import { SubmitEvent, useCallback, useEffect, useState } from 'react';
import { Navigate, NavLink, Route, Routes } from 'react-router-dom';
import { api, Claim, Notification, Payment, Policy, Product, Quote, SessionExpired, User } from './api/client';
import { ChatWidget } from './components/ChatWidget';
import { Kyc, KycStatus } from './components/KycPanel';
import { Payments, Profile } from './pages/Account';
import { Checkout } from './pages/Checkout';
import { Claims } from './pages/Claims';
import { Policies, Products, Quotes } from './pages/Coverage';
import { Dashboard } from './pages/Dashboard';
import { Finder } from './pages/Finder';

type AuthResponse = { accessToken: string; refreshToken: string; user: User };

export const NAV = [
  { to: '/', label: 'Dashboard', icon: '▦' },
  { to: '/finder', label: 'AI policy finder', icon: '✦' },
  { to: '/products', label: 'Products', icon: '◫' },
  { to: '/quotes', label: 'Quotes', icon: '≡' },
  { to: '/policies', label: 'Policies', icon: '⛉' },
  { to: '/claims', label: 'Claims', icon: '✚' },
  { to: '/payments', label: 'Payments', icon: '▭' },
  { to: '/profile', label: 'Profile & KYC', icon: '◯' },
];

function initials(name: string) {
  return name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase();
}

function SignIn({ onSignedIn, error, setError }: { onSignedIn: (r: AuthResponse) => void; error: string; setError: (m: string) => void }) {
  const [busy, setBusy] = useState(false);
  async function login(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      onSignedIn(await api<AuthResponse>('/auth/login', undefined, {
        method: 'POST', body: JSON.stringify({ email: form.get('email'), password: form.get('password') }),
      }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Login failed');
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="signin">
      <section className="signin-card">
        <div className="brand"><span className="brand-mark">N</span><span>Nexora Insurance</span></div>
        <h1>Welcome back</h1>
        <p className="muted-text">Sign in to manage your cover, payments and claims. Use a seeded demo account locally.</p>
        {error && <div className="notice" role="alert"><span>!</span>{error}</div>}
        <form onSubmit={(e) => void login(e)}>
          <label>Email<input name="email" type="email" defaultValue="asha@example.local" required /></label>
          <label>Password<input name="password" type="password" defaultValue="Demo@12345" required /></label>
          <button type="submit" className="primary wide" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        </form>
      </section>
    </main>
  );
}

export function App() {
  const [token, setToken] = useState(() => localStorage.getItem('accessToken') || '');
  const [user, setUser] = useState<User | null>(() => JSON.parse(localStorage.getItem('user') || 'null'));
  const [products, setProducts] = useState<Product[]>([]);
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [claims, setClaims] = useState<Claim[]>([]);
  const [kycStatus, setKycStatus] = useState<KycStatus | null>(null);
  const [error, setError] = useState('');

  const signOut = useCallback((message = '') => {
    localStorage.clear();
    setToken('');
    setUser(null);
    setError(message);
  }, []);

  const refresh = useCallback(async () => {
    if (!token) return;
    try {
      const [q, p, pay, n, c, k] = await Promise.all([
        api<{ items?: Quote[] }>('/quotes', token),
        api<{ items?: Policy[] }>('/policies', token),
        api<{ items?: Payment[] }>('/payments', token),
        api<{ items?: Notification[] }>('/notifications', token),
        api<{ items?: Claim[] }>('/claims', token),
        api<Kyc>('/kyc/me', token).catch(() => null),
      ]);
      setQuotes(q.items || []);
      setPolicies(p.items || []);
      setPayments(pay.items || []);
      setNotifications(n.items || []);
      setClaims(c.items || []);
      if (k) setKycStatus(k.status);
    } catch (reason) {
      if (reason instanceof SessionExpired) signOut(reason.message);
      else setError(reason instanceof Error ? reason.message : 'Could not load your account');
    }
  }, [token, signOut]);

  useEffect(() => { void api<{ items?: Product[] }>('/catalog/products?size=100').then((d) => setProducts(d.items || [])).catch(() => undefined); }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  if (!user || !token) {
    return <SignIn error={error} setError={setError} onSignedIn={(data) => {
      localStorage.setItem('accessToken', data.accessToken);
      localStorage.setItem('refreshToken', data.refreshToken);
      localStorage.setItem('user', JSON.stringify(data.user));
      setToken(data.accessToken);
      setUser(data.user);
    }} />;
  }

  return (
    <div className="layout">
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand"><span className="brand-mark">N</span><span>Nexora</span></div>
        <nav>
          {NAV.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.to === '/'} className={({ isActive }) => `side-link${isActive ? ' active' : ''}`}>
              <span className="side-icon" aria-hidden="true">{item.icon}</span>{item.label}
            </NavLink>
          ))}
        </nav>
        <div className="user-card">
          <span className="avatar">{initials(user.fullName)}</span>
          <div><b>{user.fullName}</b><small>{user.email}</small></div>
          <button type="button" className="signout" onClick={() => signOut()}>Sign out</button>
        </div>
      </aside>
      <main className="content">
        {error && <div className="notice" role="alert"><span>!</span>{error}<button type="button" onClick={() => setError('')} aria-label="Dismiss">×</button></div>}
        <Routes>
          <Route path="/" element={<Dashboard userName={user.fullName} policies={policies} claims={claims} payments={payments} kycStatus={kycStatus} />} />
          <Route path="/products" element={<Products token={token} products={products} kycStatus={kycStatus} onError={setError} onQuote={(q) => setQuotes((c) => [q, ...c])} />} />
          <Route path="/finder" element={<Finder token={token} onError={setError} onQuote={(q) => setQuotes((c) => [q, ...c])} />} />
          <Route path="/quotes" element={<Quotes token={token} quotes={quotes} onError={setError} onBought={(p, quoteId) => {
            setPolicies((c) => [p, ...c]);
            setQuotes((c) => c.map((q) => (q.id === quoteId ? { ...q, status: 'USED' } : q)));
          }} />} />
          <Route path="/policies" element={<Policies token={token} policies={policies} onError={setError} />} />
          <Route path="/pay/:policyId" element={<Checkout token={token} onPaid={(payment) => { setPayments((c) => [payment, ...c]); setTimeout(() => void refresh(), 1500); }} />} />
          <Route path="/claims" element={<Claims token={token} claims={claims} policies={policies} kycStatus={kycStatus} onError={setError}
            onFiled={(c) => setClaims((all) => [c, ...all])}
            onStatus={(id, status) => setClaims((all) => all.map((c) => (c.id === id && c.status !== status ? { ...c, status } : c)))} />} />
          <Route path="/payments" element={<Payments payments={payments} notifications={notifications} />} />
          <Route path="/profile" element={<Profile user={user} token={token} onKycStatus={setKycStatus} />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
      <ChatWidget token={token} userName={user.fullName} />
    </div>
  );
}
