import { SubmitEvent, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './styles.css';
import { ChatWidget } from './components/ChatWidget';
import { ClaimDocuments } from './components/ClaimDocuments';
import { downloadFile } from './api/files';

const API = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8080/api';

type AuthResponse = { accessToken: string; refreshToken: string; user: User };
type User = { id: string; email: string; fullName: string; role: string };
type Product = { id?: string; code?: string; name?: string; description?: string; type?: string; startingPremium?: number; planCount?: number; plans?: Plan[] };
type Plan = { planId?: string; name?: string; description?: string; sumInsuredOptions?: number[]; termOptionsMonths?: number[] };
type Quote = { id: string; planName: string; status: string; currency: string; totalPremium: number };
type Policy = { id: string; policyNumber?: string; status: string; premiumAmount?: number; premiumTotal?: number; documentUrl?: string | null };
type Payment = { id: string; status: string; amount: number; method: string };
type Notification = { id: string; subject?: string; status: string; channel: string };
type Claim = { id: string; claimNumber: string; status: string; claimedAmount: number };

const implementationStatus = [
  { name: 'API gateway', detail: 'JWT routing and public APIs', status: 'Live' },
  { name: 'Auth service', detail: 'Login, roles and seeded users', status: 'Live' },
  { name: 'Catalog service', detail: 'Products, plans and premium rules', status: 'Live' },
  { name: 'Quote service', detail: 'Quote creation and comparison', status: 'Live' },
  { name: 'Policy service', detail: 'Policy issue, list and status', status: 'Live' },
  { name: 'Customer portal', detail: 'Catalog, login and account views', status: 'Live' },
  { name: 'Payment service', detail: 'Mock payment API and PostgreSQL persistence are deployed', status: 'Live' },
  { name: 'Notification service', detail: 'API, worker, SMTP and RabbitMQ consumer are deployed', status: 'Live' },
  { name: 'Claims service', detail: 'Claims API, documents and PostgreSQL storage are deployed', status: 'Live' },
  { name: 'Admin/Agent portal', detail: 'Role-aware operations portal is deployed', status: 'Live' },
  { name: 'Customer flow', detail: 'Catalog, quotes, policies, payments and claims are connected', status: 'Live' },
  { name: 'Docker delivery', detail: 'Both portals and all core services run in Compose', status: 'Live' },
  { name: 'AI assistant', detail: 'Agent answers account questions with tools and escalates sensitive requests', status: 'Live' },
  { name: 'RAG knowledge base', detail: 'Policy documents indexed in pgvector; grounded answers with sources', status: 'Live' },
];

/** The saved access token expired or was revoked: the user has to sign in again. */
class SessionExpired extends Error {
  constructor() {
    super('Your session has expired. Please sign in again.');
  }
}

async function api<T>(path: string, token?: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers },
  });
  if (!response.ok) {
    if (response.status === 401 && token) throw new SessionExpired();
    const body = await response.json().catch(() => ({ message: response.statusText }));
    throw new Error(body.message || body.detail || 'Request failed');
  }
  return response.status === 204 ? null as T : await response.json() as T;
}

function rupees(paise = 0) {
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(paise / 100);
}

function productSymbol(type?: string) {
  if (type === 'HEALTH') return '+';
  if (type === 'MOTOR') return '◎';
  return '◇';
}

function quoteButtonLabel(busy: boolean, authenticated: boolean) {
  if (busy) return 'Calculating...';
  if (authenticated) return 'Get quote';
  return 'Sign in first';
}

function App() {
  const [token, setToken] = useState(() => localStorage.getItem('accessToken') || '');
  const [user, setUser] = useState<User | null>(() => JSON.parse(localStorage.getItem('user') || 'null'));
  const [products, setProducts] = useState<Product[]>([]);
  const [selected, setSelected] = useState<Product | null>(null);
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [claims, setClaims] = useState<Claim[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [openClaim, setOpenClaim] = useState<string | null>(null);

  async function downloadPolicy(policy: Policy) {
    setError('');
    try {
      await downloadFile(`${API}/policies/${policy.id}/document`, token, `${policy.policyNumber || 'policy'}.pdf`);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : 'Download failed';
      setError(message === 'DOCUMENT_NOT_READY' ? 'Your policy document is still being prepared. Try again in a minute.' : message);
    }
  }

  async function loadCatalog() {
    const data = await api<{ items?: Product[] }>('/catalog/products?size=20');
    setProducts(data.items || []);
  }

  useEffect(() => { void loadCatalog().catch((reason) => setError(reason.message)); }, []);
  useEffect(() => {
    if (!token) return;
    void Promise.all([
      api<{ items?: Quote[] }>('/quotes', token),
      api<{ items?: Policy[] }>('/policies', token),
      api<{ items?: Payment[] }>('/payments', token),
      api<{ items?: Notification[] }>('/notifications', token),
      api<{ items?: Claim[] }>('/claims', token),
    ]).then(([quoteData, policyData, paymentData, notificationData, claimData]) => {
      setQuotes(quoteData.items || []);
      setPolicies(policyData.items || []);
      setPayments(paymentData.items || []);
      setNotifications(notificationData.items || []);
      setClaims(claimData.items || []);
    }).catch((reason) => {
      if (reason instanceof SessionExpired) {
        localStorage.clear();
        setToken('');
        setUser(null);
      }
      setError(reason instanceof Error ? reason.message : 'Could not load account');
    });
  }, [token]);

  async function login(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      const data = await api<AuthResponse>('/auth/login', undefined, {
        method: 'POST', body: JSON.stringify({ email: form.get('email'), password: form.get('password') }),
      });
      localStorage.setItem('accessToken', data.accessToken);
      localStorage.setItem('refreshToken', data.refreshToken);
      localStorage.setItem('user', JSON.stringify(data.user));
      setToken(data.accessToken);
      setUser(data.user);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Login failed');
    } finally {
      setBusy(false);
    }
  }

  function logout() {
    localStorage.clear();
    setToken('');
    setUser(null);
  }

  async function payPolicy(policy: Policy) {
    setBusy(true);
    setError('');
    try {
      const payment = await api<Payment>('/payments', token, {
        method: 'POST',
        headers: { 'Idempotency-Key': crypto.randomUUID() },
        body: JSON.stringify({ policyId: policy.id, method: 'CARD', paymentToken: 'tok_mock_success' }),
      });
      setPayments((current) => [payment, ...current]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Payment failed');
    } finally {
      setBusy(false);
    }
  }

  async function fileClaim(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      const claim = await api<Claim>('/claims', token, {
        method: 'POST',
        body: JSON.stringify({
          policyId: form.get('policyId'),
          incidentDate: form.get('incidentDate'),
          claimedAmount: Number(form.get('claimedAmount')) * 100,
          description: form.get('description'),
        }),
      });
      setClaims((current) => [claim, ...current]);
      event.currentTarget.reset();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not file claim');
    } finally {
      setBusy(false);
    }
  }

  async function openProduct(product: Product) {
    if (!product.id) return;
    setBusy(true);
    try {
      setSelected(await api<Product>(`/catalog/products/${product.id}`));
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not open product');
    } finally {
      setBusy(false);
    }
  }

  async function createQuote(event: SubmitEvent<HTMLFormElement>, plan: Plan) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      const quote = await api<Quote>('/quotes', token, {
        method: 'POST',
        body: JSON.stringify({
          planId: plan.planId,
          sumInsured: Number(form.get('sumInsured')) * 100,
          termMonths: Number(form.get('termMonths')),
          age: Number(form.get('age')) || undefined,
          vehicleAgeYears: form.has('vehicleAge') ? Number(form.get('vehicleAge')) : undefined,
        }),
      });
      setQuotes((current) => [quote, ...current]);
      setSelected(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not create quote');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <button type="button" className="brand" onClick={() => setSelected(null)} aria-label="Go to dashboard">
          <span className="brand-mark">N</span>
          <span>Nexora Insurance</span>
        </button>
        <nav aria-label="Primary">
          <button type="button" className="nav-item active">Overview</button>
          <button type="button" className="nav-item" onClick={() => document.getElementById('products')?.scrollIntoView()}>Products</button>
          <button type="button" className="nav-item" onClick={() => document.getElementById('quotes')?.scrollIntoView()}>Quotes</button>
          <button type="button" className="nav-item" onClick={() => document.getElementById('policies')?.scrollIntoView()}>Policies</button>
          <button type="button" className="nav-item" onClick={() => document.getElementById('payments')?.scrollIntoView()}>Payments</button>
          <button type="button" className="nav-item" onClick={() => document.getElementById('claims')?.scrollIntoView()}>Claims</button>
          <button type="button" className="nav-item" onClick={() => document.getElementById('progress')?.scrollIntoView()}>Project status</button>
        </nav>
        {user ? (
          <button type="button" className="profile" onClick={logout} title="Sign out"><span>{user.fullName.split(' ').map((part) => part[0]).join('').slice(0, 2)}</span><b>{user.fullName}</b></button>
        ) : <a className="sign-in" href="#login">Sign in</a>}
      </header>

      <main>
        {error && <div className="notice" role="alert"><span>!</span>{error}<button type="button" onClick={() => setError('')} aria-label="Dismiss">×</button></div>}

        <section className="hero">
          <div>
            <p className="eyebrow">Protection, made personal</p>
            <h1>Coverage that moves<br />with your life.</h1>
            <p>Compare plans, create quotes, and manage policies in one place.</p>
          </div>
          <div className="hero-stat"><span>Active protection</span><strong>{policies.filter((p) => p.status === 'ACTIVE').length}</strong><small>policies</small></div>
        </section>

        {!user && (
          <section className="login-panel" id="login">
            <div>
              <p className="eyebrow">Customer access</p>
              <h2>Welcome back</h2>
              <p>Use a seeded demo account to explore the platform.</p>
            </div>
            <form onSubmit={login}>
              <label>Email<input name="email" type="email" defaultValue="asha@example.local" required /></label>
              <label>Password<input name="password" type="password" defaultValue="Demo@12345" required /></label>
              <button type="submit" className="primary" disabled={busy}>{busy ? 'Signing in...' : 'Sign in'}</button>
            </form>
          </section>
        )}

        <section id="products" className="section">
          <div className="section-heading"><div><p className="eyebrow">Explore</p><h2>Insurance products</h2></div><span>{products.length} available</span></div>
          <div className="product-grid">
            {products.map((product) => (
              <article className="product-card" key={product.id || product.code}>
                <div className={`product-art ${product.type?.toLowerCase() || ''}`}><span>{productSymbol(product.type)}</span></div>
                <p className="product-type">{product.type} insurance</p>
                <h3>{product.name}</h3>
                <p>{product.description || 'Flexible cover designed for everyday life.'}</p>
                <div className="card-footer"><span>From <strong>{rupees(product.startingPremium)}</strong></span><button type="button" onClick={() => openProduct(product)}>View plans <b>→</b></button></div>
              </article>
            ))}
          </div>
        </section>

        <section id="progress" className="section progress-section">
          <div className="section-heading">
            <div><p className="eyebrow">Build tracker</p><h2>Implementation status</h2></div>
            <span>Live · Built · Remaining</span>
          </div>
          <div className="status-grid">
            {implementationStatus.map((item) => (
              <article className="status-card" key={item.name}>
                <div className="status-title"><h3>{item.name}</h3><span className={`status-badge ${item.status.toLowerCase()}`}>{item.status}</span></div>
                <p>{item.detail}</p>
              </article>
            ))}
          </div>
        </section>

        {user && (
          <div className="account-grid">
            <section id="quotes" className="section list-section">
              <div className="section-heading"><div><p className="eyebrow">Recent</p><h2>Your quotes</h2></div></div>
              {quotes.length ? quotes.slice(0, 4).map((quote) => (
                <article className="list-row" key={quote.id}><div><p>{quote.planName}</p><small>{quote.status} · {quote.currency}</small></div><strong>{rupees(quote.totalPremium)}</strong></article>
              )) : <div className="empty-state">No quotes yet. Choose a plan to begin.</div>}
            </section>
            <section id="policies" className="section list-section">
              <div className="section-heading"><div><p className="eyebrow">Owned</p><h2>Policies</h2></div></div>
              {policies.length ? policies.slice(0, 4).map((policy) => (
                <article className="list-row" key={policy.id}><div><p>{policy.policyNumber || 'Policy'}</p><small>{policy.status}</small></div><div className="row-actions"><strong>{rupees(policy.premiumAmount || policy.premiumTotal)}</strong>{policy.status === 'PENDING_PAYMENT' && <button type="button" className="small-button" disabled={busy} onClick={() => payPolicy(policy)}>Pay</button>}{policy.documentUrl && <button type="button" className="small-button" onClick={() => void downloadPolicy(policy)} aria-label={`Download policy document ${policy.policyNumber || ''}`.trim()}>PDF</button>}</div></article>
              )) : <div className="empty-state">No policies issued for this account.</div>}
            </section>
          </div>
        )}

        {user && (
          <div className="account-grid">
            <section id="payments" className="section list-section">
              <div className="section-heading"><div><p className="eyebrow">Transactions</p><h2>Payments</h2></div></div>
              {payments.length ? payments.slice(0, 4).map((payment) => (
                <article className="list-row" key={payment.id}><div><p>{payment.method}</p><small>{payment.status}</small></div><strong>{rupees(payment.amount)}</strong></article>
              )) : <div className="empty-state">No payments yet.</div>}
            </section>
            <section id="notifications" className="section list-section">
              <div className="section-heading"><div><p className="eyebrow">Inbox</p><h2>Notifications</h2></div></div>
              {notifications.length ? notifications.slice(0, 4).map((notification) => (
                <article className="list-row" key={notification.id}><div><p>{notification.subject || notification.channel}</p><small>{notification.status}</small></div></article>
              )) : <div className="empty-state">No notifications yet.</div>}
            </section>
          </div>
        )}

        {user && (
          <section id="claims" className="section">
            <div className="section-heading"><div><p className="eyebrow">Assistance</p><h2>Claims</h2></div></div>
            <div className="claims-layout">
              <form className="claim-form" onSubmit={fileClaim}>
                <label>Policy<select name="policyId" required><option value="">Select policy</option>{policies.map((policy) => <option key={policy.id} value={policy.id}>{policy.policyNumber || policy.id}</option>)}</select></label>
                <label>Incident date<input name="incidentDate" type="date" required /></label>
                <label>Claim amount (₹)<input name="claimedAmount" type="number" min="1" required /></label>
                <label>Description<textarea name="description" minLength={10} maxLength={5000} required /></label>
                <button type="submit" className="primary" disabled={busy}>File claim</button>
              </form>
              <div className="claim-list">
                {claims.length ? claims.map((claim) => (
                  <article className="list-row claim-row" key={claim.id}>
                    <div className="claim-row-head">
                      <div><p>{claim.claimNumber}</p><small>{claim.status}</small></div>
                      <div className="row-actions">
                        <strong>{rupees(claim.claimedAmount)}</strong>
                        <button type="button" className="small-button" aria-expanded={openClaim === claim.id} onClick={() => setOpenClaim(openClaim === claim.id ? null : claim.id)}>{openClaim === claim.id ? 'Hide' : 'Documents'}</button>
                      </div>
                    </div>
                    {openClaim === claim.id && <ClaimDocuments apiBase={API} token={token} claimId={claim.id} onUpdated={({ id, status }) => setClaims((current) => current.map((c) => (c.id === id && c.status !== status ? { ...c, status } : c)))} />}
                  </article>
                )) : <div className="empty-state">No claims filed.</div>}
              </div>
            </div>
          </section>
        )}
      </main>

      {user && token && <ChatWidget token={token} userName={user.fullName} />}

      {selected && (
        <div className="modal-backdrop">
          <dialog open className="modal" aria-label={`${selected.name} plans`} onCancel={(event) => { event.preventDefault(); setSelected(null); }}>
            <button type="button" className="close" onClick={() => setSelected(null)} aria-label="Close">×</button>
            <p className="eyebrow">{selected.type} insurance</p>
            <h2>{selected.name}</h2>
            <p className="modal-copy">{selected.description}</p>
            <div className="plan-list">
              {(selected.plans || []).map((plan) => (
                <form className="plan-card" key={plan.planId} onSubmit={(event) => createQuote(event, plan)}>
                  <div><h3>{plan.name}</h3><p>{plan.description}</p></div>
                  <label>Cover (₹ lakhs)<input name="sumInsured" type="number" min="1" defaultValue={plan.sumInsuredOptions?.[0] ? plan.sumInsuredOptions[0] / 10000000 : 10} required /></label>
                  <label>Term<select name="termMonths" defaultValue={plan.termOptionsMonths?.[0] || 12}><option value="12">12 months</option><option value="24">24 months</option><option value="36">36 months</option></select></label>
                  {selected.type !== 'MOTOR' && <label>Age<input name="age" type="number" min="0" max="100" defaultValue="35" /></label>}
                  {selected.type === 'MOTOR' && <label>Vehicle age<input name="vehicleAge" type="number" min="0" max="30" defaultValue="3" /></label>}
                  <button type="submit" className="primary" disabled={busy || !token}>{quoteButtonLabel(busy, Boolean(token))}</button>
                </form>
              ))}
            </div>
          </dialog>
        </div>
      )}
    </div>
  );
}

type RootContainer = HTMLElement & { __insuranceRoot?: ReturnType<typeof createRoot> };
const rootContainer = document.getElementById('root') as RootContainer;
rootContainer.__insuranceRoot ??= createRoot(rootContainer);
rootContainer.__insuranceRoot.render(<App />);
