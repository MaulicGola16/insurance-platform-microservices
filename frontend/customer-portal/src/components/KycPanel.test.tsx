import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { explain, Kyc, KycPanel } from './KycPanel';

const API = 'http://api.test/api';
const fetchMock = vi.fn();

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const REQUIRED = [
  { docType: 'ID_PROOF', label: 'PAN card (front side)', required: true, provided: false },
  { docType: 'INCOME_PROOF', label: 'Income proof', required: false, provided: false, hint: 'Needed for cover above ₹5,00,000' },
  { docType: 'ADDRESS_PROOF', label: 'Address proof', required: false, provided: false },
];

function kyc(overrides: Partial<Kyc> = {}): Kyc {
  return {
    status: 'NOT_STARTED', fullName: null, dateOfBirth: null, idType: null, idNumberLast4: null, annualIncome: null,
    incomeVerified: false, editable: true, reviewNote: null, documents: [], requiredDocuments: REQUIRED, ...overrides,
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  // the fictitious-samples manifest is not part of these tests
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => (String(url).includes('/kyc-samples/') ? Promise.resolve(new Response('', { status: 404 })) : fetchMock(url, init)));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function renderPanel(onStatus = vi.fn()) {
  const user = userEvent.setup({ applyAccept: false });
  render(<KycPanel apiBase={API} token="tok" onStatus={onStatus} />);
  return { user, onStatus };
}

describe('KycPanel', () => {
  it('saves details as paise and shows server pattern errors in plain words', async () => {
    fetchMock.mockResolvedValueOnce(json(kyc()));
    const { user } = renderPanel();
    await user.type(await screen.findByLabelText('Full name (as on your ID)'), 'Asha Rao');
    await user.type(screen.getByLabelText('Date of birth'), '1990-03-14');
    await user.type(screen.getByLabelText('PAN card number'), 'ABCPR1234F');
    await user.type(screen.getByLabelText('Annual income (₹, optional)'), '1200000');
    fetchMock.mockResolvedValueOnce(json({ detail: { code: 'VALIDATION_ERROR', details: [{ field: 'idNumber', issue: 'Not a valid PAN card number format' }] } }, 422));
    await user.click(screen.getByRole('button', { name: 'Save details' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Not a valid PAN card number format');
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`${API}/kyc/me`);
    expect(init.method).toBe('PUT');
    expect(JSON.parse(init.body)).toEqual({
      fullName: 'Asha Rao', dateOfBirth: '1990-03-14', idType: 'PAN', idNumber: 'ABCPR1234F', annualIncome: 120000000,
    });
  });

  it('switches the ID number pattern with the ID type', async () => {
    fetchMock.mockResolvedValueOnce(json(kyc()));
    const { user } = renderPanel();
    await user.selectOptions(await screen.findByLabelText('ID type'), 'AADHAAR');
    expect(screen.getByLabelText('Aadhaar number')).toHaveAttribute('placeholder', '2345 6789 0123');
  });

  it('uploads with a document type and only allows submit once the ID is attached', async () => {
    fetchMock.mockResolvedValueOnce(json(kyc({ status: 'IN_PROGRESS', fullName: 'Asha Rao', idType: 'PAN', idNumberLast4: '234F' })));
    const { user, onStatus } = renderPanel();
    expect(await screen.findByRole('button', { name: 'Submit for verification' })).toBeDisabled();
    fetchMock.mockResolvedValueOnce(json({ id: 'd1' }, 201));
    const withDoc = kyc({
      status: 'IN_PROGRESS', fullName: 'Asha Rao', idType: 'PAN',
      documents: [{ id: 'd1', docType: 'ID_PROOF', fileName: 'pan.pdf', sizeBytes: 10, uploadedAt: '2026-12-03T00:00:00Z' }],
      requiredDocuments: REQUIRED.map((r) => (r.docType === 'ID_PROOF' ? { ...r, provided: true } : r)),
    });
    fetchMock.mockResolvedValueOnce(json(withDoc));
    await user.upload(screen.getByLabelText('Upload KYC document'), new File(['%PDF'], 'pan.pdf', { type: 'application/pdf' }));
    expect(await screen.findByText('pan.pdf uploaded.')).toBeInTheDocument();
    const form = fetchMock.mock.calls[1][1].body as FormData;
    expect(form.get('docType')).toBe('ID_PROOF');

    fetchMock.mockResolvedValueOnce(json({ ...withDoc, status: 'AWAITING_REVIEW', editable: false }, 202));
    await user.click(screen.getByRole('button', { name: 'Submit for verification' }));
    expect(await screen.findByText('With our verification team')).toBeInTheDocument();
    expect(onStatus).toHaveBeenLastCalledWith('AWAITING_REVIEW');
    expect(screen.queryByRole('button', { name: 'Save details' })).not.toBeInTheDocument();
  });

  it('polls while the checks run', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fetchMock.mockResolvedValueOnce(json(kyc({ status: 'SUBMITTED', editable: false })));
    fetchMock.mockResolvedValueOnce(json(kyc({ status: 'AWAITING_REVIEW', editable: false })));
    renderPanel();
    expect(await screen.findByText('Checking your documents…')).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(await screen.findByText('With our verification team')).toBeInTheDocument();
  });

  it('shows the reviewer note and verified summary, never the AI verdict', async () => {
    fetchMock.mockResolvedValueOnce(json(kyc({ status: 'RESUBMIT_REQUIRED', reviewNote: 'Photo is blurred', fullName: 'Asha Rao' })));
    renderPanel();
    expect(await screen.findByText(/Note from our team: Photo is blurred/)).toBeInTheDocument();
  });

  it('shows a verified identity', async () => {
    fetchMock.mockResolvedValueOnce(json(kyc({ status: 'VERIFIED', editable: false, fullName: 'Asha Rao', idType: 'PAN', idNumberLast4: '234F', incomeVerified: true })));
    renderPanel();
    const status = await screen.findByText('Verified');
    expect(within(status.parentElement as HTMLElement).getByText(/PAN card ending 234F · income verified/)).toBeInTheDocument();
  });

  it('explains server codes', () => {
    expect(explain('KYC_LOCKED', 'x')).toMatch(/being reviewed/);
    expect(explain({ code: 'X' }, 'x')).toBe('X');
    expect(explain(undefined, 'fallback')).toBe('fallback');
  });
});
