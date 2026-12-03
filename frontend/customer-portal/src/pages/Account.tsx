import { API, label, Notification, Payment, rupees, shortDate, statusTone, User } from '../api/client';
import { KycPanel, KycStatus } from '../components/KycPanel';
import { FAILURE_TEXT } from './Checkout';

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

export function Profile({ user, token, onKycStatus }: { user: User; token: string; onKycStatus: (s: KycStatus) => void }) {
  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Account</p><h1>Profile & KYC</h1></div></div>
      <div className="card-surface profile-card">
        <span className="avatar large">{user.fullName.split(' ').map((p) => p[0]).join('').slice(0, 2)}</span>
        <div><h2>{user.fullName}</h2><p className="muted-text">{user.email} · {label(user.role)}</p></div>
      </div>
      <div className="card-surface section-gap">
        <h2>KYC verification</h2>
        <KycPanel apiBase={API} token={token} onStatus={onKycStatus} />
      </div>
    </section>
  );
}
