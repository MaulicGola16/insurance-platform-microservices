import { useState } from 'react';
import { downloadFile } from './files';
import './admin-views.css';

// Read-only tables for catalog, policies, payments and notifications (data already loaded by App).
export type Product = { id: string; code: string; type: string; name: string; active: boolean; planCount: number; startingPremium: number };
export type Policy = {
  id: string; policyNumber: string | null; customerId: string; productType: string; planName: string; sumInsured: number;
  premiumAmount: number; termMonths: number; startDate: string | null; endDate: string | null; status: string; documentUrl: string | null;
};
export type Payment = { id: string; policyId: string; amount: number; method: string; status: string; refundedAmount: number; failureReason: string | null; createdAt: string };
export type Notification = { id: string; channel: string; template: string; to: string; subject: string | null; status: string; attempts: number; createdAt: string };

export function rupees(paise?: number | null) {
  if (paise == null) return '—';
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(paise / 100);
}

export function shortId(id?: string | null) {
  return id ? id.slice(0, 8) : '—';
}

export function date(value?: string | null) {
  return value ? new Date(value).toLocaleDateString() : '—';
}

/** Recipients are personal data: show only enough to recognise them. */
export function maskRecipient(to?: string | null) {
  if (!to) return '—';
  const at = to.indexOf('@');
  if (at > 0) return `${to[0]}•••${to.slice(at)}`;
  return to.length > 4 ? `•••${to.slice(-4)}` : '••••';
}

export function statusClass(status: string) {
  if (['ACTIVE', 'SUCCEEDED', 'SENT', 'APPROVED', 'PAID'].includes(status)) return 'status-approved';
  if (['FAILED', 'CANCELLED', 'REJECTED', 'EXPIRED', 'REFUNDED'].includes(status)) return 'status-rejected';
  return 'status-open';
}

const label = (code?: string | null) => (code ? code.toLowerCase().replace(/_/g, ' ') : '—');
const Status = ({ value }: { value: string }) => <span className={`pill ${statusClass(value)}`}>{label(value)}</span>;

function Empty({ what }: { what: string }) {
  return <p className="muted">No {what} yet.</p>;
}

export function ProductsTable({ items }: { items: Product[] }) {
  if (!items.length) return <Empty what="products" />;
  return (
    <div className="table-scroll"><table className="data-table">
      <thead><tr><th scope="col">Product</th><th scope="col">Code</th><th scope="col">Type</th><th scope="col">Plans</th><th scope="col">From</th><th scope="col">Status</th></tr></thead>
      <tbody>{items.map((p) => (
        <tr key={p.id}><td><b>{p.name}</b></td><td><code>{p.code}</code></td><td className="cap">{label(p.type)}</td><td>{p.planCount}</td><td>{rupees(p.startingPremium)}</td><td><Status value={p.active ? 'ACTIVE' : 'INACTIVE'} /></td></tr>
      ))}</tbody>
    </table></div>
  );
}

type PoliciesProps = { items: Policy[]; apiBase: string; token: string };

export function PoliciesTable({ items, apiBase, token }: PoliciesProps) {
  const [error, setError] = useState('');
  if (!items.length) return <Empty what="policies" />;

  async function download(p: Policy) {
    setError('');
    try {
      await downloadFile(`${apiBase}/policies/${p.id}/document`, token, `${p.policyNumber || 'policy'}.pdf`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Download failed');
    }
  }

  return (
    <>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="table-scroll"><table className="data-table">
        <thead><tr><th scope="col">Policy</th><th scope="col">Product</th><th scope="col">Customer</th><th scope="col">Sum insured</th><th scope="col">Premium</th><th scope="col">Period</th><th scope="col">Status</th><th scope="col"><span className="visually-hidden">Document</span></th></tr></thead>
        <tbody>{items.map((p) => (
          <tr key={p.id}>
            <td><b>{p.policyNumber || 'Not issued'}</b><small className="muted block">{p.termMonths} months</small></td>
            <td className="cap">{label(p.productType)} · {p.planName}</td>
            <td><code title={p.customerId}>{shortId(p.customerId)}</code></td>
            <td>{rupees(p.sumInsured)}</td>
            <td>{rupees(p.premiumAmount)}</td>
            <td>{date(p.startDate)} – {date(p.endDate)}</td>
            <td><Status value={p.status} /></td>
            <td className="actions">{p.documentUrl && <button type="button" className="secondary" onClick={() => void download(p)} aria-label={`Download ${p.policyNumber} PDF`}>PDF</button>}</td>
          </tr>
        ))}</tbody>
      </table></div>
    </>
  );
}

export function PaymentsTable({ items }: { items: Payment[] }) {
  if (!items.length) return <Empty what="payments" />;
  return (
    <div className="table-scroll"><table className="data-table">
      <thead><tr><th scope="col">Payment</th><th scope="col">Policy</th><th scope="col">Method</th><th scope="col">Amount</th><th scope="col">Refunded</th><th scope="col">Date</th><th scope="col">Status</th></tr></thead>
      <tbody>{items.map((p) => (
        <tr key={p.id}>
          <td><code title={p.id}>{shortId(p.id)}</code></td>
          <td><code title={p.policyId}>{shortId(p.policyId)}</code></td>
          <td>{p.method}</td>
          <td>{rupees(p.amount)}</td>
          <td>{p.refundedAmount ? rupees(p.refundedAmount) : '—'}</td>
          <td>{date(p.createdAt)}</td>
          <td><Status value={p.status} />{p.failureReason && <small className="muted block">{p.failureReason}</small>}</td>
        </tr>
      ))}</tbody>
    </table></div>
  );
}

export function NotificationsTable({ items }: { items: Notification[] }) {
  if (!items.length) return <Empty what="notifications" />;
  return (
    <div className="table-scroll"><table className="data-table">
      <thead><tr><th scope="col">Template</th><th scope="col">Channel</th><th scope="col">Recipient</th><th scope="col">Attempts</th><th scope="col">Created</th><th scope="col">Status</th></tr></thead>
      <tbody>{items.map((n) => (
        <tr key={n.id}>
          <td className="cap"><b>{label(n.template)}</b>{n.subject && <small className="muted block">{n.subject}</small>}</td>
          <td>{n.channel}</td>
          <td>{maskRecipient(n.to)}</td>
          <td>{n.attempts}</td>
          <td>{date(n.createdAt)}</td>
          <td><Status value={n.status} /></td>
        </tr>
      ))}</tbody>
    </table></div>
  );
}
