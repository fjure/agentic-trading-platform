import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const API = '/api/v1/experience/';
const DEMO_RUN = '8c0c8b85-b804-4f0e-89bc-4387a73231b4';
const DEMO = { context: 'DEMO', namespace: 'demo', demoRunId: DEMO_RUN };
const RESEARCH = { context: 'RESEARCH', namespace: 'research' };
const PAPER = { context: 'ALPACA_PAPER', namespace: 'alpaca-paper' };
const OPERATION = 'c03fac24-2b46-4239-8d01-f15bccc727a1';
const HOME = '/home?context=DEMO&demoRunId=' + DEMO_RUN;
const ACTIVITY = '/activity?context=ALPACA_PAPER';
const AT = '2026-12-05T12:05:00Z';
const FROM = '2026-12-05T00:00:00Z';
const TO = '2026-12-06T00:00:00Z';
const example = (name: string) => JSON.parse(readFileSync('contracts/examples/v1/ief-' + name + '.valid.json', 'utf8'));

const opRef = { kind: 'OPERATION', id: OPERATION, version: 3 };
const orderRef = { kind: 'ORDER', id: 'real-order-evidence', version: 5 };
const unknown = {
  activityId: 'paper-event-1', occurredAt: AT, contextReference: PAPER, kind: 'ORDER',
  title: 'Ausgang der Paperorder ungeklärt', sourceReference: orderRef, relatedReferences: [opRef],
  actorId: 'runtime-execution', sourceStatus: 'UNKNOWN', reasonCodes: [],
  allowedActions: [{ kind: 'OPEN_ORDER_STATUS', resource: opRef, reasonCodes: [] }],
};
const older = { ...unknown, activityId: 'paper-event-2', occurredAt: '2026-12-05T12:00:00Z',
  title: 'Älterer bestätigter Zustand', sourceStatus: 'ACKNOWLEDGED', allowedActions: [] };

async function install(page: Page) {
  const calls: string[] = [];
  const writes: string[] = [];
  let activeSession = true;
  let taskUnavailable = false;
  let wrongDemo = false;
  let failedCursor: 'expired' | 'duplicate' | 'none' = 'none';
  let coverage = true;
  const prefs = example('investmentPreferencesV1');
  prefs.contextReference = DEMO;
  prefs.onboardingSteps = [{ step: 'CONTEXT', state: 'COMPLETED', updatedAt: AT }];
  const portfolio = example('investmentPortfolioViewV1');
  portfolio.contextReference = DEMO;
  portfolio.snapshotId = 'demo-snapshot-08';
  portfolio.snapshotVersion = 4;
  portfolio.accountGeneration = null;
  portfolio.observedAt = AT;
  portfolio.metrics.cash.value = '47.200000000000000001';
  const research = example('investmentActivityPageV1.research');

  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/') && request.method() !== 'GET') writes.push(request.method() + ' ' + url.pathname);
  });
  await page.route('**' + API + '**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.slice(API.length);
    calls.push(path + url.search);
    if (!activeSession) return route.fulfill({ status: 401, json: { code: 'SESSION_REQUIRED' } });
    if (path === 'preferences') return route.fulfill({ json: wrongDemo
      ? { ...prefs, contextReference: { ...DEMO, demoRunId: 'foreign-demo' } } : prefs });
    if (path === 'tasks') {
      if (taskUnavailable) return route.fulfill({ status: 503, json: { code: 'CAPABILITY_UNAVAILABLE' } });
      return route.fulfill({ json: { schemaVersion: '1', observedAt: AT, snapshotId: 'task-snapshot', contextReference: RESEARCH, items: [], nextCursor: null } });
    }
    const context = url.searchParams.get('context');
    if (path === 'portfolio') {
      if (context === 'DEMO') {
        expect(url.searchParams.get('demoRunId')).toBe(DEMO_RUN);
        return route.fulfill({ json: portfolio });
      }
      return route.fulfill({ json: { ...portfolio, snapshotId: 'paper-snapshot-08', quality: 'STALE',
        contextReference: PAPER, accountGeneration: 1, reconciliation: 'REQUIRED',
        metrics: { ...portfolio.metrics, cash: { ...portfolio.metrics.cash, value: '81.50', availability: 'STALE', reasonCodes: ['STALE_EVIDENCE'] } },
      } });
    }
    if (path === 'activity') {
      const cursor = url.searchParams.get('cursor');
      if (context === 'ALPACA_PAPER') {
        if (cursor && failedCursor === 'expired') return route.fulfill({ status: 409, json: { code: 'CURSOR_EXPIRED' } });
        const items = url.searchParams.get('kind') === 'FILL' ? []
          : (cursor && failedCursor !== 'duplicate' ? [older] : [unknown]);
        return route.fulfill({ json: { schemaVersion: '1', observedAt: AT, snapshotId: 'paper-snapshot', contextReference: PAPER, items,
          nextCursor: cursor || !items.length ? null : 'signed-page-1',
          ...(coverage ? { coverage: [{ sourceKind: 'ORDER', availability: 'AVAILABLE', reasonCodes: [] },
            { sourceKind: 'FILL', availability: 'UNAVAILABLE', reasonCodes: ['CAPABILITY_UNAVAILABLE'] }] } : {}),
        } });
      }
      if (context === 'DEMO') {
        expect(url.searchParams.get('demoRunId')).toBe(DEMO_RUN);
        return route.fulfill({ json: { schemaVersion: '1', observedAt: AT, snapshotId: 'demo-activity',
          contextReference: DEMO, items: [], nextCursor: null, coverage: [{sourceKind:'ANALYSIS', availability:'AVAILABLE', reasonCodes:[]}] } });
      }
      return route.fulfill({ json: research });
    }
    return route.fulfill({ status: 404, json: { code: 'RESOURCE_NOT_FOUND' } });
  });

  return { calls, writes, takeSession: () => { activeSession = false; }, offlineTasks: () => { taskUnavailable = true; },
    chooseOtherDemo: () => { wrongDemo = true; }, expire: () => { failedCursor = 'expired'; },
    duplicate: () => { failedCursor = 'duplicate'; },
    noCoverage: () => { coverage = false; } };
}

test('real Home binds the saved Demo, preserves exact links, and keeps independent stale or unavailable cards honest', async ({ page }) => {
  const fixture = await install(page);
  fixture.offlineTasks();
  await page.setViewportSize({ width: 360, height: 900 });
  await page.goto(HOME);
  const title = page.getByRole('heading', { name: 'Mein Überblick', exact: true });
  await expect(title).toBeFocused();
  await expect(page.getByText('47.200000000000000001 USD', { exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Offene Entscheidungen und Research-Aufträge' })).toContainText('derzeit nicht erreichbar');
  const analysis = page.getByRole('link', { name: 'Portfolio lokal analysieren', exact: true });
  const href = await analysis.getAttribute('href');
  expect(Object.fromEntries(new URL(href!, 'http://localhost').searchParams)).toEqual({
    context: 'DEMO', demoRunId: DEMO_RUN, snapshotId: 'demo-snapshot-08', snapshotVersion: '4',
  });
  const portfolioLink = page.getByRole('link', { name: 'Portfolio öffnen', exact: true });
  await portfolioLink.click();
  await expect(page).toHaveURL(new RegExp('/portfolio\\?context=DEMO&demoRunId=' + DEMO_RUN));
  await page.goBack();
  await expect(page.getByText('47.200000000000000001 USD', { exact: true })).toBeVisible();
  await page.getByRole('navigation', { name: 'Portfolioquelle' }).getByRole('link', { name: 'Alpaca Paper' }).click();
  await expect(page.getByText('81.50 USD · veraltet', { exact: true })).toBeVisible();
  await expect(page.getByText('47.200000000000000001 USD', { exact: true })).toHaveCount(0);
  await page.reload();
  await expect(page.getByText('Veralteter Datenstand', { exact: true })).toBeVisible();
  fixture.takeSession();
  await page.getByRole('button', { name: 'Bestätigte Stände aktualisieren' }).click();
  await expect(page.getByRole('alert')).toContainText('lokale Sitzung fehlt');
  await expect(page.getByText('81.50 USD · veraltet', { exact: true })).toHaveCount(0);
  expect(fixture.writes).toEqual([]);
});

test('explicit foreign Demo binding never reads another financial source or a synthetic fixture', async ({ page }) => {
  const fixture = await install(page);
  fixture.chooseOtherDemo();
  await page.goto(HOME);
  await expect(page.getByText('Die gespeicherte Auswahl konnte nicht bestätigt werden.', { exact: false })).toBeVisible();
  expect(fixture.calls.some(call => call.startsWith('portfolio?'))).toBe(false);
  await expect(page.getByText(/Klickbarer Prototyp/)).toHaveCount(0);
  await page.goto('/home?context=DEMO&demoRunId=prototype-demo-01');
  await expect(page).toHaveURL(/\/prototype\/home\?/);
  await expect(page.getByText(/Klickbarer Prototyp/)).toBeVisible();
  expect(fixture.writes).toEqual([]);
});

test('Paper activity shows UNKNOWN, partial provenance, and only the authorized original operation link', async ({ page }) => {
  const fixture = await install(page);
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto(ACTIVITY);
  await expect(page.getByRole('heading', { name: unknown.title })).toBeVisible();
  await expect(page.getByText('Brokerstatus ungeklärt', { exact: true })).toBeVisible();
  await expect(page.getByText(/Der Verlauf ist unvollständig/)).toBeVisible();
  const link = page.getByRole('link', { name: 'Bestehenden Vorgang öffnen' });
  await expect(link).toHaveAttribute('href', '/paper/operations/' + OPERATION);
  await expect(page.getByRole('link', { name: /Paper-LIMIT-Anfrage vorbereiten/ })).toHaveCount(0);
  await page.getByText('Herkunft und bestätigte Belege').click();
  await expect(page.getByText('runtime-execution', { exact: true })).toBeVisible();
  await expect(page.getByText('5', { exact: true })).toBeVisible();
  const more = page.getByRole('button', { name: 'Weitere Ereignisse laden' });
  await more.focus();
  await more.press('Enter');
  await expect(page.getByRole('heading', { name: older.title })).toBeVisible();
  await expect(more).toBeFocused();
  await expect(more).toHaveAttribute('aria-disabled', 'true');
  await expect(page.getByRole('heading', { name: unknown.title })).toHaveCount(1);
  expect(fixture.writes).toEqual([]);
});

test('period filters survive history and cursor failures require an explicit first-page read', async ({ page }) => {
  const fixture = await install(page);
  await page.goto(ACTIVITY);
  await expect(page.getByRole('heading', { name: unknown.title })).toBeVisible();
  await page.getByLabel('Von (UTC, inklusiv)').fill(FROM);
  await page.getByLabel('Bis (UTC, exklusiv)').fill(TO);
  await page.getByLabel('Ereignisart').selectOption('ORDER');
  await page.getByRole('button', { name: 'Filter anwenden' }).click();
  await expect(page).toHaveURL(/kind=ORDER/);
  await expect(page.getByRole('heading', { name: unknown.title })).toBeVisible();
  const bound = fixture.calls.map(call => new URL(call, 'http://localhost').searchParams)
    .find(params => params.get('kind') === 'ORDER');
  expect(bound?.get('from')).toBe(FROM);
  expect(bound?.get('to')).toBe(TO);
  fixture.duplicate();
  await page.getByRole('button', { name: 'Weitere Ereignisse laden' }).click();
  await expect(page.getByRole('alert')).toContainText('Lesen Sie den Verlauf von Anfang an');
  await expect(page.getByRole('heading', { name: unknown.title })).toHaveCount(0);
  await page.getByRole('button', { name: 'Verlauf von Anfang an lesen' }).click();
  await expect(page.getByRole('heading', { name: unknown.title })).toBeVisible();
  fixture.expire();
  await page.getByRole('button', { name: 'Weitere Ereignisse laden' }).click();
  await expect(page.getByRole('alert')).toContainText('Cursor ist abgelaufen');
  await page.goBack();
  await expect(page.getByLabel('Ereignisart')).toHaveValue('');
  await page.goForward();
  await expect(page.getByLabel('Von (UTC, inklusiv)')).toHaveValue(FROM);
  await expect(page.getByLabel('Ereignisart')).toHaveValue('ORDER');
  fixture.noCoverage();
  await page.getByLabel('Ereignisart').selectOption('FILL');
  await page.getByRole('button', { name: 'Filter anwenden' }).click();
  await expect(page.getByText(/Die Quellenabdeckung fehlt/)).toBeVisible();
  await expect(page.getByText('Keine gespeicherten Ereignisse in dieser Auswahl.')).toHaveCount(0);
  expect(fixture.writes).toEqual([]);
});

test('a Research approval opens the exact approval and run revisions in the established read path', async ({ page }) => {
  const fixture = await install(page);
  await page.goto('/activity?context=RESEARCH');
  const link = page.getByRole('link', { name: 'Gebundene Freigabe prüfen' });
  const url = new URL((await link.getAttribute('href'))!, 'http://localhost');
  expect(url.pathname).toBe('/operations');
  expect(Object.fromEntries(url.searchParams)).toEqual({
    researchApproval: 'synthetic-approval-1', researchApprovalVersion: '1',
    taskRun: 'synthetic-run-1', taskRunVersion: '7',
  });
  expect(fixture.writes).toEqual([]);
});
