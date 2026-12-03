import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Application, KycReviews, label } from './KycReviews';

const API = 'http://api.test/api';
const CID = 'c0000000-0000-4000-8000-000000000001';
const fetchMock = vi.fn();

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

async function errorMessage(response: Response) {
  const body = await response.json().catch(() => ({})) as { detail?: string };
  return body.detail || `${response.status}`;
}

function application(overrides: Partial<Application> = {}): Application {
  return {
    customerId: CID, status: 'AWAITING_REVIEW', fullName: 'Asha Rao', dateOfBirth: '1990-03-14', idType: 'PAN',
    idNumberLast4: '234F', annualIncome: 120000000, incomeVerified: false, reviewNote: null, submittedAt: '2026-12-03T00:00:00Z',
    documents: [{ id: 'd1', docType: 'ID_PROOF', fileName: 'pan.pdf', sizeBytes: 100 }, { id: 'd2', docType: 'INCOME_PROOF', fileName: 'form16.pdf', sizeBytes: 100 }],
    check: {
      id: 'k1', status: 'COMPLETED', recommendation: 'NEEDS_MORE_INFO', confidenceBand: 'MEDIUM', summary: 'Name differs slightly',
      model: 'gpt-4.1-mini', error: null, completedAt: '2026-12-03T00:01:00Z',
      redFlags: [{ severity: 'HIGH', text: 'AI suggested verification but a pattern / keyword check failed' }],
      findings: [{
        documentId: 'd1', docType: 'ID_PROOF', fileName: 'pan.pdf', detectedType: 'PAN', concerns: [], signals: [],
        checks: [
          { code: 'KEYWORDS', label: 'Issuer keywords present', passed: true, detail: 'Found: income tax department', hard: false },
          { code: 'ID_NUMBER_MATCH', label: 'PAN card number matches', passed: false, detail: 'none ending 234F', hard: true },
        ],
      }],
    },
    ...overrides,
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

async function openFirst() {
  const user = userEvent.setup();
  fetchMock.mockResolvedValueOnce(json({ items: [{ customerId: CID, status: 'AWAITING_REVIEW', fullName: 'Asha Rao', idType: 'PAN', idNumberLast4: '234F', submittedAt: null }] }));
  render(<KycReviews apiBase={API} token="tok" role="ADMIN" errorMessage={errorMessage} />);
  fetchMock.mockResolvedValueOnce(json(application()));
  await user.click(await screen.findByRole('button', { name: 'Open KYC of Asha Rao' }));
  const panel = await screen.findByRole('region', { name: 'KYC of Asha Rao' });
  return { user, panel };
}

describe('KycReviews', () => {
  it('lists waiting applications and shows pattern / keyword checks with the AI suggestion', async () => {
    const { panel } = await openFirst();
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/kyc/applications?size=100&status=AWAITING_REVIEW`);
    expect(within(panel).getByText('AI suggests: Needs more information')).toBeInTheDocument();
    expect(within(panel).getByText('none ending 234F')).toBeInTheDocument();
    expect(within(panel).getByText(/pattern \/ keyword check failed/)).toBeInTheDocument();
    expect(within(panel).getAllByText('(advisory)')).toHaveLength(1);
  });

  it('approves with income verified', async () => {
    const { user, panel } = await openFirst();
    await user.click(within(panel).getByRole('button', { name: 'Approve KYC' }));
    await user.click(within(panel).getByLabelText(/Income proof checked/));
    fetchMock.mockResolvedValueOnce(json(application({ status: 'VERIFIED', incomeVerified: true })));
    fetchMock.mockResolvedValueOnce(json({ items: [] }));
    await user.click(within(panel).getByRole('button', { name: 'Confirm' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Asha Rao is now verified.');
    const [url, init] = fetchMock.mock.calls[2];
    expect(url).toBe(`${API}/kyc/applications/${CID}/review`);
    expect(JSON.parse(init.body)).toEqual({ decision: 'APPROVE', note: null, incomeVerified: true });
  });

  it('requires a note to ask for resubmission and shows server errors in plain words', async () => {
    const { user, panel } = await openFirst();
    await user.click(within(panel).getByRole('button', { name: 'Ask to resubmit' }));
    expect(within(panel).getByLabelText(/Note to the customer/)).toBeRequired();
    await user.type(within(panel).getByLabelText(/Note to the customer/), 'Photo is blurred');
    fetchMock.mockResolvedValueOnce(json({ detail: 'INVALID_STATE' }, 409));
    await user.click(within(panel).getByRole('button', { name: 'Confirm' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('not waiting for review');
  });

  it('downloads a document with the token', async () => {
    const { user, panel } = await openFirst();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }));
    fetchMock.mockResolvedValueOnce(new Response(new Blob(['%PDF'])));
    await user.click(within(panel).getByRole('button', { name: 'Download pan.pdf' }));
    expect(fetchMock).toHaveBeenLastCalledWith(`${API}/kyc/applications/${CID}/documents/d1`, { headers: { Authorization: 'Bearer tok' } });
  });

  it('is closed to agents', () => {
    render(<KycReviews apiBase={API} token="tok" role="AGENT" errorMessage={errorMessage} />);
    expect(screen.getByText(/only admins can review/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('labels statuses', () => {
    expect(label('RESUBMIT_REQUIRED')).toBe('resubmit required');
  });
});
