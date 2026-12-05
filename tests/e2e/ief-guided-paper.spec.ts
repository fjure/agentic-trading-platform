import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';
import type { PaperLimitPreviewRequestV1, PaperLimitPreviewV1 } from '../../apps/dashboard/src/app/api/generated/control-api';

const API = '/api/v1/paper/';
const ENTRY = '/paper/orders/new?context=ALPACA_PAPER&origin=PORTFOLIO';
const OP = 'c03fac24-2b46-4239-8d01-f15bccc727a1';
const TRACE = '4bf92f3577b34da6a3ce929d0e0e4736';
const PREVIEW_ID = 'guided-preview-1';
const HASH = 'b'.repeat(64);
const example = (name: string) => JSON.parse(readFileSync('contracts/examples/v1/' + name + '.valid.json', 'utf8'));
const now = () => new Date().toISOString();
const expires = () => new Date(Date.now() + 120_000).toISOString();

async function install(page: Page) {
  const snapshot = example('paper-snapshot');
  Object.assign(snapshot.status, { operatingState: 'RUNNING', entryGateOpen: true, blockers: [] });
  const orders = example('paper-order-page');
  const fills = example('paper-fill-page');
  const calls: string[] = [];
  const writes: { path: string; key: string; body: unknown }[] = [];
  let omitResponse = false;
  let previewBlocked = false;
  let staleBasis = false;
  let staleAtCommit = false;
  let tamperedTerms = false;
  let commitKey = '';
  let orderStatus = 'UNKNOWN';
  const orderId: string = orders.items[0].orderId;
  let scriptedReceipt: Promise<void> | null = null;
  let releaseReceipt: (() => void) | null = null;
  function operation() {
    return { operationId: OP, operationType: 'PLACE_LIMIT_ORDER', status: 'SUCCEEDED',
      idempotencyKey: commitKey, acceptedGeneration: 7, acceptedAt: now(), updatedAt: now(), traceId: TRACE, orderId };
  }
  await page.route('**/api/v1/paper/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(API.length);
    calls.push(request.method() + ' ' + path);
    if (request.method() === 'GET') {
      if (path === 'snapshot') return route.fulfill({ json: { ...snapshot, observedAt: now() } });
      if (path === 'order-preview-basis/SPY') return route.fulfill({ json: {
        schemaVersion: '1', context: 'ALPACA_PAPER', symbol: 'SPY', observedAt: now(), availability: 'AVAILABLE',
        reasonCodes: [], basis: { portfolioLedgerVersion: staleBasis ? 3 : 2, marketStateId: 'paper-state-1',
          quoteId: 'paper-quote-1', evidenceHash: 'a'.repeat(64), credentialGeneration: 1, accountGeneration: 1,
          policyVersion: 1, profileVersion: 1, budgetVersion: 1, limitPolicyVersion: 1, riskBudget: '100', validUntil: expires() },
      } });
      if (path === 'operations/' + OP) return route.fulfill({ json: operation() });
      if (path === 'orders') return route.fulfill({ json: {
        ...orders, items: [{ ...orders.items[0], status: orderStatus,
          ...(orderStatus === 'UNKNOWN' ? { filledQuantity: '0', averageFillPrice: null } : {}) }],
      } });
      if (path === 'fills') return route.fulfill({ json: orderStatus === 'UNKNOWN' ? { ...fills, items: [] } : fills });
      if (path === 'traces/' + TRACE) return route.fulfill({ json: example('paper-trace') });
      return route.fulfill({ status: 404, json: { code: 'OPERATION_NOT_FOUND' } });
    }
    const key = request.headers()['idempotency-key'];
    writes.push({ path, key, body: request.postDataJSON() });
    if (path === 'order-previews') {
      const expected = request.postDataJSON() as PaperLimitPreviewRequestV1;
      const terms = tamperedTerms ? { ...expected.terms, quantity: '2' } : expected.terms;
      const metric = (value: string | null, unit: 'USD' | 'QUANTITY' | 'RATIO' = 'USD') => ({
        value, currency: 'USD' as const, unit, methodVersion: 'limit-test-v1',
        availability: value === null ? 'UNAVAILABLE' as const : 'AVAILABLE' as const, asOf: now(),
        reasonCodes: [], sourceReferences: [],
      });
      const preview: PaperLimitPreviewV1 = {
        ...expected, terms, schemaVersion: '1', previewId: PREVIEW_ID, version: 1, requestHash: HASH,
        context: 'ALPACA_PAPER', observedAt: now(), validUntil: terms.expiresAt,
        credentialGeneration: terms.credentialGeneration, accountGeneration: terms.accountGeneration,
        policyVersion: terms.policyVersion, profileVersion: terms.profileVersion, budgetVersion: terms.budgetVersion,
        limitPolicyVersion: terms.limitPolicyVersion, availability: previewBlocked ? 'BLOCKED' : 'AVAILABLE',
        blockers: previewBlocked ? ['RISK_PRECHECK_BLOCKED'] : [],
        riskPrecheck: { status: previewBlocked ? 'BLOCKED' : 'PASSED_NON_BINDING', checkedAt: now(), reasonCodes: [], sourceReferences: [] },
        grossNotional: metric('15.0000'), grossNotionalMeaning: terms.side === 'BUY' ? 'BUY_MAXIMUM_GROSS_COST' : 'SELL_MINIMUM_GROSS_PROCEEDS',
        feeAssumption: metric('0.00'), reserveAssumption: metric('15.0000'), availableCash: metric('99992.5'),
        availableLongQuantity: metric('0.5', 'QUANTITY'), cashImpact: metric('-15.0000'), weightImpact: metric(null, 'RATIO'),
      };
      return route.fulfill({ status: 201, json: preview });
    }
    if (path === 'guided-order-requests') {
      if (scriptedReceipt) await scriptedReceipt;
      if (staleAtCommit) return route.fulfill({ status: 409, json: { code: 'VERSION_CONFLICT' } });
      commitKey = key;
      if (omitResponse) {
        omitResponse = false;
        return route.abort();
      }
      return route.fulfill({ status: 202, json: operation() });
    }
    return route.fulfill({ status: 400, json: { code: 'INVALID_REQUEST' } });
  });
  return {
    calls, writes, omitResponse: () => { omitResponse = true; }, blockPreview: () => { previewBlocked = true; },
    staleBasis: () => { staleBasis = true; }, staleAtCommit: () => { staleAtCommit = true; },
    tamper: () => { tamperedTerms = true; }, fill: () => { orderStatus = 'PARTIALLY_FILLED'; },
    delayReceipt: () => { scriptedReceipt = new Promise(resolve => { releaseReceipt = resolve; }); },
    releaseReceipt: () => releaseReceipt?.(),
  };
}

async function enter(page: Page, side: 'BUY' | 'SELL' = 'BUY') {
  await page.goto(ENTRY);
  await page.getByLabel('Instrument', { exact: true }).selectOption('SPY');
  await page.getByLabel('Richtung', { exact: true }).selectOption(side);
  await page.getByLabel('Stückzahl', { exact: true }).fill('1.000');
  await page.getByLabel('Limitpreis in USD', { exact: true }).fill('15.0000');
}

async function preview(page: Page) {
  await page.getByRole('button', { name: 'Unverbindliche Vorschau prüfen' }).click();
}

async function confirm(page: Page) {
  await page.getByRole('button', { name: 'Zur ausdrücklichen Bestätigung' }).click();
  const submit = page.getByRole('button', { name: 'Paper-LIMIT-Anfrage absenden' });
  await expect(submit).toBeDisabled();
  await page.getByRole('checkbox', { name: 'Ich habe die konkrete Paper-Fassung geprüft.' }).check();
  await expect(submit).toBeEnabled();
  return submit;
}

test('manual terms stay exact, preview needs consent, and ambiguous receipt replays the same request before status', async ({ page }) => {
  const fixture = await install(page);
  await page.setViewportSize({ width: 320, height: 900 });
  await enter(page);
  expect(fixture.writes).toEqual([]);
  await preview(page);
  await expect(page.getByText('15.0000 USD', { exact: true }).first()).toBeVisible();
  expect(fixture.writes.map(write => write.path)).toEqual(['order-previews']);
  expect(fixture.writes[0].body).toMatchObject({
    provenance: { origin: 'PORTFOLIO' },
    terms: { symbol: 'SPY', side: 'BUY', quantity: '1.000', limitPrice: '15.0000', orderType: 'LIMIT', timeInForce: 'DAY', session: 'REGULAR' },
  });
  await page.getByText('Kapazität, Auswirkungen und Datenbelege').click();
  await expect(page.getByText('Erwartete Gewichtsauswirkung')).toBeVisible();
  const submit = await confirm(page);
  fixture.omitResponse();
  fixture.delayReceipt();
  await submit.click();
  await expect(submit).toBeDisabled();
  await expect.poll(() => fixture.writes.filter(write => write.path === 'guided-order-requests').length).toBe(1);
  fixture.releaseReceipt();
  await expect(page.getByRole('heading', { name: 'Antwort zur Bestätigung fehlt' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Unverbindliche Vorschau prüfen' })).toHaveCount(0);
  const savedFields = await page.evaluate(() => Object.keys(JSON.parse(sessionStorage.getItem('atl.guided-paper.pending.v1')!)).sort());
  expect(savedFields).toEqual(['accountGeneration', 'expectedPreviewVersion', 'key', 'previewId', 'requestHash', 'scope']);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Antwort zur Bestätigung fehlt' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Unverbindliche Vorschau prüfen' })).toHaveCount(0);
  expect(fixture.writes).toHaveLength(2);
  await page.getByRole('button', { name: 'Dieselbe Bestätigung erneut prüfen' }).click();
  await expect(page).toHaveURL(new RegExp('/paper/operations/' + OP + '$'));
  expect(fixture.writes[1]).toEqual(fixture.writes[2]);
  expect(await page.evaluate(() => sessionStorage.getItem('atl.guided-paper.pending.v1'))).toBeNull();
  expect(fixture.writes[1].body).toEqual({
    previewId: PREVIEW_ID, expectedPreviewVersion: 1, requestHash: HASH, accountGeneration: 1, confirmation: 'PLACE_PAPER_LIMIT',
  });
  await expect(page.getByRole('heading', { name: 'Brokerstatus ungeklärt' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Paper-Kontoabgleich und bestehende Vorgänge öffnen' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Paper-LIMIT-Anfrage absenden' })).toHaveCount(0);
  fixture.fill();
  await page.reload();
  await expect(page.getByText('Teilweise ausgeführt', { exact: true })).toBeVisible();
  expect(fixture.writes).toHaveLength(3);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('missing strategy references do not fall back, and stale finance is rejected before preview', async ({ page }) => {
  const fixture = await install(page);
  for (const query of ['?context=ALPACA_PAPER', '?context=ALPACA_PAPER&origin=PORTFOLIO&strategyId=partial', '']) {
    await page.goto('/paper/orders/new' + query);
    await expect(page.getByRole('alert')).toContainText('bleibt gesperrt');
    await expect(page.getByLabel('Limitpreis in USD')).toHaveCount(0);
  }
  expect(fixture.calls).toEqual([]);
  fixture.staleBasis();
  await enter(page);
  await preview(page);
  await expect(page.getByRole('alert')).toContainText('Portfolioversion hat sich geändert');
  expect(fixture.writes).toEqual([]);
});

test('blocked Risk, discarded previews and stale commit never keep actionable confirmation', async ({ page }) => {
  const fixture = await install(page);
  await enter(page, 'SELL');
  await preview(page);
  await expect(page.getByText('Brutto-Verkaufsuntergrenze bei Ausführung')).toBeVisible();
  await expect(page.getByText(/tatsächliche Nettoerlös bleibt/)).toBeVisible();
  await confirm(page);
  await page.getByRole('button', { name: 'Vorschau verwerfen' }).click();
  await expect(page.getByRole('button', { name: 'Paper-LIMIT-Anfrage absenden' })).toHaveCount(0);
  await preview(page);
  fixture.staleAtCommit();
  await (await confirm(page)).click();
  await expect(page.getByRole('alert')).toContainText('Voraussetzungen haben sich geändert');
  await expect(page.getByRole('button', { name: 'Paper-LIMIT-Anfrage absenden' })).toHaveCount(0);
  fixture.blockPreview();
  await preview(page);
  await expect(page.getByText('Die Vorprüfung ist blockiert.', { exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Zur ausdrücklichen Bestätigung' })).toBeDisabled();
  const commits = fixture.writes.filter(write => write.path === 'guided-order-requests');
  expect(commits).toHaveLength(1);
  fixture.tamper();
  await preview(page);
  await expect(page.getByRole('alert')).toContainText('stimmt nicht mit Ihren Eingaben und Belegen überein');
  await expect(page.getByRole('button', { name: 'Paper-LIMIT-Anfrage absenden' })).toHaveCount(0);
});

test('strategy preview carries the exact selected historical and eligibility references', async ({ page }) => {
  const fixture = await install(page);
  const proof = {
    status: 'ELIGIBLE', instrument: 'SPY', eligibilityId: 'eligibility-a', revision: 3,
    checkedAt: now(), validUntil: expires(), accountGeneration: 1, policyVersion: 1,
    dataReferences: [{ kind: 'REPORT', id: 'report-a', version: 4 }],
    approvalReferences: [{ kind: 'EVIDENCE', id: 'approval-a', version: 1 }],
    reasonCodes: [],
  };
  await page.route('**/api/v1/experience/strategies/historical-guide/versions/2?*', route => {
    const query = new URL(route.request().url()).searchParams;
    expect(query.get('instrument')).toBe('SPY');
    expect(query.get('evidenceId')).toBe('historical-a');
    return route.fulfill({ json: {
      schemaVersion: '1', strategyId: 'historical-guide', version: 2,
      paperCheck: { status: 'ELIGIBLE', instrument: 'SPY', checkedAt: proof.checkedAt, reasonCodes: [] },
      paperEligibility: proof,
      historicalEvidence: [{ status: 'COMPLETE', resultId: 'historical-a', instrument: 'SPY', reportId: 'report-a', resultVersion: 4 }],
    } });
  });
  const query = 'context=ALPACA_PAPER&strategyId=historical-guide&version=2&instrument=SPY&evidenceId=historical-a&evidenceVersion=4&reportId=report-a&eligibilityId=eligibility-a&eligibilityRevision=3';
  await page.goto('/paper/orders/new?' + query);
  await expect(page.getByText('Gebundenes Instrument')).toContainText('SPY');
  await expect(page.getByLabel('Instrument', { exact: true })).toHaveCount(0);
  await expect(page.getByLabel('Stückzahl', { exact: true })).toHaveValue('');
  await expect(page.getByLabel('Limitpreis in USD', { exact: true })).toHaveValue('');
  await page.getByLabel('Richtung', { exact: true }).selectOption('SELL');
  await page.getByLabel('Stückzahl', { exact: true }).fill('0.25');
  await page.getByLabel('Limitpreis in USD', { exact: true }).fill('15.0000');
  await preview(page);
  await expect(page.getByRole('button', { name: 'Zur ausdrücklichen Bestätigung' })).toBeEnabled();
  expect(fixture.writes.map(write => write.path)).toEqual(['order-previews']);
  expect(fixture.writes[0].body).toMatchObject({
    provenance: { origin: 'STRATEGY', strategyId: 'historical-guide', strategyVersion: 2, instrument: 'SPY',
      historicalEvidence: { kind: 'REPORT', id: 'report-a', version: 4 }, eligibility: proof },
    terms: { symbol: 'SPY', side: 'SELL', quantity: '0.25', limitPrice: '15.0000' },
  });
});
