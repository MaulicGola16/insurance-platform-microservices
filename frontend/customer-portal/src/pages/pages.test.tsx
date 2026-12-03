import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import { Checkout, expiryProblem, formatCardNumber, luhnValid, TEST_CARDS, tokenFor } from './Checkout';
import { ClaimTimeline, timelineTitle } from './Claims';
import { summarise } from './Dashboard';

const fetchMock = vi.fn();
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

const POLICY = { id: 'p1', status: 'PENDING_PAYMENT', premiumAmount: 250000, planName: 'Silver', productType: 'MOTOR', sumInsured: 30000000 };

describe('checkout helpers', () => {
  it('formats, validates and maps test cards without sending numbers', () => {
    expect(formatCardNumber('4242424242424242999')).toBe('4242 4242 4242 4242');
    expect(TEST_CARDS.every((c) => luhnValid(c.number))).toBe(true);
    expect(luhnValid('4242 4242 4242 4241')).toBe(false);
    expect(tokenFor('4000000000009995')).toBe('tok_mock_insufficient_funds');
    expect(tokenFor('5555 5555 5555 4444')).toBeNull();
  });

  it('checks expiry', () => {
    const now = new Date(2026, 11, 3);
    expect(expiryProblem('12/30', now)).toBeNull();
    expect(expiryProblem('12/26', now)).toBeNull();
    expect(expiryProblem('11/26', now)).toBe('This card has expired');
    expect(expiryProblem('13/30', now)).toBe('Month must be 01–12');
    expect(expiryProblem('1230', now)).toBe('Use MM/YY');
  });
});

function renderCheckout(onPaid = vi.fn()) {
  const user = userEvent.setup();
  fetchMock.mockResolvedValueOnce(json(POLICY));
  render(
    <MemoryRouter initialEntries={['/pay/p1']}>
      <Routes><Route path="/pay/:policyId" element={<Checkout token="tok" onPaid={onPaid} />} /></Routes>
    </MemoryRouter>,
  );
  return { user, onPaid };
}

async function fillCard(user: ReturnType<typeof userEvent.setup>, number: string) {
  await user.type(screen.getByLabelText('Name on card'), 'Asha Rao');
  await user.clear(screen.getByLabelText('Card number'));
  await user.type(screen.getByLabelText('Card number'), number);
  await user.clear(screen.getByLabelText('Expiry (MM/YY)'));
  await user.type(screen.getByLabelText('Expiry (MM/YY)'), '12/30');
  await user.clear(screen.getByLabelText('CVC'));
  await user.type(screen.getByLabelText('CVC'), '123');
}

describe('Checkout', () => {
  it('sends only the mock token and shows a receipt', async () => {
    const { user, onPaid } = renderCheckout();
    expect(await screen.findByRole('button', { name: 'Pay ₹2,500.00' })).toBeEnabled();
    await fillCard(user, '4242424242424242');
    fetchMock.mockResolvedValueOnce(json({ id: 'pay1', status: 'SUCCEEDED', amount: 250000, method: 'CARD' }, 201));
    await user.click(screen.getByRole('button', { name: 'Pay ₹2,500.00' }));
    expect(await screen.findByText('Payment received')).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toMatch(/\/payments$/);
    const body = JSON.parse(init.body);
    expect(body).toEqual({ policyId: 'p1', method: 'CARD', paymentToken: 'tok_mock_success' });
    expect(init.body).not.toContain('4242');
    expect(onPaid).toHaveBeenCalledOnce();
  });

  it('explains a declined payment and counts attempts', async () => {
    const { user } = renderCheckout();
    await screen.findByRole('button', { name: 'Pay ₹2,500.00' });
    await fillCard(user, '4000000000009995');
    fetchMock.mockResolvedValueOnce(json({ id: 'pay2', status: 'FAILED', amount: 250000, method: 'CARD', failureReason: 'INSUFFICIENT_FUNDS' }, 201));
    await user.click(screen.getByRole('button', { name: 'Pay ₹2,500.00' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('insufficient funds');
    expect(screen.getByText(/Failed attempts: 1 of 3/)).toBeInTheDocument();
  });

  it('rejects non-test cards before calling the server', async () => {
    const { user } = renderCheckout();
    await screen.findByRole('button', { name: 'Pay ₹2,500.00' });
    await fillCard(user, '5555555555554444');
    await user.click(screen.getByRole('button', { name: 'Pay ₹2,500.00' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('use one of the test cards');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('fills a test card from the table', async () => {
    const { user } = renderCheckout();
    await screen.findByRole('button', { name: 'Pay ₹2,500.00' });
    await user.click(screen.getByRole('button', { name: '4000 0000 0000 0002' }));
    expect(screen.getByLabelText('Card number')).toHaveValue('4000 0000 0000 0002');
  });
});

describe('dashboard + timeline', () => {
  it('summarises cover, dues and open claims', () => {
    const s = summarise(
      [{ id: 'a', status: 'ACTIVE', sumInsured: 50000000 }, { id: 'b', status: 'PENDING_PAYMENT', premiumAmount: 250000 }, { id: 'c', status: 'CANCELLED', sumInsured: 1 }],
      [{ id: 'x', claimNumber: 'C1', status: 'UNDER_REVIEW', claimedAmount: 1 }, { id: 'y', claimNumber: 'C2', status: 'PAID', claimedAmount: 1 }],
    );
    expect(s).toEqual({ activeCount: 1, activeCover: 50000000, dueCount: 1, dueAmount: 250000, openClaims: 1 });
  });

  it('renders the customer timeline', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [
      { id: null, kind: 'FILED', status: 'SUBMITTED', note: null, createdAt: '2026-12-03T09:00:00Z' },
      { id: 'e2', kind: 'INFO_REQUESTED', status: null, note: 'Itemised hospital bill', createdAt: '2026-12-03T10:00:00Z' },
      { id: 'e3', kind: 'STATUS_CHANGED', status: 'APPROVED', note: 'Bills verified', createdAt: '2026-12-03T11:00:00Z' },
    ] }));
    render(<ClaimTimeline token="tok" claimId="c1" refreshKey={0} />);
    const list = await screen.findByRole('list', { name: 'Claim timeline' });
    expect(await within(list).findByText('Claim approved')).toBeInTheDocument();
    expect(within(list).getByText('Itemised hospital bill').closest('li')).toHaveClass('attention');
    expect(timelineTitle({ id: null, kind: 'NOTE', status: null, note: 'x', createdAt: '' })).toBe('Update from your claims officer');
  });
});

describe('App shell', () => {
  it('shows sign-in when signed out', () => {
    fetchMock.mockResolvedValue(json({ items: [] }));
    render(<MemoryRouter><App /></MemoryRouter>);
    expect(screen.getByRole('heading', { name: 'Welcome back' })).toBeInTheDocument();
  });

  it('shows the sidebar and dashboard tiles when signed in', async () => {
    localStorage.setItem('accessToken', 'tok');
    localStorage.setItem('user', JSON.stringify({ id: 'u1', email: 'asha@example.local', fullName: 'Asha Rao', role: 'CUSTOMER' }));
    fetchMock.mockImplementation((url: string) => {
      if (url.includes('/policies')) return Promise.resolve(json({ items: [POLICY] }));
      if (url.includes('/kyc/me')) return Promise.resolve(json({ status: 'VERIFIED' }));
      return Promise.resolve(json({ items: [] }));
    });
    render(<MemoryRouter><App /></MemoryRouter>);
    const nav = screen.getByRole('complementary', { name: 'Main navigation' });
    expect(within(nav).getByRole('link', { name: /Profile & KYC/ })).toHaveAttribute('href', '/profile');
    expect(await screen.findByText('1 awaiting payment')).toBeInTheDocument();
    expect(await screen.findByText('Verified')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Premium due/ })).toHaveAttribute('href', '/pay/p1');
  });
});
