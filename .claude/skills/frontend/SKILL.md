---
name: frontend
description: Scaffold and extend the two React + TypeScript (Vite) portals under frontend/ — customer-portal (:5173) and admin-portal (:5174) — with React Router, TanStack Query, React Hook Form + Zod, Axios and Tailwind. Use when creating, modifying or testing any page, form, API hook, auth/route guard or Playwright e2e test in frontend/customer-portal or frontend/admin-portal.
---

# frontend skill

Read first: `specs/services/frontend/{spec,plan,tasks}.md` (page tables map every route to its API calls and FR ids) and the OpenAPI contracts in `specs/contracts/openapi/`.

## Scaffold (repeat for each portal)
```bash
cd frontend
npm create vite@5.4.0 customer-portal -- --template react-ts    # admin-portal likewise
cd customer-portal
npm i react-router-dom@6.27.0 @tanstack/react-query@5.59.0 react-hook-form@7.53.0 zod@3.23.8 \
      @hookform/resolvers@3.9.0 axios@1.7.7
npm i -D tailwindcss@3.4.14 postcss autoprefixer vitest@2.1.4 @vitest/coverage-v8@2.1.4 jsdom \
      @testing-library/react@16.0.1 @testing-library/user-event@14.5.2 @testing-library/jest-dom \
      msw@2.4.11 @playwright/test@1.48.2 openapi-typescript@7.4.2 \
      eslint@9 typescript-eslint eslint-plugin-react-hooks eslint-plugin-jsx-a11y prettier@3
npx tailwindcss init -p
```
`package.json` scripts: `"gen:api": "openapi-typescript ../../specs/contracts/openapi/<name>.yaml -o src/api/types/<name>.ts"` (one per contract), `"test": "vitest run --coverage"`, `"lint": "eslint ."`, `"typecheck": "tsc --noEmit"`, `"e2e": "playwright test"`.
`vite.config.ts`: `server: { port: 5173 /* 5174 admin */, proxy: { '/api': 'http://localhost:8080' } }`, `test: { environment: 'jsdom', coverage: { thresholds: { lines: 70 } } }`.

## Layout
| Path | Contents |
|---|---|
| `src/api/client.ts` | single axios instance (`/api`), auth + refresh interceptors, `X-Correlation-Id` |
| `src/api/types/` | **generated** — never edit; re-run `npm run gen:api` after contract changes |
| `src/api/<domain>.ts` | typed functions + `useQuery`/`useMutation` hooks |
| `src/auth/` | `AuthProvider`, `tokenStore`, `RequireAuth` guard |
| `src/features/<feature>/` | pages, forms, zod schemas |
| `src/components/` | Button, Field, Money, DataTable, ErrorBanner |
| `src/lib/` | `money.ts`, `dates.ts`, `errors.ts` (code → message) |
| `src/test/` | MSW handlers, `renderWithProviders` |
| `e2e/` | Playwright (customer-portal `buy-flow.spec.ts`) |

## Core patterns

**Token store (BR-3)** — access in memory, refresh in sessionStorage only:
```ts
let accessToken: string | null = null;
export const tokenStore = {
  get access() { return accessToken; },
  set(access: string, refresh: string) { accessToken = access; sessionStorage.setItem('refreshToken', refresh); },
  get refresh() { return sessionStorage.getItem('refreshToken'); },
  clear() { accessToken = null; sessionStorage.removeItem('refreshToken'); },
};
```

**API client with single-flight refresh**:
```ts
export const api = axios.create({ baseURL: import.meta.env.VITE_API_BASE_URL ?? '/api' });
api.interceptors.request.use((cfg) => {
  cfg.headers['X-Correlation-Id'] = crypto.randomUUID();
  if (tokenStore.access) cfg.headers.Authorization = `Bearer ${tokenStore.access}`;
  return cfg;
});
let refreshing: Promise<string> | null = null;
api.interceptors.response.use(undefined, async (err: AxiosError) => {
  const original = err.config as InternalAxiosRequestConfig & { _retried?: boolean };
  if (err.response?.status !== 401 || original._retried || !tokenStore.refresh) throw err;
  original._retried = true;
  refreshing ??= axios.post('/api/auth/refresh', { refreshToken: tokenStore.refresh })
    .then(({ data }) => { tokenStore.set(data.accessToken, data.refreshToken); return data.accessToken; })
    .catch((e) => { tokenStore.clear(); window.location.assign(`/login?next=${encodeURIComponent(location.pathname)}`); throw e; })
    .finally(() => { refreshing = null; });
  original.headers.Authorization = `Bearer ${await refreshing}`;
  return api(original);
});
```

**Route guard (BR-4)** — UX only; backend is the authority:
```tsx
export function RequireAuth({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { user } = useAuth();
  const location = useLocation();
  if (!user) return <Navigate to={`/login?next=${encodeURIComponent(location.pathname)}`} replace />;
  if (!roles.includes(user.role)) return <AccessDenied />;
  return <>{children}</>;
}
// { path: '/products/new', element: <RequireAuth roles={['ADMIN']}><NewProductPage/></RequireAuth> }
```

**TanStack Query hook**:
```ts
type Policy = components['schemas']['Policy'];
export const usePolicy = (id: string, opts?: { pollUntilActive?: boolean }) =>
  useQuery({
    queryKey: ['policy', id],
    queryFn: async () => (await api.get<Policy>(`/policies/${id}`)).data,
    refetchInterval: (q) => opts?.pollUntilActive && q.state.data?.status !== 'ACTIVE' ? 2000 : false, // BR-8
  });

export const usePay = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ key, body }: { key: string; body: PaymentRequest }) =>
      api.post<Payment>('/payments', body, { headers: { 'Idempotency-Key': key } }).then((r) => r.data),
    onSuccess: (p) => { qc.invalidateQueries({ queryKey: ['policy', p.policyId] }); qc.invalidateQueries({ queryKey: ['policies'] }); },
  });
};
```
Pay page: create the key once per attempt (`useState(() => crypto.randomUUID())`), regenerate only after a FAILED result; disable the button while `isPending` (BR-7). Only two token options: `tok_mock_success` / `tok_mock_fail` (BR-6).

**Form validation (BR-9)** — mirror the contract, map server `details`:
```ts
const signupSchema = z.object({
  email: z.string().email(),
  password: z.string().min(10).regex(/[A-Z]/).regex(/[a-z]/).regex(/\d/),
  fullName: z.string().min(2).max(100),
  phone: z.string().regex(/^\+[1-9]\d{7,14}$/).optional().or(z.literal('')),
  dateOfBirth: z.string().date(),
});
const form = useForm<z.infer<typeof signupSchema>>({ resolver: zodResolver(signupSchema) });
const onError = (e: AxiosError<ApiError>) =>
  e.response?.data.details?.forEach((d) => form.setError(d.field as any, { message: d.issue }));
```

**Money (BR-1)**: `formatInr(paise) = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(paise / 100)` — display only, never compute premiums.

## Recipe: add a page
1. Confirm the route and its API calls are in `frontend/spec.md` page tables (add there first if new).
2. If the contract changed: `npm run gen:api`.
3. Add typed hook(s) in `src/api/<domain>.ts`.
4. Build the page in `src/features/<feature>/`, form schema with zod; errors via `ErrorBanner` showing `correlationId` (BR-10).
5. Register the route wrapped in `RequireAuth` with the right roles.
6. Tests: RTL + MSW happy path, main error codes, guard behaviour.
7. Tick `specs/services/frontend/tasks.md`.

## Recipe: add a test
```tsx
it('sends one payment on double click', async () => {
  const calls: string[] = [];
  server.use(http.post('/api/payments', ({ request }) => {
    calls.push(request.headers.get('Idempotency-Key')!);
    return HttpResponse.json(paymentFixture({ status: 'SUCCEEDED' }), { status: 201 });
  }));
  renderWithProviders(<PayPage />, { route: '/pay/p1', user: customer });
  const pay = await screen.findByRole('button', { name: /pay/i });
  await userEvent.dblClick(pay);
  await waitFor(() => expect(calls).toHaveLength(1));
});
```
E2E (`e2e/buy-flow.spec.ts`) runs against `docker compose up`: browse → quote → signup → buy → pay "Test success" → policy `ACTIVE` with number and PDF link.

## Before finishing
- [ ] Tokens never in localStorage/cookies/URLs/logs; no `dangerouslySetInnerHTML`
- [ ] All calls through `api` client with `/api` base; types from generated files
- [ ] Guards per role; AGENT can't see ADMIN screens; CUSTOMER refused in admin-portal
- [ ] Money displayed from server values only
- [ ] `npm run typecheck`, `npm run lint`, `npm test` (≥ 70% lines) pass
- [ ] `tasks.md` ticked
