import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KycSamples } from '../components/KycSamples';
import { DEFAULT_FILTERS, filterProducts, Products } from './Coverage';
import { Finder, finderBody } from './Finder';

const fetchMock = vi.fn();
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
beforeEach(() => { fetchMock.mockReset(); vi.stubGlobal('fetch', fetchMock); });
afterEach(() => vi.unstubAllGlobals());

const PRODUCTS = [
  { id: 'h1', type: 'HEALTH', name: 'Health Secure', description: 'Individual hospital cover', startingPremium: 415_185, planCount: 2 },
  { id: 'h2', type: 'HEALTH', name: 'Family Floater Care', description: 'Maternity and newborn cover', startingPremium: 1_250_000, planCount: 2 },
  { id: 'm1', type: 'MOTOR', name: 'EV Drive Cover', description: 'Battery cover for electric cars', startingPremium: 2_100_000, planCount: 1 },
  { id: 'l1', type: 'LIFE', name: 'Life Term', description: 'Pure term cover', startingPremium: 354_000, planCount: 2 },
];

describe('product filters', () => {
  it('filters by category, text and budget, and sorts', () => {
    expect(filterProducts(PRODUCTS, { ...DEFAULT_FILTERS, type: 'HEALTH' }).map((p) => p.id)).toEqual(['h1', 'h2']);
    expect(filterProducts(PRODUCTS, { ...DEFAULT_FILTERS, search: 'maternity' }).map((p) => p.id)).toEqual(['h2']);
    expect(filterProducts(PRODUCTS, { ...DEFAULT_FILTERS, maxPremium: 500_000 }).map((p) => p.id)).toEqual(['l1', 'h1']);
    expect(filterProducts(PRODUCTS, { ...DEFAULT_FILTERS, sort: 'price-desc' })[0].id).toBe('m1');
    expect(filterProducts(PRODUCTS, { ...DEFAULT_FILTERS, sort: 'name' })[0].name).toBe('EV Drive Cover');
  });

  it('chips, search and clear work on the page', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><Products token="tok" products={PRODUCTS} kycStatus="VERIFIED" onQuote={vi.fn()} onError={vi.fn()} /></MemoryRouter>);
    expect(screen.getByText('4 of 4 products')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Motor/ }));
    expect(screen.getByText('1 of 4 products')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'EV Drive Cover' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Clear' }));
    await user.type(screen.getByLabelText('Search products'), 'zzz');
    expect(screen.getByText('No products match these filters.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Find my policy with AI/ })).toHaveAttribute('href', '/finder');
  });
});

describe('policy finder', () => {
  it('builds the request in paise and omits empty fields', () => {
    const form = new FormData();
    form.set('productType', 'HEALTH'); form.set('age', '34'); form.set('familyMembers', '4'); form.set('children', '2');
    form.set('annualIncome', '1200000'); form.set('annualBudget', ''); form.set('vehicle', 'NONE');
    form.set('hasEmployerCover', 'on'); form.set('notes', '  baby next year ');
    expect(finderBody(form, ['MATERNITY'])).toEqual({
      productType: 'HEALTH', age: 34, familyMembers: 4, children: 2, annualIncome: 120_000_000, vehicle: 'NONE',
      vehicleAgeYears: 0, preExistingConditions: false, hasEmployerCover: true, goals: ['MATERNITY'], notes: 'baby next year',
    });
  });

  it('shows ranked recommendations with reasons, watch-outs and the KYC hint', async () => {
    const user = userEvent.setup();
    fetchMock.mockResolvedValueOnce(json({ status: 'VERIFIED', dateOfBirth: '1990-03-14' }));
    render(<MemoryRouter><Finder token="tok" onQuote={vi.fn()} onError={vi.fn()} /></MemoryRouter>);
    await screen.findByDisplayValue(String(new Date().getFullYear() - 1990 - (new Date() < new Date(new Date().getFullYear(), 2, 14) ? 1 : 0)));
    await user.click(screen.getByRole('button', { name: 'Maternity' }));
    fetchMock.mockResolvedValueOnce(json({
      blocked: false, summary: 'Family Floater fits best.', considered: 6, model: 'gpt-4.1-mini', guardrails: [],
      questionsToConsider: ['Planning a baby soon?'],
      recommendations: [{
        productId: 'h2', productName: 'Family Floater Care', productType: 'HEALTH', planId: 'p2', planName: 'Family Plus',
        suggestedSumInsured: 250_000_000, sumInsuredOptions: [100_000_000, 250_000_000], startingPremium: 1_250_000, fit: 'HIGH',
        reasons: ['Maternity and newborn cover'], watchOuts: ['Cosmetic surgery excluded'],
        eligibility: { eligible: false, reasons: ['Cover above ₹1,00,000 needs verified KYC'] },
      }],
    }));
    await user.click(screen.getByRole('button', { name: /Recommend plans/ }));
    const card = (await screen.findByRole('heading', { name: 'Family Floater Care' })).closest('article') as HTMLElement;
    expect(within(card).getByText('Strong match')).toBeInTheDocument();
    expect(within(card).getByText('Maternity and newborn cover')).toBeInTheDocument();
    expect(within(card).getByText('Cosmetic surgery excluded')).toBeInTheDocument();
    expect(within(card).getByText(/needs verified KYC/)).toBeInTheDocument();
    expect(screen.getByText('Planning a baby soon?')).toBeInTheDocument();
    const body = JSON.parse(fetchMock.mock.calls[1][1].body);
    expect(body.goals).toEqual(['HOSPITAL_COVER', 'MATERNITY']);
    expect(fetchMock.mock.calls[1][0]).toMatch(/\/assistant\/recommendations$/);
  });
});

describe('KYC samples', () => {
  it('lists fictitious personas and download links', async () => {
    fetchMock.mockResolvedValueOnce(json({
      note: 'Synthetic data.', negatives: [{ file: 'negative-pan-specimen.pdf', use: 'Ravi', expect: 'fails' }],
      personas: [{ persona: 'Ravi Kumar', login: 'ravi@example.local', dateOfBirth: '1992-11-02', annualIncomeRupees: 1450000,
        ids: { PAN: 'BQXPK4821M' }, files: { PAN: 'ravi-pan.pdf' } }],
    }));
    render(<KycSamples />);
    expect(await screen.findByText('Ravi Kumar')).toBeInTheDocument();
    expect(screen.getByText('BQXPK4821M')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'PAN (PDF)' })).toHaveAttribute('href', '/kyc-samples/ravi-pan.pdf');
  });
});
