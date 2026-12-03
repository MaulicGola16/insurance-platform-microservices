import { ChangeEvent, useCallback, useEffect, useRef, useState } from 'react';
import { downloadFile, MAX_UPLOAD_BYTES, uploadFile } from '../api/files';

// Contract: specs/contracts/openapi/claims.yaml — GET /claims/{id}, POST /claims/{id}/documents (multipart),
// GET /claims/{id}/documents/{docId}. Files live in Azure Blob Storage behind claims-service.
export type ClaimDocument = { id: string; fileName: string; contentType: string; sizeBytes: number; uploadedAt: string };
type ClaimDetail = { id: string; claimNumber: string; status: string; documents: ClaimDocument[] };

export const MAX_DOCUMENTS = 5;
const OPEN_STATUSES = new Set(['SUBMITTED', 'UNDER_REVIEW']);
const ACCEPT = '.pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png';
const ALLOWED_TYPES = new Set(['application/pdf', 'image/jpeg', 'image/png']);

const FRIENDLY: Record<string, string> = {
  FILE_TOO_LARGE: 'That file is larger than 10 MB.',
  UNSUPPORTED_MEDIA_TYPE: 'Only PDF, JPEG or PNG files can be attached.',
  TOO_MANY_DOCUMENTS: `A claim can have at most ${MAX_DOCUMENTS} documents.`,
  CLAIM_CLOSED: 'Documents can only be added while the claim is submitted or under review.',
  STORAGE_UNAVAILABLE: 'Document storage is temporarily unavailable. Please try again shortly.',
};

export function friendlyError(message: string): string {
  return FRIENDLY[message] || message;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

type Props = { apiBase: string; token: string; claimId: string };

export function ClaimDocuments({ apiBase, token, claimId }: Props) {
  const [claim, setClaim] = useState<ClaimDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const response = await fetch(`${apiBase}/claims/${claimId}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error('Could not load claim documents');
      setClaim(await response.json() as ClaimDetail);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load claim documents');
    }
  }, [apiBase, token, claimId]);

  useEffect(() => { void load(); }, [load]);

  async function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setError('');
    setStatus('');
    if (file.size > MAX_UPLOAD_BYTES) { setError(FRIENDLY.FILE_TOO_LARGE); return; }
    if (file.type && !ALLOWED_TYPES.has(file.type)) { setError(FRIENDLY.UNSUPPORTED_MEDIA_TYPE); return; }
    setBusy(true);
    try {
      await uploadFile<ClaimDocument>(`${apiBase}/claims/${claimId}/documents`, token, file);
      setStatus(`Uploaded ${file.name}.`);
      await load();
    } catch (reason) {
      setError(friendlyError(reason instanceof Error ? reason.message : 'Upload failed'));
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
  const canUpload = OPEN_STATUSES.has(claim.status) && documents.length < MAX_DOCUMENTS;

  return (
    <div className="claim-docs" aria-label={`Documents for ${claim.claimNumber}`}>
      {documents.length ? (
        <ul>
          {documents.map((doc) => (
            <li key={doc.id}>
              <span>{doc.fileName}<small> · {formatBytes(doc.sizeBytes)}</small></span>
              <button type="button" className="small-button" onClick={() => void download(doc)}>Download</button>
            </li>
          ))}
        </ul>
      ) : <small>No documents attached yet.</small>}
      {canUpload ? (
        <div className="claim-docs-upload">
          <input ref={input} type="file" accept={ACCEPT} onChange={(event) => void onFile(event)} disabled={busy} aria-label={`Attach a document to ${claim.claimNumber}`} hidden />
          <button type="button" className="small-button" onClick={() => input.current?.click()} disabled={busy}>{busy ? 'Uploading…' : 'Attach document'}</button>
          <small>PDF, JPEG or PNG · up to 10 MB · {MAX_DOCUMENTS - documents.length} left</small>
        </div>
      ) : (
        <small>{OPEN_STATUSES.has(claim.status) ? `Document limit reached (${MAX_DOCUMENTS}).` : 'This claim is closed for new documents.'}</small>
      )}
      {error && <p className="field-error" role="alert">{error}</p>}
      {status && <p className="field-ok" role="status">{status}</p>}
    </div>
  );
}
