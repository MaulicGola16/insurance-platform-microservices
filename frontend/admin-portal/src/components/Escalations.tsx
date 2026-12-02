import { FormEvent, useCallback, useEffect, useState } from 'react';
import './admin-views.css';

// Contract: specs/contracts/openapi/assistant.yaml — GET /assistant/tasks, POST /assistant/tasks/{id}/resolve.
type AgentTask = {
  id: string;
  conversationId?: string | null;
  customerId: string;
  assignedAgentId?: string | null;
  type: string;
  summary: string;
  status: 'OPEN' | 'APPROVED' | 'REJECTED' | 'DONE';
  resolutionNote?: string | null;
  createdAt: string;
  resolvedAt?: string | null;
};

type Decision = 'APPROVED' | 'REJECTED' | 'DONE';

type Props = {
  apiBase: string;
  token: string;
  errorMessage: (response: Response) => Promise<string>;
};

const DECISION_LABEL: Record<Decision, string> = { APPROVED: 'Approve', REJECTED: 'Reject', DONE: 'Mark done' };

function label(code: string) {
  return code.toLowerCase().replace(/_/g, ' ');
}

export function Escalations({ apiBase, token, errorMessage }: Props) {
  const [filter, setFilter] = useState<'OPEN' | 'ALL'>('OPEN');
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [pending, setPending] = useState<{ id: string; decision: Decision } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const query = filter === 'OPEN' ? '?status=OPEN' : '';
      const response = await fetch(`${apiBase}/assistant/tasks${query}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = await response.json() as { items: AgentTask[] };
      setTasks(data.items || []);
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load escalations');
    } finally {
      setLoading(false);
    }
  }, [apiBase, token, filter, errorMessage]);

  useEffect(() => { void load(); }, [load]);

  async function resolve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!pending) return;
    const note = String(new FormData(event.currentTarget).get('note') || '').trim();
    setBusy(true);
    setError('');
    try {
      const response = await fetch(`${apiBase}/assistant/tasks/${pending.id}/resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ decision: pending.decision, note }),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      setPending(null);
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not resolve task');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="admin-view">
      <section className="panel">
        <div className="panel-heading">
          <h2>Requests the assistant escalated</h2>
          <label className="inline-label">Show
            <select value={filter} onChange={(event) => setFilter(event.target.value as 'OPEN' | 'ALL')}>
              <option value="OPEN">Open only</option>
              <option value="ALL">All</option>
            </select>
          </label>
        </div>
        {error && <div className="error" role="alert">{error}</div>}
        {loading ? <p className="muted">Loading…</p> : tasks.length === 0 ? <p className="muted">No escalations{filter === 'OPEN' ? ' waiting for review' : ''}.</p> : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr><th scope="col">Type</th><th scope="col">Summary</th><th scope="col">Customer</th><th scope="col">Status</th><th scope="col">Created</th><th scope="col"><span className="visually-hidden">Actions</span></th></tr>
              </thead>
              <tbody>
                {tasks.map((task) => (
                  <tr key={task.id}>
                    <td className="cap"><b>{label(task.type)}</b></td>
                    <td>{task.summary}{task.resolutionNote && <small className="muted block">Note: {task.resolutionNote}</small>}</td>
                    <td><code title={task.customerId}>{task.customerId.slice(0, 8)}</code></td>
                    <td><span className={`pill status-${task.status.toLowerCase()}`}>{label(task.status)}</span></td>
                    <td>{new Date(task.createdAt).toLocaleString()}</td>
                    <td className="actions">
                      {task.status === 'OPEN' && pending?.id !== task.id && (Object.keys(DECISION_LABEL) as Decision[]).map((decision) => (
                        <button key={decision} type="button" className={decision === 'REJECTED' ? 'danger' : 'secondary'} onClick={() => setPending({ id: task.id, decision })}>
                          {DECISION_LABEL[decision]}
                        </button>
                      ))}
                      {pending?.id === task.id && (
                        <form className="resolve-form" onSubmit={resolve}>
                          <label>Note for {DECISION_LABEL[pending.decision].toLowerCase()}
                            <textarea name="note" minLength={3} maxLength={1000} required rows={2} />
                          </label>
                          <div className="actions">
                            <button type="submit" className="primary" disabled={busy}>{busy ? 'Saving…' : DECISION_LABEL[pending.decision]}</button>
                            <button type="button" className="secondary" onClick={() => setPending(null)} disabled={busy}>Cancel</button>
                          </div>
                        </form>
                      )}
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
