import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { acceptLabel, AiAssessment, Assessment } from './AiAssessment';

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
    id: 'a1', claimId: 'c1', status: 'COMPLETED', recommendation: 'APPROVE', confidence: 84, suggestedAmount: 400000,
    summary: 'Bill and discharge summary agree.', decisionReason: 'Your hospital stay is covered.',
    reasons: ['Amounts match'], missingInformation: [], redFlags: ['Bill date is a Sunday'],
    ruleChecks: [
      { code: 'POLICY_ACTIVE', label: 'Policy is active', passed: true, detail: 'Policy status ACTIVE' },
      { code: 'REQUIRED_DOCUMENTS', label: 'Required documents provided', passed: false, detail: 'Missing: Photo ID' },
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
    expect(await screen.findByText('AI recommends: Approve')).toBeInTheDocument();
    expect(screen.getByText('84%')).toBeInTheDocument();
    expect(screen.getByText(/Suggested amount/)).toHaveTextContent('₹4,000');
    expect(screen.getByText('Bill date is a Sunday')).toBeInTheDocument();
    expect(screen.getByText('Missing: Photo ID')).toBeInTheDocument();
    expect(screen.getByText('bill.pdf')).toBeInTheDocument();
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
    expect(await screen.findByText('AI recommends: Approve')).toBeInTheDocument();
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

  it('labels the accept button by recommendation', () => {
    expect(acceptLabel('APPROVE')).toBe('Accept: approve claim');
    expect(acceptLabel('REJECT')).toBe('Accept: reject claim');
    expect(acceptLabel('NEEDS_MORE_INFO')).toBe('Accept: request more information');
  });
});
