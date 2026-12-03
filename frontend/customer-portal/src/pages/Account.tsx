import { SubmitEvent, useCallback, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { API, api, label, Notification, Payment, rupees, shortDate, statusTone, User } from '../api/client';
import { KycPanel, KycStatus } from '../components/KycPanel';
import { FAILURE_TEXT } from './Checkout';
import { normalisePhone } from './Landing';

export type Address = { line1: string; line2?: string | null; city: string; state: string; pincode: string };
export type Profile = User & { phone?: string | null; dateOfBirth?: string | null; address?: Address | null; createdAt?: string };

export function Payments({ payments, notifications }: { payments: Payment[]; notifications: Notification[] }) {
  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Transactions</p><h1>Payments</h1></div></div>
      <div className="card-surface">
        {payments.length ? (
          <table className="data-table">
            <thead><tr><th>Date</th><th>Method</th><th>Amount</th><th>Status</th><th>Details</th></tr></thead>
            <tbody>{payments.map((p) => (
              <tr key={p.id}>
                <td>{shortDate(p.createdAt)}</td><td>{label(p.method)}</td><td>{rupees(p.amount, true)}</td>
                <td><span className={`badge ${statusTone(p.status)}`}>{label(p.status)}</span></td>
                <td className="muted-text">{p.failureReason ? FAILURE_TEXT[p.failureReason] || label(p.failureReason) : '—'}</td>
              </tr>
            ))}</tbody>
          </table>
        ) : <p className="empty">No payments yet.</p>}
      </div>
      <div className="card-surface section-gap">
        <h2>Notifications</h2>
        {notifications.length ? <ul className="rows">{notifications.slice(0, 8).map((n) => (
          <li key={n.id}><div><b>{n.subject || label(n.channel)}</b><small>{label(n.channel)} · {shortDate(n.createdAt)}</small></div><span className={`badge ${statusTone(n.status)}`}>{label(n.status)}</span></li>
        ))}</ul> : <p className="empty">No notifications yet.</p>}
      </div>
    </section>
  );
}

function useProfile(token: string) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const load = useCallback(async () => setProfile(await api<Profile>('/auth/me', token)), [token]);
  useEffect(() => { void load().catch(() => undefined); }, [load]);
  return { profile, setProfile };
}

/** Editable profile (name, mobile, address). Email and date of birth are identity data checked by KYC. */
export function ProfileEditor({ token, onSaved }: { token: string; onSaved: (p: Profile) => void }) {
  const { profile, setProfile } = useProfile(token);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');

  async function save(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const phoneRaw = String(form.get('phone') || '').trim();
    const phone = phoneRaw ? normalisePhone(phoneRaw) : null;
    if (phoneRaw && !phone) { setError('Enter a 10-digit Indian mobile number.'); return; }
    setError('');
    try {
      const updated = await api<Profile>('/auth/me', token, {
        method: 'PATCH',
        body: JSON.stringify({
          fullName: String(form.get('fullName')).trim(), ...(phone ? { phone } : {}),
          address: {
            line1: String(form.get('line1')).trim(), line2: String(form.get('line2') || '').trim() || null,
            city: String(form.get('city')).trim(), state: String(form.get('state')).trim(), pincode: String(form.get('pincode')).trim(),
          },
        }),
      });
      setProfile(updated);
      onSaved(updated);
      setEditing(false);
      setSaved('Profile saved.');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save');
    }
  }

  if (!profile) return <div className="card-surface">Loading profile…</div>;
  const a = profile.address;
  return (
    <div className="card-surface profile-editor">
      <div className="profile-card">
        <span className="avatar large">{profile.fullName.split(' ').map((p) => p[0]).join('').slice(0, 2)}</span>
        <div><h2>{profile.fullName}</h2><p className="muted-text">{profile.email} · member since {shortDate(profile.createdAt)}</p></div>
        {!editing && <button type="button" className="small-button push-right" onClick={() => { setEditing(true); setSaved(''); }}>Edit profile</button>}
      </div>
      {error && <div className="notice" role="alert"><span>!</span>{error}</div>}
      {saved && <p className="kyc-info" role="status">{saved}</p>}
      {!editing ? (
        <dl className="profile-facts">
          <div><dt>Mobile</dt><dd>{profile.phone || '—'}</dd></div>
          <div><dt>Date of birth</dt><dd>{profile.dateOfBirth ? shortDate(profile.dateOfBirth) : '—'}</dd></div>
          <div className="wide"><dt>Address</dt><dd>{a ? [a.line1, a.line2, `${a.city}, ${a.state} ${a.pincode}`].filter(Boolean).join(', ') : '—'}</dd></div>
        </dl>
      ) : (
        <form className="profile-form" onSubmit={(e) => void save(e)}>
          <label>Full name<input name="fullName" defaultValue={profile.fullName} minLength={2} maxLength={100} required /></label>
          <div className="two-col">
            <label>Email<input value={profile.email} disabled /><small className="hint">Contact support to change your email.</small></label>
            <label>Mobile<input name="phone" defaultValue={profile.phone?.replace('+91', '') || ''} placeholder="98765 43210" /></label>
            <label>Date of birth<input value={profile.dateOfBirth || ''} disabled /><small className="hint">Verified through KYC; not editable.</small></label>
          </div>
          <label>Address<input name="line1" defaultValue={a?.line1 || ''} placeholder="House, street" required /></label>
          <input name="line2" defaultValue={a?.line2 || ''} placeholder="Area, landmark (optional)" aria-label="Address line 2" />
          <div className="two-col">
            <label>City<input name="city" defaultValue={a?.city || ''} required /></label>
            <label>State<input name="state" defaultValue={a?.state || ''} required /></label>
            <label>PIN code<input name="pincode" defaultValue={a?.pincode || ''} pattern="[1-9][0-9]{5}" maxLength={6} required /></label>
          </div>
          <div className="actions-row"><button type="submit" className="primary">Save changes</button><button type="button" className="small-button" onClick={() => setEditing(false)}>Cancel</button></div>
        </form>
      )}
    </div>
  );
}

export function Profile({ user, token, onKycStatus, onProfile }: { user: User; token: string; onKycStatus: (s: KycStatus) => void; onProfile: (p: Profile) => void }) {
  const { profile } = useProfile(token);
  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Account</p><h1>Profile & KYC</h1></div></div>
      <ProfileEditor token={token} onSaved={onProfile} />
      <div className="card-surface section-gap">
        <h2>KYC verification</h2>
        <KycPanel apiBase={API} token={token} onStatus={onKycStatus} defaults={{ fullName: profile?.fullName || user.fullName, dateOfBirth: profile?.dateOfBirth }} />
      </div>
    </section>
  );
}

/** First stop after registration: verify identity now (it unlocks claims and higher cover). */
export function Welcome({ user, token, onKycStatus }: { user: User; token: string; onKycStatus: (s: KycStatus) => void }) {
  const { profile } = useProfile(token);
  const [status, setStatus] = useState<KycStatus | null>(null);
  const navigate = useNavigate();
  const done = status === 'SUBMITTED' || status === 'AWAITING_REVIEW' || status === 'VERIFIED';
  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Welcome, {user.fullName.split(' ')[0]}</p><h1>Verify your identity</h1></div></div>
      <ol className="steps">
        <li className="done">Account created</li>
        <li className={done ? 'done' : 'current'}>Verify identity (KYC)</li>
        <li className={done ? 'current' : ''}>Explore cover</li>
      </ol>
      <div className="card-surface">
        <p className="muted-text">KYC is a one-time check of your ID. It is needed to file claims and to buy cover above ₹1,00,000. Enter your details as printed on your ID, upload it, and submit — our checks run instantly and a person confirms.</p>
        <KycPanel apiBase={API} token={token} defaults={{ fullName: profile?.fullName || user.fullName, dateOfBirth: profile?.dateOfBirth }}
          onStatus={(s) => { setStatus(s); onKycStatus(s); }} />
      </div>
      <div className="actions-row">
        {done ? <button type="button" className="primary" onClick={() => navigate('/finder')}>Find the right cover →</button>
          : <Link to="/" className="back-link">Do this later</Link>}
      </div>
    </section>
  );
}
