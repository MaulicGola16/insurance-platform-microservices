import { FormEvent, useCallback, useEffect, useState } from 'react';
import { downloadFile } from './files';
import { date, statusClass } from './Records';
import './admin-views.css';

// KYC review (ADR-0008): pattern + keyword checks and the AI read-out are advisory; the admin decides.
// Contract: kyc-service /kyc/applications. Opening an application or a document is written to the access log.
type Check = { code: string; label: string; passed: boolean | null; detail: string; hard: boolean };
type Finding = {
  documentId: string; docType: string; fileName: string; detectedType: string | null;
  checks: Check[]; concerns: string[]; signals: string[];
};
type KycCheck = {
  id: string; status: 'PENDING' | 'COMPLETED' | 'FAILED'; recommendation: 'VERIFY' | 'REJECT' | 'NEEDS_MORE_INFO' | null;
  confidenceBand: 'LOW' | 'MEDIUM' | 'HIGH' | null; summary: string | null; model: string | null; error: string | null;
  findings: Finding[]; redFlags: { severity: 'HIGH' | 'MEDIUM' | 'LOW'; text: string }[]; completedAt: string | null;
  guidelines?: { ref: string; title: string; excerpt: string }[];
};
type Doc = { id: string; docType: string; fileName: string; sizeBytes: number };
export type Application = {
  customerId: string; status: string; fullName: string | null; dateOfBirth: string | null; idType: string | null;
  idNumberLast4: string | null; annualIncome: number | null; incomeVerified: boolean; reviewNote: string | null;
  submittedAt: string | null; documents: Doc[]; check: KycCheck | null;
};
type Row = { customerId: string; status: string; fullName: string | null; idType: string | null; idNumberLast4: string | null; submittedAt: string | null };

const RECOMMENDATION: Record<string, { label: string; cls: string }> = {
  VERIFY: { label: 'Verify', cls: 'status-approved' },
  REJECT: { label: 'Reject', cls: 'status-rejected' },
  NEEDS_MORE_INFO: { label: 'Needs more information', cls: 'status-open' },
};
const FILTERS = ['AWAITING_REVIEW', 'SUBMITTED', 'RESUBMIT_REQUIRED', 'VERIFIED', 'REJECTED', 'IN_PROGRESS'];
const ERRORS: Record<string, string> = {
  INVALID_STATE: 'This application is not waiting for review any more.',
  NOTE_REQUIRED: 'Add a note the customer will see.',
  INCOME_NOT_VERIFIABLE: 'Income can only be marked verified when an income proof and a declared income exist.',
  CHECK_IN_PROGRESS: 'A check is already running.',
  MODEL_UNAVAILABLE: 'The AI model could not be reached.',
  INVALID_MODEL_OUTPUT: 'The AI returned an answer that failed validation.',
  CONTENT_FILTERED: 'The AI provider blocked this content.',
};

export function label(status: string) {
  return status.toLowerCase().replaceAll('_', ' ');
}

type Props = { apiBase: string; token: string; role: string; errorMessage: (r: Response) => Promise<string> };

export function KycReviews({ apiBase, token, role, errorMessage }: Props) {
  const [filter, setFilter] = useState('AWAITING_REVIEW');
  const [rows, setRows] = useState<Row[]>([]);
  const [open, setOpen] = useState<Application | null>(null);
  const [mode, setMode] = useState<'APPROVE' | 'REJECT' | 'REQUEST_RESUBMIT' | null>(null);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  const [busy, setBusy] = useState(false);
  const isAdmin = role === 'ADMIN';

  const call = useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const response = await fetch(apiBase + path, {
      ...init, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
    });
    if (!response.ok) {
      const message = await errorMessage(response);
      throw new Error(ERRORS[message] || message);
    }
    return await response.json() as T;
  }, [apiBase, token, errorMessage]);

  const loadList = useCallback(async () => {
    const data = await call<{ items: Row[] }>(`/kyc/applications?size=100${filter ? `&status=${filter}` : ''}`);
    setRows(data.items);
  }, [call, filter]);

  useEffect(() => {
    if (!isAdmin) return;
    void loadList().catch((e: Error) => setError(e.message));
  }, [loadList, isAdmin]);

  if (!isAdmin) return <section className="table admin-view"><p className="muted">KYC applications contain identity documents: only admins can review them.</p></section>;

  async function act(fn: () => Promise<void>) {
    setBusy(true);
    setError('');
    setDone('');
    try {
      await fn();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Something went wrong');
    } finally {
      setBusy(false);
    }
  }

  const openApplication = (customerId: string) => act(async () => {
    setMode(null);
    setOpen(await call<Application>(`/kyc/applications/${customerId}`));
  });

  async function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!open || !mode) return;
    const form = new FormData(event.currentTarget);
    await act(async () => {
      const updated = await call<Application>(`/kyc/applications/${open.customerId}/review`, {
        method: 'POST',
        body: JSON.stringify({ decision: mode, note: form.get('note') || null, incomeVerified: form.get('incomeVerified') === 'on' }),
      });
      setOpen(updated);
      setMode(null);
      setDone(`${updated.fullName || 'Customer'} is now ${label(updated.status)}.`);
      await loadList();
    });
  }

  const rerun = () => act(async () => {
    if (open) setOpen(await call<Application>(`/kyc/applications/${open.customerId}/checks`, { method: 'POST' }));
  });

  const check = open?.check;
  const rec = check?.recommendation ? RECOMMENDATION[check.recommendation] : null;
  const hasIncomeProof = Boolean(open?.documents.some((d) => d.docType === 'INCOME_PROOF') && open?.annualIncome);

  return (
    <section className="admin-view">
      <div className="panel">
        <div className="panel-heading">
          <h2>KYC applications</h2>
          <label className="inline-label">Status
            <select value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="">All</option>
              {FILTERS.map((f) => <option key={f} value={f}>{label(f)}</option>)}
            </select>
          </label>
        </div>
        {error && <div className="error" role="alert">{error}</div>}
        {done && <div className="success" role="status">{done}</div>}
        {rows.length === 0 ? <p className="muted">No applications {filter ? `with status ${label(filter)}` : ''}.</p> : (
          <div className="table-scroll"><table className="data-table">
            <thead><tr><th>Customer</th><th>ID</th><th>Status</th><th>Submitted</th><th /></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.customerId}>
                <td>{r.fullName || '—'}</td>
                <td>{r.idType ? `${label(r.idType)} ••${r.idNumberLast4}` : '—'}</td>
                <td><span className={`pill ${statusClass(r.status === 'VERIFIED' ? 'APPROVED' : r.status)}`}>{label(r.status)}</span></td>
                <td>{date(r.submittedAt)}</td>
                <td><button type="button" className="secondary" onClick={() => void openApplication(r.customerId)} aria-label={`Open KYC of ${r.fullName || r.customerId}`}>Open</button></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </div>

      {open && (
        <div className="panel" role="region" aria-label={`KYC of ${open.fullName}`}>
          <div className="panel-heading"><h2>{open.fullName}</h2><span className="pill">{label(open.status)}</span></div>
          <dl className="claim-facts">
            <div><dt>Date of birth</dt><dd>{open.dateOfBirth || '—'}</dd></div>
            <div><dt>ID</dt><dd>{open.idType ? `${label(open.idType)} ending ${open.idNumberLast4}` : '—'}</dd></div>
            <div><dt>Declared income</dt><dd>{open.annualIncome ? `₹${(open.annualIncome / 100).toLocaleString('en-IN')}` : '—'}{open.incomeVerified ? ' (verified)' : ''}</dd></div>
          </dl>
          <h3 className="subhead">Documents</h3>
          <ul className="doc-list">{open.documents.map((d) => (
            <li key={d.id}><span>{d.fileName} <small className="muted">{label(d.docType)}</small></span>
              <button type="button" className="secondary" onClick={() => void act(() => downloadFile(`${apiBase}/kyc/applications/${open.customerId}/documents/${d.id}`, token, d.fileName))} aria-label={`Download ${d.fileName}`}>Download</button></li>
          ))}</ul>

          <section className="ai-panel" aria-label="Automated checks">
            <div className="panel-heading"><h3>Automated checks</h3>
              {open.status === 'AWAITING_REVIEW' && <button type="button" className="secondary" disabled={busy} onClick={() => void rerun()}>Run again</button>}
            </div>
            {!check ? <p className="muted">Not checked yet.</p> : check.status === 'PENDING' ? <p className="muted" role="status">Checking the documents…</p> : (
              <>
                {check.status === 'FAILED' ? <p role="status">The AI read-out failed: {ERRORS[check.error || ''] || check.error}. Review the documents manually.</p> : (
                  <div className="verdict">
                    {rec && <span className={`pill verdict-pill ${rec.cls}`}>AI suggests: {rec.label}</span>}
                    {check.confidenceBand && <span><b>{check.confidenceBand.toLowerCase()}</b> confidence</span>}
                    <small className="muted">{check.model} · {date(check.completedAt)}</small>
                  </div>
                )}
                {check.summary && <p className="claim-description">{check.summary}</p>}
                {check.findings.map((f) => (
                  <div key={f.documentId}>
                    <b>{f.fileName}</b> <small className="muted">{label(f.docType)}{f.detectedType ? ` · read as ${label(f.detectedType)}` : ''}</small>
                    <table className="data-table checks"><caption className="visually-hidden">Checks for {f.fileName}</caption>
                      <tbody>{f.checks.map((c) => (
                        <tr key={c.code}>
                          <td><span className={`check ${c.passed === true ? 'ok' : c.passed === false ? 'bad' : 'unknown'}`}>{c.passed === true ? '✓' : c.passed === false ? '✕' : '?'}</span> {c.label}{c.hard ? '' : <small className="muted"> (advisory)</small>}</td>
                          <td className="muted">{c.detail}</td>
                        </tr>
                      ))}</tbody>
                    </table>
                    {f.concerns.length > 0 && <div className="concern">{f.concerns.join(' · ')}</div>}
                  </div>
                ))}
                {check.guidelines && check.guidelines.length > 0 && (
                  <details><summary>KYC guidelines the AI applied ({check.guidelines.length})</summary>
                    {check.guidelines.map((g) => <details key={g.ref} className="wording"><summary>{g.title} <small className="muted">{g.ref.toLowerCase()}</small></summary><p>{g.excerpt}</p></details>)}
                  </details>
                )}
                {check.redFlags.length > 0 && <div><h4 className="mini-head">Risk flags</h4><ul className="flag-list">{check.redFlags.map((x) => <li key={x.text}><span className={`severity ${x.severity.toLowerCase()}`}>{x.severity.toLowerCase()}</span> {x.text}</li>)}</ul></div>}
              </>
            )}
          </section>

          {open.status === 'AWAITING_REVIEW' && (
            <>
              <div className="actions" style={{ marginTop: 12 }}>
                <button type="button" className="primary" disabled={busy} aria-pressed={mode === 'APPROVE'} onClick={() => setMode('APPROVE')}>Approve KYC</button>
                <button type="button" className="secondary" disabled={busy} aria-pressed={mode === 'REQUEST_RESUBMIT'} onClick={() => setMode('REQUEST_RESUBMIT')}>Ask to resubmit</button>
                <button type="button" className="danger" disabled={busy} aria-pressed={mode === 'REJECT'} onClick={() => setMode('REJECT')}>Reject</button>
              </div>
              {mode && (
                <form className="decision-form" onSubmit={(e) => void review(e)}>
                  {mode === 'APPROVE' && hasIncomeProof && <label className="inline-label"><input type="checkbox" name="incomeVerified" /> Income proof checked (enables cover above ₹5,00,000)</label>}
                  <label>{mode === 'APPROVE' ? 'Note (optional)' : 'Note to the customer (required)'}
                    <textarea name="note" maxLength={1000} required={mode !== 'APPROVE'} />
                  </label>
                  <div className="actions">
                    <button type="submit" className={mode === 'REJECT' ? 'danger' : 'primary'} disabled={busy}>Confirm</button>
                    <button type="button" className="secondary" onClick={() => setMode(null)} disabled={busy}>Cancel</button>
                  </div>
                </form>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
