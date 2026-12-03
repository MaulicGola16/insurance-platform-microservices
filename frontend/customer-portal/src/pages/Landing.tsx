import { SubmitEvent, useState } from 'react';
import { api, User } from '../api/client';

// Public landing: product promise on the left, Sign in / Register on the right. Registration signs the customer in
// and sends them straight to KYC (App routes a new account to /welcome).
export type AuthResponse = { accessToken: string; refreshToken: string; user: User };

const PASSWORD = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d).{10,}$/;

/** "98765 43210" / "+91 98765-43210" → "+919876543210"; null when it is not an Indian mobile number. */
export function normalisePhone(value: string): string | null {
  const d = value.replace(/\D/g, '');
  const ten = d.length === 12 && d.startsWith('91') ? d.slice(2) : d;
  return /^[6-9]\d{9}$/.test(ten) ? `+91${ten}` : null;
}

export function registrationProblems(form: FormData): string[] {
  const issues: string[] = [];
  if (!PASSWORD.test(String(form.get('password') || ''))) issues.push('Password needs 10+ characters with upper case, lower case and a digit.');
  if (String(form.get('phone') || '').trim() && !normalisePhone(String(form.get('phone')))) issues.push('Enter a 10-digit Indian mobile number.');
  if (!/^[1-9]\d{5}$/.test(String(form.get('pincode') || ''))) issues.push('PIN code is 6 digits.');
  return issues;
}

export function Landing({ onAuthenticated }: { onAuthenticated: (r: AuthResponse, isNew: boolean) => void }) {
  const [tab, setTab] = useState<'signin' | 'register'>('signin');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError('');
    if (tab === 'register') {
      const issues = registrationProblems(form);
      if (issues.length) { setError(issues.join(' ')); return; }
    }
    setBusy(true);
    try {
      if (tab === 'signin') {
        onAuthenticated(await api<AuthResponse>('/auth/login', undefined, {
          method: 'POST', body: JSON.stringify({ email: form.get('email'), password: form.get('password') }),
        }), false);
      } else {
        const phone = normalisePhone(String(form.get('phone') || ''));
        onAuthenticated(await api<AuthResponse>('/auth/signup', undefined, {
          method: 'POST',
          body: JSON.stringify({
            fullName: String(form.get('fullName')).trim(), email: form.get('email'), password: form.get('password'),
            dateOfBirth: form.get('dateOfBirth'), ...(phone ? { phone } : {}),
            address: {
              line1: String(form.get('line1')).trim(), line2: String(form.get('line2') || '').trim() || null,
              city: String(form.get('city')).trim(), state: String(form.get('state')).trim(), pincode: String(form.get('pincode')),
            },
          }),
        }), true);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Something went wrong');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="landing">
      <section className="landing-hero">
        <div className="brand"><span className="brand-mark">N</span><span>Nexora Insurance</span></div>
        <div>
          <h1>Insurance with claims you can follow.</h1>
          <p>Health, motor and life cover in one place. Get a quote in seconds, verify once, and see every step of a claim as it happens.</p>
          <ul className="landing-points">
            <li>Instant quotes and policy purchase</li>
            <li>AI policy finder that only suggests plans you can buy</li>
            <li>One-time KYC with instant document checks</li>
            <li>Claim tracking with a full timeline</li>
            <li>A human always makes the final decision</li>
          </ul>
        </div>
        <small>Demo platform · simulated payments · fictitious data</small>
      </section>

      <section className="landing-panel">
        <div className="landing-form">
          <h2>{tab === 'signin' ? 'Welcome back' : 'Create your account'}</h2>
          <div className="tabs" role="tablist">
            <button type="button" role="tab" aria-selected={tab === 'signin'} className={tab === 'signin' ? 'on' : ''} onClick={() => { setTab('signin'); setError(''); }}>Sign in</button>
            <button type="button" role="tab" aria-selected={tab === 'register'} className={tab === 'register' ? 'on' : ''} onClick={() => { setTab('register'); setError(''); }}>Register</button>
          </div>
          {error && <div className="notice" role="alert"><span>!</span>{error}</div>}
          <form onSubmit={(e) => void submit(e)} key={tab}>
            {tab === 'signin' ? (
              <>
                <label>Email<input name="email" type="email" defaultValue="asha@example.local" required /></label>
                <label>Password<input name="password" type="password" defaultValue="Demo@12345" required /></label>
              </>
            ) : (
              <>
                <label>Full name (as on your ID)<input name="fullName" minLength={2} maxLength={100} required /></label>
                <div className="two-col">
                  <label>Email<input name="email" type="email" required /></label>
                  <label>Mobile<input name="phone" inputMode="tel" placeholder="98765 43210" /></label>
                  <label>Date of birth<input name="dateOfBirth" type="date" required /></label>
                  <label>Password<input name="password" type="password" required /><small className="hint">10+ characters with upper case, lower case and a digit.</small></label>
                </div>
                <label>Address<input name="line1" placeholder="House, street" required /></label>
                <input name="line2" placeholder="Area, landmark (optional)" aria-label="Address line 2" />
                <div className="two-col">
                  <label>City<input name="city" required /></label>
                  <label>State<input name="state" required /></label>
                  <label>PIN code<input name="pincode" inputMode="numeric" maxLength={6} required /></label>
                </div>
              </>
            )}
            <button type="submit" className="primary wide" disabled={busy}>{busy ? 'Please wait…' : tab === 'signin' ? 'Sign in' : 'Create account'}</button>
            {tab === 'register' && <p className="muted-text">Next you will verify your identity (KYC). It takes a couple of minutes.</p>}
          </form>
        </div>
      </section>
    </main>
  );
}
