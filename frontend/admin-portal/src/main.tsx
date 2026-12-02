import { SubmitEvent, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './styles.css';
import { ChatWidget } from './components/ChatWidget';
import { Escalations } from './components/Escalations';
import { KnowledgeBase } from './components/KnowledgeBase';

const API = 'http://127.0.0.1:8080/api';

type User = { fullName: string; email: string; role: string };
type DataMap = Record<string, unknown>;

// Error body per contract: {code, message, details?, correlationId}. Falls back to the raw text.
async function errorMessage(response: Response): Promise<string> {
  const text = await response.text();
  try {
    const body = JSON.parse(text) as { message?: string; detail?: string };
    if (body.message || body.detail) return String(body.message || body.detail);
  } catch {
    // not JSON
  }
  return `${response.status} ${text || response.statusText}`;
}

async function api<T>(path: string, token: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(API + path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      ...options.headers,
    },
  });
  if (!response.ok) throw new Error(await errorMessage(response));
  if (response.status === 204) return null as T;
  return await response.json() as T;
}

function App() {
  const [token, setToken] = useState('');
  const [user, setUser] = useState<User | null>(null);
  const [view, setView] = useState('overview');
  const [data, setData] = useState<DataMap>({});
  const [error, setError] = useState('');

  useEffect(() => {
    if (!token || !user) return;
    void Promise.all([
      api<{ items?: unknown[] }>('/catalog/products?size=100', token),
      api<{ items?: unknown[] }>('/policies?size=100', token),
      api<{ items?: unknown[] }>('/payments?size=100', token),
      api<{ items?: unknown[] }>('/notifications?size=100', token),
      api<{ items?: unknown[] }>('/claims?size=100', token),
    ]).then(([products, policies, payments, notifications, claims]) => {
      setData({ products, policies, payments, notifications, claims });
    }).catch((reason: unknown) => {
      setError(reason instanceof Error ? reason.message : 'Could not load operations data');
    });
  }, [token, user]);

  async function login(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const response = await fetch(API + '/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: form.get('email'), password: form.get('password') }),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      const result = await response.json();
      if (result.user.role === 'CUSTOMER') throw new Error('This portal is for ADMIN and AGENT accounts');
      setToken(result.accessToken);
      setUser(result.user);
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Login failed');
    }
  }

  const products = (data.products as { items?: unknown[] } | undefined)?.items || [];
  const policies = (data.policies as { items?: unknown[] } | undefined)?.items || [];
  const payments = (data.payments as { items?: unknown[] } | undefined)?.items || [];
  const notifications = (data.notifications as { items?: unknown[] } | undefined)?.items || [];
  const claims = (data.claims as { items?: unknown[] } | undefined)?.items || [];

  if (!user) {
    return (
      <main className="login">
        <section>
          <p>OPERATIONS</p>
          <h1>Nexora<br />Control Center</h1>
          <form onSubmit={login}>
            <label>Email<input name="email" type="email" defaultValue="admin@example.local" /></label>
            <label>Password<input name="password" type="password" defaultValue="Demo@12345" /></label>
            {error && <div className="error">{error}</div>}
            <button type="submit">Sign in</button>
          </form>
        </section>
      </main>
    );
  }

  const counts = [
    ['Catalog', products.length],
    ['Policies', policies.length],
    ['Payments', payments.length],
    ['Notifications', notifications.length],
    ['Claims', claims.length],
  ];
  const navigation = [
    ['overview', 'Overview'],
    ['catalog', 'Catalog'],
    ['policies', 'Policies'],
    ['payments', 'Payments'],
    ['notifications', 'Notifications'],
    ['claims', 'Claims'],
    ['knowledge', 'Knowledge base'],
    ['escalations', 'AI escalations'],
  ];
  const titles: Record<string, string> = { knowledge: 'Knowledge base', escalations: 'AI escalations' };

  return (
    <div className="shell">
      <aside>
        <div className="brand">N <span>Nexora Ops</span></div>
        <nav>
          {navigation.map(([id, label]) => (
            <button type="button" key={id} onClick={() => setView(id)} aria-current={view === id ? 'page' : undefined}>{label}</button>
          ))}
        </nav>
        <button type="button" className="logout" onClick={() => { setToken(''); setUser(null); }}>Sign out</button>
      </aside>
      <main>
        <header>
          <div><p>Operations workspace</p><h1>{titles[view] || view[0].toUpperCase() + view.slice(1)}</h1></div>
          <div className="person">
            <span>{user.fullName.split(' ').map((part) => part[0]).join('').slice(0, 2)}</span>
            <div><b>{user.fullName}</b><small>{user.role}</small></div>
          </div>
        </header>
        {error && <div className="error">{error}</div>}
        <section className="metrics">
          {counts.map(([label, count]) => (
            <article key={String(label)}><span>{String(label)}</span><strong>{String(count)}</strong></article>
          ))}
        </section>
        {view === 'knowledge' && <KnowledgeBase apiBase={API} token={token} role={user.role} errorMessage={errorMessage} />}
        {view === 'escalations' && <Escalations apiBase={API} token={token} errorMessage={errorMessage} />}
        {view === 'knowledge' || view === 'escalations' ? null : view === 'claims' ? (
          <section className="table">
            <h2>Claims queue</h2>
            {claims.map((claim) => <div key={JSON.stringify(claim)}>{JSON.stringify(claim)}</div>)}
          </section>
        ) : (
          <section className="table">
            <h2>{view === 'overview' ? 'Live operational view' : view}</h2>
            {view === 'overview' ? counts.map(([label, count]) => (
              <div className="row" key={String(label)}><span>{String(label)}</span><b>{String(count)}</b></div>
            )) : <pre>{JSON.stringify(data[view] || {}, null, 2)}</pre>}
          </section>
        )}
      </main>
      <ChatWidget token={token} userName={user.fullName} apiBase={API} />
    </div>
  );
}

type RootContainer = HTMLElement & { __insuranceRoot?: ReturnType<typeof createRoot> };
const rootContainer = document.getElementById('root') as RootContainer;
rootContainer.__insuranceRoot ??= createRoot(rootContainer);
rootContainer.__insuranceRoot.render(<App />);
