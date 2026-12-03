import { FormEvent, useCallback, useEffect, useState } from 'react';
import './admin-views.css';

// Claim timeline + status notes (claims BR-19). Staff see internal notes too; customers only see visible ones.
export type TimelineEvent = {
  id: string | null; kind: string; status: string | null; note: string | null; createdAt: string;
  actorRole: string | null; visibleToCustomer?: boolean;
};

const KIND: Record<string, string> = {
  FILED: 'Claim filed',
  DOCUMENT_ADDED: 'Document added',
  REVIEW_STARTED: 'Review started',
  STATUS_CHANGED: 'Status changed',
  INFO_REQUESTED: 'More information requested',
  NOTE: 'Note',
};

export function eventTitle(e: TimelineEvent): string {
  if (e.kind === 'STATUS_CHANGED' && e.status) return `Status: ${e.status.toLowerCase().replaceAll('_', ' ')}`;
  return KIND[e.kind] || e.kind;
}

type Props = {
  apiBase: string; token: string; role: string; claimId: string; refreshKey: number;
  errorMessage: (r: Response) => Promise<string>;
};

export function ClaimTimeline({ apiBase, token, role, claimId, refreshKey, errorMessage }: Props) {
  const [items, setItems] = useState<TimelineEvent[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const canNote = role === 'ADMIN' || role === 'AGENT';

  const load = useCallback(async () => {
    const response = await fetch(`${apiBase}/claims/${claimId}/timeline`, { headers: { Authorization: `Bearer ${token}` } });
    if (!response.ok) throw new Error(await errorMessage(response));
    setItems(((await response.json()) as { items: TimelineEvent[] }).items);
  }, [apiBase, token, claimId, errorMessage]);

  useEffect(() => { void load().catch((e: Error) => setError(e.message)); }, [load, refreshKey]);

  async function addNote(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formEl = event.currentTarget;
    const form = new FormData(formEl);
    setBusy(true);
    setError('');
    try {
      const response = await fetch(`${apiBase}/claims/${claimId}/notes`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ note: String(form.get('note') || '').trim(), visibleToCustomer: form.get('internal') !== 'on' }),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      formEl.reset();
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not add the note');
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {canNote && (
        <form className="side-card decision-form" onSubmit={(e) => void addNote(e)} aria-label="Add a status note">
          <h3 className="side-title">Add a status note</h3>
          <label className="visually-hidden" htmlFor={`note-${claimId}`}>Note</label>
          <textarea id={`note-${claimId}`} name="note" minLength={2} maxLength={1000} required placeholder="Shown to the customer in the timeline" />
          <label className="inline-label check-label"><input type="checkbox" name="internal" /> Internal only (staff)</label>
          <button type="submit" className="secondary" disabled={busy}>{busy ? 'Adding…' : 'Add note'}</button>
        </form>
      )}
      <section className="side-card" aria-label="Claim timeline">
        <h3 className="side-title">Timeline</h3>
        {error && <div className="error" role="alert">{error}</div>}
        <ol className="timeline">
          {items.map((e, i) => (
            <li key={e.id || `synth-${i}`} className={e.visibleToCustomer === false ? 'internal' : undefined}>
              <b>{eventTitle(e)}</b>
              {e.note && <span>{e.note}</span>}
              <small className="muted">{new Date(e.createdAt).toLocaleString()} · {(e.actorRole || 'system').toLowerCase()}{e.visibleToCustomer === false ? ' · internal' : ''}</small>
            </li>
          ))}
        </ol>
      </section>
    </>
  );
}
