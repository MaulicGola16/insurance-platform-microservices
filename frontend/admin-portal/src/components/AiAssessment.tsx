import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { date, rupees } from './Records';
import './admin-views.css';

// AI pre-assessment of a claim (ADR-0007). The AI only recommends; the officer accepts (which applies the verdict)
// or overrides it with a note and decides manually. Contract: specs/contracts/openapi/claims.yaml.
type RuleCheck = { code: string; label: string; passed: boolean | null; detail: string };
type Finding = { documentId: string; detectedType: string; matchesDeclaredType: boolean; keyFacts: string[]; concerns: string[] };
export type Assessment = {
  id: string;
  claimId: string;
  status: 'PENDING' | 'COMPLETED' | 'FAILED';
  recommendation: 'APPROVE' | 'REJECT' | 'NEEDS_MORE_INFO' | null;
  confidence: number | null;
  suggestedAmount: number | null;
  summary: string | null;
  decisionReason: string | null;
  reasons: string[];
  ruleChecks: RuleCheck[];
  documentFindings: Finding[];
  missingInformation: string[];
  redFlags: string[];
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

const RECOMMENDATION: Record<string, { label: string; cls: string }> = {
  APPROVE: { label: 'Approve', cls: 'status-approved' },
  REJECT: { label: 'Reject', cls: 'status-rejected' },
  NEEDS_MORE_INFO: { label: 'Needs more information', cls: 'status-open' },
};
const ERRORS: Record<string, string> = {
  MODEL_UNAVAILABLE: 'The AI model could not be reached.',
  INVALID_MODEL_OUTPUT: 'The AI returned an answer that could not be used.',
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

type Props = {
  apiBase: string;
  token: string;
  role: string;
  claim: ClaimLike;
  errorMessage: (response: Response) => Promise<string>;
  onClaimUpdated: (claim: unknown) => void;
};

export function AiAssessment({ apiBase, token, role, claim, errorMessage, onClaimUpdated }: Props) {
  const isAdmin = role === 'ADMIN';
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [mode, setMode] = useState<'ACCEPT' | 'OVERRIDE' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const polls = useRef(0);
  const auth = { Authorization: `Bearer ${token}` };

  const load = useCallback(async () => {
    try {
      const response = await fetch(`${apiBase}/claims/${claim.id}/assessments/latest`, { headers: { Authorization: `Bearer ${token}` } });
      if (response.status === 404) { setAssessment(null); return; }
      if (!response.ok) throw new Error(await errorMessage(response));
      setAssessment(await response.json() as Assessment);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load the AI assessment');
    } finally {
      setLoaded(true);
    }
  }, [apiBase, token, claim.id, errorMessage]);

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
      setAssessment(await response.json() as Assessment);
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
      setAssessment(result.assessment);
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
        <h3 className="subhead">AI assessment <small className="muted">recommendation only · you decide</small></h3>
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
            {rec && <span className={`pill verdict-pill ${rec.cls}`}>AI recommends: {rec.label}</span>}
            <span>Confidence <b>{assessment.confidence}%</b></span>
            {assessment.suggestedAmount != null && <span>Suggested amount <b>{rupees(assessment.suggestedAmount)}</b> of {rupees(claim.claimedAmount)}</span>}
            <small className="muted">{assessment.model} · {date(assessment.completedAt)}</small>
          </div>
          {assessment.stale && <div className="error">Documents changed after this check. Run it again before accepting.</div>}
          {assessment.summary && <p className="claim-description">{assessment.summary}</p>}

          <table className="data-table checks">
            <caption className="visually-hidden">Rule checks</caption>
            <tbody>{assessment.ruleChecks.map((c) => (
              <tr key={c.code}>
                <td><span className={`check ${c.passed === true ? 'ok' : c.passed === false ? 'bad' : 'unknown'}`}>{c.passed === true ? '✓' : c.passed === false ? '✕' : '?'}</span> {c.label}</td>
                <td className="muted">{c.detail}</td>
              </tr>
            ))}</tbody>
          </table>

          {assessment.redFlags.length > 0 && (
            <div className="flags"><b>Red flags</b><ul>{assessment.redFlags.map((f) => <li key={f}>{f}</li>)}</ul></div>
          )}
          {assessment.reasons.length > 0 && <div><b>Reasons</b><ul>{assessment.reasons.map((r) => <li key={r}>{r}</li>)}</ul></div>}
          {assessment.missingInformation.length > 0 && <div><b>Missing information</b><ul>{assessment.missingInformation.map((m) => <li key={m}>{m}</li>)}</ul></div>}
          {assessment.documentFindings.length > 0 && (
            <details>
              <summary>Document findings ({assessment.documentFindings.length})</summary>
              <ul className="findings">{assessment.documentFindings.map((f) => (
                <li key={f.documentId}>
                  <b>{fileName(f.documentId)}</b> <small className="muted">read as {f.detectedType}{f.matchesDeclaredType ? '' : ' — does not match the declared type'}</small>
                  {f.keyFacts.length > 0 && <div>{f.keyFacts.join(' · ')}</div>}
                  {f.concerns.length > 0 && <div className="concern">{f.concerns.join(' · ')}</div>}
                </li>
              ))}</ul>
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
                  {mode === 'OVERRIDE' && <small className="muted">The claim stays as it is; decide it with the buttons below.</small>}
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
