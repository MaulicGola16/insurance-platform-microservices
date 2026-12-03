import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { filenameFrom } from '../api/files';
import { ClaimDocuments, docTypeOptions, formatBytes, friendlyError, PROGRESS } from './ClaimDocuments';

const API = 'http://api.test/api';
const CLAIM = 'c1';

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const REQUIRED = [
  { docType: 'HOSPITAL_BILL', label: 'Final hospital bill', provided: false },
  { docType: 'DISCHARGE_SUMMARY', label: 'Discharge summary', provided: false },
  { docType: 'ID_PROOF', label: 'Photo ID of the insured', provided: false },
];

function claim(status = 'SUBMITTED', documents: unknown[] = [], extra: Record<string, unknown> = {}) {
  return { id: CLAIM, claimNumber: 'CLM-2026-000001', status, documents, productType: 'HEALTH', requiredDocuments: REQUIRED, assessmentStatus: 'NONE', requestedInformation: [], ...extra };
}

const DOC = { id: 'd1', fileName: 'receipt.pdf', contentType: 'application/pdf', docType: 'HOSPITAL_BILL', sizeBytes: 2048, uploadedAt: '2026-12-03T00:00:00Z' };
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function renderDocs(onUpdated = vi.fn()) {
  const user = userEvent.setup({ applyAccept: false });
  render(<ClaimDocuments apiBase={API} token="tok" claimId={CLAIM} onUpdated={onUpdated} />);
  return { user, onUpdated };
}

describe('ClaimDocuments', () => {
  it('shows the required-document checklist and the document type of each file', async () => {
    fetchMock.mockResolvedValueOnce(json(claim('SUBMITTED', [DOC], { requiredDocuments: [{ ...REQUIRED[0], provided: true }, REQUIRED[1], REQUIRED[2]] })));
    renderDocs();
    const list = await screen.findByRole('list', { name: 'Required documents' });
    expect(list).toHaveTextContent('✓Final hospital bill');
    expect(list).toHaveTextContent('Discharge summary · needed');
    expect(screen.getByText(/receipt\.pdf/)).toHaveTextContent('Final hospital bill');
  });

  it('lists documents and downloads with the bearer token', async () => {
    fetchMock.mockResolvedValueOnce(json(claim('SUBMITTED', [DOC])));
    fetchMock.mockResolvedValueOnce(new Response(new Blob(['%PDF']), { headers: { 'Content-Disposition': "attachment; filename*=utf-8''receipt.pdf" } }));
    const createObjectURL = vi.fn(() => 'blob:x');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    const { user } = renderDocs();

    await user.click(await screen.findByRole('button', { name: 'Download' }));
    await waitFor(() => expect(createObjectURL).toHaveBeenCalled());
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`${API}/claims/${CLAIM}/documents/d1`);
    expect(init.headers).toEqual({ Authorization: 'Bearer tok' });
  });

  it('uploads with the chosen document type as multipart', async () => {
    fetchMock.mockResolvedValueOnce(json(claim()));
    fetchMock.mockResolvedValueOnce(json(DOC, 201));
    fetchMock.mockResolvedValueOnce(json(claim('SUBMITTED', [DOC])));
    const { user } = renderDocs();

    await user.selectOptions(await screen.findByLabelText('Document type'), 'DISCHARGE_SUMMARY');
    await user.upload(screen.getByLabelText(/Attach a document/), new File(['%PDF-1.4'], 'summary.pdf', { type: 'application/pdf' }));

    expect(await screen.findByText('Uploaded summary.pdf as Discharge summary.')).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`${API}/claims/${CLAIM}/documents`);
    expect(init.headers).toEqual({ Authorization: 'Bearer tok' });
    const body = init.body as FormData;
    expect(body.get('docType')).toBe('DISCHARGE_SUMMARY');
    expect((body.get('file') as File).name).toBe('summary.pdf');
  });

  it('defaults the document type to the first missing required document', async () => {
    fetchMock.mockResolvedValueOnce(json(claim()));
    renderDocs();
    expect(await screen.findByLabelText('Document type')).toHaveValue('HOSPITAL_BILL');
  });

  it('rejects oversized and unsupported files before uploading', async () => {
    fetchMock.mockResolvedValueOnce(json(claim()));
    const { user } = renderDocs();
    const input = await screen.findByLabelText(/Attach a document/);

    await user.upload(input, new File(['x'], 'notes.gif', { type: 'image/gif' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Only PDF, JPEG or PNG');

    const big = new File(['x'], 'big.pdf', { type: 'application/pdf' });
    Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 });
    await user.upload(input, big);
    expect(await screen.findByRole('alert')).toHaveTextContent('larger than 10 MB');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('submits for review, warns about missing documents and reports progress without any verdict', async () => {
    const billProvided = { requiredDocuments: [{ ...REQUIRED[0], provided: true }, REQUIRED[1], REQUIRED[2]] };
    fetchMock.mockResolvedValueOnce(json(claim('SUBMITTED', [DOC], billProvided)));
    fetchMock.mockResolvedValueOnce(json({ id: 'a1', claimId: CLAIM, status: 'PENDING' }, 202));
    fetchMock.mockResolvedValueOnce(json(claim('UNDER_REVIEW', [DOC], { ...billProvided, assessmentStatus: 'AWAITING_REVIEW' })));
    const { user, onUpdated } = renderDocs();

    const warning = await screen.findByText((_, el) => el?.tagName === 'SMALL' && Boolean(el.textContent?.startsWith('Still missing:')));
    expect(warning).toHaveTextContent('Still missing: Discharge summary, Photo ID of the insured.');
    await user.click(screen.getByRole('button', { name: 'Submit for review' }));

    expect(await screen.findByText(PROGRESS.AWAITING_REVIEW)).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][0]).toBe(`${API}/claims/${CLAIM}/assessments`);
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    expect(screen.queryByRole('button', { name: /Submit/ })).not.toBeInTheDocument();
    expect(onUpdated).toHaveBeenLastCalledWith({ id: CLAIM, status: 'UNDER_REVIEW' });
  });

  it('polls while the check is running', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fetchMock.mockResolvedValueOnce(json(claim('UNDER_REVIEW', [DOC], { assessmentStatus: 'PENDING' })));
    fetchMock.mockResolvedValueOnce(json(claim('UNDER_REVIEW', [DOC], { assessmentStatus: 'AWAITING_REVIEW' })));
    renderDocs();
    expect(await screen.findByText(PROGRESS.PENDING)).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(await screen.findByText(PROGRESS.AWAITING_REVIEW)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('shows what the claims officer asked for and allows resubmitting', async () => {
    fetchMock.mockResolvedValueOnce(json(claim('UNDER_REVIEW', [DOC], { assessmentStatus: 'REVIEWED', requestedInformation: ['Photo ID of the insured'] })));
    renderDocs();
    const heading = await screen.findByText('The claims officer needs:');
    expect(heading.parentElement).toHaveTextContent('The claims officer needs:Photo ID of the insured');
    expect(screen.getByRole('button', { name: 'Submit again for review' })).toBeInTheDocument();
  });

  it('shows the server error in plain words', async () => {
    fetchMock.mockResolvedValueOnce(json(claim('SUBMITTED', [DOC])));
    fetchMock.mockResolvedValueOnce(json({ detail: 'ASSESSMENT_IN_PROGRESS' }, 409));
    const { user } = renderDocs();
    await user.click(await screen.findByRole('button', { name: 'Submit for review' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('already being checked');
  });

  it('hides upload and review on closed claims', async () => {
    fetchMock.mockResolvedValueOnce(json(claim('APPROVED', [DOC], { assessmentStatus: 'REVIEWED' })));
    renderDocs();
    expect(await screen.findByText('This claim is closed for new documents.')).toBeInTheDocument();
    expect(screen.queryByText('Attach document')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Submit/ })).not.toBeInTheDocument();
  });

  it('shows the limit message when five documents are attached', async () => {
    const five = Array.from({ length: 5 }, (_, i) => ({ ...DOC, id: `d${i}`, fileName: `f${i}.pdf` }));
    fetchMock.mockResolvedValueOnce(json(claim('UNDER_REVIEW', five)));
    renderDocs();
    expect(await screen.findByText('Document limit reached (5).')).toBeInTheDocument();
  });
});

describe('helpers', () => {
  it('orders document types: missing required, product extras, provided, other', () => {
    const required = [{ ...REQUIRED[0], provided: true }, REQUIRED[1], REQUIRED[2]];
    expect(docTypeOptions('HEALTH', required)).toEqual(['DISCHARGE_SUMMARY', 'ID_PROOF', 'MEDICAL_REPORT', 'PAYMENT_RECEIPT', 'HOSPITAL_BILL', 'OTHER']);
    expect(docTypeOptions(null, [])).toEqual(['OTHER']);
  });

  it('parses Content-Disposition filenames', () => {
    expect(filenameFrom("attachment; filename*=utf-8''my%20claim.pdf", 'x')).toBe('my claim.pdf');
    expect(filenameFrom('attachment; filename="POL-1.pdf"', 'x')).toBe('POL-1.pdf');
    expect(filenameFrom(null, 'fallback.pdf')).toBe('fallback.pdf');
  });

  it('formats sizes and maps error codes', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2 KB');
    expect(formatBytes(3 * 1024 * 1024)).toBe('3.0 MB');
    expect(friendlyError('TOO_MANY_DOCUMENTS')).toMatch(/at most 5/);
    expect(friendlyError('Something else')).toBe('Something else');
  });
});
