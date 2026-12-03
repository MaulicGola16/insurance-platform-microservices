import { SubmitEvent, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api, label, Product, Quote, rupees } from '../api/client';

// AI policy finder (agent-service POST /assistant/recommendations, ADR-0010). The AI only chooses among plans the
// system already found suitable; every amount comes from the catalogue. Guidance, not financial advice.
export type Recommendation = {
  productId: string; productName: string; productType: string; planId: string; planName: string;
  suggestedSumInsured: number; sumInsuredOptions: number[]; startingPremium: number | null; fit: 'HIGH' | 'MEDIUM' | 'LOW';
  reasons: string[]; watchOuts: string[]; eligibility: { eligible: boolean; reasons: string[] } | null;
};
export type FinderResult = {
  blocked: boolean; summary: string; recommendations: Recommendation[]; questionsToConsider: string[];
  considered: number; model: string; guardrails: string[];
};

export const GOAL_OPTIONS: [string, string][] = [
  ['HOSPITAL_COVER', 'Hospital bills'], ['FAMILY', 'Cover my family'], ['MATERNITY', 'Maternity'],
  ['SENIOR', 'Senior citizen cover'], ['TOP_UP', 'Top up existing cover'], ['CRITICAL_ILLNESS', 'Critical illness'],
  ['VEHICLE', 'My vehicle'], ['LIFE_PROTECTION', 'Protect my family financially'], ['SAVINGS', 'Savings'],
  ['CHILD_EDUCATION', "Child's education"],
];
const FIT: Record<string, string> = { HIGH: 'Strong match', MEDIUM: 'Good match', LOW: 'Possible match' };

/** Form → API body (rupees → paise, empty → omitted). Pure, tested. */
export function finderBody(form: FormData, goals: string[]): Record<string, unknown> {
  const num = (k: string) => (String(form.get(k) || '').trim() ? Number(form.get(k)) : undefined);
  const paise = (k: string) => (num(k) != null ? Math.round(Number(num(k)) * 100) : undefined);
  const type = String(form.get('productType') || '');
  return {
    ...(type ? { productType: type } : {}),
    age: num('age'),
    familyMembers: num('familyMembers') ?? 1,
    children: num('children') ?? 0,
    ...(paise('annualIncome') != null ? { annualIncome: paise('annualIncome') } : {}),
    ...(paise('annualBudget') != null ? { annualBudget: paise('annualBudget') } : {}),
    vehicle: String(form.get('vehicle') || 'NONE'),
    vehicleAgeYears: num('vehicleAgeYears') ?? 0,
    preExistingConditions: form.get('preExistingConditions') === 'on',
    hasEmployerCover: form.get('hasEmployerCover') === 'on',
    goals,
    notes: String(form.get('notes') || '').trim(),
  };
}

export function Finder({ token, onQuote, onError }: { token: string; onQuote: (q: Quote) => void; onError: (m: string) => void }) {
  const [goals, setGoals] = useState<string[]>(['HOSPITAL_COVER']);
  const [result, setResult] = useState<FinderResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [age, setAge] = useState(35);
  const [vehicle, setVehicle] = useState('NONE');
  const navigate = useNavigate();

  // Start from the verified age when KYC is done (the customer can still change it, e.g. for a parent).
  useEffect(() => {
    void api<{ status: string; dateOfBirth: string | null }>('/kyc/me', token).then((k) => {
      if (k.status !== 'VERIFIED' || !k.dateOfBirth) return;
      const dob = new Date(k.dateOfBirth);
      const now = new Date();
      setAge(now.getFullYear() - dob.getFullYear() - (now < new Date(now.getFullYear(), dob.getMonth(), dob.getDate()) ? 1 : 0));
    }).catch(() => undefined);
  }, [token]);

  const toggle = (g: string) => setGoals((cur) => (cur.includes(g) ? cur.filter((x) => x !== g) : [...cur, g]));

  async function find(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setResult(null);
    try {
      setResult(await api<FinderResult>('/assistant/recommendations', token, {
        method: 'POST', body: JSON.stringify(finderBody(new FormData(event.currentTarget), goals)),
      }));
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : 'Could not get recommendations');
    } finally {
      setBusy(false);
    }
  }

  async function quote(r: Recommendation, sumInsured: number) {
    setBusy(true);
    try {
      const product = await api<Product>(`/catalog/products/${r.productId}`);
      const plan = product.plans?.find((p) => p.planId === r.planId);
      const q = await api<Quote>('/quotes', token, {
        method: 'POST',
        body: JSON.stringify({
          planId: r.planId, sumInsured, termMonths: plan?.termOptionsMonths?.[0] || 12,
          ...(r.productType === 'MOTOR' ? { vehicleAgeYears: 0 } : { age }),
        }),
      });
      onQuote(q);
      navigate('/quotes');
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : 'Could not create quote');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">AI policy finder</p><h1>Find the right cover</h1></div><Link to="/products" className="back-link">Browse all products →</Link></div>
      <div className="finder">
        <form className="card-surface finder-form" onSubmit={(e) => void find(e)}>
          <h2>Tell us about you</h2>
          <div className="two-col">
            <label>Looking for<select name="productType" defaultValue=""><option value="">Any type</option><option value="HEALTH">Health</option><option value="MOTOR">Motor</option><option value="LIFE">Life</option></select></label>
            <label>Your age<input name="age" type="number" min="18" max="80" value={age} onChange={(e) => setAge(Number(e.target.value))} required /></label>
            <label>People to cover<input name="familyMembers" type="number" min="1" max="8" defaultValue="1" /></label>
            <label>Children<input name="children" type="number" min="0" max="6" defaultValue="0" /></label>
            <label>Annual income (₹)<input name="annualIncome" type="number" min="0" step="1000" placeholder="optional" /></label>
            <label>Yearly budget (₹)<input name="annualBudget" type="number" min="1" step="500" placeholder="optional" /></label>
            <label>Vehicle<select name="vehicle" value={vehicle} onChange={(e) => setVehicle(e.target.value)}><option value="NONE">None</option><option value="CAR">Car</option><option value="EV">Electric car</option><option value="TWO_WHEELER">Two-wheeler</option><option value="COMMERCIAL">Commercial vehicle</option></select></label>
            {vehicle !== 'NONE' && <label>Vehicle age (years)<input name="vehicleAgeYears" type="number" min="0" max="30" defaultValue="2" /></label>}
          </div>
          <fieldset className="goal-set">
            <legend>What matters to you?</legend>
            <div className="chips">{GOAL_OPTIONS.map(([value, text]) => (
              <button key={value} type="button" className={`chip${goals.includes(value) ? ' on' : ''}`} aria-pressed={goals.includes(value)} onClick={() => toggle(value)}>{text}</button>
            ))}</div>
          </fieldset>
          <label className="check-row"><input type="checkbox" name="hasEmployerCover" /> I already have cover through my employer</label>
          <label className="check-row"><input type="checkbox" name="preExistingConditions" /> Someone to be covered has a pre-existing condition</label>
          <label>Anything else? (optional)<textarea name="notes" maxLength={500} placeholder="e.g. planning a baby next year, parents live with us" /></label>
          <button type="submit" className="primary wide" disabled={busy}>{busy ? 'Finding plans…' : '✦ Recommend plans'}</button>
          <p className="muted-text">AI guidance based on our live catalogue, not financial advice. You choose what to buy.</p>
        </form>

        <div className="finder-results" aria-live="polite">
          {!result && !busy && <div className="card-surface empty-finder"><h3>Your recommendations appear here</h3><p className="muted-text">Answer a few questions and the AI shortlists plans you can actually buy, with reasons and the things to watch out for.</p></div>}
          {busy && <div className="card-surface"><p className="muted-text">Comparing plans…</p></div>}
          {result && (
            <>
              <div className={`card-surface finder-summary${result.blocked ? ' warn' : ''}`}>
                <p>{result.summary}</p>
                <small className="muted-text">{result.considered} suitable plan(s) compared · {result.model === 'local-rules' ? 'rule-based ranking' : `ranked by ${result.model}`}</small>
              </div>
              {result.recommendations.map((r, i) => (
                <article key={r.planId} className="card-surface rec-card">
                  <div className="rec-head">
                    <span className="rec-rank">{i + 1}</span>
                    <div><h3>{r.productName}</h3><small className="muted-text">{r.planName} · {label(r.productType)}</small></div>
                    <span className={`badge ${r.fit === 'HIGH' ? 'good' : 'wait'}`}>{FIT[r.fit]}</span>
                  </div>
                  <dl className="mini-facts">
                    <div><dt>Suggested cover</dt><dd>{rupees(r.suggestedSumInsured)}</dd></div>
                    <div><dt>From</dt><dd>{r.startingPremium ? `${rupees(r.startingPremium)}/yr` : '—'}</dd></div>
                    <div><dt>Cover options</dt><dd>{r.sumInsuredOptions.map((o) => rupees(o)).join(' · ')}</dd></div>
                  </dl>
                  {r.reasons.length > 0 && <ul className="rec-list good">{r.reasons.map((x) => <li key={x}>{x}</li>)}</ul>}
                  {r.watchOuts.length > 0 && <ul className="rec-list watch">{r.watchOuts.map((x) => <li key={x}>{x}</li>)}</ul>}
                  {r.eligibility && !r.eligibility.eligible && <p className="kyc-hint">{r.eligibility.reasons.join(' ')} <Link to="/profile">Complete KYC</Link></p>}
                  <div className="actions-row"><button type="button" className="primary" disabled={busy} onClick={() => void quote(r, r.suggestedSumInsured)}>Get quote for {rupees(r.suggestedSumInsured)}</button></div>
                </article>
              ))}
              {result.questionsToConsider.length > 0 && <div className="card-surface"><h3>Worth thinking about</h3><ul className="rec-list">{result.questionsToConsider.map((q) => <li key={q}>{q}</li>)}</ul></div>}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
