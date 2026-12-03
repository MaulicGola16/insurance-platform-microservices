import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ClaimTimeline, eventTitle } from './ClaimTimeline';

const API = 'http://api.test/api';
const fetchMock = vi.fn();
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const errorMessage = async (r: Response) => `${r.status}`;

const EVENTS = [
  { id: 'e1', kind: 'FILED', status: 'SUBMITTED', note: null, createdAt: '2026-12-02T00:00:00Z', actorRole: 'CUSTOMER', visibleToCustomer: true },
  { id: 'e2', kind: 'NOTE', status: null, note: 'Possible duplicate', createdAt: '2026-12-02T01:00:00Z', actorRole: 'ADMIN', visibleToCustomer: false },
];

beforeEach(() => { fetchMock.mockReset(); vi.stubGlobal('fetch', fetchMock); });
afterEach(() => vi.unstubAllGlobals());

describe('ClaimTimeline', () => {
  it('shows events, marks internal notes and adds a customer-visible note', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: EVENTS }));
    const user = userEvent.setup();
    render(<ClaimTimeline apiBase={API} token="tok" role="ADMIN" claimId="c1" refreshKey={0} errorMessage={errorMessage} />);
    expect(await screen.findByText('Claim filed')).toBeInTheDocument();
    expect(screen.getByText('Possible duplicate').closest('li')).toHaveClass('internal');

    await user.type(screen.getByPlaceholderText(/Shown to the customer/), 'We called the hospital');
    fetchMock.mockResolvedValueOnce(json({ id: 'e3' }, 201));
    fetchMock.mockResolvedValueOnce(json({ items: EVENTS }));
    await user.click(screen.getByRole('button', { name: 'Add note' }));
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`${API}/claims/c1/notes`);
    expect(JSON.parse(init.body)).toEqual({ note: 'We called the hospital', visibleToCustomer: true });
  });

  it('has no note form for customers and titles status changes', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [] }));
    render(<ClaimTimeline apiBase={API} token="tok" role="CUSTOMER" claimId="c1" refreshKey={0} errorMessage={errorMessage} />);
    expect(screen.queryByRole('button', { name: 'Add note' })).not.toBeInTheDocument();
    expect(eventTitle({ id: null, kind: 'STATUS_CHANGED', status: 'UNDER_REVIEW', note: null, createdAt: '', actorRole: null })).toBe('Status: under review');
  });
});
