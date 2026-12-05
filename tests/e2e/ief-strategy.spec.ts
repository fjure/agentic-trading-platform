import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const API = '/api/v1/experience/strategies';
const ID = 'ema-cross-v1';
const DETAIL = '/strategies/' + ID + '?version=1';
const AT = '2026-10-12T14:45:05Z';
const REPORT = 'report-a';
const BATCH = 'batch-a';
const ELIGIBILITY = 'eligibility-a';
const SOURCE = { context: 'FAKE', namespace: 'fake' };
const EVIDENCE = {
  resultId: 'result-a', resultVersion: 4, reportId: REPORT, batchId: BATCH,
  candidateId: 'b'.repeat(64), candidateRole: 'SEARCH', instrument: 'SPY', researchMode: 'STRICT_PIT',
  researchRole: 'WALK_FORWARD_OOS', startAt: '2026-08-03T14:00:00Z', endAt: '2026-08-21T20:00:00Z',
  completedAt: AT, datasetRevision: 'c'.repeat(64), phaseRevision: 'd'.repeat(64), feeUsd: '0.20',
  slippageBps: '2', status: 'COMPLETE', comparisonKey: 'e'.repeat(64), netReturn: '-0.015',
  maxDrawdown: '0.025', reasonCodes: [], limitations: ['DIVIDENDS_EXCLUDED', 'FEW_POSITION_ENTRIES'],
};
const SECOND = { ...EVIDENCE, resultId: 'result-b', reportId: 'report-b', batchId: 'batch-b', netReturn: '0.05' };
const INCOMPATIBLE = { ...EVIDENCE, resultId: 'result-c', reportId: 'report-c', feeUsd: '1', comparisonKey: 'f'.repeat(64) };
const BLOCKED = {
  ...EVIDENCE, resultId: 'result-d', reportId: null, status: 'BLOCKED',
  comparisonKey: null, netReturn: null, maxDrawdown: null, reasonCodes: ['DATASET_UNAVAILABLE'],
};
const STRATEGY = {
  schemaVersion: '1', strategyId: ID, version: 1, title: 'EMA-Kreuzung',
  explanation: 'Eine schnelle und eine langsame gleitende Linie bestimmen den Trend.',
  assumptions: ['Spot-Historie'], limitations: ['DIVIDENDS_EXCLUDED'],
  instrumentReferences: ['SPY', 'QQQ'], dataRequirements: ['15 Minuten, IEX, raw'],
  resultReferences: [], paperEligibility: null, reasonCodes: [], allowedActions: [],
  researchStatus: 'AVAILABLE', observedAt: AT, registryRevision: 'a'.repeat(64), evidenceAvailability: 'AVAILABLE',
  historicalEvidence: [EVIDENCE, SECOND, INCOMPATIBLE, BLOCKED],
};

function observe(page: Page) {
  const calls: string[] = [];
  const writes: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith('/api/')) return;
    if (url.pathname.startsWith(API)) calls.push(url.pathname + url.search);
    if (request.method() !== 'GET') writes.push(url.pathname);
  });
  return { calls, writes };
}

test('reads the catalog, filters without requests, and distinguishes no hits from an offline catalog', async ({ page }) => {
  const { calls, writes } = observe(page);
  let online = true;
  await page.route('**' + API + '?*', route => online ? route.fulfill({
    json: {
      schemaVersion: '1', observedAt: AT, snapshotId: 'catalog-a', contextReference: SOURCE, nextCursor: null,
      items: [{ ...STRATEGY, historicalEvidence: [] }],
    },
  }) : route.fulfill({ status: 503 }));
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto('/strategies');
  await expect(page.getByRole('heading', { name: 'Strategien entdecken' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'EMA-Kreuzung' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  await page.getByText('Strategien filtern').click();
  await page.getByLabel('Suche nach Strategie').fill('RSI');
  await expect(page.getByText(/keine Treffer/)).toBeVisible();
  expect(calls).toHaveLength(1);
  await page.getByRole('button', { name: 'Filter zurücksetzen' }).click();
  await expect(page.getByRole('link', { name: 'Strategie verstehen: EMA-Kreuzung' })).toHaveAttribute('href', DETAIL);
  online = false;
  await page.reload();
  await expect(page.getByRole('alert')).toContainText('lokale Verbindung');
  await expect(page.getByText(/keine Treffer/)).toHaveCount(0);
  expect(writes).toEqual([]);
});

test('shows exact historical phases and costs, and compares only matching server evidence', async ({ page }) => {
  const { calls, writes } = observe(page);
  await page.route('**' + API + '/' + ID + '/versions/1', route => route.fulfill({ json: STRATEGY }));
  await page.goto(DETAIL);
  await expect(page.getByRole('heading', { name: 'EMA-Kreuzung' })).toBeVisible();
  await page.getByText('Zwei Ergebnisse vergleichen').click();
  await page.getByLabel('Erstes Ergebnis').selectOption(EVIDENCE.resultId);
  await page.getByLabel('Zweites Ergebnis').selectOption(SECOND.resultId);
  const comparison = page.getByRole('group', { name: 'Vergleichbare Ergebnisse' });
  await expect(comparison).toBeVisible();
  await expect(comparison.getByText('-0.015', { exact: true })).toBeVisible();
  await expect(comparison.getByText('0.05', { exact: true })).toBeVisible();
  await expect(comparison.getByText('0.20 USD', { exact: true }).first()).toBeVisible();
  await expect(comparison.getByText('Die Strategie eröffnete nur wenige Positionen.').first()).toBeVisible();
  await page.getByLabel('Zweites Ergebnis').selectOption(INCOMPATIBLE.resultId);
  await expect(page.getByText(/Unterschiede: Kostenannahmen/)).toBeVisible();
  await expect(comparison).toHaveCount(0);
  await page.getByText(/Test außerhalb des Trainings · SPY · Blockiert/).click();
  await expect(page.getByText('DATASET_UNAVAILABLE')).toBeVisible();
  expect(calls).toHaveLength(1);
  expect(writes).toEqual([]);
});

test('prepares an exact strategy and instrument link without an experiment or fallback strategy', async ({ page }) => {
  const { writes } = observe(page);
  await page.route('**' + API + '/**', route => route.fulfill({ json: STRATEGY }));
  await page.goto(DETAIL);
  await expect(page.getByRole('link', { name: 'Research-Experiment entwerfen' })).toHaveCount(0);
  await page.getByLabel('Instrument für den Entwurf').selectOption('QQQ');
  const bound = page.getByRole('link', { name: 'Research-Experiment entwerfen' });
  await expect(bound).toHaveAttribute('href', '/operations?quantStrategy=ema-cross-v1&quantStrategyVersion=1&quantInstrument=QQQ');
  await expect(page.getByRole('link', { name: 'Eigene Research-Frage klären' })).toHaveAttribute('href', '/operations?researchCompose=1');
  expect(writes).toEqual([]);
  await page.goto('/operations?quantStrategy=unknown&quantStrategyVersion=1&quantInstrument=QQQ');
  await expect(page.getByRole('alert')).toContainText('eindeutige Strategieversion');
  expect(writes).toEqual([]);
});

test('checks selected evidence explicitly and carries only validated Paper references', async ({ page }) => {
  const { calls, writes } = observe(page);
  let currentProof = ELIGIBILITY;
  let reference = REPORT;
  const snapshot = JSON.parse(readFileSync('contracts/examples/v1/paper-snapshot.valid.json', 'utf8'));
  snapshot.status.accountGeneration = 2;
  snapshot.profile.accountGeneration = 2;
  snapshot.profile.policyVersion = 3;
  await page.route('**/api/v1/paper/snapshot', route => route.fulfill({ json: snapshot }));
  await page.route('**' + API + '/' + ID + '/versions/1*', route => {
    const url = new URL(route.request().url());
    if (!url.search) return route.fulfill({ json: STRATEGY });
    expect(url.searchParams.get('instrument')).toBe(EVIDENCE.instrument);
    expect(url.searchParams.get('evidenceId')).toBe(EVIDENCE.resultId);
    return route.fulfill({ json: {
      ...STRATEGY,
      paperCheck: { status: 'ELIGIBLE', instrument: 'SPY', checkedAt: AT, reasonCodes: [] },
      paperEligibility: { status: 'ELIGIBLE', instrument: 'SPY', eligibilityId: currentProof, revision: 3,
        checkedAt: AT, validUntil: new Date(Date.now() + 600000).toISOString(),
        accountGeneration: 2, policyVersion: 3,
        dataReferences: [{ kind: 'REPORT', id: reference, version: 4 }], approvalReferences: [], reasonCodes: [] },
    } });
  });
  await page.goto(DETAIL);
  await page.getByLabel('Instrument für Paper').selectOption('SPY');
  await page.getByLabel('Historischer Bericht').selectOption(EVIDENCE.resultId);
  expect(calls).toHaveLength(1);
  const handoff = page.getByRole('link', { name: 'Zur manuellen Paper-Vorbereitung' });
  await expect(handoff).toHaveCount(0);
  reference = 'unrelated-report';
  await page.getByRole('button', { name: 'Aktuelle Paper-Eignung prüfen' }).click();
  await expect(page.getByText(/Übergang bleibt gesperrt/)).toBeVisible();
  await expect(handoff).toHaveCount(0);
  reference = REPORT;
  await page.getByRole('button', { name: 'Aktuelle Paper-Eignung prüfen' }).click();
  await expect(handoff).toBeVisible();
  const url = new URL((await handoff.getAttribute('href'))!, 'http://localhost');
  expect(Object.fromEntries(url.searchParams)).toEqual({
    context: 'ALPACA_PAPER', strategyId: ID, version: '1', instrument: 'SPY', evidenceId: 'result-a',
    evidenceVersion: '4', reportId: REPORT, eligibilityId: ELIGIBILITY, eligibilityRevision: '3',
  });
  await handoff.click();
  await expect(page.getByText(/wurden bestätigt/)).toBeVisible();
  await expect(page.getByLabel('Limitpreis in USD')).toHaveValue('');
  await expect(page.getByText(/Klickbarer Prototyp/)).toHaveCount(0);
  currentProof = 'eligibility-current';
  await page.reload();
  await expect(page.getByRole('alert')).toContainText('bleibt gesperrt');
  await expect(page.getByRole('link', { name: 'Zur Strategie zurück' })).toBeVisible();
  expect(writes).toEqual([]);
});

test('a stripped real Paper link stays blocked and separate from the synthetic workbench', async ({ page }) => {
  const { calls, writes } = observe(page);
  await page.goto('/paper/orders/new?context=ALPACA_PAPER');
  await expect(page.getByRole('alert')).toContainText('keine gültige Strategie-, Versions- oder Quellenbindung');
  await expect(page.getByText(/Klickbarer Prototyp/)).toHaveCount(0);
  await page.goto('/paper/orders/new');
  await expect(page.getByRole('alert')).toContainText('bleibt gesperrt');
  await expect(page.getByText(/Klickbarer Prototyp/)).toHaveCount(0);
  await page.goto('/prototype/paper/orders/new');
  await expect(page.getByText(/Klickbarer Prototyp/)).toBeVisible();
  expect(calls).toEqual([]);
  expect(writes).toEqual([]);
});


test('the established Quant form opens at the exact research seed without saving or starting', async ({ page }) => {
  await page.request.post('/__test/reset');
  await page.route('**/api/v1/research/sources', route => route.fulfill({ json: {
    observedAt: AT, incomplete: false, items: [{ kind: 'BAR', instruments: [
      { instrumentId: '913e7870-f5b3-4f69-9892-99a0c41ef033', baseUnit: 'QQQ', currency: 'USD' },
    ] }],
  } }));
  await page.route('**/api/v1/research/strategies', route => route.fulfill({
    json: JSON.parse(readFileSync('contracts/examples/v1/quant-lab-strategy-catalog.valid.json', 'utf8')),
  }));
  await page.route('**/api/v1/research/experiments?*', route => route.fulfill({ json: { items: [], nextCursor: null } }));
  const { writes } = observe(page);
  await page.goto('/operations?quantStrategy=ema-cross-v1&quantStrategyVersion=1&quantInstrument=QQQ');
  await page.getByLabel('Aktivierungscode', { exact: true }).fill('synthetic-local-activation-code-000001');
  await page.getByRole('button', { name: 'Sitzung aktivieren', exact: true }).click();
  const builder = page.locator('atl-quant-lab-builder');
  await expect(builder).toContainText('Strategieübergang ema-cross-v1 · Version 1 · QQQ');
  await expect(builder.getByRole('combobox', { name: 'Instrument', exact: true })).toContainText('QQQ');
  await expect(builder.getByRole('combobox', { name: 'Strategie für Raster 1' })).toContainText('ema-cross-v1');
  await expect(builder.getByLabel('Holdout Start UTC')).toHaveValue('');
  await expect(page.getByRole('button', { name: 'Batch starten' })).toHaveCount(0);
  expect(writes).toEqual(['/api/v1/session']);
});
