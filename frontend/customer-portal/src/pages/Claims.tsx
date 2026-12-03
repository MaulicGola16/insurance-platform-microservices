import { SubmitEvent, useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { API, api, Claim, label, Policy, rupees, shortDate, statusTone } from '../api/client';
import { ClaimDocuments } from '../components/ClaimDocuments';
import { KycStatus } from '../components/KycPanel';

// Claims: file, attach documents, follow the timeline (claims BR-19). The AI verdict is never shown to customers.
export type TimelineItem = { id: string | null; kind: string; status: string | null; note: string | null; createdAt: string };

const KIND: Record<string, string> = {
  FILED: 'Claim filed',
  DOCUMENT_ADDED: 'Document added',
  REVIEW_STARTED: 'Review started',
  INFO_REQUESTED: 'More information needed',
  NOTE: 'Update from your claims officer',
};

export function timelineTitle(e: TimelineItem) {
  if (e.kind === 'STATUS_CHANGED') return `Claim ${label(e.status)}`;
  return KIND[e.kind] || label(e.kind);
}

export function ClaimTimeline({ token, claimId, refreshKey }: { token: string; claimId: string; refreshKey: number }) {
  const [items, setItems] = useState<TimelineItem[]>([]);
  const load = useCallback(async () => {
    const data = await api<{ items: TimelineItem[] }>(`/claims/${claimId}/timeline`, token);
    setItems(data.items);
  }, [claimId, token]);
  useEffect(() => { void load().catch(() => undefined); }, [load, refreshKey]);
  return (
    <ol className="timeline" aria-label="Claim timeline">
      {items.map((e, i) => (
        <li key={e.id || `t-${i}`} className={e.kind === 'INFO_REQUESTED' ? 'attention' : e.kind === 'STATUS_CHANGED' ? 'milestone' : undefined}>
          <b>{timelineTitle(e)}</b>
          {e.note && <span>{e.note}</span>}
          <small>{new Date(e.createdAt).toLocaleString('en-IN')}</small>
        </li>
      ))}
    </ol>
  );
}

type Props = {
  token: string; claims: Claim[]; policies: Policy[]; kycStatus: KycStatus | null;
  onFiled: (c: Claim) => void; onStatus: (id: string, status: string) => void; onError: (m: string) => void;
};

export function Claims({ token, claims, policies, kycStatus, onFiled, onStatus, onError }: Props) {
  const [openClaim, setOpenClaim] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const active = policies.filter((p) => p.status === 'ACTIVE');

  async function fileClaim(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const formEl = event.currentTarget;
    const form = new FormData(formEl);
    setBusy(true);
    try {
      const claim = await api<Claim>('/claims', token, {
        method: 'POST',
        body: JSON.stringify({
          policyId: form.get('policyId'),
          incidentDate: form.get('incidentDate'),
          claimedAmount: Math.round(Number(form.get('claimedAmount')) * 100),
          description: form.get('description'),
        }),
      });
      onFiled(claim);
      formEl.reset();
      setOpenClaim(claim.id);
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : 'Could not file claim');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Assistance</p><h1>Claims</h1></div></div>
      <div className="claims-layout">
        <form className="card-surface claim-form" onSubmit={(e) => void fileClaim(e)}>
          <h2>File a claim</h2>
          {kycStatus && kycStatus !== 'VERIFIED' && <p className="kyc-hint">Claims can be filed once your KYC is verified. <Link to="/profile">Complete KYC</Link></p>}
          <label>Policy<select name="policyId" required><option value="">Select policy</option>{active.map((p) => <option key={p.id} value={p.id}>{p.policyNumber || p.planName || p.id}</option>)}</select></label>
          <label>Incident date<input name="incidentDate" type="date" required /></label>
          <label>Claim amount (₹)<input name="claimedAmount" type="number" min="1" required /></label>
          <label>What happened?<textarea name="description" minLength={10} maxLength={5000} required /></label>
          <button type="submit" className="primary" disabled={busy}>{busy ? 'Filing…' : 'File claim'}</button>
        </form>
        <div className="claim-list">
          {claims.length ? claims.map((claim) => (
            <article className="card-surface claim-card" key={claim.id}>
              <div className="claim-row-head">
                <div><p className="mono"><b>{claim.claimNumber}</b></p><small>Incident {shortDate(claim.incidentDate)}</small></div>
                <div className="row-actions">
                  <span className={`badge ${statusTone(claim.status)}`}>{label(claim.status)}</span>
                  <strong>{rupees(claim.claimedAmount)}</strong>
                  <button type="button" className="small-button" aria-expanded={openClaim === claim.id} onClick={() => setOpenClaim(openClaim === claim.id ? null : claim.id)}>{openClaim === claim.id ? 'Hide' : 'Details'}</button>
                </div>
              </div>
              {openClaim === claim.id && (
                <div className="claim-detail">
                  {claim.decisionReason && <p className="decision-note">Decision: {claim.decisionReason}{claim.approvedAmount ? ` · approved ${rupees(claim.approvedAmount)}` : ''}</p>}
                  <ClaimDocuments apiBase={API} token={token} claimId={claim.id} onUpdated={({ id, status }) => { onStatus(id, status); setRefreshKey((n) => n + 1); }} />
                  <h3 className="mini-head">Timeline</h3>
                  <ClaimTimeline token={token} claimId={claim.id} refreshKey={refreshKey} />
                </div>
              )}
            </article>
          )) : <p className="empty">No claims filed.</p>}
        </div>
      </div>
    </section>
  );
}
