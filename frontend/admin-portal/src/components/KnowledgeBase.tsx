import { FormEvent, useCallback, useEffect, useState } from 'react';
import './admin-views.css';
import { downloadFile } from './files';

// Contract: specs/contracts/openapi/knowledge.yaml (gateway prefix /api/knowledge).
type KnowledgeDocument = {
  id: string;
  title: string;
  docType: string;
  audience: string;
  productType?: string | null;
  sourceFilename?: string | null;
  chunkCount: number;
  embeddingModel: string;
  createdAt: string;
  hasFile?: boolean;
};

const DOC_TYPES = ['POLICY_WORDING', 'TERMS', 'CLAIM_GUIDE', 'SOP', 'FAQ'];
const PRODUCT_TYPES = ['HEALTH', 'MOTOR', 'LIFE'];

type Props = {
  apiBase: string;
  token: string;
  role: string;
  errorMessage: (response: Response) => Promise<string>;
};

function label(code?: string | null) {
  return code ? code.toLowerCase().replace(/_/g, ' ') : '—';
}

export function KnowledgeBase({ apiBase, token, role, errorMessage }: Props) {
  const isAdmin = role === 'ADMIN';
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  const authHeader = { Authorization: `Bearer ${token}` };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const response = await fetch(`${apiBase}/knowledge/documents?size=100`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = await response.json() as { items: KnowledgeDocument[]; total: number };
      setDocuments(data.items || []);
      setTotal(data.total ?? data.items?.length ?? 0);
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load documents');
    } finally {
      setLoading(false);
    }
  }, [apiBase, token, errorMessage]);

  useEffect(() => { void load(); }, [load]);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    if (!form.get('productType')) form.delete('productType');
    setBusy(true);
    setError('');
    setStatus('');
    try {
      // No Content-Type header: the browser sets the multipart boundary itself.
      const response = await fetch(`${apiBase}/knowledge/documents`, { method: 'POST', headers: authHeader, body: form });
      if (!response.ok) throw new Error(await errorMessage(response));
      const created = await response.json() as KnowledgeDocument;
      setStatus(`Indexed “${created.title}” into ${created.chunkCount} chunks.`);
      formElement.reset();
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Upload failed');
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    setBusy(true);
    setError('');
    setStatus('');
    try {
      const response = await fetch(`${apiBase}/knowledge/documents/${id}`, { method: 'DELETE', headers: authHeader });
      if (!response.ok) throw new Error(await errorMessage(response));
      setConfirmDelete(null);
      setStatus('Document deleted.');
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Delete failed');
    } finally {
      setBusy(false);
    }
  }

  async function downloadOriginal(doc: KnowledgeDocument) {
    setError('');
    try {
      await downloadFile(`${apiBase}/knowledge/documents/${doc.id}/file`, token, doc.sourceFilename || `${doc.title}.txt`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Download failed');
    }
  }

  async function reindex() {
    setBusy(true);
    setError('');
    setStatus('');
    try {
      const response = await fetch(`${apiBase}/knowledge/reindex`, { method: 'POST', headers: authHeader });
      if (!response.ok) throw new Error(await errorMessage(response));
      const result = await response.json() as { reindexedChunks: number; embeddingModel: string };
      setStatus(`Re-embedded ${result.reindexedChunks} chunks with ${result.embeddingModel}.`);
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Re-index failed');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="admin-view">
      {isAdmin && (
        <section className="panel">
          <div className="panel-heading">
            <h2>Add a document</h2>
            <button type="button" className="secondary" onClick={() => void reindex()} disabled={busy}>Re-index embeddings</button>
          </div>
          <form className="upload-form" onSubmit={upload}>
            <label>File (PDF, TXT or Markdown, up to 10 MB)<input name="file" type="file" accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown" required /></label>
            <label>Title<input name="title" type="text" minLength={3} maxLength={200} required /></label>
            <label>Document type
              <select name="docType" defaultValue="POLICY_WORDING">
                {DOC_TYPES.map((type) => <option key={type} value={type}>{label(type)}</option>)}
              </select>
            </label>
            <label>Audience
              <select name="audience" defaultValue="PUBLIC">
                <option value="PUBLIC">Public — customers and staff</option>
                <option value="STAFF">Staff only</option>
              </select>
            </label>
            <label>Product (optional)
              <select name="productType" defaultValue="">
                <option value="">Any product</option>
                {PRODUCT_TYPES.map((type) => <option key={type} value={type}>{label(type)}</option>)}
              </select>
            </label>
            <button type="submit" className="primary" disabled={busy}>{busy ? 'Working…' : 'Upload and index'}</button>
          </form>
        </section>
      )}

      {error && <div className="error" role="alert">{error}</div>}
      {status && <div className="success" role="status">{status}</div>}

      <section className="panel">
        <div className="panel-heading">
          <h2>Indexed documents</h2>
          <span className="muted">{total} total{isAdmin ? '' : ' · read-only'}</span>
        </div>
        {loading ? <p className="muted">Loading…</p> : documents.length === 0 ? <p className="muted">No documents indexed yet.</p> : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr><th scope="col">Title</th><th scope="col">Type</th><th scope="col">Audience</th><th scope="col">Product</th><th scope="col">Chunks</th><th scope="col">Embedding model</th><th scope="col">Created</th><th scope="col"><span className="visually-hidden">Actions</span></th></tr>
              </thead>
              <tbody>
                {documents.map((doc) => (
                  <tr key={doc.id}>
                    <td><b>{doc.title}</b>{doc.sourceFilename && <small className="muted block">{doc.sourceFilename}</small>}</td>
                    <td className="cap">{label(doc.docType)}</td>
                    <td><span className={`pill ${doc.audience === 'STAFF' ? 'pill-staff' : ''}`}>{label(doc.audience)}</span></td>
                    <td className="cap">{label(doc.productType)}</td>
                    <td>{doc.chunkCount}</td>
                    <td><code>{doc.embeddingModel}</code></td>
                    <td>{new Date(doc.createdAt).toLocaleDateString()}</td>
                    <td className="actions">
                      {doc.hasFile
                        ? <button type="button" className="secondary" onClick={() => void downloadOriginal(doc)} aria-label={`Download original of ${doc.title}`}>Download</button>
                        : <small className="muted" title="Uploaded before originals were kept in storage">No original</small>}
                      {isAdmin && (confirmDelete === doc.id ? (
                          <>
                            <button type="button" className="danger" onClick={() => void remove(doc.id)} disabled={busy}>Confirm delete</button>
                            <button type="button" className="secondary" onClick={() => setConfirmDelete(null)} disabled={busy}>Cancel</button>
                          </>
                        ) : (
                          <button type="button" className="secondary" onClick={() => setConfirmDelete(doc.id)} disabled={busy} aria-label={`Delete ${doc.title}`}>Delete</button>
                        ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
