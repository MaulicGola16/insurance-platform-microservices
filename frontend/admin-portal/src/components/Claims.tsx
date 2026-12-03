import { FormEvent, useCallback, useEffect, useState } from 'react';
import { AiAssessment, Assessment } from './AiAssessment';
import { ClaimTimeline } from './ClaimTimeline';
import { downloadFile } from './files';
import { date, rupees, shortId, statusClass } from './Records';
import './admin-views.css';

// Contract: specs/contracts/openapi/claims.yaml. Transitions (BR-5): SUBMITTED→UNDER_REVIEW|REJECTED,
// UNDER_REVIEW→APPROVED|REJECTED, APPROVED→PAID. ADMIN only; agents get a read-only view.
type ClaimDocument = { id: string; fileName: string; contentType: string; docType?: string; sizeBytes: number; uploadedAt: string };
type RequiredDocument = { docType: string; label: string; provided: boolean };
export type Claim = {
  id: string; claimNumber: string; policyId: string; customerId: string; incidentDate: string; claimedAmount: number;
  approvedAmount: number | null; currency: string; description: string; status: string; decisionReason: string | null;
  documents: ClaimDocument[]; createdAt: string; updatedAt: string;
  productType?: string | null; requiredDocuments?: RequiredDocument[]; assessmentStatus?: string;
};
const AI_STATUS: Record<string, { label: string; cls: string }> = {
  PENDING: { label: 'running', cls: 'status-open' },
  AWAITING_REVIEW: { label: 'to review', cls: 'status-open' },
  FAILED: { label: 'failed', cls: 'status-rejected' },
  REVIEWED: { label: 'reviewed', cls: 'status-approved' },
};
type Decision = 'UNDER_REVIEW' | 'APPROVED' | 'REJECTED' | 'PAID';

export const NEXT: Record<string, Decision[]> = {
  SUBMITTED: ['UNDER_REVIEW', 'REJECTED'],
  UNDER_REVIEW: ['APPROVED', 'REJECTED'],
  APPROVED: ['PAID'],
};
const ACTION_LABEL: Record<Decision, string> = { UNDER_REVIEW: 'Start review', APPROVED: 'Approve', REJECTED: 'Reject', PAID: 'Mark paid' };
const FRIENDLY: Record<string, string> = {
  INVALID_STATE: 'The claim changed state in the meantime. Refresh and try again.',
  DECISION_INCOMPLETE: 'Approval needs an amount and a reason; rejection needs a reason.',
  AMOUNT_EXCEEDS_COVER: 'The approved amount cannot exceed the claimed amount or the remaining cover.',
  STORAGE_UNAVAILABLE: 'Document storage is temporarily unavailable.',
};
const STATUSES = ['', 'SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'PAID'];
const label = (code: string) => code.toLowerCase().replace(/_/g, ' ');

type Props = {
  apiBase: string;
  token: string;
  role: string;
  errorMessage: (response: Response) => Promise<string>;
  onChanged: () => void;
};

export function Claims({ apiBase, token, role, errorMessage, onChanged }: Props) {
  const isAdmin = role === 'ADMIN';
  const [claims, setClaims] = useState<Claim[]>([]);
  const [filter, setFilter] = useState('');
  const [selected, setSelected] = useState<Claim | null>(null);
  const [pending, setPending] = useState<Decision | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [ai, setAi] = useState<Assessment | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const authHeader = { Authorization: `Bearer ${token}` };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const query = filter ? `&status=${filter}` : '';
      const response = await fetch(`${apiBase}/claims?size=100${query}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error(await errorMessage(response));
      setClaims(((await response.json()) as { items: Claim[] }).items || []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load claims');
    } finally {
      setLoading(false);
    }
  }, [apiBase, token, filter, errorMessage]);

  useEffect(() => { void load(); }, [load]);

  async function open(id: string) {
    setError('');
    setStatus('');
    setPending(null);
    setAi(null);
    try {
      const response = await fetch(`${apiBase}/claims/${id}`, { headers: authHeader });
      if (!response.ok) throw new Error(await errorMessage(response));
      setSelected(await response.json() as Claim);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not open claim');
    }
  }

  async function decide(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected || !pending) return;
    const form = new FormData(event.currentTarget);
    const body: Record<string, unknown> = { status: pending };
    const reason = String(form.get('reason') || '').trim();
    if (reason) body.reason = reason;
    if (pending === 'APPROVED') body.approvedAmount = Math.round(Number(form.get('approvedAmount')) * 100);
    setBusy(true);
    setError('');
    try {
      const response = await fetch(`${apiBase}/claims/${selected.id}/status`, {
        method: 'PATCH', headers: { ...authHeader, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      if (!response.ok) {
        const message = await errorMessage(response);
        throw new Error(FRIENDLY[message] || message);
      }
      const updated = await response.json() as Claim;
      setSelected({ ...updated, documents: selected.documents });
      setPending(null);
      setStatus(`${updated.claimNumber} is now ${label(updated.status)}.`);
      setRefreshKey((n) => n + 1);
      await load();
      onChanged();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Update failed');
    } finally {
      setBusy(false);
    }
  }

  async function download(doc: ClaimDocument) {
    if (!selected) return;
    setError('');
    try {
      await downloadFile(`${apiBase}/claims/${selected.id}/documents/${doc.id}`, token, doc.fileName);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : 'Download failed';
      setError(FRIENDLY[message] || message);
    }
  }

  const actions = selected && isAdmin ? NEXT[selected.status] || [] : [];

  return (
    <div className="admin-view">
      {error && <div className="error" role="alert">{error}</div>}
      {status && <div className="success" role="status">{status}</div>}
      <section className="panel">
        <div className="panel-heading">
          <h2>Claims queue</h2>
          <label className="inline-label">Status
            <select value={filter} onChange={(event) => setFilter(event.target.value)}>
              {STATUSES.map((s) => <option key={s || 'all'} value={s}>{s ? label(s) : 'All'}</option>)}
            </select>
          </label>
        </div>
        {loading ? <p className="muted">Loading…</p> : claims.length === 0 ? <p className="muted">No claims{filter ? ` with status ${label(filter)}` : ''}.</p> : (
          <div className="table-scroll"><table className="data-table">
            <thead><tr><th scope="col">Claim</th><th scope="col">Policy</th><th scope="col">Incident</th><th scope="col">Claimed</th><th scope="col">Approved</th><th scope="col">Filed</th><th scope="col">Status</th><th scope="col">AI check</th><th scope="col"><span className="visually-hidden">Open</span></th></tr></thead>
            <tbody>{claims.map((c) => (
              <tr key={c.id} className={selected?.id === c.id ? 'selected' : undefined}>
                <td><b>{c.claimNumber}</b></td>
                <td><code title={c.policyId}>{shortId(c.policyId)}</code></td>
                <td>{date(c.incidentDate)}</td>
                <td>{rupees(c.claimedAmount)}</td>
                <td>{rupees(c.approvedAmount)}</td>
                <td>{date(c.createdAt)}</td>
                <td><span className={`pill ${statusClass(c.status)}`}>{label(c.status)}</span></td>
                <td>{AI_STATUS[c.assessmentStatus || ''] ? <span className={`pill ${AI_STATUS[c.assessmentStatus || ''].cls}`}>{AI_STATUS[c.assessmentStatus || ''].label}</span> : <span className="muted">—</span>}</td>
                <td className="actions"><button type="button" className="secondary" onClick={() => void open(c.id)} aria-label={`Open ${c.claimNumber}`}>Open</button></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </section>

      {selected && (
        <section className="panel" aria-label={`Claim ${selected.claimNumber}`}>
          <div className="panel-heading">
            <h2>{selected.claimNumber} <span className={`pill ${statusClass(selected.status)}`}>{label(selected.status)}</span></h2>
            <button type="button" className="secondary" onClick={() => setSelected(null)}>Close</button>
          </div>
          <div className="claim-layout">
            <div className="claim-main">
              <dl className="claim-facts">
                <div><dt>Claimed</dt><dd>{rupees(selected.claimedAmount)}</dd></div>
                <div><dt>Approved</dt><dd>{rupees(selected.approvedAmount)}</dd></div>
                <div><dt>Incident date</dt><dd>{date(selected.incidentDate)}</dd></div>
                <div><dt>Product</dt><dd>{selected.productType ? label(selected.productType) : '—'}</dd></div>
                <div><dt>Policy</dt><dd><code>{shortId(selected.policyId)}</code></dd></div>
                {selected.decisionReason && <div><dt>Decision reason</dt><dd>{selected.decisionReason}</dd></div>}
              </dl>
              <h3 className="subhead">Description</h3>
              <p className="claim-description">{selected.description}</p>

              <h3 className="subhead">Documents ({selected.documents.length})</h3>
              {selected.documents.length ? (
                <ul className="doc-list">{selected.documents.map((d) => (
                  <li key={d.id}>
                    <span><b>{d.fileName}</b> <small className="muted">{label(d.docType || 'OTHER')} · {Math.max(1, Math.round(d.sizeBytes / 1024))} KB · {date(d.uploadedAt)}</small></span>
                    <button type="button" className="secondary" onClick={() => void download(d)} aria-label={`Download ${d.fileName}`}>Download</button>
                  </li>
                ))}</ul>
              ) : <p className="muted">No documents attached.</p>}
              {selected.requiredDocuments && selected.requiredDocuments.some((d) => !d.provided) && (
                <p className="muted">Missing required: {selected.requiredDocuments.filter((d) => !d.provided).map((d) => d.label).join(', ')}</p>
              )}

              <AiAssessment
                apiBase={apiBase} token={token} role={role} claim={selected} errorMessage={errorMessage} onLoaded={setAi}
                onClaimUpdated={(updated) => {
                  const next = updated as Claim;
                  setSelected({ ...next, documents: next.documents?.length ? next.documents : selected.documents });
                  setStatus(`${next.claimNumber} is now ${label(next.status)}.`);
                  setRefreshKey((n) => n + 1);
                  void load();
                  onChanged();
                }}
              />
            </div>

            <div className="claim-side" role="region" aria-label="Decision and timeline">
              <div className="side-card">
                <h3 className="side-title">Decision</h3>
                {isAdmin ? (actions.length > 0 ? (
                  <>
                    <div className="actions">
                      {actions.map((a) => (
                        <button key={a} type="button" className={a === 'REJECTED' ? 'danger' : 'primary'} disabled={busy} aria-pressed={pending === a} onClick={() => setPending(a)}>{ACTION_LABEL[a]}</button>
                      ))}
                    </div>
                    {pending && (
                      <form className="decision-form" onSubmit={(event) => void decide(event)}>
                        {pending === 'APPROVED' && (
                          <label>Approved amount (₹)<input name="approvedAmount" type="number" min="1" step="1" max={selected.claimedAmount / 100} defaultValue={(ai?.suggestedAmount ?? selected.claimedAmount) / 100} required /></label>
                        )}
                        {pending === 'APPROVED' && ai?.suggestedAmount != null && <small className="muted">Pre-filled with the AI suggestion; the amount is your decision.</small>}
                        {(pending === 'APPROVED' || pending === 'REJECTED') && (
                          <label>Reason (visible to the customer)<textarea name="reason" minLength={3} maxLength={1000} required /></label>
                        )}
                        <div className="actions">
                          <button type="submit" className={pending === 'REJECTED' ? 'danger' : 'primary'} disabled={busy}>{busy ? 'Saving…' : `Confirm: ${ACTION_LABEL[pending]}`}</button>
                          <button type="button" className="secondary" onClick={() => setPending(null)} disabled={busy}>Cancel</button>
                        </div>
                      </form>
                    )}
                  </>
                ) : <p className="muted">No further decision: the claim is {label(selected.status)}.</p>) : <p className="muted">Read-only: only admins can decide claims.</p>}
              </div>
              <ClaimTimeline apiBase={apiBase} token={token} role={role} claimId={selected.id} refreshKey={refreshKey} errorMessage={errorMessage} />
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
