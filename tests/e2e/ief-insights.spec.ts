import { expect, test, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const SNAPSHOT = 'portfolio-snapshot-a';
const VERSION = 9;
const TIMESTAMP = '2026-11-24T12:30:00Z';
const ANALYSIS = 'analysis-bound-a';
const FINDING = 'confirmed-cash';
const PURPOSE = 'PORTFOLIO_EXPLANATION_V1';
const LOCAL = '/api/v1/experience/portfolio-analyses';
const GENERIC_PROVIDERS = '/api/v1/research/agent/providers';
const PROCESS = '/api/v1/research/agent/portfolio-analyses/' + ANALYSIS;
const BOUND = '/portfolio/insights?context=FAKE&snapshotId=' + SNAPSHOT + '&snapshotVersion=' + VERSION;
const SOURCE = { context: 'FAKE', namespace: 'fake' };
const REFS = [{ kind: 'SNAPSHOT', id: SNAPSHOT, version: VERSION }];
const AVAILABLE = {
  value: '0.100000000000000001', currency: 'USD', unit: 'USD',
  availability: 'AVAILABLE', asOf: TIMESTAMP, methodVersion: 'ledger-v1',
  reasonCodes: [], sourceReferences: REFS,
};
const UNAVAILABLE = {
  ...AVAILABLE, value: null, availability: 'UNAVAILABLE', asOf: null,
  reasonCodes: ['VALUATION_NOT_AVAILABLE'], sourceReferences: [],
};
const INSIGHT = {
  methodVersion: 'insights-v1', title: 'Bestätigter Cashbestand',
  explanation: 'Der Cashbestand lässt sich aus dem Ledgerstand nachvollziehen.',
  availability: 'AVAILABLE', periodStart: null, periodEnd: TIMESTAMP, insightId: FINDING,
  reasonCodes: [], metrics: [AVAILABLE, UNAVAILABLE], inputReferences: REFS,
  limitations: ['Für eine zuverlässige Gewichtung fehlen Bewertungsdaten.'],
  allowedActions: [{ kind: 'OPEN_PORTFOLIO', resource: REFS[0], reasonCodes: [] }],
};
const BINDING = {
  schemaVersion: '1', contextReference: SOURCE, snapshotId: SNAPSHOT, snapshotVersion: VERSION,
  methodVersion: 'insights-v1', insights: [INSIGHT],
};
const VIEW = { ...BINDING, observedAt: TIMESTAMP };
const SAVED = {
  ...BINDING, analysisId: ANALYSIS, version: 1, createdAt: TIMESTAMP, sourceReferences: REFS,
  traceId: 'a'.repeat(32), externalExplanationAvailability: 'UNAVAILABLE', reasonCodes: ['PROVIDER_UNAVAILABLE'],
};

function recordApi(page: Page) {
  const paths: string[] = [];
  const writes: { path: string; key?: string; body: unknown }[] = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (!path.startsWith('/api/')) return;
    paths.push(path);
    if (request.method() !== 'GET') {
      writes.push({ path, key: request.headers()['idempotency-key'], body: request.postDataJSON() });
    }
  });
  return { paths, writes };
}

test('analyzes the bound snapshot only after confirmation and retries with the same key', async ({ page }) => {
  const { paths, writes } = recordApi(page);
  const metrics = {
    cash: AVAILABLE, equity: AVAILABLE, exposure: AVAILABLE, realizedPnl: UNAVAILABLE,
    marketValue: UNAVAILABLE, unrealizedPnl: UNAVAILABLE, dailyReturn: UNAVAILABLE,
    totalReturn: UNAVAILABLE, drawdown: UNAVAILABLE,
  };
  await page.route('**/api/v1/experience/portfolio?*', route => route.fulfill({
    json: {
      ...BINDING, observedAt: TIMESTAMP, accountGeneration: null, portfolioLedgerVersion: VERSION,
      asOf: TIMESTAMP, quality: 'CURRENT', reconciliation: 'NOT_APPLICABLE', metrics,
      positions: [], marketEvidence: [], blockers: [], sourceReferences: REFS,
    },
  }));
  await page.route('**/api/v1/experience/insights?*', route => {
    const params = new URL(route.request().url()).searchParams;
    expect(params.get('snapshotId')).toBe(SNAPSHOT);
    expect(params.get('context')).toBe('FAKE');
    expect(params.has('demoRunId')).toBe(false);
    return route.fulfill({ json: VIEW });
  });
  await page.route('**' + LOCAL, route => route.fulfill(writes.filter(item => item.path === LOCAL).length === 1
    ? { status: 503 } : { status: 201, json: SAVED }));
  await page.route('**' + LOCAL + '/' + ANALYSIS, route => route.fulfill({ json: SAVED }));

  await page.goto('/portfolio?context=FAKE');
  await page.getByRole('link', { name: 'Portfolio verstehen' }).click();
  await expect(page).toHaveURL(/context=FAKE&snapshotId=portfolio-snapshot-a&snapshotVersion=9/);
  await expect(page.getByRole('heading', { name: 'Portfolio verstehen', exact: true })).toBeVisible();
  await expect(page.getByText('0.100000000000000001 USD', { exact: true })).toBeVisible();
  await expect(page.getByText('Nicht verfügbar', { exact: true })).toBeVisible();
  await page.getByText('Berechnung und Grenzen', { exact: true }).click();
  await expect(page.getByText('Für eine zuverlässige Gewichtung fehlen Bewertungsdaten.')).toBeVisible();
  await expect(page.getByText('SNAPSHOT · ' + SNAPSHOT + ' · Version 9')).toBeVisible();
  const submit = page.getByRole('button', { name: 'Portfolio lokal analysieren' });
  await expect(submit).toBeDisabled();
  expect(writes).toHaveLength(0);
  await page.getByRole('checkbox', { name: 'Ich bestätige die Analyse für diesen Snapshot.' }).check();
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('Verbindung zur lokalen Analyse');
  await submit.click();
  await expect(page).toHaveURL(/analysisId=analysis-bound-a/);
  await expect(page.getByText('Eine zusätzliche KI-Erklärung ist derzeit nicht verfügbar.')).toBeVisible();
  expect(writes).toHaveLength(2);
  expect(writes[0].key).toMatch(/^[0-9a-f-]{36}$/);
  expect(writes[0]).toEqual(writes[1]);
  expect(writes[0].body).toEqual({
    contextReference: SOURCE, snapshotId: SNAPSHOT, expectedSnapshotVersion: VERSION,
  });
  await page.reload();
  await expect(page.getByText('Lokal gespeichert am', { exact: true })).toBeVisible();
  await expect(page.getByText('0.100000000000000001 USD', { exact: true })).toBeVisible();
  expect(writes).toHaveLength(2);
  expect(paths.some(path => path.startsWith('/api/v1/research'))).toBe(false);
});

test('rejects changed source and gives a read-only route back after a stale snapshot', async ({ page }) => {
  const { writes, paths } = recordApi(page);
  let views = 0;
  await page.route('**/api/v1/experience/insights?*', route => {
    views++;
    return route.fulfill(views === 1
      ? { status: 409, json: { code: 'VERSION_CONFLICT' } }
      : { json: { ...VIEW, snapshotVersion: VERSION + 1 } });
  });
  await page.goto(BOUND);
  await expect(page.getByRole('alert')).toContainText('Dieser Stand hat sich geändert');
  await expect(page.getByRole('link', { name: 'Aktuellen Portfoliostand öffnen' })).toHaveAttribute('href', '/portfolio?context=FAKE');
  await expect(page.getByRole('button', { name: 'Portfolio lokal analysieren' })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('alert')).toContainText('konnte nicht bestätigt werden');
  await expect(page.getByText('0.100000000000000001 USD')).toHaveCount(0);
  await page.goto(BOUND + '&snapshotId=foreign');
  await expect(page.getByRole('alert')).toContainText('keine gültige Quellen- und Versionsbindung');
  await page.goto('/portfolio/insights?analysisId=..');
  await expect(page.getByRole('alert')).toContainText('keine gültige Quellen- und Versionsbindung');
  expect(paths).toHaveLength(2);
  expect(writes).toHaveLength(0);
});

test('requires distinct data and cost decisions and verifies the approved result against local evidence', async ({ page }) => {
  const { paths, writes } = recordApi(page);
  const approved = { ...SAVED, externalExplanationAvailability: 'REQUIRES_DECISION', reasonCodes: ['PROCESSING_GRANT_REQUIRED'] };
  const localStatus = {
    purpose: PURPOSE, analysisId: ANALYSIS, analysisVersion: 1, state: 'LOCAL_CLARIFICATION',
    delivery: 'NOT_SENT', costState: 'NOT_INCURRED', receiptId: null, previewConsumed: false,
    revokedAt: null, runId: null, resultReference: null, reasonCodes: [],
  };
  const reference = { kind: 'REPORT', id: 'result-a', version: 1 };
  const previewProfile = {
    profileId: 'portfolio-profile-a', profileGeneration: 3, modelId: 'portfolio-model-a',
    modelGeneration: 4, provider: 'OPENAI',
  };
  let current: object = { ...localStatus, previewProfile };
  let invalid = true;
  await page.route('**' + LOCAL + '/' + ANALYSIS, route => route.fulfill({ json: approved }));
  await page.route('**' + PROCESS + '/processing', route => route.fulfill({ json: current }));
  await page.route('**' + GENERIC_PROVIDERS + '*', route => route.fulfill({ json: { items: [] } }));
  await page.route('**' + PROCESS + '/processing-previews', route => route.fulfill({
    json: {
      purpose: PURPOSE, analysisId: ANALYSIS, analysisVersion: 1, previewId: 'preview-1',
      purposeVersion: 1, projectorVersion: 1, schemaVersion: 1, agentVersion: 1, toolPolicyVersion: 1,
      ...previewProfile, credentialGeneration: 2, policyGeneration: 1,
      pricePolicyVersion: 1, budgetPolicyVersion: 1, projectionHash: 'b'.repeat(64),
      projectionBinding: 'authorized-hash',
      agentId: 'portfolio-explanation', toolAllowlist: ['READ_APPROVED_PORTFOLIO_FINDINGS'],
      dataClasses: ['MINIMIZED_PORTFOLIO_FINDINGS'],
      projection: {
        purpose: PURPOSE, schemaVersion: '1', projectorVersion: '1', methodVersion: 'insights-v1',
        findings: [{ findingReference: { kind: 'PORTFOLIO_ANALYSIS', id: FINDING, version: 1 },
          code: 'CASH_OBSERVED', value: AVAILABLE.value, availability: 'AVAILABLE', unit: 'USD' }],
      },
      observedAt: new Date().toISOString(), validUntil: new Date(Date.now() + 120_000).toISOString(),
      costCurrency: 'USD', costUpperBound: '0.0005', costDecisionReference: 'budget-decision-a',
    },
  }));
  await page.route('**' + PROCESS + '/processing-decisions', route => {
    const body = route.request().postDataJSON();
    current = body.action === 'REVOKE'
      ? { ...localStatus, state: 'REVOKED', receiptId: 'receipt-a', revokedAt: TIMESTAMP,
          delivery: 'SENT', costState: 'KNOWN', previewConsumed: true }
      : { ...localStatus, state: 'PROPOSAL_VALIDATED', receiptId: 'receipt-a', resultReference: reference,
          delivery: 'SENT', costState: 'KNOWN', runId: 'run-a', previewConsumed: true };
    return route.fulfill({ json: current });
  });
  await page.route('**' + PROCESS + '/processing-results/' + reference.id, route => route.fulfill({
    json: {
      schemaVersion: '1', resultId: reference.id, analysisId: ANALYSIS, analysisVersion: 1,
      explanations: [{ findingId: invalid ? 'foreign-finding' : FINDING, template: 'CASH_EVIDENCE' }],
    },
  }));

  await page.goto('/portfolio/insights?analysisId=' + ANALYSIS);
  await page.getByRole('button', { name: 'Zusätzliche KI-Erklärung öffnen' }).click();
  const preview = page.getByRole('button', { name: 'Vorschau für OPENAI · portfolio-model-a' });
  await expect(preview).toBeVisible();
  expect(writes).toHaveLength(0);
  await preview.click();
  await expect(page.getByText('0.0005 USD', { exact: true })).toBeVisible();
  const send = page.getByRole('button', { name: 'Gebundene Erklärung beauftragen' });
  await expect(send).toBeDisabled();
  await page.getByRole('checkbox', { name: 'Ich genehmige den Versand dieser Daten.' }).check();
  await expect(send).toBeDisabled();
  await page.getByRole('checkbox', { name: 'Ich genehmige die angezeigte Kostenobergrenze.' }).check();
  await expect(send).toBeEnabled();
  await send.click();
  expect(writes).toHaveLength(2);
  expect(writes[0].body).toEqual({
    purpose: PURPOSE, expectedAnalysisVersion: 1, profileId: previewProfile.profileId,
  });
  expect(writes[1].body).toEqual({
    purpose: PURPOSE, action: 'SEND', expectedAnalysisVersion: 1, previewId: 'preview-1',
    projectionBinding: 'authorized-hash', costDecisionReference: 'budget-decision-a',
  });
  const read = page.getByRole('button', { name: 'Geprüfte Erklärung lesen' });
  await read.click();
  await expect(page.getByRole('alert')).toContainText('Belege der Erklärung passen nicht');
  await expect(page.getByText('Der Cashbestand beruht auf dem belegten Ledgerstand.')).toHaveCount(0);
  invalid = false;
  await read.click();
  await expect(page.getByText('Der Cashbestand beruht auf dem belegten Ledgerstand.')).toBeVisible();
  await page.getByRole('button', { name: 'Freigabe widerrufen' }).click();
  await expect(page.getByText('Freigabe widerrufen', { exact: true })).toBeVisible();
  await expect(page.getByText('Der Cashbestand beruht auf dem belegten Ledgerstand.')).toHaveCount(0);
  await expect(page.getByText('0.100000000000000001 USD', { exact: true })).toBeVisible();
  expect(writes[2].body).toEqual({
    purpose: PURPOSE, action: 'REVOKE', expectedAnalysisVersion: 1, receiptId: 'receipt-a',
  });
  expect(paths).not.toContain(GENERIC_PROVIDERS);
});

test('keeps local findings accessible on narrow screens', async ({ page }) => {
  await page.route('**' + LOCAL + '/' + ANALYSIS, route => route.fulfill({ json: SAVED }));
  await page.goto('/portfolio/insights?analysisId=' + ANALYSIS);
  await expect(page.getByRole('heading', { name: 'Portfolio verstehen' })).toBeVisible();
  for (const width of [320, 360, 768, 1440]) {
    await page.setViewportSize({ width, height: 720 });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
    expect(overflow, 'insights at width ' + width).toBe(false);
  }
  await page.getByText('Berechnung und Grenzen', { exact: true }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('link', { name: 'Bestand ansehen', exact: true })).toBeVisible();
});

test('declines without a dedicated preview profile and keeps the local analysis', async ({ page }) => {
  const { paths, writes } = recordApi(page);
  const status = {
    purpose: PURPOSE, analysisId: ANALYSIS, analysisVersion: 1, state: 'LOCAL_CLARIFICATION',
    delivery: 'NOT_SENT', costState: 'NOT_INCURRED', receiptId: null, previewConsumed: false,
    revokedAt: null, runId: null, resultReference: null, reasonCodes: [],
  };
  await page.route('**' + LOCAL + '/' + ANALYSIS, route => route.fulfill({
    json: { ...SAVED, externalExplanationAvailability: 'REQUIRES_DECISION' },
  }));
  await page.route('**' + PROCESS + '/processing', route => route.fulfill({ json: status }));
  await page.route('**' + GENERIC_PROVIDERS + '*', route => route.fulfill({ json: { items: [{
    availability: 'AVAILABLE', structuredOutputSupported: true, credential: { state: 'ACTIVE', credentialGeneration: 1 },
    binding: { profileId: 'dialogue-profile', profileGeneration: 1, modelId: 'dialogue-model', modelGeneration: 1, provider: 'OPENAI' },
  }] } }));
  await page.route('**' + PROCESS + '/processing-decisions', route => route.fulfill({
    json: { ...status, state: 'DECLINED' },
  }));
  await page.goto('/portfolio/insights?analysisId=' + ANALYSIS);
  await page.getByRole('button', { name: 'Zusätzliche KI-Erklärung öffnen' }).click();
  await expect(page.getByText('Für diese Erklärung steht kein aktives Modellprofil zur Verfügung.')).toBeVisible();
  await expect(page.getByRole('button', { name: /Vorschau für/ })).toHaveCount(0);
  expect(paths).not.toContain(GENERIC_PROVIDERS);
  await page.getByRole('button', { name: 'Ohne KI-Erklärung fortfahren' }).click();
  await expect(page.getByText('Erklärung abgelehnt', { exact: true })).toBeVisible();
  await expect(page.getByText('0.100000000000000001 USD', { exact: true })).toBeVisible();
  expect(writes.map(item => [item.path, item.body])).toEqual([[
    PROCESS + '/processing-decisions', { purpose: PURPOSE, action: 'DECLINE', expectedAnalysisVersion: 1 },
  ]]);
});
