import { FormEvent, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, Payment, Policy, rupees } from '../api/client';

// Simulated checkout (payment-service BR-6). The card number never leaves the browser: a published test card is
// turned into a mock gateway token here, and only the token is sent. No real money moves.
export const TEST_CARDS = [
  { number: '4242 4242 4242 4242', token: 'tok_mock_success', outcome: 'Payment succeeds' },
  { number: '4000 0000 0000 0002', token: 'tok_mock_declined', outcome: 'Card declined' },
  { number: '4000 0000 0000 9995', token: 'tok_mock_insufficient_funds', outcome: 'Insufficient funds' },
  { number: '4000 0000 0000 0069', token: 'tok_mock_expired_card', outcome: 'Expired card' },
  { number: '4000 0000 0000 0127', token: 'tok_mock_incorrect_cvc', outcome: 'Incorrect CVC' },
];
export const FAILURE_TEXT: Record<string, string> = {
  CARD_DECLINED: 'Your card was declined. Try another card.',
  INSUFFICIENT_FUNDS: 'The card has insufficient funds.',
  EXPIRED_CARD: 'The card has expired.',
  INCORRECT_CVC: 'The CVC is incorrect.',
  INVALID_TOKEN: 'The card could not be processed.',
  GATEWAY_TIMEOUT: 'The payment gateway timed out. Nothing was charged; please try again.',
};
const MAX_FAILED_ATTEMPTS = 3; // policy-service BR-9 cancels after 3 failed payments

export function digits(value: string) {
  return value.replace(/\D/g, '');
}

export function formatCardNumber(value: string) {
  return digits(value).slice(0, 16).replace(/(\d{4})(?=\d)/g, '$1 ');
}

export function luhnValid(number: string) {
  const d = digits(number);
  if (d.length < 13) return false;
  let sum = 0;
  for (let i = 0; i < d.length; i += 1) {
    let n = Number(d[d.length - 1 - i]);
    if (i % 2 === 1) { n *= 2; if (n > 9) n -= 9; }
    sum += n;
  }
  return sum % 10 === 0;
}

/** Test card → mock token; null when it is not one of the published test cards. */
export function tokenFor(number: string): string | null {
  return TEST_CARDS.find((c) => digits(c.number) === digits(number))?.token ?? null;
}

export function expiryProblem(value: string, now = new Date()): string | null {
  const m = /^(\d{2})\s*\/\s*(\d{2})$/.exec(value.trim());
  if (!m) return 'Use MM/YY';
  const month = Number(m[1]);
  const year = 2000 + Number(m[2]);
  if (month < 1 || month > 12) return 'Month must be 01–12';
  const endOfMonth = new Date(year, month, 0, 23, 59, 59);
  return endOfMonth < now ? 'This card has expired' : null;
}

type Props = { token: string; onPaid: (payment: Payment) => void };

export function Checkout({ token, onPaid }: Props) {
  const { policyId = '' } = useParams();
  const navigate = useNavigate();
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [name, setName] = useState('');
  const [card, setCard] = useState('');
  const [expiry, setExpiry] = useState('');
  const [cvc, setCvc] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [failures, setFailures] = useState(0);
  const [receipt, setReceipt] = useState<Payment | null>(null);

  useEffect(() => {
    void api<Policy>(`/policies/${policyId}`, token).then(setPolicy).catch((e: Error) => setError(e.message));
  }, [policyId, token]);

  const amount = policy?.premiumAmount ?? policy?.premiumTotal ?? 0;

  async function pay(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    if (!luhnValid(card)) { setError('That card number is not valid.'); return; }
    const mockToken = tokenFor(card);
    if (!mockToken) { setError('This is a simulator: use one of the test cards listed on the right.'); return; }
    const expiryIssue = expiryProblem(expiry);
    if (expiryIssue) { setError(expiryIssue); return; }
    if (!/^\d{3,4}$/.test(cvc)) { setError('CVC is 3 or 4 digits.'); return; }
    setBusy(true);
    try {
      const payment = await api<Payment>('/payments', token, {
        method: 'POST',
        headers: { 'Idempotency-Key': crypto.randomUUID() },
        body: JSON.stringify({ policyId, method: 'CARD', paymentToken: mockToken }),
      });
      if (payment.status === 'SUCCEEDED') {
        setReceipt(payment);
        onPaid(payment);
      } else {
        setFailures((n) => n + 1);
        setError(FAILURE_TEXT[payment.failureReason || ''] || 'The payment failed.');
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Payment failed');
    } finally {
      setBusy(false);
    }
  }

  if (receipt) {
    return (
      <section className="page">
        <div className="receipt card-surface" role="status">
          <span className="receipt-mark">✓</span>
          <h1>Payment received</h1>
          <p>{rupees(receipt.amount, true)} paid for {policy?.planName || 'your policy'}. Your policy is being activated and the schedule PDF will be ready in a moment.</p>
          <div className="actions-row"><button type="button" className="primary" onClick={() => navigate('/policies')}>View my policies</button></div>
        </div>
      </section>
    );
  }

  return (
    <section className="page">
      <div className="page-head"><h1>Pay premium</h1><Link to="/policies" className="back-link">← Policies</Link></div>
      <div className="checkout">
        <form className="card-surface checkout-form" onSubmit={(e) => void pay(e)} noValidate>
          <h2>Simulated payment — no real money</h2>
          <p className="sim-note">This is a payment simulator. No real card is charged and the card number never leaves your browser.</p>
          {error && <div className="notice" role="alert"><span>!</span>{error}</div>}
          {failures > 0 && failures < MAX_FAILED_ATTEMPTS && <p className="muted-text">Failed attempts: {failures} of {MAX_FAILED_ATTEMPTS}. After {MAX_FAILED_ATTEMPTS} failures the policy is cancelled.</p>}
          <label>Name on card<input value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" required /></label>
          <label>Card number<input value={card} inputMode="numeric" placeholder="4242 4242 4242 4242" onChange={(e) => setCard(formatCardNumber(e.target.value))} autoComplete="off" required /></label>
          <div className="two-col">
            <label>Expiry (MM/YY)<input value={expiry} placeholder="12/30" onChange={(e) => setExpiry(e.target.value.slice(0, 5))} autoComplete="off" required /></label>
            <label>CVC<input value={cvc} inputMode="numeric" placeholder="123" onChange={(e) => setCvc(digits(e.target.value).slice(0, 4))} autoComplete="off" required /></label>
          </div>
          <button type="submit" className="primary wide" disabled={busy || !policy}>{busy ? 'Processing…' : `Pay ${rupees(amount, true)}`}</button>
        </form>

        <div className="checkout-side">
          <div className="card-preview" aria-hidden="true">
            <span className="chip" />
            <span className="brand-tag">CARD</span>
            <span className="number">{card ? `•••• •••• •••• ${digits(card).slice(-4).padStart(4, '•')}` : '•••• •••• •••• ••••'}</span>
            <div className="card-meta"><div><small>Card holder</small><b>{name.toUpperCase() || 'YOUR NAME'}</b></div><div><small>Expires</small><b>{expiry || 'MM/YY'}</b></div></div>
          </div>
          <div className="card-surface">
            <h3>Test cards</h3>
            <table className="test-cards">
              <thead><tr><th>Card number</th><th>Outcome</th></tr></thead>
              <tbody>{TEST_CARDS.map((c) => (
                <tr key={c.token}><td><button type="button" className="link-button" onClick={() => setCard(c.number)}>{c.number}</button></td><td>{c.outcome}</td></tr>
              ))}</tbody>
            </table>
            <p className="muted-text">Use any future expiry and any 3-digit CVC.</p>
            <dl className="due">
              <div><dt>Policy</dt><dd>{policy ? `${policy.planName || 'Policy'} · ${policy.productType || ''}` : '…'}</dd></div>
              <div><dt>Amount due</dt><dd>{rupees(amount, true)}</dd></div>
            </dl>
          </div>
        </div>
      </div>
    </section>
  );
}
