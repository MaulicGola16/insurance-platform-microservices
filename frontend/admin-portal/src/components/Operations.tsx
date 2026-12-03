import { FormEvent, useCallback, useEffect, useState } from 'react';
import { date, rupees, statusClass } from './Records';
import './admin-views.css';

// Phase 3 admin screens: Users (auth-service), Underwriting queue (kyc-service, ADR-0011) and Audit (human decisions
// across claims, KYC and underwriting, plus AI guardrail events).
type Props = { apiBase: string; token: string; errorMessage: (r: Response) => Promise<string> };
const label = (s?: string | null) => (s || '').toLowerCase().replaceAll('_', ' ');

function useApi({ apiBase, token, errorMessage }: Props) {
  return useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const response = await fetch(apiBase + path, {
      ...init, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
    });
    if (!response.ok) throw new Error(await errorMessage(response));
    return (response.status === 204 ? null : await response.json()) as T;
  }, [apiBase, token, errorMessage]);
}

// ------------------------------------------------------------------------------------------------ Users
type UserRow = { id: string; email: string; fullName: string; role: string; status: string; assignedAgentId: string | null; createdAt: string };

export function Users(props: Props) {
  const call = useApi(props);
  const [role, setRole] = useState('');
  const [users, setUsers] = useState<UserRow[]>([]);
  const [agents, setAgents] = useState<UserRow[]>([]);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    const [list, ag] = await Promise.all([
      call<{ items: UserRow[] }>(`/auth/users?size=100${role ? `&role=${role}` : ''}`),
      call<{ items: UserRow[] }>('/auth/users?size=100&role=AGENT'),
    ]);
    setUsers(list.items);
    setAgents(ag.items);
  }, [call, role]);
  useEffect(() => { void load().catch((e: Error) => setError(e.message)); }, [load]);

  async function act(fn: () => Promise<unknown>, message: string) {
    setError(''); setDone('');
    try { await fn(); setDone(message); await load(); } catch (e) { setError(e instanceof Error ? e.message : 'Failed'); }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const f = new FormData(event.currentTarget);
    await act(() => call('/auth/users', { method: 'POST', body: JSON.stringify({
      email: f.get('email'), password: f.get('password'), fullName: f.get('fullName'), role: f.get('role') }) }),
    `${f.get('fullName')} was created.`);
    setCreating(false);
  }

  return (
    <section className="admin-view">
      <div className="panel">
        <div className="panel-heading">
          <h2>Users</h2>
          <div className="actions">
            <label className="inline-label">Role<select value={role} onChange={(e) => setRole(e.target.value)}><option value="">All</option><option>CUSTOMER</option><option>AGENT</option><option>ADMIN</option></select></label>
            <button type="button" className="primary" onClick={() => setCreating((v) => !v)}>New staff user</button>
          </div>
        </div>
        {error && <div className="error" role="alert">{error}</div>}
        {done && <div className="success" role="status">{done}</div>}
        {creating && (
          <form className="upload-form" onSubmit={(e) => void create(e)} aria-label="New staff user">
            <label>Full name<input name="fullName" required minLength={2} /></label>
            <label>Email<input name="email" type="email" required /></label>
            <label>Temporary password<input name="password" type="password" required minLength={10} /></label>
            <label>Role<select name="role"><option>AGENT</option><option>ADMIN</option></select></label>
            <button type="submit" className="primary">Create</button>
          </form>
        )}
        <div className="table-scroll"><table className="data-table">
          <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th>Agent</th><th>Joined</th><th /></tr></thead>
          <tbody>{users.map((u) => (
            <tr key={u.id}>
              <td><b>{u.fullName}</b></td><td>{u.email}</td><td><span className="pill">{label(u.role)}</span></td>
              <td><span className={`pill ${u.status === 'ACTIVE' ? 'status-approved' : 'status-rejected'}`}>{label(u.status)}</span></td>
              <td>{u.role === 'CUSTOMER' ? (
                <select aria-label={`Agent for ${u.fullName}`} value={u.assignedAgentId || ''} onChange={(e) => void act(
                  () => call(`/auth/users/${u.id}/agent`, { method: 'PUT', body: JSON.stringify({ agentId: e.target.value || null }) }),
                  `Agent updated for ${u.fullName}.`)}>
                  <option value="">Unassigned</option>{agents.map((a) => <option key={a.id} value={a.id}>{a.fullName}</option>)}
                </select>) : '—'}</td>
              <td>{date(u.createdAt)}</td>
              <td><button type="button" className={u.status === 'ACTIVE' ? 'danger' : 'secondary'} onClick={() => void act(
                () => call(`/auth/users/${u.id}`, { method: 'PATCH', body: JSON.stringify({ status: u.status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE' }) }),
                `${u.fullName} is now ${u.status === 'ACTIVE' ? 'disabled' : 'active'}.`)}>{u.status === 'ACTIVE' ? 'Disable' : 'Enable'}</button></td>
            </tr>
          ))}</tbody>
        </table></div>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ Underwriting
type Application = {
  id: string; customerId: string; quoteId: string; productType: string; sumInsured: number; age: number | null; status: string;
  reasons: { code: string; message: string }[]; customerNote: string | null; decisionNote: string | null; createdAt: string;
  riskSummary: { kycStatus: string; incomeVerified: boolean; declaredIncome: number | null; coverToIncome: number | null;
    allowedMultiple: number | null; quotedAge: number | null; verifiedAge: number | null; ageMatches: boolean | null };
};

export function Underwriting(props: Props) {
  const call = useApi(props);
  const [status, setStatus] = useState('PENDING');
  const [items, setItems] = useState<Application[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState('');
  const load = useCallback(async () => setItems((await call<{ items: Application[] }>(`/kyc/underwriting${status ? `?status=${status}` : ''}`)).items), [call, status]);
  useEffect(() => { void load().catch((e: Error) => setError(e.message)); }, [load]);

  async function decide(form: HTMLFormElement | null, app: Application, decision: 'APPROVE' | 'DECLINE') {
    if (!form?.reportValidity()) return;
    const note = String(new FormData(form).get('note') || '');
    try {
      await call(`/kyc/underwriting/${app.id}/decision`, { method: 'POST', body: JSON.stringify({ decision, note }) });
      setOpen(null); await load();
    } catch (e) { setError(e instanceof Error ? e.message : 'Failed'); }
  }

  return (
    <section className="admin-view">
      <div className="panel">
        <div className="panel-heading">
          <h2>Underwriting queue</h2>
          <label className="inline-label">Status<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option><option>PENDING</option><option>APPROVED</option><option>DECLINED</option></select></label>
        </div>
        <p className="muted">Customers ask for a review when cover is above the automatic limits. Approving makes that one quote buyable.</p>
        {error && <div className="error" role="alert">{error}</div>}
        {items.length === 0 ? <p className="muted">No applications.</p> : items.map((a) => {
          const r = a.riskSummary;
          return (
            <article key={a.id} className="uw-card">
              <div className="panel-heading">
                <div><b>{label(a.productType)} cover of {rupees(a.sumInsured)}</b> <small className="muted">requested {date(a.createdAt)} · customer {a.customerId.slice(0, 8)}…</small></div>
                <span className={`pill ${statusClass(a.status === 'DECLINED' ? 'REJECTED' : a.status === 'APPROVED' ? 'APPROVED' : 'OPEN')}`}>{label(a.status)}</span>
              </div>
              <dl className="claim-facts">
                <div><dt>KYC</dt><dd>{label(r.kycStatus)}{r.incomeVerified ? ' · income verified' : ''}</dd></div>
                <div><dt>Declared income</dt><dd>{rupees(r.declaredIncome)}</dd></div>
                <div><dt>Cover / income</dt><dd>{r.coverToIncome ?? '—'}×{r.allowedMultiple ? ` (auto limit ${r.allowedMultiple}×)` : ''}</dd></div>
                <div><dt>Age</dt><dd>{r.quotedAge ?? '—'} quoted · {r.verifiedAge ?? '—'} verified{r.ageMatches === false ? ' ⚠' : ''}</dd></div>
              </dl>
              <ul className="flag-list">{a.reasons.map((x) => <li key={x.code}><span className="severity medium">{label(x.code)}</span> {x.message}</li>)}</ul>
              {a.customerNote && <p className="claim-description">Customer: “{a.customerNote}”</p>}
              {a.decisionNote && <p className="success">Decision note: {a.decisionNote}</p>}
              {a.status === 'PENDING' && (open === a.id ? (
                <form className="decision-form" onSubmit={(e) => e.preventDefault()}>
                  <label>Note (required, shown to the customer)<textarea name="note" required minLength={3} /></label>
                  <div className="actions">
                    <button type="button" className="primary" onClick={(e) => void decide(e.currentTarget.form, a, 'APPROVE')}>Approve</button>
                    <button type="button" className="danger" onClick={(e) => void decide(e.currentTarget.form, a, 'DECLINE')}>Decline</button>
                    <button type="button" className="secondary" onClick={() => setOpen(null)}>Cancel</button>
                  </div>
                </form>
              ) : <button type="button" className="secondary" onClick={() => setOpen(a.id)}>Review</button>)}
            </article>
          );
        })}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ Audit
type AuditRow = { when: string; area: string; what: string; who: string; detail: string };

export function Audit(props: Props) {
  const call = useApi(props);
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [area, setArea] = useState('');
  const [failed, setFailed] = useState<string[]>([]);

  useEffect(() => {
    void (async () => {
      const results = await Promise.allSettled([
        call<{ items: { kind: string; status: string | null; note: string | null; createdAt: string; actorRole: string | null; claimNumber: string; visibleToCustomer: boolean }[] }>('/claims/audit/events?size=200'),
        call<{ items: { fullName: string | null; status: string; updatedAt: string; idType: string | null }[] }>('/kyc/applications?size=200'),
        call<{ items: Application[] & { decidedAt: string | null }[] }>('/kyc/underwriting'),
        call<{ items: { kind: string; outcome: string; actorRole: string | null; resourceType: string | null; createdAt: string; service: string }[] }>('/claims/guardrail-events?size=100'),
      ]);
      const out: AuditRow[] = [];
      const [claims, kyc, uw, guard] = results;
      if (claims.status === 'fulfilled') out.push(...claims.value.items.filter((e) => e.kind !== 'DOCUMENT_ADDED').map((e) => ({
        when: e.createdAt, area: 'Claims', what: `${e.claimNumber} · ${label(e.kind)}${e.status ? ` → ${label(e.status)}` : ''}`,
        who: label(e.actorRole), detail: `${e.note || ''}${e.visibleToCustomer ? '' : ' (internal)'}` })));
      if (kyc.status === 'fulfilled') out.push(...kyc.value.items.filter((k) => ['VERIFIED', 'REJECTED', 'RESUBMIT_REQUIRED'].includes(k.status)).map((k) => ({
        when: k.updatedAt, area: 'KYC', what: `${k.fullName || 'Customer'} → ${label(k.status)}`, who: 'admin', detail: label(k.idType) })));
      if (uw.status === 'fulfilled') out.push(...uw.value.items.filter((u) => u.status !== 'PENDING').map((u) => ({
        when: (u as Application & { decidedAt?: string }).decidedAt || u.createdAt, area: 'Underwriting',
        what: `${label(u.productType)} ${rupees(u.sumInsured)} → ${label(u.status)}`, who: 'admin', detail: u.decisionNote || '' })));
      if (guard.status === 'fulfilled') out.push(...guard.value.items.filter((g) => g.outcome !== 'ALLOWED').map((g) => ({
        when: g.createdAt, area: 'AI guardrail', what: `${label(g.kind)} · ${label(g.outcome)}`, who: label(g.actorRole), detail: label(g.resourceType) })));
      setFailed(results.flatMap((r, i) => (r.status === 'rejected' ? [['Claims', 'KYC', 'Underwriting', 'Guardrails'][i]] : [])));
      setRows(out.sort((a, b) => b.when.localeCompare(a.when)));
    })();
  }, [call]);

  const shown = rows.filter((r) => !area || r.area === area);
  return (
    <section className="admin-view">
      <div className="panel">
        <div className="panel-heading">
          <h2>Audit trail</h2>
          <label className="inline-label">Area<select value={area} onChange={(e) => setArea(e.target.value)}><option value="">All</option><option>Claims</option><option>KYC</option><option>Underwriting</option><option>AI guardrail</option></select></label>
        </div>
        <p className="muted">Human decisions and status changes across claims, KYC and underwriting, plus blocked or corrected AI output.</p>
        {failed.length > 0 && <div className="error" role="alert">Could not load: {failed.join(', ')}</div>}
        <div className="table-scroll"><table className="data-table">
          <thead><tr><th>When</th><th>Area</th><th>What</th><th>Who</th><th>Detail</th></tr></thead>
          <tbody>{shown.map((r, i) => (
            <tr key={`${r.when}-${i}`}><td>{new Date(r.when).toLocaleString()}</td><td><span className="pill">{r.area}</span></td><td>{r.what}</td><td>{r.who}</td><td className="muted">{r.detail}</td></tr>
          ))}</tbody>
        </table></div>
        {shown.length === 0 && <p className="muted">Nothing recorded yet.</p>}
      </div>
    </section>
  );
}
