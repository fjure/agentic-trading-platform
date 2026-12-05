import { expect, test } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const BASE = '/api/v1/experience/tasks';
const RUN = '00000000-0000-4000-8000-000000000001';
const ANALYSIS = 'analysis:00000000-0000-4000-8000-000000000002';
const AT = '2026-11-23T12:00:00Z';
const RESEARCH = { context: 'RESEARCH', namespace: 'research' };
const DEMO = { context: 'DEMO', namespace: 'demo', demoRunId: 'demo-owned' };
const view = {
  schemaVersion: '1', taskId: RUN, title: 'Research-Frage', kind: 'RESEARCH', sourceType: 'RUN',
  sourceId: RUN, sourceVersion: 4, statusVersion: 4, intentVersion: 1, runId: RUN,
  rawState: 'RUNNING', displayState: 'RUNNING', contextReference: RESEARCH, observedAt: AT,
  resultAvailability: 'UNAVAILABLE', reasonCodes: [], deadlineAt: AT, createdAt: AT, updatedAt: AT,
  lastActivityAt: AT, providerOutcome: 'OUTCOME_UNKNOWN', capabilityAvailability: 'AVAILABLE',
  boundedProgress: { completed: 2, total: null, percentage: null, reasonCodes: ['TOTAL_WORK_UNKNOWN'] },
  budgetSummary: { currency: 'USD', reserved: '0.20', settled: null, costState: 'UNKNOWN', reasonCodes: [] },
  approvalReferences: [], reportReferences: [], allowedActions: [],
  taskActions: [{ action: 'CANCEL_RUN', id: RUN, version: 4 }],
};

test('lists saved demo analyses without an agent, preserves the source and rejects a mismatch', async ({ page }) => {
  const task = { ...view, title: 'Lokale Portfolioanalyse', taskId: ANALYSIS, sourceId: ANALYSIS,
    contextReference: DEMO, kind: 'PORTFOLIO_ANALYSIS', sourceType: 'PORTFOLIO_ANALYSIS', runId: null,
    rawState: 'COMPLETED', displayState: 'COMPLETED', providerOutcome: undefined,
    resultAvailability: 'AVAILABLE', sourceReferences: [{ kind: 'SNAPSHOT', id: 'snapshot-owned', version: 4 }],
    taskActions: [{ action: 'OPEN_ANALYSIS', id: ANALYSIS, version: 4 }] };
  let actual = task;
  const writes: string[] = [];
  page.on('request', request => { if (request.method() !== 'GET') writes.push(request.url()); });
  await page.route('**/api/v1/experience/preferences', route => route.fulfill({ json: {
    schemaVersion: '1', contextReference: DEMO,
  } }));
  await page.route('**' + BASE + '?*', route => {
    const demo = new URL(route.request().url()).searchParams.get('context') === 'DEMO';
    return route.fulfill({ json: {
      schemaVersion: '1', contextReference: demo ? DEMO : RESEARCH, observedAt: AT, snapshotId: 'cursor-a',
      items: demo ? [task] : [], nextCursor: null,
    } });
  });
  await page.route('**' + BASE + '/**', route => route.fulfill({ json: actual }));
  await page.setViewportSize({ width: 320, height: 900 });
  await page.goto('/tasks');
  await page.getByText('Markt- und Newsbeobachtung', { exact: true }).click();
  await expect(page.getByText('Für laufende Markt- und Newsbeobachtung steht hier kein Agent zur Verfügung.')).toBeVisible();
  await page.getByRole('link', { name: 'Gewähltes Demo-Portfolio' }).click();
  await expect(page).toHaveURL(/context=DEMO&demoRunId=demo-owned/);
  await expect(page.getByRole('heading', { name: 'Lokale Portfolioanalyse' })).toBeVisible();
  await page.getByLabel('Status filtern').selectOption('active');
  await expect(page.getByText('Auf dieser Seite passt kein Auftrag zum Filter.')).toBeVisible();
  await page.getByLabel('Status filtern').selectOption('finished');
  await page.getByRole('link', { name: 'Auftrag und Ergebnis ansehen' }).click();
  await expect(page.getByRole('heading', { name: 'Abgeschlossen' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Analysebefund öffnen' })).toHaveAttribute(
    'href', /snapshotId=snapshot-owned.*snapshotVersion=4/);
  await expect(page.getByRole('button', { name: 'Auftrag abbrechen' })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  actual = { ...task, contextReference: { ...DEMO, demoRunId: 'demo-other' } };
  await page.reload();
  await expect(page.getByRole('alert')).toContainText('Auftragsbindung');
  await expect(page.getByRole('link', { name: 'Analysebefund öffnen' })).toHaveCount(0);
  expect(writes).toEqual([]);
});

test('requires explicit cancellation and retries ambiguity with the original version and key', async ({ page }) => {
  let actual = view;
  await page.route('**' + BASE + '/' + RUN, route => route.fulfill({ json: actual }));
  let auditReads = 0;
  await page.route('**/api/v1/research/agent/runs/' + RUN + '/events?*', route => {
    auditReads++;
    return route.fulfill({ json: { items: [{ eventId: 'event-4', kind: 'STATE_CHANGED',
      runId: RUN, runVersion: 4, occurredAt: AT, state: 'RUNNING', traceId: 'a'.repeat(32) }] } });
  });
  const commands: { key: string | undefined; payload: unknown }[] = [];
  await page.route('**/api/v1/research/agent/runs/' + RUN + '/cancel', route => {
    commands.push({ key: route.request().headers()['idempotency-key'], payload: route.request().postDataJSON() });
    if (commands.length === 1) return route.fulfill({ status: 503 });
    actual = { ...view, rawState: 'CANCELLED', displayState: 'CANCELLED', statusVersion: 5,
      sourceVersion: 5, taskActions: [] };
    return route.fulfill({ json: { runId: RUN, state: 'CANCELLED', runVersion: 5, recordedAt: AT, receiptId: 'receipt' } });
  });
  await page.goto('/tasks/' + RUN);
  await expect(page.getByRole('heading', { name: 'In Bearbeitung' })).toBeVisible();
  expect(auditReads).toBe(0);
  await page.getByText('Prüfhistorie dieses Laufs', { exact: true }).click();
  await page.getByRole('button', { name: 'Prüfhistorie lesen' }).click();
  await expect(page.getByText(/v4 · RUNNING/)).toBeVisible();
  expect(auditReads).toBe(1);
  await expect(page.getByText('Der externe Versand kann bereits erfolgt sein.', { exact: false })).toBeVisible();
  await page.getByRole('button', { name: 'Auftrag abbrechen' }).click();
  expect(commands).toHaveLength(0);
  await page.getByRole('button', { name: 'Abbruch bestätigen' }).click();
  await expect(page.getByRole('alert')).toContainText('Bestätigung fehlt');
  await page.getByRole('button', { name: 'Denselben Abbruch erneut prüfen' }).click();
  await expect(page.getByRole('heading', { name: 'Abgebrochen' })).toBeVisible();
  expect(commands[0].key).toBeTruthy();
  expect(commands[0].payload).toEqual({ expectedVersion: 4 });
  expect(commands).toEqual([commands[0], commands[0]]);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Abgebrochen' })).toBeVisible();
  expect(commands).toHaveLength(2);
});
