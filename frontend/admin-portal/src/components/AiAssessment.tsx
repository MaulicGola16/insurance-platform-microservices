import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { date, rupees } from './Records';
import './admin-views.css';

// AI pre-assessment of a claim (ADR-0007, v2). Advisory only: the officer accepts (which applies the verdict) or
// overrides it with a note and decides manually. Every finding cites its sources; the system removed any it invented.
type RuleCheck = { code: string; label: string; passed: boolean | null; detail: string; kind?: 'RULE' | 'INFO' };
type DocFinding = { documentId: string; detectedType: string; matchesDeclaredType: boolean; keyFacts: string[]; concerns: string[] };
export type Finding = { stance: 'SUPPORTS' | 'CONCERN' | 'MISSING'; text: string; sources: string[] };
export type RedFlag = { severity: 'HIGH' | 'MEDIUM' | 'LOW'; text: string };
type Wording = { ref: string; title: string; excerpt: string };
export type Assessment = {
  id: string;
  claimId: string;
  status: 'PENDING' | 'COMPLETED' | 'FAILED';
  recommendation: 'APPROVE' | 'REJECT' | 'NEEDS_MORE_INFO' | 'INSUFFICIENT_EVIDENCE' | null;
  confidenceBand: 'LOW' | 'MEDIUM' | 'HIGH' | null;
  suggestedAmount: number | null;
  summary: string | null;
  decisionReason: string | null;
  findings: Finding[];
  amountBreakdown?: { item: string; billed: number; admissible: number; reason: string; sources: string[]; verified: boolean | null }[];
  computedPayable?: number | null;
  ruleChecks: RuleCheck[];
  documentFindings: DocFinding[];
  missingInformation: string[];
  redFlags: RedFlag[];
  sources?: Record<string, { documentId: string; fileName: string }>;
  wording?: Wording[];
  claimant?: { name: string | null; age: number | null; kycVerified: boolean } | null;
  history?: { total: number; approvedOrPaid: number; rejected: number; open: number } | null;
  model: string | null;
  error: string | null;
  stale: boolean;
  reviewDecision: 'ACCEPTED' | 'OVERRIDDEN' | null;
  reviewNote: string | null;
  reviewedAt: string | null;
  createdAt: string;
  completedAt: string | null;
};
type ClaimLike = { id: string; status: string; claimedAmount: number; documents: { id: string; fileName: string }[] };

export const RECOMMENDATION: Record<string, { label: string; cls: string }> = {
  APPROVE: { label: 'Approve', cls: 'status-approved' },
  REJECT: { label: 'Reject', cls: 'status-rejected' },
  NEEDS_MORE_INFO: { label: 'Needs more information', cls: 'status-open' },
  INSUFFICIENT_EVIDENCE: { label: 'Insufficient evidence', cls: 'status-open' },
};
const STANCE: Record<Finding['stance'], string> = { SUPPORTS: 'supports', CONCERN: 'concern', MISSING: 'missing' };
const ERRORS: Record<string, string> = {
  MODEL_UNAVAILABLE: 'The AI model could not be reached.',
  INVALID_MODEL_OUTPUT: 'The AI returned an answer that failed validation.',
  CONTENT_FILTERED: 'The AI provider blocked this content.',
  TIMED_OUT: 'The check did not finish in time.',
  INTERNAL_ERROR: 'An unexpected error stopped the check.',
};
const REVIEW_ERRORS: Record<string, string> = {
  ASSESSMENT_STALE: 'Documents changed after this check. Run it again before accepting.',
  ASSESSMENT_ALREADY_REVIEWED: 'This verdict was already reviewed.',
  ASSESSMENT_NOT_REVIEWABLE: 'Only the latest finished check can be reviewed.',
  ASSESSMENT_IN_PROGRESS: 'A check is already running.',
  AMOUNT_EXCEEDS_COVER: 'That amount is more than the claimed amount or the remaining cover.',
  INVALID_STATE: 'The claim is not in a state where this verdict can be applied.',
  DECISION_INCOMPLETE: 'A note is required to override the AI verdict.',
  NO_DOCUMENTS: 'The customer has not attached any documents yet.',
};

export function acceptLabel(recommendation: string | null): string {
  if (recommendation === 'APPROVE') return 'Accept: approve claim';
  if (recommendation === 'REJECT') return 'Accept: reject claim';
  return 'Accept: request more information';
}

/** "DOC-1" → the file name, "WORDING-2" → the clause title; unknown ids stay as they are. */
export function sourceLabel(ref: string, a: Pick<Assessment, 'sources' | 'wording'>): string {
  if (a.sources?.[ref]) return a.sources[ref].fileName;
  const w = a.wording?.find((x) => x.ref === ref);
  if (w) return w.title;
  return ref.toLowerCase();
}

function checkMark(c: RuleCheck) {
  if (c.kind === 'INFO') return { cls: 'info', text: 'INFO' };
  if (c.passed === true) return { cls: 'pass', text: 'PASS' };
  if (c.passed === false) return { cls: 'fail', text: 'FAIL' };
  return { cls: 'info', text: '?' };
}

type Props = {
  apiBase: string;
  token: string;
  role: string;
  claim: ClaimLike;
  errorMessage: (response: Response) => Promise<string>;
  onClaimUpdated: (claim: unknown) => void;
  onLoaded?: (assessment: Assessment | null) => void;
};

export function AiAssessment({ apiBase, token, role, claim, errorMessage, onClaimUpdated, onLoaded }: Props) {
  const isAdmin = role === 'ADMIN';
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [mode, setMode] = useState<'ACCEPT' | 'OVERRIDE' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const polls = useRef(0);
  const onLoadedRef = useRef(onLoaded);
  useEffect(() => { onLoadedRef.current = onLoaded; }, [onLoaded]);
  const auth = { Authorization: `Bearer ${token}` };

  const show = useCallback((a: Assessment | null) => {
    setAssessment(a);
    onLoadedRef.current?.(a);
  }, []);

  const load = useCallback(async () => {
    try {
      const response = await fetch(`${apiBase}/claims/${claim.id}/assessments/latest`, { headers: { Authorization: `Bearer ${token}` } });
      if (response.status === 404) { show(null); return; }
      if (!response.ok) throw new Error(await errorMessage(response));
      show(await response.json() as Assessment);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load the AI assessment');
    } finally {
      setLoaded(true);
    }
  }, [apiBase, token, claim.id, errorMessage, show]);

  useEffect(() => { setMode(null); polls.current = 0; void load(); }, [load]);
  useEffect(() => {
    if (assessment?.status !== 'PENDING' || polls.current >= 60) return undefined;
    const timer = setTimeout(() => { polls.current += 1; void load(); }, 3000);
    return () => clearTimeout(timer);
  }, [assessment, load]);

  async function run() {
    setBusy(true);
    setError('');
    try {
      const response = await fetch(`${apiBase}/claims/${claim.id}/assessments`, { method: 'POST', headers: auth });
      if (!response.ok) { const m = await errorMessage(response); throw new Error(REVIEW_ERRORS[m] || m); }
      polls.current = 0;
      show(await response.json() as Assessment);
      setMode(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not start the check');
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!assessment || !mode) return;
    const form = new FormData(event.currentTarget);
    const body: Record<string, unknown> = { decision: mode };
    const note = String(form.get('note') || '').trim();
    if (note) body.note = note;
    if (mode === 'ACCEPT' && assessment.recommendation === 'APPROVE') body.approvedAmount = Math.round(Number(form.get('approvedAmount')) * 100);
    setBusy(true);
    setError('');
    try {
      const response = await fetch(`${apiBase}/claims/${claim.id}/assessments/${assessment.id}/review`, {
        method: 'POST', headers: { ...auth, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      if (!response.ok) { const m = await errorMessage(response); throw new Error(REVIEW_ERRORS[m] || m); }
      const result = await response.json() as { claim: unknown; assessment: Assessment };
      show(result.assessment);
      setMode(null);
      onClaimUpdated(result.claim);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Review failed');
    } finally {
      setBusy(false);
    }
  }

  const open = claim.status === 'SUBMITTED' || claim.status === 'UNDER_REVIEW';
  const canRun = isAdmin && open && claim.documents.length > 0 && assessment?.status !== 'PENDING';
  const fileName = (id: string) => claim.documents.find((d) => d.id === id)?.fileName || id.slice(0, 8);
  const rec = assessment?.recommendation ? RECOMMENDATION[assessment.recommendation] : null;
  const reviewable = isAdmin && assessment?.status === 'COMPLETED' && !assessment.reviewDecision;

  return (
    <section className="ai-panel" aria-label="AI assessment">
      <div className="panel-heading">
        <h3 className="subhead">AI review <small className="muted">(advisory)</small></h3>
        {canRun && <button type="button" className="secondary" onClick={() => void run()} disabled={busy}>{assessment ? 'Run again' : 'Run AI assessment'}</button>}
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      {!loaded ? <p className="muted">Loading…</p> : !assessment ? (
        <p className="muted">{claim.documents.length ? 'Not assessed yet. The customer can submit their documents, or you can run the check.' : 'Waiting for the customer to attach documents.'}</p>
      ) : assessment.status === 'PENDING' ? (
        <p className="muted" role="status">Analysing the documents…</p>
      ) : assessment.status === 'FAILED' ? (
        <p role="status">The check failed: {ERRORS[assessment.error || ''] || assessment.error}. Review the documents manually or run it again.</p>
      ) : (
        <>
          <div className="verdict">
            <span className="muted">AI recommendation</span>
            {rec && <span className={`pill verdict-pill ${rec.cls}`}>{rec.label}</span>}
            {assessment.confidenceBand && <span><b>{assessment.confidenceBand.toLowerCase()}</b> confidence</span>}
            {assessment.suggestedAmount != null && <span>Suggested <b>{rupees(assessment.suggestedAmount)}</b> of {rupees(claim.claimedAmount)}</span>}
            <small className="muted">read by {assessment.model} · {date(assessment.completedAt)}</small>
          </div>
          <div className="advisory" role="note">AI recommendation for the claims officer. It is advisory only: the decision and the amount are yours. Check the cited documents before relying on it.</div>
          {assessment.stale && <div className="error">Documents changed after this check. Run it again before accepting.</div>}
          {assessment.summary && <p className="claim-description">{assessment.summary}</p>}

          {(assessment.claimant || assessment.history) && (
            <dl className="claim-facts context-cards">
              {assessment.claimant && <div><dt>Claimant</dt><dd>{assessment.claimant.name || 'Unverified'}{assessment.claimant.age != null ? `, age ${assessment.claimant.age}` : ''}{assessment.claimant.kycVerified ? ' · KYC verified' : ''}</dd></div>}
              {assessment.history && <div><dt>Claim history</dt><dd>{assessment.history.total} other claim(s) by this customer</dd></div>}
            </dl>
          )}

          {assessment.findings.length > 0 && (
            <div>
              <h4 className="mini-head">Findings</h4>
              <ul className="stance-list">{assessment.findings.map((f, i) => (
                <li key={`${f.stance}-${i}`}>
                  <b className={`stance ${f.stance.toLowerCase()}`}>{STANCE[f.stance]}</b> {f.text}{' '}
                  {f.sources.length ? f.sources.map((s) => <span key={s} className="source-chip" title={s}>{sourceLabel(s, assessment)}</span>)
                    : <span className="source-chip none">no source</span>}
                </li>
              ))}</ul>
            </div>
          )}

          {assessment.amountBreakdown && assessment.amountBreakdown.length > 0 && (
            <div>
              <h4 className="mini-head">Amount recommendation (itemised)</h4>
              <table className="data-table checks breakdown">
                <thead><tr><th>Item</th><th>Billed</th><th>Allowed</th><th>Why</th><th>Source</th></tr></thead>
                <tbody>{assessment.amountBreakdown.map((b, i) => (
                  <tr key={`${b.item}-${i}`} className={b.verified === false ? 'excluded' : undefined}>
                    <td>{b.item}</td><td>{rupees(b.billed)}</td><td><b>{rupees(b.admissible)}</b></td><td className="muted">{b.reason}</td>
                    <td>{b.sources.map((s) => <span key={s} className="source-chip">{sourceLabel(s, assessment)}</span>)}
                      {' '}<span className={`rule-mark ${b.verified ? 'pass' : b.verified === false ? 'fail' : 'info'}`} title="Is the billed figure printed in the cited document?">{b.verified ? 'FOUND' : b.verified === false ? 'NOT FOUND' : 'CHECK'}</span></td>
                  </tr>
                ))}</tbody>
              </table>
              {assessment.computedPayable != null && <p className="muted">Payable from grounded lines: <b>{rupees(assessment.computedPayable)}</b> (lines not found in the documents are excluded).</p>}
            </div>
          )}

          {assessment.redFlags.length > 0 && (
            <div>
              <h4 className="mini-head">Risk flags</h4>
              <ul className="flag-list">{assessment.redFlags.map((f) => (
                <li key={f.text}><span className={`severity ${f.severity.toLowerCase()}`}>{f.severity.toLowerCase()}</span> {f.text}</li>
              ))}</ul>
            </div>
          )}
          {assessment.missingInformation.length > 0 && <div><h4 className="mini-head">Missing information</h4><ul>{assessment.missingInformation.map((m) => <li key={m}>{m}</li>)}</ul></div>}

          <div>
            <h4 className="mini-head">Rule checks</h4>
            <ul className="rule-list">{assessment.ruleChecks.map((c) => {
              const mark = checkMark(c);
              return <li key={c.code}><span className={`rule-mark ${mark.cls}`}>{mark.text}</span> {c.label}: <span className="muted">{c.detail}</span></li>;
            })}</ul>
          </div>

          {assessment.documentFindings.length > 0 && (
            <details>
              <summary>Documents checked ({assessment.documentFindings.length})</summary>
              <ul className="findings">{assessment.documentFindings.map((f) => (
                <li key={f.documentId}>
                  <b>{fileName(f.documentId)}</b> <small className="muted">read as {f.detectedType}{f.matchesDeclaredType ? '' : ' — does not match the declared type'}</small>
                  {f.keyFacts.length > 0 && <div>{f.keyFacts.join(' · ')}</div>}
                  {f.concerns.length > 0 && <div className="concern">{f.concerns.join(' · ')}</div>}
                </li>
              ))}</ul>
            </details>
          )}
          {assessment.wording && assessment.wording.length > 0 && (
            <details>
              <summary>Why the AI suggests this</summary>
              <p className="muted">Policy wording checked:</p>
              {assessment.wording.map((w) => (
                <details key={w.ref} className="wording"><summary>{w.title} <small className="muted">{w.ref.toLowerCase()}</small></summary><p>{w.excerpt}</p></details>
              ))}
            </details>
          )}

          {assessment.reviewDecision ? (
            <div className="success" role="status">
              {assessment.reviewDecision === 'ACCEPTED' ? 'Verdict accepted' : 'Verdict overridden'} on {date(assessment.reviewedAt)}
              {assessment.reviewNote && <>: “{assessment.reviewNote}”</>}
            </div>
          ) : reviewable ? (
            <>
              <div className="actions">
                <button type="button" className="primary" disabled={busy || assessment.stale} aria-pressed={mode === 'ACCEPT'} onClick={() => setMode('ACCEPT')}>{acceptLabel(assessment.recommendation)}</button>
                <button type="button" className="danger" disabled={busy} aria-pressed={mode === 'OVERRIDE'} onClick={() => setMode('OVERRIDE')}>Override</button>
              </div>
              {mode && (
                <form className="decision-form" onSubmit={(event) => void submit(event)}>
                  {mode === 'ACCEPT' && assessment.recommendation === 'APPROVE' && (
                    <label>Approved amount (₹)<input name="approvedAmount" type="number" min="1" step="1" max={claim.claimedAmount / 100} defaultValue={(assessment.suggestedAmount ?? claim.claimedAmount) / 100} required /></label>
                  )}
                  <label>{mode === 'OVERRIDE' ? 'Why are you overriding the AI? (required)' : 'Reason shown to the customer'}
                    <textarea name="note" maxLength={1000} required={mode === 'OVERRIDE'} defaultValue={mode === 'ACCEPT' ? assessment.decisionReason || '' : ''} />
                  </label>
                  {mode === 'OVERRIDE' && <small className="muted">The claim stays as it is; decide it in the decision panel.</small>}
                  <div className="actions">
                    <button type="submit" className={mode === 'OVERRIDE' ? 'danger' : 'primary'} disabled={busy}>{busy ? 'Saving…' : mode === 'OVERRIDE' ? 'Confirm override' : 'Confirm and apply'}</button>
                    <button type="button" className="secondary" onClick={() => setMode(null)} disabled={busy}>Cancel</button>
                  </div>
                </form>
              )}
            </>
          ) : !isAdmin ? <p className="muted">Read-only: only admins can accept or override the AI verdict.</p> : null}
        </>
      )}
    </section>
  );
}
