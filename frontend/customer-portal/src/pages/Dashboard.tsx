import { Link } from 'react-router-dom';
import { Claim, label, Payment, Policy, rupees, shortDate, statusTone } from '../api/client';
import { KycStatus, STATUS_TEXT } from '../components/KycPanel';

type Props = { userName: string; policies: Policy[]; claims: Claim[]; payments: Payment[]; kycStatus: KycStatus | null };

/** What the tiles show (pure, tested). */
export function summarise(policies: Policy[], claims: Claim[]) {
  const active = policies.filter((p) => p.status === 'ACTIVE');
  const due = policies.filter((p) => p.status === 'PENDING_PAYMENT');
  return {
    activeCount: active.length,
    activeCover: active.reduce((sum, p) => sum + (p.sumInsured || 0), 0),
    dueCount: due.length,
    dueAmount: due.reduce((sum, p) => sum + (p.premiumAmount || p.premiumTotal || 0), 0),
    openClaims: claims.filter((c) => c.status === 'SUBMITTED' || c.status === 'UNDER_REVIEW').length,
  };
}

export function Dashboard({ userName, policies, claims, payments, kycStatus }: Props) {
  const s = summarise(policies, claims);
  const firstDue = policies.find((p) => p.status === 'PENDING_PAYMENT');
  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Welcome back</p><h1>Hello, {userName.split(' ')[0]}</h1></div></div>
      <div className="tiles">
        <Link to="/policies" className="tile"><span>Active cover</span><strong>{rupees(s.activeCover)}</strong><small>{s.activeCount} active polic{s.activeCount === 1 ? 'y' : 'ies'}</small></Link>
        <Link to={firstDue ? `/pay/${firstDue.id}` : '/policies'} className={`tile${s.dueCount ? ' attention' : ''}`}><span>Premium due</span><strong>{rupees(s.dueAmount)}</strong><small>{s.dueCount ? `${s.dueCount} awaiting payment` : 'Nothing due'}</small></Link>
        <Link to="/claims" className="tile"><span>Open claims</span><strong>{s.openClaims}</strong><small>{claims.length} in total</small></Link>
        <Link to="/profile" className={`tile${kycStatus && kycStatus !== 'VERIFIED' ? ' attention' : ''}`}><span>KYC</span><strong className="tile-text">{kycStatus ? STATUS_TEXT[kycStatus] : '…'}</strong><small>{kycStatus === 'VERIFIED' ? 'Claims and higher cover unlocked' : 'Needed for claims and cover above ₹1,00,000'}</small></Link>
      </div>

      <div className="two-panels">
        <div className="card-surface">
          <div className="panel-head"><h2>Recent claims</h2><Link to="/claims">All claims →</Link></div>
          {claims.length ? <ul className="rows">{claims.slice(0, 4).map((c) => (
            <li key={c.id}><div><b>{c.claimNumber}</b><small>{shortDate(c.createdAt)}</small></div><span className={`badge ${statusTone(c.status)}`}>{label(c.status)}</span><strong>{rupees(c.claimedAmount)}</strong></li>
          ))}</ul> : <p className="empty">No claims filed.</p>}
        </div>
        <div className="card-surface">
          <div className="panel-head"><h2>Recent payments</h2><Link to="/payments">All payments →</Link></div>
          {payments.length ? <ul className="rows">{payments.slice(0, 4).map((p) => (
            <li key={p.id}><div><b>{label(p.method)}</b><small>{p.failureReason ? label(p.failureReason) : shortDate(p.createdAt)}</small></div><span className={`badge ${statusTone(p.status)}`}>{label(p.status)}</span><strong>{rupees(p.amount, true)}</strong></li>
          ))}</ul> : <p className="empty">No payments yet.</p>}
        </div>
      </div>
    </section>
  );
}
