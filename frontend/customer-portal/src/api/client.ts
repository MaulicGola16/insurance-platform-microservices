// Shared API client for the customer portal (all calls go through the gateway).
export const API: string = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8080/api';

export type User = { id: string; email: string; fullName: string; role: string };
export type Product = { id?: string; code?: string; name?: string; description?: string; type?: string; startingPremium?: number; planCount?: number; plans?: Plan[] };
export type Plan = { planId?: string; name?: string; description?: string; sumInsuredOptions?: number[]; termOptionsMonths?: number[] };
export type Quote = { id: string; planName: string; status: string; currency: string; totalPremium: number; productType?: string; inputs?: { sumInsured?: number; age?: number } };
export type Policy = {
  id: string; policyNumber?: string | null; status: string; premiumAmount?: number; premiumTotal?: number;
  documentUrl?: string | null; planName?: string; productType?: string; sumInsured?: number; startDate?: string | null;
  endDate?: string | null; paymentDueBy?: string | null;
};
export type Payment = { id: string; status: string; amount: number; method: string; policyId?: string; failureReason?: string | null; createdAt?: string };
export type Notification = { id: string; subject?: string; status: string; channel: string; createdAt?: string };
export type Claim = { id: string; claimNumber: string; status: string; claimedAmount: number; approvedAmount?: number | null; incidentDate?: string; createdAt?: string; description?: string; decisionReason?: string | null };

/** The saved access token expired or was revoked: the user has to sign in again. */
export class SessionExpired extends Error {
  constructor() {
    super('Your session has expired. Please sign in again.');
  }
}

// Server codes shown in plain words (kyc gate on claims, eligibility on purchase: ADR-0008)
export const FRIENDLY_ERRORS: Record<string, string> = {
  KYC_NOT_VERIFIED: 'Please complete KYC verification (Profile & KYC) before filing a claim.',
  KYC_SERVICE_UNAVAILABLE: 'Identity checks are temporarily unavailable. Please try again shortly.',
};

export async function api<T>(path: string, token?: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers },
  });
  if (!response.ok) {
    if (response.status === 401 && token) throw new SessionExpired();
    const body = await response.json().catch(() => ({ message: response.statusText }));
    const code = typeof body.detail === 'string' ? body.detail : body.code;
    throw new Error(FRIENDLY_ERRORS[code] || body.message || (typeof body.detail === 'string' ? body.detail : '') || 'Request failed');
  }
  return response.status === 204 ? null as T : await response.json() as T;
}

/** Cover above this needs verified KYC (ADR-0008); the server is authoritative, this is only a hint. */
export const KYC_FREE_LIMIT_PAISE = 10_000_000;

export function rupees(paise = 0, fraction = false) {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency', currency: 'INR', maximumFractionDigits: fraction ? 2 : 0, minimumFractionDigits: fraction ? 2 : 0,
  }).format(paise / 100);
}

export function shortDate(value?: string | null) {
  return value ? new Date(value).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '—';
}

export function label(code?: string | null) {
  return (code || '').toLowerCase().replaceAll('_', ' ');
}

export function statusTone(status: string) {
  if (['ACTIVE', 'SUCCEEDED', 'APPROVED', 'PAID', 'VERIFIED', 'SENT'].includes(status)) return 'good';
  if (['FAILED', 'REJECTED', 'CANCELLED', 'EXPIRED'].includes(status)) return 'bad';
  return 'wait';
}
