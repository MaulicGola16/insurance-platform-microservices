import { ChangeEvent, useCallback, useEffect, useRef, useState } from 'react';
import { downloadFile, MAX_UPLOAD_BYTES, uploadFile } from '../api/files';

// Contract: specs/contracts/openapi/claims.yaml. Documents live in Azure Blob behind claims-service.
// "Submit for review" starts an AI pre-check; a claims officer makes the decision (ADR-0007). Customers only ever
// see progress here, never the AI's verdict.
export type ClaimDocument = { id: string; fileName: string; contentType: string; docType?: string; sizeBytes: number; uploadedAt: string };
type RequiredDocument = { docType: string; label: string; provided: boolean };
export type AssessmentStatus = 'NONE' | 'PENDING' | 'AWAITING_REVIEW' | 'FAILED' | 'REVIEWED';
type ClaimDetail = {
  id: string;
  claimNumber: string;
  status: string;
  productType?: string | null;
  documents: ClaimDocument[];
  requiredDocuments?: RequiredDocument[];
  assessmentStatus?: AssessmentStatus;
  requestedInformation?: string[];
};

export const MAX_DOCUMENTS = 5;
const OPEN_STATUSES = new Set(['SUBMITTED', 'UNDER_REVIEW']);
const ACCEPT = '.pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png';
const ALLOWED_TYPES = new Set(['application/pdf', 'image/jpeg', 'image/png']);
const POLL_MS = 3000;
const POLL_LIMIT = 60;

export const DOC_LABELS: Record<string, string> = {
  HOSPITAL_BILL: 'Final hospital bill',
  DISCHARGE_SUMMARY: 'Discharge summary',
  MEDICAL_REPORT: 'Medical / investigation report',
  PAYMENT_RECEIPT: 'Payment receipt',
  ID_PROOF: 'Photo ID of the insured',
  REPAIR_ESTIMATE: 'Repair estimate or invoice',
  DAMAGE_PHOTO: 'Photo of the damage',
  DRIVING_LICENCE: 'Driving licence',
  VEHICLE_RC: 'Vehicle registration certificate (RC)',
  POLICE_REPORT: 'Police report / FIR',
  DEATH_CERTIFICATE: 'Death certificate',
  NOMINEE_ID_PROOF: 'Photo ID of the nominee',
  OTHER: 'Other supporting document',
};
const OPTIONAL_BY_PRODUCT: Record<string, string[]> = {
  HEALTH: ['MEDICAL_REPORT', 'PAYMENT_RECEIPT'],
  MOTOR: ['POLICE_REPORT'],
  LIFE: ['MEDICAL_REPORT'],
};

const FRIENDLY: Record<string, string> = {
  FILE_TOO_LARGE: 'That file is larger than 10 MB.',
  UNSUPPORTED_MEDIA_TYPE: 'Only PDF, JPEG or PNG files can be attached.',
  TOO_MANY_DOCUMENTS: `A claim can have at most ${MAX_DOCUMENTS} documents.`,
  CLAIM_CLOSED: 'This claim is no longer open for documents.',
  STORAGE_UNAVAILABLE: 'Document storage is temporarily unavailable. Please try again shortly.',
  NO_DOCUMENTS: 'Attach at least one document before submitting.',
  ASSESSMENT_IN_PROGRESS: 'Your documents are already being checked.',
};

export const PROGRESS: Record<AssessmentStatus, string> = {
  NONE: 'Attach your documents, then submit them for review.',
  PENDING: 'Checking your documents…',
  AWAITING_REVIEW: 'Your documents have been checked and are waiting for a claims officer.',
  FAILED: 'The automatic check could not finish. A claims officer will review your documents directly.',
  REVIEWED: 'A claims officer has reviewed your documents.',
};

export function friendlyError(message: string): string {
  return FRIENDLY[message] || message;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Document types offered for upload: missing required ones first, then product extras, then OTHER. */
export function docTypeOptions(productType: string | null | undefined, required: RequiredDocument[]): string[] {
  const missing = required.filter((d) => !d.provided).map((d) => d.docType);
  const provided = required.filter((d) => d.provided).map((d) => d.docType);
  const extras = OPTIONAL_BY_PRODUCT[productType || ''] || [];
  return [...new Set([...missing, ...extras, ...provided, 'OTHER'])];
}

type Props = {
  apiBase: string;
  token: string;
  claimId: string;
  onUpdated?: (claim: { id: string; status: string }) => void;
};

export function ClaimDocuments({ apiBase, token, claimId, onUpdated }: Props) {
  const [claim, setClaim] = useState<ClaimDetail | null>(null);
  const [docType, setDocType] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const polls = useRef(0);
  const notify = useRef(onUpdated);
  useEffect(() => { notify.current = onUpdated; }, [onUpdated]);

  const load = useCallback(async () => {
    try {
      const response = await fetch(`${apiBase}/claims/${claimId}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error('Could not load claim documents');
      const data = await response.json() as ClaimDetail;
      setClaim(data);
      notify.current?.({ id: data.id, status: data.status });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load claim documents');
    }
  }, [apiBase, token, claimId]);

  useEffect(() => { void load(); }, [load]);

  // While the check runs, refresh until it finishes (bounded).
  useEffect(() => {
    if (claim?.assessmentStatus !== 'PENDING' || polls.current >= POLL_LIMIT) return undefined;
    const timer = setTimeout(() => { polls.current += 1; void load(); }, POLL_MS);
    return () => clearTimeout(timer);
  }, [claim, load]);

  async function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file || !claim) return;
    setError('');
    setStatus('');
    if (file.size > MAX_UPLOAD_BYTES) { setError(FRIENDLY.FILE_TOO_LARGE); return; }
    if (file.type && !ALLOWED_TYPES.has(file.type)) { setError(FRIENDLY.UNSUPPORTED_MEDIA_TYPE); return; }
    const chosen = docType || docTypeOptions(claim.productType, claim.requiredDocuments || [])[0];
    setBusy(true);
    try {
      await uploadFile<ClaimDocument>(`${apiBase}/claims/${claimId}/documents`, token, file, 'file', { docType: chosen });
      setStatus(`Uploaded ${file.name} as ${DOC_LABELS[chosen] || chosen}.`);
      setDocType('');
      await load();
    } catch (reason) {
      setError(friendlyError(reason instanceof Error ? reason.message : 'Upload failed'));
    } finally {
      setBusy(false);
    }
  }

  async function submitForReview() {
    setError('');
    setStatus('');
    setBusy(true);
    try {
      const response = await fetch(`${apiBase}/claims/${claimId}/assessments`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) {
        const body = await response.json().catch(() => ({})) as { detail?: string; message?: string };
        throw new Error(body.detail || body.message || 'Could not submit');
      }
      polls.current = 0;
      setStatus('Submitted. We are checking your documents.');
      await load();
    } catch (reason) {
      setError(friendlyError(reason instanceof Error ? reason.message : 'Could not submit'));
    } finally {
      setBusy(false);
    }
  }

  async function download(doc: ClaimDocument) {
    setError('');
    try {
      await downloadFile(`${apiBase}/claims/${claimId}/documents/${doc.id}`, token, doc.fileName);
    } catch (reason) {
      setError(friendlyError(reason instanceof Error ? reason.message : 'Download failed'));
    }
  }

  if (!claim) return <div className="claim-docs">{error ? <p className="field-error" role="alert">{error}</p> : <small>Loading documents…</small>}</div>;

  const documents = claim.documents || [];
  const required = claim.requiredDocuments || [];
  const missing = required.filter((d) => !d.provided);
  const open = OPEN_STATUSES.has(claim.status);
  const canUpload = open && documents.length < MAX_DOCUMENTS;
  const progress = claim.assessmentStatus || 'NONE';
  const options = docTypeOptions(claim.productType, required);
  const canSubmit = open && documents.length > 0 && progress !== 'PENDING' && progress !== 'AWAITING_REVIEW';

  return (
    <div className="claim-docs" aria-label={`Documents for ${claim.claimNumber}`}>
      {required.length > 0 && (
        <ul className="checklist" aria-label="Required documents">
          {required.map((d) => (
            <li key={d.docType} className={d.provided ? 'done' : ''}>
              <span aria-hidden="true">{d.provided ? '✓' : '○'}</span>{d.label}{!d.provided && <small> · needed</small>}
            </li>
          ))}
        </ul>
      )}

      {documents.length ? (
        <ul>
          {documents.map((doc) => (
            <li key={doc.id}>
              <span>{doc.fileName}<small> · {DOC_LABELS[doc.docType || 'OTHER'] || doc.docType} · {formatBytes(doc.sizeBytes)}</small></span>
              <button type="button" className="small-button" onClick={() => void download(doc)}>Download</button>
            </li>
          ))}
        </ul>
      ) : <small>No documents attached yet.</small>}

      {canUpload ? (
        <div className="claim-docs-upload">
          <label className="doc-type">Document type
            <select value={docType || options[0]} onChange={(event) => setDocType(event.target.value)} disabled={busy}>
              {options.map((t) => <option key={t} value={t}>{DOC_LABELS[t] || t}</option>)}
            </select>
          </label>
          <input ref={input} type="file" accept={ACCEPT} onChange={(event) => void onFile(event)} disabled={busy} aria-label={`Attach a document to ${claim.claimNumber}`} hidden />
          <button type="button" className="small-button" onClick={() => input.current?.click()} disabled={busy}>{busy ? 'Working…' : 'Attach document'}</button>
          <small>PDF, JPEG or PNG · up to 10 MB · {MAX_DOCUMENTS - documents.length} left</small>
        </div>
      ) : (
        <small>{open ? `Document limit reached (${MAX_DOCUMENTS}).` : 'This claim is closed for new documents.'}</small>
      )}

      {open && (
        <div className="review-box" role="status" aria-live="polite">
          <p>{PROGRESS[progress]}</p>
          {claim.requestedInformation && claim.requestedInformation.length > 0 && (
            <div className="requested">
              <b>The claims officer needs:</b>
              <ul>{claim.requestedInformation.map((item) => <li key={item}>{item}</li>)}</ul>
            </div>
          )}
          {canSubmit && (
            <>
              {missing.length > 0 && <small>Still missing: {missing.map((d) => d.label).join(', ')}. You can submit now, but missing documents may slow down your claim.</small>}
              <button type="button" className="primary" onClick={() => void submitForReview()} disabled={busy}>
                {progress === 'NONE' ? 'Submit for review' : 'Submit again for review'}
              </button>
            </>
          )}
        </div>
      )}
      {error && <p className="field-error" role="alert">{error}</p>}
      {status && <p className="field-ok">{status}</p>}
    </div>
  );
}
