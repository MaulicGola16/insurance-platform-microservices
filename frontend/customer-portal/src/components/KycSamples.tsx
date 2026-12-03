import { useEffect, useState } from 'react';

// Fictitious KYC documents for trying the verification flow (scripts/generate-kyc-samples.py). Served from
// /kyc-samples by the portal. Hidden when VITE_SHOW_KYC_SAMPLES=false (e.g. a production build).
type Persona = {
  persona: string; login: string; dateOfBirth: string; annualIncomeRupees: number;
  ids: Record<string, string>; files: Record<string, string>;
};
type Manifest = { note: string; personas: Persona[]; negatives: { file: string; use: string; expect: string }[] };

const DOC_LABEL: Record<string, string> = {
  PAN: 'PAN (PDF)', PAN_IMAGE: 'PAN (image)', AADHAAR: 'Aadhaar', PASSPORT: 'Passport', DRIVING_LICENCE: 'Driving licence',
  VOTER_ID: 'Voter ID', INCOME_PROOF: 'Form 16', ADDRESS_PROOF: 'Electricity bill',
};

export const SAMPLES_ENABLED = import.meta.env.VITE_SHOW_KYC_SAMPLES !== 'false';

export function KycSamples({ base = '/kyc-samples' }: { base?: string }) {
  const [manifest, setManifest] = useState<Manifest | null>(null);
  useEffect(() => {
    if (!SAMPLES_ENABLED) return;
    void fetch(`${base}/manifest.json`).then((r) => (r.ok ? r.json() : null)).then(setManifest).catch(() => undefined);
  }, [base]);
  if (!SAMPLES_ENABLED || !manifest) return null;
  return (
    <details className="kyc-samples">
      <summary>Test documents (fictitious) for trying KYC</summary>
      <p className="muted-text">{manifest.note} Enter the details exactly as listed, upload the matching files, then submit.</p>
      {manifest.personas.map((p) => (
        <div key={p.persona} className="sample-persona">
          <b>{p.persona}</b> <small className="muted-text">{p.login} · born {p.dateOfBirth} · income ₹{p.annualIncomeRupees.toLocaleString('en-IN')}</small>
          <div className="sample-ids">{Object.entries(p.ids).map(([type, value]) => <span key={type}>{type.replace('_', ' ').toLowerCase()}: <code>{value}</code></span>)}</div>
          <div className="sample-files">{Object.entries(p.files).map(([type, file]) => (
            <a key={file} href={`${base}/${file}`} download>{DOC_LABEL[type] || type}</a>
          ))}</div>
        </div>
      ))}
      <div className="sample-persona">
        <b>Negative samples</b> <small className="muted-text">should be caught by the checks</small>
        <div className="sample-files">{manifest.negatives.map((n) => <a key={n.file} href={`${base}/${n.file}`} download title={`Use with ${n.use}: ${n.expect}`}>{n.file.replace('negative-', '').replace('.pdf', '')}</a>)}</div>
      </div>
    </details>
  );
}
