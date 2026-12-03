import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Claim, Claims, NEXT } from './Claims';
import { maskRecipient, rupees, statusClass } from './Records';

const API = 'http://api.test/api';
const fetchMock = vi.fn();

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

async function errorMessage(response: Response) {
  const body = await response.json().catch(() => ({})) as { detail?: string };
  return body.detail || `${response.status}`;
}

function claim(overrides: Partial<Claim> = {}): Claim {
  return {
    id: 'c1', claimNumber: 'CLM-2026-000001', policyId: 'p1', customerId: 'u1', incidentDate: '2026-12-01',
    claimedAmount: 500000, approvedAmount: null, currency: 'INR', description: 'Hospital stay after a fall',
    status: 'UNDER_REVIEW', decisionReason: null, createdAt: '2026-12-02T00:00:00Z', updatedAt: '2026-12-02T00:00:00Z',
    documents: [{ id: 'd1', fileName: 'bill.pdf', contentType: 'application/pdf', sizeBytes: 4096, uploadedAt: '2026-12-02T00:00:00Z' }],
    ...overrides,
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  // The AI panel asks for the latest assessment; these tests cover the manual flow, so there is none.
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => (
    String(url).endsWith('/assessments/latest')
      ? Promise.resolve(json({ detail: 'ASSESSMENT_NOT_FOUND' }, 404))
      : String(url).endsWith('/timeline')
        ? Promise.resolve(json({ items: [{ id: 'e1', kind: 'FILED', status: 'SUBMITTED', note: null, createdAt: '2026-12-02T00:00:00Z', actorRole: 'CUSTOMER' }] }))
        : fetchMock(url, init)
  ));
});
afterEach(() => vi.unstubAllGlobals());

function renderClaims(role = 'ADMIN', onChanged = vi.fn()) {
  const user = userEvent.setup();
  render(<Claims apiBase={API} token="tok" role={role} errorMessage={errorMessage} onChanged={onChanged} />);
  return { user, onChanged };
}

async function openFirst(user: ReturnType<typeof userEvent.setup>, detail: Claim) {
  fetchMock.mockResolvedValueOnce(json(detail));
  await user.click(await screen.findByRole('button', { name: `Open ${detail.claimNumber}` }));
  return screen.findByRole('region', { name: `Claim ${detail.claimNumber}` });
}

describe('Claims', () => {
  it('lists claims and shows the detail with documents', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [claim()] }));
    const { user } = renderClaims();
    const panel = await openFirst(user, claim());
    expect(within(panel).getByText('Hospital stay after a fall')).toBeInTheDocument();
    expect(within(panel).getByText('bill.pdf')).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: 'Reject' })).toBeInTheDocument();
  });

  it('approves with amount in paise and a reason, then refreshes', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [claim()] }));
    const { user, onChanged } = renderClaims();
    const panel = await openFirst(user, claim());

    await user.click(within(panel).getByRole('button', { name: 'Approve' }));
    const amount = within(panel).getByLabelText('Approved amount (₹)');
    await user.clear(amount);
    await user.type(amount, '4000');
    await user.type(within(panel).getByLabelText(/Reason/), 'Bills verified');
    fetchMock.mockResolvedValueOnce(json(claim({ status: 'APPROVED', approvedAmount: 400000, decisionReason: 'Bills verified' })));
    fetchMock.mockResolvedValueOnce(json({ items: [claim({ status: 'APPROVED' })] }));
    await user.click(within(panel).getByRole('button', { name: 'Confirm: Approve' }));

    expect(await screen.findByRole('status')).toHaveTextContent('CLM-2026-000001 is now approved.');
    const [url, init] = fetchMock.mock.calls[2];
    expect(url).toBe(`${API}/claims/c1/status`);
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(init.body)).toEqual({ status: 'APPROVED', approvedAmount: 400000, reason: 'Bills verified' });
    expect(onChanged).toHaveBeenCalledOnce();
    expect(within(panel).getByRole('button', { name: 'Mark paid' })).toBeInTheDocument();
  });

  it('shows a plain-language error for a stale transition', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [claim({ status: 'SUBMITTED' })] }));
    const { user } = renderClaims();
    const panel = await openFirst(user, claim({ status: 'SUBMITTED' }));
    await user.click(within(panel).getByRole('button', { name: 'Start review' }));
    fetchMock.mockResolvedValueOnce(json({ detail: 'INVALID_STATE' }, 409));
    await user.click(within(panel).getByRole('button', { name: 'Confirm: Start review' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('changed state in the meantime');
  });

  it('is read-only for agents', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [claim()] }));
    const { user } = renderClaims('AGENT');
    const panel = await openFirst(user, claim());
    expect(within(panel).queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(within(panel).getByText(/only admins can decide/)).toBeInTheDocument();
  });

  it('filters by status through the API', async () => {
    fetchMock.mockResolvedValue(json({ items: [] }));
    const { user } = renderClaims();
    await user.selectOptions(await screen.findByLabelText('Status'), 'PAID');
    await waitFor(() => expect(fetchMock).toHaveBeenLastCalledWith(`${API}/claims?size=100&status=PAID`, expect.anything()));
    expect(await screen.findByText('No claims with status paid.')).toBeInTheDocument();
  });

  it('downloads a claim document with the token', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [claim()] }));
    const { user } = renderClaims();
    const panel = await openFirst(user, claim());
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }));
    fetchMock.mockResolvedValueOnce(new Response(new Blob(['%PDF'])));
    await user.click(within(panel).getByRole('button', { name: 'Download bill.pdf' }));
    await waitFor(() => expect(fetchMock).toHaveBeenLastCalledWith(`${API}/claims/c1/documents/d1`, { headers: { Authorization: 'Bearer tok' } }));
  });
});

describe('helpers', () => {
  it('encodes the claim state machine', () => {
    expect(NEXT.SUBMITTED).toEqual(['UNDER_REVIEW', 'REJECTED']);
    expect(NEXT.APPROVED).toEqual(['PAID']);
    expect(NEXT.PAID).toBeUndefined();
  });

  it('masks recipients and formats money', () => {
    expect(maskRecipient('+919876543210')).toBe('•••3210');
    expect(maskRecipient('asha@example.local')).toBe('a•••@example.local');
    expect(maskRecipient(null)).toBe('—');
    expect(rupees(1076569)).toContain('10,766');
    expect(rupees(null)).toBe('—');
    expect(statusClass('ACTIVE')).toBe('status-approved');
    expect(statusClass('REJECTED')).toBe('status-rejected');
    expect(statusClass('PENDING_PAYMENT')).toBe('status-open');
  });
});
