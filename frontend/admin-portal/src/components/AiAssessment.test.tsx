import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { acceptLabel, AiAssessment, Assessment, sourceLabel } from './AiAssessment';

const API = 'http://api.test/api';
const LATEST = `${API}/claims/c1/assessments/latest`;
const fetchMock = vi.fn();

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

async function errorMessage(response: Response) {
  const body = await response.json().catch(() => ({})) as { detail?: string };
  return body.detail || `${response.status}`;
}

const CLAIM = { id: 'c1', status: 'UNDER_REVIEW', claimedAmount: 500000, documents: [{ id: 'd1', fileName: 'bill.pdf' }] };

function assessment(overrides: Partial<Assessment> = {}): Assessment {
  return {
    id: 'a1', claimId: 'c1', status: 'COMPLETED', recommendation: 'APPROVE', confidenceBand: 'HIGH', suggestedAmount: 400000,
    summary: 'Bill and discharge summary agree.', decisionReason: 'Your hospital stay is covered.',
    findings: [
      { stance: 'SUPPORTS', text: 'Amounts match', sources: ['DOC-1', 'RULES'] },
      { stance: 'CONCERN', text: 'Bill is not itemised', sources: [] },
    ],
    missingInformation: [], redFlags: [{ severity: 'HIGH', text: 'Bill date is a Sunday' }],
    sources: { 'DOC-1': { documentId: 'd1', fileName: 'bill.pdf' } },
    wording: [{ ref: 'WORDING-1', title: 'Health Secure §4 Hospitalisation', excerpt: 'In-patient care is covered.' }],
    claimant: { name: 'Asha Rao', age: 36, kycVerified: true }, history: { total: 2, approvedOrPaid: 1, rejected: 0, open: 1 },
    ruleChecks: [
      { code: 'POLICY_ACTIVE', label: 'Policy is active', passed: true, detail: 'Policy status ACTIVE' },
      { code: 'REQUIRED_DOCUMENTS', label: 'Required documents provided', passed: false, detail: 'Missing: Photo ID' },
      { code: 'CLAIM_HISTORY', label: 'Previous claims (context only)', passed: null, detail: '2 earlier claim(s)', kind: 'INFO' },
    ],
    documentFindings: [{ documentId: 'd1', detectedType: 'HOSPITAL_BILL', matchesDeclaredType: true, keyFacts: ['Total ₹4,000'], concerns: [] }],
    model: 'gpt-4.1-mini', error: null, stale: false, reviewDecision: null, reviewNote: null, reviewedAt: null,
    createdAt: '2026-12-03T00:00:00Z', completedAt: '2026-12-03T00:00:10Z', ...overrides,
  };
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function renderPanel(role = 'ADMIN', claim = CLAIM, onClaimUpdated = vi.fn()) {
  const user = userEvent.setup();
  render(<AiAssessment apiBase={API} token="tok" role={role} claim={claim} errorMessage={errorMessage} onClaimUpdated={onClaimUpdated} />);
  return { user, onClaimUpdated };
}

describe('AiAssessment', () => {
  it('shows the verdict, rule checks, red flags and findings', async () => {
    fetchMock.mockResolvedValueOnce(json(assessment()));
    renderPanel();
    expect(await screen.findByText('Approve', { selector: '.verdict-pill' })).toBeInTheDocument();
    expect(screen.getByText('confidence').parentElement).toHaveTextContent('high confidence');
    expect(screen.getByText(/advisory only/)).toBeInTheDocument();
    expect(screen.getByText('Amounts match').parentElement).toHaveTextContent('supports Amounts match bill.pdfrules');
    expect(screen.getByText('no source')).toBeInTheDocument();
    expect(screen.getByText('Bill date is a Sunday').parentElement).toHaveTextContent('high');
    expect(screen.getByText('INFO')).toBeInTheDocument();
    expect(screen.getByText(/Asha Rao, age 36 · KYC verified/)).toBeInTheDocument();
    expect(screen.getByText('Health Secure §4 Hospitalisation')).toBeInTheDocument();
    expect(screen.getByText(/Suggested/)).toHaveTextContent('₹4,000');
    expect(screen.getByText('Bill date is a Sunday')).toBeInTheDocument();
    expect(screen.getByText('Missing: Photo ID')).toBeInTheDocument();
    expect(screen.getAllByText('bill.pdf').length).toBeGreaterThan(0);
    expect(fetchMock).toHaveBeenCalledWith(LATEST, { headers: { Authorization: 'Bearer tok' } });
  });

  it('accepts the verdict with an edited amount and reason, then reports the updated claim', async () => {
    fetchMock.mockResolvedValueOnce(json(assessment()));
    const { user, onClaimUpdated } = renderPanel();
    await user.click(await screen.findByRole('button', { name: 'Accept: approve claim' }));
    const amount = screen.getByLabelText('Approved amount (₹)');
    expect(amount).toHaveValue(4000);
    await user.clear(amount);
    await user.type(amount, '3500');
    const reason = screen.getByLabelText('Reason shown to the customer');
    expect(reason).toHaveValue('Your hospital stay is covered.');

    fetchMock.mockResolvedValueOnce(json({ claim: { id: 'c1', status: 'APPROVED' }, assessment: assessment({ reviewDecision: 'ACCEPTED', reviewedAt: '2026-12-03T01:00:00Z' }) }));
    await user.click(screen.getByRole('button', { name: 'Confirm and apply' }));

    expect(await screen.findByText(/Verdict accepted/)).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`${API}/claims/c1/assessments/a1/review`);
    expect(JSON.parse(init.body)).toEqual({ decision: 'ACCEPT', approvedAmount: 350000, note: 'Your hospital stay is covered.' });
    expect(onClaimUpdated).toHaveBeenCalledWith({ id: 'c1', status: 'APPROVED' });
  });

  it('requires a note to override and keeps the claim unchanged', async () => {
    fetchMock.mockResolvedValueOnce(json(assessment({ recommendation: 'REJECT', suggestedAmount: null })));
    const { user } = renderPanel();
    await user.click(await screen.findByRole('button', { name: 'Override' }));
    expect(screen.getByLabelText(/Why are you overriding/)).toBeRequired();
    await user.type(screen.getByLabelText(/Why are you overriding/), 'Hospital confirmed the bill');
    fetchMock.mockResolvedValueOnce(json({ claim: { id: 'c1', status: 'UNDER_REVIEW' }, assessment: assessment({ reviewDecision: 'OVERRIDDEN', reviewNote: 'Hospital confirmed the bill' }) }));
    await user.click(screen.getByRole('button', { name: 'Confirm override' }));
    expect(await screen.findByText(/Verdict overridden/)).toHaveTextContent('Hospital confirmed the bill');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ decision: 'OVERRIDE', note: 'Hospital confirmed the bill' });
  });

  it('blocks accepting a stale verdict and explains review errors', async () => {
    fetchMock.mockResolvedValueOnce(json(assessment({ stale: true })));
    renderPanel();
    expect(await screen.findByText(/Documents changed after this check/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Accept: approve claim' })).toBeDisabled();
  });

  it('shows server review errors in plain words', async () => {
    fetchMock.mockResolvedValueOnce(json(assessment({ recommendation: 'NEEDS_MORE_INFO', suggestedAmount: null })));
    const { user } = renderPanel();
    await user.click(await screen.findByRole('button', { name: 'Accept: request more information' }));
    fetchMock.mockResolvedValueOnce(json({ detail: 'ASSESSMENT_ALREADY_REVIEWED' }, 409));
    await user.click(screen.getByRole('button', { name: 'Confirm and apply' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('already reviewed');
  });

  it('runs an assessment and polls until it completes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fetchMock.mockResolvedValueOnce(json({ detail: 'ASSESSMENT_NOT_FOUND' }, 404));
    const { user } = renderPanel();
    expect(await screen.findByText(/Not assessed yet/)).toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(json(assessment({ status: 'PENDING', recommendation: null }), 202));
    fetchMock.mockResolvedValueOnce(json(assessment()));
    await user.click(screen.getByRole('button', { name: 'Run AI assessment' }));
    expect(await screen.findByText('Analysing the documents…')).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(await screen.findByText('Approve', { selector: '.verdict-pill' })).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][0]).toBe(`${API}/claims/c1/assessments`);
  });

  it('shows failures with a plain reason', async () => {
    fetchMock.mockResolvedValueOnce(json(assessment({ status: 'FAILED', error: 'MODEL_UNAVAILABLE', recommendation: null })));
    renderPanel();
    expect(await screen.findByText(/The AI model could not be reached/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Run again' })).toBeInTheDocument();
  });

  it('is read-only for agents', async () => {
    fetchMock.mockResolvedValueOnce(json(assessment()));
    renderPanel('AGENT');
    expect(await screen.findByText(/only admins can accept or override/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Accept/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Run/ })).not.toBeInTheDocument();
  });

  it('cannot run without documents', async () => {
    fetchMock.mockResolvedValueOnce(json({}, 404));
    renderPanel('ADMIN', { ...CLAIM, documents: [] });
    expect(await screen.findByText('Waiting for the customer to attach documents.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('button', { name: /Run/ })).not.toBeInTheDocument());
  });

  it('labels sources and accept buttons', () => {
    expect(sourceLabel('DOC-1', assessment())).toBe('bill.pdf');
    expect(sourceLabel('WORDING-1', assessment())).toBe('Health Secure §4 Hospitalisation');
    expect(sourceLabel('RULES', assessment())).toBe('rules');
    expect(acceptLabel('INSUFFICIENT_EVIDENCE')).toBe('Accept: request more information');
  });

  it('labels the accept button by recommendation', () => {
    expect(acceptLabel('APPROVE')).toBe('Accept: approve claim');
    expect(acceptLabel('REJECT')).toBe('Accept: reject claim');
    expect(acceptLabel('NEEDS_MORE_INFO')).toBe('Accept: request more information');
  });
});
