import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { describe as describeDetail, FEEDS, GuardrailEvent, Guardrails, tally } from './Guardrails';

const API = 'http://api.test/api';
const fetchMock = vi.fn();

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

async function errorMessage(response: Response) {
  return `${response.status}`;
}

function event(service: string, kind: string, outcome: string, createdAt: string, extra: Partial<GuardrailEvent> = {}): GuardrailEvent {
  return {
    id: `${service}-${kind}-${createdAt}`, service, kind, outcome, actorId: 'aaaaaaaa-1111', actorRole: 'CUSTOMER',
    resourceType: 'POLICY', resourceId: 'p1', detail: {}, createdAt, ...extra,
  };
}

const FEED_BODIES: Record<string, unknown> = {
  '/assistant/guardrail-events': {
    service: 'agent-service', total: 2,
    items: [
      event('agent-service', 'PROMPT_BLOCKED', 'BLOCKED', '2026-12-03T10:00:00Z', { detail: { code: 'INJECTION' } }),
      event('agent-service', 'RECORD_ACCESS', 'DENIED', '2026-12-03T09:00:00Z'),
    ],
    summary: [{ kind: 'PROMPT_BLOCKED', outcome: 'BLOCKED', count: 1 }, { kind: 'RECORD_ACCESS', outcome: 'DENIED', count: 1 }],
  },
  '/knowledge/guardrail-events': {
    service: 'rag-service', total: 1,
    items: [event('rag-service', 'OUTPUT_REDACTED', 'REDACTED', '2026-12-03T11:00:00Z', { detail: { signals: ['OUTPUT_PII'] } })],
    summary: [{ kind: 'OUTPUT_REDACTED', outcome: 'REDACTED', count: 1 }],
  },
  '/claims/guardrail-events': { service: 'claims-service', total: 0, items: [], summary: [] },
};

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation((url: string) => {
    const path = Object.keys(FEED_BODIES).find((p) => url.includes(p));
    return Promise.resolve(path ? json(FEED_BODIES[path]) : json({ detail: 'down' }, 503));
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe('Guardrails', () => {
  it('merges the four feeds newest first and reports the one that failed', async () => {
    render(<Guardrails apiBase={API} token="tok" role="ADMIN" errorMessage={errorMessage} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load: KYC checks');
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows.map((r) => within(r).getAllByRole('cell')[2].textContent)).toEqual([
      'Reply redacted', 'Prompt blocked', 'Record accessed',
    ]);
    expect(within(rows[1]).getByText('code: INJECTION')).toBeInTheDocument();
    const tiles = screen.getByRole('region', { name: 'Guardrail totals' });
    expect(within(tiles).getByText('Access denied').nextSibling).toHaveTextContent('1');
    expect(fetchMock).toHaveBeenCalledTimes(FEEDS.length);
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/size=200&since=/);
  });

  it('filters by source and by type', async () => {
    const user = userEvent.setup();
    render(<Guardrails apiBase={API} token="tok" role="ADMIN" errorMessage={errorMessage} />);
    await screen.findByRole('cell', { name: 'Reply redacted' });
    await user.selectOptions(screen.getByLabelText('Source'), 'agent-service');
    expect(screen.queryByRole('cell', { name: 'Reply redacted' })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Type'), 'PROMPT_BLOCKED');
    expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain('kind=PROMPT_BLOCKED');
  });

  it('is admin only', () => {
    render(<Guardrails apiBase={API} token="tok" role="AGENT" errorMessage={errorMessage} />);
    expect(screen.getByText(/Only admins/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('tallies groups and describes details', () => {
    const t = tally([FEED_BODIES['/assistant/guardrail-events'], FEED_BODIES['/knowledge/guardrail-events']] as never);
    expect(t.groups).toEqual({ 'Prompt validation': 1, 'Record access': 1, 'Response validation': 1 });
    expect(t.denied).toBe(1);
    expect(describeDetail({ a: 1, b: [], c: null, d: ['x', 'y'] })).toBe('a: 1 · d: x, y');
  });
});
