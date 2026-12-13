import { test, expect, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const demo = (page: Page) => page.locator('atl-demo-setup');
type Run = { runId: string; traceId: string; status: string; initialBudget: string; strategy: string };
test.skip(!process.env.DEMO_BROWSER_CONTAINER, 'Run through scripts/test-demo-browser.ps1 with its isolated real API owner.');

async function start(page: Page, budget: string, variant: string): Promise<Run> {
  await demo(page).getByLabel('Startbudget (USD)', { exact: true }).fill(budget);
  await demo(page).getByRole('combobox', { name: 'Strategievariante' }).first().click();
  await page.getByRole('option', { name: variant, exact: true }).click();
  const response = page.waitForResponse(r => r.url().endsWith('/api/v1/demo/runs') && r.request().method() === 'POST');
  await demo(page).getByRole('button', { name: 'Demo starten', exact: true }).click();
  const reply = await response;
  expect(reply.status()).toBe(202);
  await expect(demo(page).getByRole('heading', { name: /Demo-Ergebnis: (SUCCEEDED|FAILED)/ })).toBeVisible();
  const listed = await page.request.get('/api/v1/demo/runs');
  expect(listed.status()).toBe(200);
  return (await listed.json()).items[0] as Run;
}

async function snapshot(page: Page, run: Run) {
  const response = await page.request.get(`/api/v1/demo/runs/${run.runId}/snapshot`);
  expect(response.status()).toBe(200);
  return response.json();
}

test('Chromium click → canonical API → persistent PostgreSQL: budgets, traces, reload, setup and closed failure', async ({ page }) => {
  const external: string[] = [];
  page.on('request', request => {
    if (!request.url().startsWith('http://127.0.0.1:4210/')) external.push(new URL(request.url()).origin);
  });
  await page.goto('/');
  await expect(page.getByLabel('Aktivierungscode')).toBeVisible();
  await page.getByLabel('Aktivierungscode').fill(process.env.DEMO_BROWSER_ACTIVATION!);
  await page.getByRole('button', { name: 'Sitzung aktivieren' }).click();
  await expect(demo(page).getByRole('heading', { name: 'Demo & Einrichtung' })).toBeVisible();
  await expect(demo(page).getByRole('note')).toContainText('Simulation – keine Brokerverbindung');

  const runs: Run[] = [];
  for (const [budget, variant, expectedCash] of [
    ['100', 'Mock neutral', '95'],
    ['200', 'Deterministic neutral baseline', '195'],
  ]) {
    const run = await start(page, budget, variant);
    runs.push(run);
    await expect(demo(page).getByRole('heading', { name: 'Demo-Ergebnis: SUCCEEDED', exact: true })).toBeVisible();
    const result = demo(page).locator('.result-card');
    await expect(result).toContainText(run.traceId);
    await expect(result.locator('.portfolio')).toContainText('FILLED');
    await expect(result.locator('.portfolio > div').filter({ hasText: 'Demo-Cash' })).toContainText(new RegExp(`${expectedCash}(?:\\.0+)? USD`));
    await expect(result.getByRole('region', { name: 'Demo-Positionen' })).toContainText('SPY');
    await expect(result.getByRole('region', { name: 'Demo-Positionen' })).toContainText('Menge 1');
    const before = await snapshot(page, run);
    expect(before.portfolioCash).toMatch(new RegExp(`^${expectedCash}(?:\\.0+)?$`));
    expect(before.mode.pauseNew).toBe(true);
    expect(before.recentOrders).toHaveLength(1);
    expect(before.recentOrders[0]).toMatchObject({ status: 'FILLED', traceId: run.traceId });
    expect(before.recentOrders[0].filledQuantity).toMatch(/^1(?:\.0+)?$/);
    for (const resource of ['market-states', 'decisions', 'proposals', 'risk-decisions', 'orders', 'audit']) {
      const response = await page.request.get(`/api/v1/demo/runs/${run.runId}/history/${resource}?traceId=${run.traceId}`);
      expect(response.status()).toBe(200);
      const history = await response.json();
      expect(history.items.length).toBeGreaterThan(0);
      expect(history.items.every((item: { traceId: string }) => item.traceId === run.traceId)).toBe(true);
    }
    for (const section of ['Orders', 'Entscheidungen', 'Risk', 'Audit']) {
      const evidence = result.locator('section.evidence').filter({ has: page.getByRole('heading', { name: section, exact: true }) });
      await expect(evidence.locator('details').first()).toBeVisible();
      await evidence.locator('summary').first().click();
      await expect(evidence).toContainText(run.traceId);
    }
    await page.reload();
    await expect(demo(page).locator('.run-id')).toContainText(run.runId);
    await expect(demo(page).locator('.result-card')).toContainText(run.traceId);
    await expect(demo(page).locator('.portfolio')).toContainText('FILLED');
    const restored = await snapshot(page, run);
    expect(restored.recentOrders[0].id).toBe(before.recentOrders[0].id);
    expect(restored.portfolioCash).toMatch(new RegExp(`^${expectedCash}(?:\\.0+)?$`));
    expect(restored.positions).toEqual(before.positions);
  }
  expect(runs[0].runId).not.toBe(runs[1].runId);

  // Only synthetic canaries. No body, value, screenshot, trace or video is logged.
  for (const provider of ['alpaca', 'jev']) {
    await demo(page).getByRole('button', { name: provider === 'alpaca' ? 'Alpaca einrichten' : 'Jev einrichten' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel(provider === 'alpaca' ? 'API Key' : 'Jev API Key', { exact: true }).fill('synthetic-demo-canary-key');
    if (provider === 'alpaca') {
      await dialog.getByLabel('API Secret', { exact: true }).fill('synthetic-demo-canary-secret');
      await dialog.getByLabel('Erwartete Account UUID').fill('2bc296c4-e33d-4fea-a6cd-292e51498204');
    }
    // Read the real reply as soon as its headers arrive, before the completed
    // click can detach the dialog and Chromium can release the response body.
    // Retain only status/boolean evidence, never a credential-bearing payload.
    const saved = page.waitForResponse(r => r.url().endsWith(`/api/v1/integrations/${provider}`) && r.request().method() === 'PUT').then(async response => ({
      status: response.status(), leaksCanary: (await response.text()).includes('synthetic-demo-canary'),
    }));
    await dialog.getByRole('button', { name: 'Speichern', exact: true }).click();
    const savedReply = await saved;
    expect(savedReply.status).toBe(200);
    // Avoid printing any body even if a future regression echoes credentials.
    expect(savedReply.leaksCanary).toBe(false);
    await expect(dialog).toHaveCount(0);
    await demo(page).getByRole('button', { name: provider === 'alpaca' ? 'Alpaca einrichten' : 'Jev einrichten' }).click();
    // Boolean-only comparisons keep a failed assertion from exposing field values.
    expect(await page.getByRole('dialog').locator('input').evaluateAll(inputs => inputs.every(input => (input as HTMLInputElement).value === ''))).toBe(true);
    await page.getByRole('dialog').getByRole('button', { name: 'Abbrechen' }).click();
  }
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]).includes('synthetic-demo-canary'))).toBe(false);
  expect((await page.locator('body').innerText()).includes('synthetic-demo-canary')).toBe(false);
  const integrationReply = await page.request.get('/api/v1/integrations');
  expect((await integrationReply.text()).includes('synthetic-demo-canary')).toBe(false);
  expect(await integrationReply.json()).toMatchObject({ alpaca: { status: 'CONFIGURED' }, jev: { status: 'CONFIGURED' } });

  const failed = await start(page, '0.01', 'Deterministic neutral baseline');
  await expect(demo(page).getByRole('heading', { name: 'Demo-Ergebnis: FAILED', exact: true })).toBeVisible();
  const closed = await snapshot(page, failed);
  expect(closed.mode.pauseNew).toBe(true);
  expect(closed.recentOrders).toHaveLength(0);
  expect(closed.portfolioCash).toMatch(/^0\.010*$/);
  await page.reload();
  await expect(demo(page).getByRole('heading', { name: 'Demo-Ergebnis: FAILED', exact: true })).toBeVisible();
  await expect(demo(page).locator('.run-id')).toContainText(failed.runId);
  // Earlier runs stay selectable with the same durable order after failure.
  await demo(page).getByRole('button', { name: new RegExp(runs[0].runId) }).click();
  await expect(demo(page).locator('.run-id')).toContainText(runs[0].runId);
  await expect(demo(page).locator('.portfolio')).toContainText('FILLED');
  expect(external).toEqual([]);
});

test('IEF-09 Demo J1/J2 – saved demo, exact portfolio facts and persistent local analysis', async ({ page }) => {
  const local = 'http://127.0.0.1:4210';
  const read = (url: string) => page.request.get(url, { headers: { Connection: 'close' } });
  const external: string[] = [];
  const writes: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.origin !== local) external.push(url.origin);
    if (url.pathname.startsWith('/api/') && request.method() !== 'GET') writes.push(request.method() + ' ' + url.pathname);
  });

  await page.setViewportSize({ width: 360, height: 900 });
  const anonymous = await page.request.post('/api/v1/experience/portfolio-analyses', {
    headers: { Origin: local, Connection: 'close', 'Idempotency-Key': 'ief09-anonymous-analysis' },
    data: {},
  });
  expect(anonymous.status()).toBe(401);
  await page.goto('/onboarding');
  await page.getByLabel('Aktivierungscode', { exact: true }).fill(process.env.DEMO_BROWSER_ACTIVATION!);
  await page.getByRole('button', { name: 'Lokale Sitzung aktivieren', exact: true }).click();
  await expect(page.getByText('Bestätigte Präferenzversion: 0', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'Alle freiwilligen Fragen überspringen und speichern' }).click();
  await expect(page.getByText('Bestätigte Präferenzversion: 1', { exact: true })).toBeVisible();
  const integrations = await read('/api/v1/integrations');
  expect(integrations.status()).toBe(200);
  expect(await integrations.json()).toMatchObject({
    alpaca: { status: 'UNCONFIGURED' }, jev: { status: 'UNCONFIGURED' },
  });
  await page.getByText('Neue isolierte Demo ausdrücklich anlegen', { exact: true }).click();
  await page.getByRole('button', { name: 'Isolierte synthetische Demo mit 100 USD anlegen' }).click();
  const demoChoice = page.getByLabel('Vorhandener Demolauf');
  await expect(demoChoice).not.toHaveValue('');
  const runId = await demoChoice.inputValue();
  expect(runId).toMatch(/^[a-f0-9-]{36}$/);
  await expect.poll(async () => {
    const response = await read('/api/v1/demo/runs');
    expect(response.status()).toBe(200);
    return ((await response.json()).items as Run[]).find(run => run.runId === runId)?.status;
  }).toBe('SUCCEEDED');
  await page.getByRole('button', { name: 'Diese Demoauswahl speichern' }).click();
  await expect(page.getByText('Bestätigte Präferenzversion: 2', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Gespeichertes Demo-Cockpit öffnen' }).last().click();
  await expect(page.getByRole('heading', { name: 'Bestätigter synthetischer Bestand' })).toBeVisible();
  const selected = '?context=DEMO&demoRunId=' + runId;
  await page.getByRole('link', { name: 'Zum Überblick dieser Demo' }).click();
  await expect(page).toHaveURL(local + '/home' + selected);
  const portfolioCard = page.getByRole('region', { name: 'Portfolio und Datenqualität' });
  await expect(portfolioCard).toContainText(/95(?:\.0+)? USD/);
  await expect(page.getByText(/Klickbarer Prototyp/)).toHaveCount(0);
  await page.reload();
  await expect(portfolioCard).toContainText(/95(?:\.0+)? USD/);
  await page.getByRole('link', { name: 'Portfolio öffnen', exact: true }).click();
  await expect(page).toHaveURL(local + '/portfolio' + selected);
  await expect(page.getByRole('main')).toContainText(/95(?:\.0+)? USD/);
  const positions = page.getByRole('region', { name: 'Positionen' });
  await expect(positions).toContainText('SPY');
  await expect(positions).toContainText('Nicht verfügbar');
  const portfolioReply = await read('/api/v1/experience/portfolio' + selected);
  expect(portfolioReply.status()).toBe(200);
  const portfolio = await portfolioReply.json();
  expect(portfolio.contextReference).toEqual({ context: 'DEMO', namespace: 'demo', demoRunId: runId });
  expect(portfolio.metrics.cash.value).toMatch(/^95(?:\.0+)?$/);
  expect(portfolio.positions[0]).toMatchObject({
    instrument: 'SPY', marketValue: { availability: 'UNAVAILABLE', value: null },
  });
  expect(portfolio.positions[0].quantity.value).toMatch(/^1(?:\.0+)?$/);
  const fakeReply = await read('/api/v1/experience/portfolio?context=FAKE');
  expect(fakeReply.status()).toBe(200);
  const fake = await fakeReply.json();
  expect(fake.contextReference).toEqual({ context: 'FAKE', namespace: 'fake' });
  expect(fake.metrics.cash.value).toMatch(/^999(?:\.0+)?$/);
  expect(fake.snapshotId).not.toBe(portfolio.snapshotId);
  const foreign = await read(
    '/api/v1/experience/portfolio?context=DEMO&demoRunId=00000000-0000-4000-8000-000000000001',
  );
  expect(foreign.status()).toBe(404);
  const stale = await page.request.post('/api/v1/experience/portfolio-analyses', {
    headers: { Origin: local, Connection: 'close', 'Idempotency-Key': 'ief09-stale-analysis' },
    data: {
      contextReference: portfolio.contextReference,
      snapshotId: portfolio.snapshotId,
      expectedSnapshotVersion: portfolio.snapshotVersion + 1,
    },
  });
  expect(stale.status()).toBe(409);

  await page.getByRole('link', { name: 'Portfolio verstehen', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Datengrundlage', exact: true })).toBeVisible();
  const analyze = page.getByRole('button', { name: 'Portfolio lokal analysieren', exact: true });
  await expect(analyze).toBeDisabled();
  expect(writes).not.toContain('POST /api/v1/experience/portfolio-analyses');
  await page.getByRole('checkbox', { name: 'Ich bestätige die Analyse für diesen Snapshot.' }).check();
  const saved = page.waitForResponse(response => response.url().endsWith('/api/v1/experience/portfolio-analyses') &&
    response.request().method() === 'POST');
  await analyze.click();
  const reply = await saved;
  expect(reply.status()).toBe(201);
  await page.getByRole('link', { name: 'Gespeicherten Auftrag ansehen' }).click();
  await expect(page.getByRole('heading', { name: 'Lokale Portfolioanalyse', exact: true })).toBeVisible();
  const analysisId = decodeURIComponent(new URL(page.url()).pathname.split('/').at(-1) ?? '');
  expect(analysisId).toMatch(/^analysis:[a-f0-9-]{36}$/);
  const persistedAnalysis = await read(
    '/api/v1/experience/portfolio-analyses/' + encodeURIComponent(analysisId),
  );
  expect(persistedAnalysis.status()).toBe(200);
  const analysis = await persistedAnalysis.json();
  expect(analysis).toMatchObject({
    schemaVersion: '1', analysisId, version: 1,
    contextReference: portfolio.contextReference,
    snapshotId: portfolio.snapshotId, snapshotVersion: portfolio.snapshotVersion,
    externalExplanationAvailability: 'UNAVAILABLE',
  });
  expect(analysis.methodVersion).toBeTruthy();
  await expect(page.getByRole('heading', { name: 'Abgeschlossen', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Lokale Portfolioanalyse', exact: true })).toBeVisible();
  const taskReply = await read('/api/v1/experience/tasks/' + encodeURIComponent(analysisId) + selected);
  expect(taskReply.status()).toBe(200);
  expect(await taskReply.json()).toMatchObject({
    sourceType: 'PORTFOLIO_ANALYSIS', runId: null, sourceId: analysis.analysisId, sourceVersion: 1,
    contextReference: portfolio.contextReference, methodVersion: analysis.methodVersion,
  });
  await page.getByRole('link', { name: 'Zurück zu AI-Aufgaben' }).click();
  await expect(page.getByRole('link', { name: 'Auftrag und Ergebnis ansehen' })).toBeVisible();

  await page.goto('/activity' + selected + '&kind=ANALYSIS');
  const event = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Lokale Portfolioanalyse gespeichert' }) });
  await expect(event).toHaveCount(1);
  await page.reload();
  await expect(event).toHaveCount(1);
  await event.getByText('Herkunft und bestätigte Belege', { exact: true }).click();
  await expect(event.getByText(analysis.analysisId, { exact: false })).toBeVisible();
  await event.getByRole('link', { name: 'Gebundenen Auftrag öffnen' }).click();
  await page.getByRole('link', { name: 'Analysebefund öffnen' }).click();
  await expect(page.getByText('Lokal gespeichert am', { exact: true })).toBeVisible();
  await expect.poll(() => new URL(page.url()).searchParams.get('analysisId')).toBe(analysis.analysisId);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(external).toEqual([]);
  expect(writes).toEqual([
    'POST /api/v1/session',
    'PUT /api/v1/experience/preferences',
    'POST /api/v1/demo/runs',
    'PUT /api/v1/experience/preferences',
    'POST /api/v1/experience/portfolio-analyses',
  ]);
});
