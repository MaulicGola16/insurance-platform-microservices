import { ChangeEvent, SubmitEvent, useCallback, useEffect, useRef, useState } from 'react';
import { downloadFile, uploadFile } from '../api/files';
import { KycSamples } from './KycSamples';

// Contract: kyc-service (ADR-0008). Details are pattern-checked by the server; documents are keyword / pattern
// checked and read by the AI, then an admin decides. Customers only see the status and the admin's note.
export type KycStatus =
  | 'NOT_STARTED' | 'IN_PROGRESS' | 'SUBMITTED' | 'AWAITING_REVIEW' | 'VERIFIED' | 'REJECTED' | 'RESUBMIT_REQUIRED';
type KycDocument = { id: string; docType: string; fileName: string; sizeBytes: number; uploadedAt: string };
type RequiredDocument = { docType: string; label: string; required: boolean; provided: boolean; hint?: string };
export type Kyc = {
  status: KycStatus;
  fullName: string | null;
  dateOfBirth: string | null;
  idType: string | null;
  idNumberLast4: string | null;
  annualIncome: number | null;
  incomeVerified: boolean;
  editable: boolean;
  reviewNote: string | null;
  documents: KycDocument[];
  requiredDocuments: RequiredDocument[];
  warnings?: string[];
};

export const ID_TYPES: Record<string, { label: string; placeholder: string; pattern: string }> = {
  PAN: { label: 'PAN card', placeholder: 'ABCPE1234F', pattern: '[A-Za-z]{5}\\s?[0-9]{4}\\s?[A-Za-z]' },
  AADHAAR: { label: 'Aadhaar', placeholder: '2345 6789 0123', pattern: '[2-9][0-9]{3}[\\s-]?[0-9]{4}[\\s-]?[0-9]{4}' },
  PASSPORT: { label: 'Passport', placeholder: 'K1234567', pattern: '[A-Za-z][0-9]{7}' },
  DRIVING_LICENCE: { label: 'Driving licence', placeholder: 'MH12 20110012345', pattern: '[A-Za-z]{2}[0-9]{2}[\\s-]?[0-9]{11}' },
  VOTER_ID: { label: 'Voter ID', placeholder: 'ABC1234567', pattern: '[A-Za-z]{3}[0-9]{7}' },
};

export const STATUS_TEXT: Record<KycStatus, string> = {
  NOT_STARTED: 'Not started',
  IN_PROGRESS: 'Draft — not yet submitted',
  SUBMITTED: 'Checking your documents…',
  AWAITING_REVIEW: 'With our verification team',
  VERIFIED: 'Verified',
  REJECTED: 'Not verified',
  RESUBMIT_REQUIRED: 'Action needed',
};

const FRIENDLY: Record<string, string> = {
  KYC_LOCKED: 'Your KYC is being reviewed and cannot be changed right now.',
  DETAILS_MISSING: 'Save your details before submitting.',
  ID_PROOF_MISSING: 'Upload your photo ID before submitting.',
  UNSUPPORTED_FILE_TYPE: 'Only PDF, JPEG or PNG files can be uploaded.',
  FILE_TOO_LARGE: 'That file is larger than 5 MB.',
  TOO_MANY_DOCUMENTS: 'You can upload at most 6 KYC documents.',
  INVALID_DOC_TYPE: 'Choose what kind of document this is.',
};
const POLL_MS = 3000;
const POLL_LIMIT = 60;

type Detail = string | { code?: string; details?: { field: string; issue: string }[] };

export function explain(detail: Detail | undefined, fallback: string): string {
  if (!detail) return fallback;
  if (typeof detail === 'string') return FRIENDLY[detail] || detail;
  if (detail.details?.length) return detail.details.map((d) => d.issue).join(' · ');
  return detail.code || fallback;
}

async function request<T>(url: string, token: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...init.headers },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: Detail; message?: string };
    throw new Error(explain(body.detail, body.message || 'Request failed'));
  }
  return (response.status === 204 ? null : await response.json()) as T;
}

type Props = {
  apiBase: string; token: string; onStatus?: (status: KycStatus) => void;
  /** Prefill from the registration profile when KYC has no details yet. */
  defaults?: { fullName?: string | null; dateOfBirth?: string | null };
};

export function KycPanel({ apiBase, token, onStatus, defaults }: Props) {
  const [kyc, setKyc] = useState<Kyc | null>(null);
  const [error, setError] = useState('');
  const [info, setInfo] = useState('');
  const [busy, setBusy] = useState(false);
  const [docType, setDocType] = useState('ID_PROOF');
  const [idType, setIdType] = useState('PAN');
  const polls = useRef(0);
  const onStatusRef = useRef(onStatus);
  useEffect(() => { onStatusRef.current = onStatus; }, [onStatus]);

  const load = useCallback(async () => {
    const data = await request<Kyc>(`${apiBase}/kyc/me`, token);
    setKyc(data);
    if (data.idType) setIdType(data.idType);
    onStatusRef.current?.(data.status);
    return data;
  }, [apiBase, token]);

  useEffect(() => { void load().catch((e: Error) => setError(e.message)); }, [load]);

  useEffect(() => {
    if (kyc?.status !== 'SUBMITTED' || polls.current >= POLL_LIMIT) return undefined;
    const timer = setTimeout(() => {
      polls.current += 1;
      void load().catch(() => undefined);
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [kyc, load]);

  async function run(action: () => Promise<unknown>, done?: string) {
    setBusy(true);
    setError('');
    setInfo('');
    try {
      await action();
      if (done) setInfo(done);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Something went wrong');
    } finally {
      setBusy(false);
    }
  }

  async function saveDetails(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const income = String(form.get('annualIncome') || '').trim();
    await run(async () => {
      const data = await request<Kyc>(`${apiBase}/kyc/me`, token, {
        method: 'PUT',
        body: JSON.stringify({
          fullName: form.get('fullName'),
          dateOfBirth: form.get('dateOfBirth'),
          idType: form.get('idType'),
          idNumber: form.get('idNumber'),
          annualIncome: income ? Math.round(Number(income) * 100) : null,
        }),
      });
      setKyc(data);
      onStatusRef.current?.(data.status);
      if (data.warnings?.length) setInfo(data.warnings.join(' '));
    }, 'Details saved.');
  }

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    await run(async () => {
      try {
        await uploadFile(`${apiBase}/kyc/me/documents`, token, file, 'file', { docType });
      } catch (reason) {
        throw new Error(explain(reason instanceof Error ? reason.message : undefined, 'Upload failed'));
      }
      await load();
    }, `${file.name} uploaded.`);
  }

  async function remove(doc: KycDocument) {
    await run(async () => {
      await request(`${apiBase}/kyc/me/documents/${doc.id}`, token, { method: 'DELETE' });
      await load();
    });
  }

  async function submit() {
    polls.current = 0;
    await run(async () => {
      const data = await request<Kyc>(`${apiBase}/kyc/me/submit`, token, { method: 'POST' });
      setKyc(data);
      onStatusRef.current?.(data.status);
    }, 'Submitted. We will let you know once your identity is verified.');
  }

  if (!kyc) return <div className="kyc-panel">{error ? <div className="notice" role="alert">{error}</div> : 'Loading KYC…'}</div>;

  const id = ID_TYPES[idType];
  const missingRequired = kyc.requiredDocuments.filter((d) => d.required && !d.provided);
  const canSubmit = kyc.editable && Boolean(kyc.fullName) && missingRequired.length === 0;

  return (
    <div className="kyc-panel">
      <div className="kyc-status">
        <span className={`kyc-badge ${kyc.status.toLowerCase()}`}>{STATUS_TEXT[kyc.status]}</span>
        {kyc.status === 'VERIFIED' && (
          <small>
            {kyc.fullName} · {ID_TYPES[kyc.idType || '']?.label} ending {kyc.idNumberLast4}
            {kyc.incomeVerified ? ' · income verified' : ''}
          </small>
        )}
      </div>
      {kyc.reviewNote && <p className="kyc-note" role="status">Note from our team: {kyc.reviewNote}</p>}
      {error && <div className="notice" role="alert"><span>!</span>{error}</div>}
      {info && <p className="kyc-info" role="status">{info}</p>}

      {kyc.editable && (
        <form className="kyc-form" onSubmit={saveDetails}>
          <label>Full name (as on your ID)<input name="fullName" defaultValue={kyc.fullName || defaults?.fullName || ''} required minLength={2} maxLength={100} /></label>
          <label>Date of birth<input name="dateOfBirth" type="date" defaultValue={kyc.dateOfBirth || defaults?.dateOfBirth || ''} required /></label>
          <label>ID type
            <select name="idType" value={idType} onChange={(e) => setIdType(e.target.value)}>
              {Object.entries(ID_TYPES).map(([value, t]) => <option key={value} value={value}>{t.label}</option>)}
            </select>
          </label>
          <label>{id.label} number
            <input name="idNumber" required placeholder={id.placeholder} pattern={id.pattern} title={`Format: ${id.placeholder}`} autoComplete="off" />
          </label>
          <label>Annual income (₹, optional)<input name="annualIncome" type="number" min="0" step="1" defaultValue={kyc.annualIncome ? kyc.annualIncome / 100 : ''} /></label>
          <button type="submit" className="small-button" disabled={busy}>Save details</button>
        </form>
      )}

      <ul className="checklist" aria-label="KYC documents">
        {kyc.requiredDocuments.map((d) => (
          <li key={d.docType} className={d.provided ? 'done' : ''}>
            <span aria-hidden="true">{d.provided ? '✓' : '○'}</span>
            {d.label}{d.required ? '' : ' (optional)'}{d.hint ? <small> — {d.hint}</small> : null}
          </li>
        ))}
      </ul>

      {kyc.documents.length > 0 && (
        <ul className="kyc-docs">
          {kyc.documents.map((doc) => (
            <li key={doc.id}>
              <span>{doc.fileName}</span>
              <div className="row-actions">
                <button type="button" className="small-button" onClick={() => void downloadFile(`${apiBase}/kyc/me/documents/${doc.id}`, token, doc.fileName)} aria-label={`Download ${doc.fileName}`}>View</button>
                {kyc.editable && <button type="button" className="small-button" disabled={busy} onClick={() => void remove(doc)} aria-label={`Remove ${doc.fileName}`}>Remove</button>}
              </div>
            </li>
          ))}
        </ul>
      )}

      {kyc.editable && (
        <div className="kyc-upload">
          <label className="doc-type">Document
            <select value={docType} onChange={(e) => setDocType(e.target.value)} aria-label="Document type">
              {kyc.requiredDocuments.map((d) => <option key={d.docType} value={d.docType}>{d.label}</option>)}
            </select>
          </label>
          <label className="small-button file-button">
            Upload file
            <input type="file" accept=".pdf,.jpg,.jpeg,.png" onChange={(e) => void upload(e)} disabled={busy} aria-label="Upload KYC document" />
          </label>
          <button type="button" className="primary" disabled={busy || !canSubmit} onClick={() => void submit()}>Submit for verification</button>
        </div>
      )}
      {kyc.status === 'NOT_STARTED' && <small>KYC is needed to file claims and for cover above ₹1,00,000.</small>}
      {kyc.editable && <KycSamples />}
    </div>
  );
}
