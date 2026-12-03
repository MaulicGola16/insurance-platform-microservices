import { useCallback, useEffect, useMemo, useState } from 'react';
import './admin-views.css';

// AI guardrails dashboard (ADR-0009): merges the event feeds of the four AI services. Events hold metadata only
// (kind, outcome, actor, resource) — never prompts, replies or document text.
export type GuardrailEvent = {
  id: string; service: string; kind: string; outcome: string; actorId: string | null; actorRole: string | null;
  resourceType: string | null; resourceId: string | null; detail: Record<string, unknown>; createdAt: string;
};
type Feed = { service: string; items: GuardrailEvent[]; total: number; summary: { kind: string; outcome: string; count: number }[] };

export const FEEDS = [
  { service: 'agent-service', label: 'Assistant', path: '/assistant/guardrail-events' },
  { service: 'rag-service', label: 'Knowledge Q&A', path: '/knowledge/guardrail-events' },
  { service: 'claims-service', label: 'Claim assessment', path: '/claims/guardrail-events' },
  { service: 'kyc-service', label: 'KYC checks', path: '/kyc/guardrail-events' },
];
export const KINDS: Record<string, { label: string; group: string }> = {
  PROMPT_BLOCKED: { label: 'Prompt blocked', group: 'Prompt validation' },
  UNTRUSTED_CONTENT: { label: 'Instructions found in content', group: 'Prompt validation' },
  RECORD_ACCESS: { label: 'Record accessed', group: 'Record access' },
  OUTPUT_REDACTED: { label: 'Reply redacted', group: 'Response validation' },
  OUTPUT_UNVERIFIED: { label: 'Unverified amount flagged', group: 'Response validation' },
  OUTPUT_BLOCKED: { label: 'Reply blocked', group: 'Response validation' },
  OUTPUT_INVALID: { label: 'Model output rejected / corrected', group: 'Response validation' },
};
const RANGES = [['24h', 1], ['7 days', 7], ['30 days', 30]] as const;

function outcomeClass(outcome: string) {
  if (outcome === 'ALLOWED') return 'status-approved';
  if (outcome === 'BLOCKED' || outcome === 'DENIED') return 'status-rejected';
  return 'status-open';
}

/** Totals per guardrail group across all services: what the three tiles show. */
export function tally(feeds: Feed[]) {
  const groups: Record<string, number> = { 'Prompt validation': 0, 'Record access': 0, 'Response validation': 0 };
  let denied = 0;
  for (const feed of feeds) {
    for (const s of feed.summary) {
      const group = KINDS[s.kind]?.group;
      if (group) groups[group] += s.count;
      if (s.outcome === 'DENIED') denied += s.count;
    }
  }
  return { groups, denied };
}

export function describe(detail: Record<string, unknown>): string {
  return Object.entries(detail)
    .filter(([, v]) => v !== null && v !== '' && !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : String(v)}`)
    .join(' · ');
}

type Props = { apiBase: string; token: string; role: string; errorMessage: (r: Response) => Promise<string> };

export function Guardrails({ apiBase, token, role, errorMessage }: Props) {
  const [feeds, setFeeds] = useState<Feed[]>([]);
  const [failed, setFailed] = useState<string[]>([]);
  const [days, setDays] = useState<number>(7);
  const [kind, setKind] = useState('');
  const [service, setService] = useState('');
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    const since = new Date(Date.now() - days * 86_400_000).toISOString();
    const params = new URLSearchParams({ size: '200', since, ...(kind ? { kind } : {}) });
    const results = await Promise.allSettled(FEEDS.map(async (f) => {
      const response = await fetch(`${apiBase}${f.path}?${params}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error(`${f.label}: ${await errorMessage(response)}`);
      return await response.json() as Feed;
    }));
    setFeeds(results.flatMap((r) => (r.status === 'fulfilled' ? [r.value] : [])));
    setFailed(results.flatMap((r, i) => (r.status === 'rejected' ? [FEEDS[i].label] : [])));
    setLoading(false);
  }, [apiBase, token, errorMessage, days, kind]);

  useEffect(() => {
    if (role !== 'ADMIN') return undefined;
    void load();
    const timer = setInterval(() => void load(), 30_000);
    return () => clearInterval(timer);
  }, [load, role]);

  const events = useMemo(() => feeds
    .filter((f) => !service || f.service === service)
    .flatMap((f) => f.items)
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt)), [feeds, service]);
  const { groups, denied } = tally(feeds);

  if (role !== 'ADMIN') return <section className="table admin-view"><p className="muted">Only admins can see the guardrail log.</p></section>;

  return (
    <section className="admin-view">
      <section className="metrics guardrail-tiles" aria-label="Guardrail totals">
        {Object.entries(groups).map(([group, count]) => <article key={group}><span>{group}</span><strong>{count}</strong></article>)}
        <article><span>Access denied</span><strong>{denied}</strong></article>
      </section>
      <div className="panel">
        <div className="panel-heading">
          <h2>Guardrail events</h2>
          <div className="actions">
            <label className="inline-label">Period
              <select value={days} onChange={(e) => setDays(Number(e.target.value))}>{RANGES.map(([l, d]) => <option key={d} value={d}>{l}</option>)}</select>
            </label>
            <label className="inline-label">Type
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                <option value="">All</option>
                {Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
            </label>
            <label className="inline-label">Source
              <select value={service} onChange={(e) => setService(e.target.value)}>
                <option value="">All</option>
                {FEEDS.map((f) => <option key={f.service} value={f.service}>{f.label}</option>)}
              </select>
            </label>
            <button type="button" className="secondary" onClick={() => void load()} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
          </div>
        </div>
        {failed.length > 0 && <div className="error" role="alert">Could not load: {failed.join(', ')}</div>}
        {events.length === 0 ? <p className="muted">No guardrail events in this period.</p> : (
          <div className="table-scroll"><table className="data-table">
            <thead><tr><th>When</th><th>Source</th><th>Event</th><th>Outcome</th><th>Who</th><th>Record</th><th>Detail</th></tr></thead>
            <tbody>{events.map((e) => (
              <tr key={`${e.service}-${e.id}`}>
                <td>{new Date(e.createdAt).toLocaleString()}</td>
                <td>{FEEDS.find((f) => f.service === e.service)?.label || e.service}</td>
                <td>{KINDS[e.kind]?.label || e.kind}</td>
                <td><span className={`pill ${outcomeClass(e.outcome)}`}>{e.outcome.toLowerCase()}</span></td>
                <td>{e.actorRole || '—'}{e.actorId ? <small className="muted block">{e.actorId.slice(0, 8)}…</small> : null}</td>
                <td>{e.resourceType ? e.resourceType.toLowerCase().replaceAll('_', ' ') : '—'}{e.resourceId ? <small className="muted block">{e.resourceId.slice(0, 12)}</small> : null}</td>
                <td className="muted">{describe(e.detail)}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </div>
    </section>
  );
}
