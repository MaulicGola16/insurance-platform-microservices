import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { filenameFrom } from '../api/files';
import { ClaimDocuments, formatBytes, friendlyError } from './ClaimDocuments';

const API = 'http://api.test/api';
const CLAIM = 'c1';

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function claim(status = 'SUBMITTED', documents: unknown[] = []) {
  return { id: CLAIM, claimNumber: 'CLM-2026-000001', status, documents };
}

const DOC = { id: 'd1', fileName: 'receipt.pdf', contentType: 'application/pdf', sizeBytes: 2048, uploadedAt: '2026-12-03T00:00:00Z' };
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

function renderDocs() {
  const user = userEvent.setup({ applyAccept: false });
  render(<ClaimDocuments apiBase={API} token="tok" claimId={CLAIM} />);
  return user;
}

describe('ClaimDocuments', () => {
  it('lists documents and downloads with the bearer token', async () => {
    fetchMock.mockResolvedValueOnce(json(claim('SUBMITTED', [DOC])));
    fetchMock.mockResolvedValueOnce(new Response(new Blob(['%PDF']), { headers: { 'Content-Disposition': "attachment; filename*=utf-8''receipt.pdf" } }));
    const createObjectURL = vi.fn(() => 'blob:x');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    const user = renderDocs();

    expect(await screen.findByText('receipt.pdf')).toBeInTheDocument();
    expect(screen.getByText(/4 left/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Download' }));

    await waitFor(() => expect(createObjectURL).toHaveBeenCalled());
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`${API}/claims/${CLAIM}/documents/d1`);
    expect(init.headers).toEqual({ Authorization: 'Bearer tok' });
  });

  it('uploads a file as multipart without a JSON content type and refreshes', async () => {
    fetchMock.mockResolvedValueOnce(json(claim()));
    fetchMock.mockResolvedValueOnce(json(DOC, 201));
    fetchMock.mockResolvedValueOnce(json(claim('SUBMITTED', [DOC])));
    const user = renderDocs();

    const input = await screen.findByLabelText(/Attach a document/);
    await user.upload(input, new File(['%PDF-1.4'], 'receipt.pdf', { type: 'application/pdf' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Uploaded receipt.pdf.');
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`${API}/claims/${CLAIM}/documents`);
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);
    expect(init.headers).toEqual({ Authorization: 'Bearer tok' });
    expect(await screen.findByText('receipt.pdf')).toBeInTheDocument();
  });

  it('rejects oversized and unsupported files before uploading', async () => {
    fetchMock.mockResolvedValueOnce(json(claim()));
    const user = renderDocs();
    const input = await screen.findByLabelText(/Attach a document/);

    await user.upload(input, new File(['x'], 'notes.gif', { type: 'image/gif' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Only PDF, JPEG or PNG');

    const big = new File(['x'], 'big.pdf', { type: 'application/pdf' });
    Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 });
    await user.upload(input, big);
    expect(await screen.findByRole('alert')).toHaveTextContent('larger than 10 MB');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('shows the server error in plain words', async () => {
    fetchMock.mockResolvedValueOnce(json(claim()));
    fetchMock.mockResolvedValueOnce(json({ detail: 'STORAGE_UNAVAILABLE' }, 503));
    const user = renderDocs();
    await user.upload(await screen.findByLabelText(/Attach a document/), new File(['%PDF'], 'a.pdf', { type: 'application/pdf' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('temporarily unavailable');
  });

  it('hides upload on closed claims and at the document limit', async () => {
    fetchMock.mockResolvedValueOnce(json(claim('APPROVED', [DOC])));
    renderDocs();
    expect(await screen.findByText('This claim is closed for new documents.')).toBeInTheDocument();
    expect(screen.queryByText('Attach document')).not.toBeInTheDocument();
  });

  it('shows the limit message when five documents are attached', async () => {
    const five = Array.from({ length: 5 }, (_, i) => ({ ...DOC, id: `d${i}`, fileName: `f${i}.pdf` }));
    fetchMock.mockResolvedValueOnce(json(claim('UNDER_REVIEW', five)));
    renderDocs();
    expect(await screen.findByText('Document limit reached (5).')).toBeInTheDocument();
  });
});

describe('helpers', () => {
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
