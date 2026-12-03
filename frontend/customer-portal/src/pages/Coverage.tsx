import { SubmitEvent, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { downloadFile } from '../api/files';
import { API, api, ApiError, KYC_FREE_LIMIT_PAISE, label, Plan, Policy, Product, Quote, rupees, shortDate, statusTone } from '../api/client';
import { KycStatus } from '../components/KycPanel';

// Products → quotes → policies (buy, pay, download). Eligibility is enforced by policy-service (ADR-0008).

function productSymbol(type?: string) {
  if (type === 'HEALTH') return '+';
  if (type === 'MOTOR') return '◎';
  return '◇';
}

export type ProductFilters = { type: string; search: string; maxPremium: number | null; sort: 'price-asc' | 'price-desc' | 'name' };
export const DEFAULT_FILTERS: ProductFilters = { type: '', search: '', maxPremium: null, sort: 'price-asc' };
export const BUDGETS = [5_000_00, 10_000_00, 20_000_00, 50_000_00]; // paise: ₹5k, ₹10k, ₹20k, ₹50k a year

/** Category, free-text, budget (starting premium) and sort — pure, so it is easy to test. */
export function filterProducts(products: Product[], f: ProductFilters): Product[] {
  const q = f.search.trim().toLowerCase();
  const kept = products.filter((p) => (!f.type || p.type === f.type)
    && (!q || `${p.name} ${p.description} ${p.type}`.toLowerCase().includes(q))
    && (f.maxPremium == null || (p.startingPremium ?? Infinity) <= f.maxPremium));
  const price = (p: Product) => p.startingPremium ?? Number.MAX_SAFE_INTEGER;
  return [...kept].sort((a, b) => (f.sort === 'name' ? (a.name || '').localeCompare(b.name || '')
    : f.sort === 'price-desc' ? price(b) - price(a) : price(a) - price(b)));
}

type ProductsProps = { token: string; products: Product[]; kycStatus: KycStatus | null; onQuote: (q: Quote) => void; onError: (m: string) => void };

export function Products({ token, products, kycStatus, onQuote, onError }: ProductsProps) {
  const [selected, setSelected] = useState<Product | null>(null);
  const [busy, setBusy] = useState(false);
  const [filters, setFilters] = useState<ProductFilters>(DEFAULT_FILTERS);
  const navigate = useNavigate();
  const shown = filterProducts(products, filters);
  const counts = (type: string) => products.filter((p) => !type || p.type === type).length;
  const set = (patch: Partial<ProductFilters>) => setFilters((f) => ({ ...f, ...patch }));

  async function openProduct(product: Product) {
    if (!product.id) return;
    try {
      setSelected(await api<Product>(`/catalog/products/${product.id}`));
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : 'Could not open product');
    }
  }

  async function createQuote(event: SubmitEvent<HTMLFormElement>, plan: Plan) {
    event.preventDefault();
    setBusy(true);
    const form = new FormData(event.currentTarget);
    try {
      const quote = await api<Quote>('/quotes', token, {
        method: 'POST',
        body: JSON.stringify({
          planId: plan.planId,
          sumInsured: Number(form.get('sumInsured')),
          termMonths: Number(form.get('termMonths')),
          age: Number(form.get('age')) || undefined,
          vehicleAgeYears: form.has('vehicleAge') ? Number(form.get('vehicleAge')) : undefined,
        }),
      });
      onQuote(quote);
      setSelected(null);
      navigate('/quotes');
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : 'Could not create quote');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Explore</p><h1>Insurance products</h1></div><Link to="/finder" className="primary link-btn">✦ Find my policy with AI</Link></div>
      <div className="filter-bar" role="search" aria-label="Filter products">
        <div className="chips" role="group" aria-label="Category">
          {[['', 'All'], ['HEALTH', 'Health'], ['MOTOR', 'Motor'], ['LIFE', 'Life']].map(([value, text]) => (
            <button key={value || 'all'} type="button" className={`chip${filters.type === value ? ' on' : ''}`} aria-pressed={filters.type === value} onClick={() => set({ type: value })}>{text} <small>{counts(value)}</small></button>
          ))}
        </div>
        <input type="search" placeholder="Search cover, e.g. maternity, EV, senior" aria-label="Search products" value={filters.search} onChange={(e) => set({ search: e.target.value })} />
        <select aria-label="Budget" value={filters.maxPremium ?? ''} onChange={(e) => set({ maxPremium: e.target.value ? Number(e.target.value) : null })}>
          <option value="">Any budget</option>
          {BUDGETS.map((b) => <option key={b} value={b}>From under {rupees(b)}/yr</option>)}
        </select>
        <select aria-label="Sort" value={filters.sort} onChange={(e) => set({ sort: e.target.value as ProductFilters['sort'] })}>
          <option value="price-asc">Price: low to high</option>
          <option value="price-desc">Price: high to low</option>
          <option value="name">Name</option>
        </select>
        {(filters.type || filters.search || filters.maxPremium != null) && <button type="button" className="link-button" onClick={() => setFilters(DEFAULT_FILTERS)}>Clear</button>}
      </div>
      <p className="muted-text" aria-live="polite">{shown.length} of {products.length} products</p>
      {shown.length === 0 && <p className="empty">No products match these filters.</p>}
      <div className="product-grid">
        {shown.map((product) => (
          <article className="product-card" key={product.id || product.code}>
            <div className={`product-art ${product.type?.toLowerCase() || ''}`}><span>{productSymbol(product.type)}</span></div>
            <p className="product-type">{product.type} insurance</p>
            <h3>{product.name}</h3>
            <p>{product.description || 'Flexible cover designed for everyday life.'}</p>
            {product.planCount != null && <p className="plan-count">{product.planCount} plan{product.planCount === 1 ? '' : 's'}</p>}
            <div className="card-footer"><span>From <strong>{rupees(product.startingPremium)}</strong></span><button type="button" onClick={() => void openProduct(product)}>View plans <b>→</b></button></div>
          </article>
        ))}
      </div>
      {selected && (
        <div className="modal-backdrop">
          <dialog open className="modal" aria-label={`${selected.name} plans`} onCancel={(event) => { event.preventDefault(); setSelected(null); }}>
            <button type="button" className="close" onClick={() => setSelected(null)} aria-label="Close">×</button>
            <p className="eyebrow">{selected.type} insurance</p>
            <h2>{selected.name}</h2>
            <p className="modal-copy">{selected.description}</p>
            {kycStatus !== 'VERIFIED' && <p className="kyc-hint">Cover above {rupees(KYC_FREE_LIMIT_PAISE)} needs verified KYC; above ₹5,00,000 also verified income. <Link to="/profile">Complete KYC</Link></p>}
            <div className="plan-list">
              {(selected.plans || []).map((plan) => (
                <form className="plan-card" key={plan.planId} onSubmit={(event) => void createQuote(event, plan)}>
                  <div><h3>{plan.name}</h3><p>{plan.description}</p></div>
                  <label>Cover<select name="sumInsured" defaultValue={plan.sumInsuredOptions?.[0]}>{(plan.sumInsuredOptions || []).map((o) => <option key={o} value={o}>{rupees(o)}</option>)}</select></label>
                  <label>Term<select name="termMonths" defaultValue={plan.termOptionsMonths?.[0] || 12}>{(plan.termOptionsMonths?.length ? plan.termOptionsMonths : [12]).map((t) => <option key={t} value={t}>{t} months</option>)}</select></label>
                  {selected.type !== 'MOTOR' && <label>Age<input name="age" type="number" min="0" max="100" defaultValue="35" /></label>}
                  {selected.type === 'MOTOR' && <label>Vehicle age<input name="vehicleAge" type="number" min="0" max="30" defaultValue="3" /></label>}
                  <button type="submit" className="primary" disabled={busy}>{busy ? 'Calculating…' : 'Get quote'}</button>
                </form>
              ))}
            </div>
          </dialog>
        </div>
      )}
    </section>
  );
}

type QuotesProps = { token: string; quotes: Quote[]; onBought: (p: Policy, quoteId: string) => void; onError: (m: string) => void };

type Review = { id: string; quoteId: string; status: string; decisionNote: string | null; sumInsured: number };

export function Quotes({ token, quotes, onBought, onError }: QuotesProps) {
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState<Record<string, string>>({}); // quoteId -> why it could not be bought
  const [reviews, setReviews] = useState<Review[]>([]);
  const navigate = useNavigate();
  useEffect(() => { void api<{ items: Review[] }>('/kyc/me/underwriting', token).then((d) => setReviews(d.items)).catch(() => undefined); }, [token]);
  const reviewFor = (id: string) => reviews.find((r) => r.quoteId === id);

  async function askUnderwriter(q: Quote) {
    const note = window.prompt('Anything the underwriter should know? (optional)') ?? '';
    try {
      const review = await api<Review>('/kyc/me/underwriting', token, { method: 'POST', body: JSON.stringify({
        quoteId: q.id, productType: q.productType, sumInsured: q.inputs?.sumInsured, ...(q.inputs?.age != null ? { age: q.inputs.age } : {}), note }) });
      setReviews((r) => [review, ...r.filter((x) => x.id !== review.id)]);
    } catch (reason) {
      onError(reason instanceof Error ? reason.message : 'Could not request a review');
    }
  }

  async function buy(quote: Quote) {
    setBusy(true);
    try {
      let body: Record<string, unknown> = { quoteId: quote.id };
      if (quote.productType === 'LIFE') {
        const name = window.prompt('Nominee full name (required for life cover)');
        const relationship = name ? window.prompt('Nominee relationship (e.g. Spouse)') : null;
        if (!name || !relationship) return;
        body = { ...body, nominee: { name, relationship } };
      }
      const policy = await api<Policy>('/policies', token, { method: 'POST', body: JSON.stringify(body) });
      onBought(policy, quote.id);
      navigate(`/pay/${policy.id}`);
    } catch (reason) {
      if (reason instanceof ApiError && reason.code === 'NOT_ELIGIBLE') setBlocked((b) => ({ ...b, [quote.id]: reason.message }));
      onError(reason instanceof Error ? reason.message : 'Could not buy this policy');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Compare</p><h1>Your quotes</h1></div><Link to="/products" className="primary link-btn">New quote</Link></div>
      <div className="card-surface">
        {quotes.length ? (
          <table className="data-table">
            <thead><tr><th>Plan</th><th>Product</th><th>Cover</th><th>Premium</th><th>Status</th><th /></tr></thead>
            <tbody>{quotes.map((q) => (
              <tr key={q.id}>
                <td><b>{q.planName}</b></td><td>{label(q.productType)}</td><td>{rupees(q.inputs?.sumInsured)}</td>
                <td>{rupees(q.totalPremium, true)}</td><td><span className={`badge ${statusTone(q.status)}`}>{label(q.status)}</span></td>
                <td className="right">
                  {q.status === 'ACTIVE' && <button type="button" className="small-button" disabled={busy} onClick={() => void buy(q)}>Buy</button>}
                  {reviewFor(q.id) ? <small className={`badge ${reviewFor(q.id)?.status === 'APPROVED' ? 'good' : reviewFor(q.id)?.status === 'DECLINED' ? 'bad' : 'wait'}`} title={reviewFor(q.id)?.decisionNote || ''}>review {label(reviewFor(q.id)?.status)}</small>
                    : blocked[q.id] && q.status === 'ACTIVE' && <button type="button" className="small-button" onClick={() => void askUnderwriter(q)}>Ask an underwriter</button>}
                </td>
              </tr>
            ))}</tbody>
          </table>
        ) : <p className="empty">No quotes yet. <Link to="/products">Choose a plan</Link> to begin.</p>}
      </div>
    </section>
  );
}

type PoliciesProps = { token: string; policies: Policy[]; onError: (m: string) => void };

export function Policies({ token, policies, onError }: PoliciesProps) {
  async function download(policy: Policy) {
    try {
      await downloadFile(`${API}/policies/${policy.id}/document`, token, `${policy.policyNumber || 'policy'}.pdf`);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : 'Download failed';
      onError(message === 'DOCUMENT_NOT_READY' ? 'Your policy document is still being prepared. Try again in a minute.' : message);
    }
  }
  return (
    <section className="page">
      <div className="page-head"><div><p className="eyebrow">Owned</p><h1>Policies</h1></div></div>
      <div className="policy-grid">
        {policies.length ? policies.map((p) => (
          <article className="card-surface policy-card" key={p.id}>
            <div className="policy-top"><span className={`badge ${statusTone(p.status)}`}>{label(p.status)}</span><small>{label(p.productType)}</small></div>
            <h3>{p.planName || 'Policy'}</h3>
            <p className="mono">{p.policyNumber || 'Number issued on payment'}</p>
            <dl className="mini-facts">
              <div><dt>Cover</dt><dd>{rupees(p.sumInsured)}</dd></div>
              <div><dt>Premium</dt><dd>{rupees(p.premiumAmount || p.premiumTotal, true)}</dd></div>
              <div><dt>Period</dt><dd>{p.startDate ? `${shortDate(p.startDate)} – ${shortDate(p.endDate)}` : '—'}</dd></div>
            </dl>
            <div className="actions-row">
              {p.status === 'PENDING_PAYMENT' && <Link to={`/pay/${p.id}`} className="primary link-btn">Pay premium</Link>}
              {p.documentUrl && <button type="button" className="small-button" onClick={() => void download(p)} aria-label={`Download policy document ${p.policyNumber || ''}`.trim()}>Policy PDF</button>}
            </div>
          </article>
        )) : <p className="empty">No policies yet. <Link to="/quotes">Buy one from a quote</Link>.</p>}
      </div>
    </section>
  );
}
