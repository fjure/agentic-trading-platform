import { expect, test, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const viewport = { width: 320, height: 740 };
test.use({ viewport, isMobile: true, hasTouch: true, reducedMotion: 'reduce' });

test.beforeEach(async ({ page }) => {
  await page.route(/https:\/\/fonts\.(?:googleapis|gstatic)\.com\//, route => route.abort());
});

async function openAtTop(page: Page, path: string, title: string) {
  await page.goto(path);
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  });
  expect(await page.evaluate(() => ({
    width: innerWidth,
    horizontalOverflow: document.documentElement.scrollWidth > innerWidth,
    documentScroll: window.scrollY,
    workspaceScroll: document.querySelector('mat-sidenav-content')?.scrollTop,
  }))).toEqual({ width: viewport.width, horizontalOverflow: false, documentScroll: 0, workspaceScroll: 0 });
}

test('320px light overview exposes the existing analysis and four source-bound metrics', async ({ page }) => {
  await openAtTop(page, '/prototype/home', 'Mein Überblick');

  const banner = page.getByRole('banner');
  const menu = banner.getByRole('button', { name: 'Menü', exact: true });
  const brand = banner.getByRole('link', { name: 'Agentic Trading Lab', exact: true });
  const settings = banner.getByRole('link', { name: 'Paper-Kontrollen', exact: true });
  await expect(banner).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  for (const control of [menu, brand, settings]) await expect(control).toBeInViewport({ ratio: 1 });
  expect((await menu.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  expect((await settings.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await expect(page.getByRole('heading', { name: 'Mein Überblick', exact: true })).toHaveCSS('font-family', /Geist.*, Arial/);
  await expect(page.locator('head link[rel="stylesheet"][href*="fonts.googleapis.com/css2?family=Geist"]')).toHaveCount(1);

  const action = page.getByRole('link', { name: 'Portfolio lokal analysieren', exact: true });
  const metrics = page.getByRole('region', { name: 'Kennzahlen des Demoportfolios', exact: true });
  await expect(action).toBeInViewport({ ratio: 1 });
  await expect(action).toHaveCount(1);
  await expect(action).toHaveCSS('background-color', 'rgb(214, 64, 27)');
  await expect(metrics.locator('dt')).toHaveText([
    'Verfügbares Guthaben', 'Bestand', 'Aktueller Marktwert', 'Wertentwicklung',
  ]);
  await expect(metrics.locator('dd')).toHaveText([
    /1 000\.00 USD/, /SPY.*2 Stück/, /Nicht verfügbar/, /Nicht verfügbar/,
  ]);

  await action.tap();
  await expect(page).toHaveURL(/\/prototype\/portfolio\/insights\?context=DEMO&demoRunId=prototype-demo-01$/);
  await expect(page.getByRole('heading', { name: 'Portfolio verstehen', exact: true })).toBeVisible();
});

test('overview metrics and analysis follow the state and selected source', async ({ page }) => {
  const metrics = page.getByRole('region', { name: 'Kennzahlen des Demoportfolios', exact: true });
  const action = page.getByRole('link', { name: 'Portfolio lokal analysieren', exact: true });
  await page.goto('/prototype/home');
  await expect(metrics).toBeVisible();
  await page.getByText('Technische Details und Testzustände', { exact: true }).click();
  await page.getByLabel('Ansichtszustand').selectOption('loading');
  await page.getByRole('link', { name: 'Zustand zeigen', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Beispiel wird geladen', exact: true })).toBeVisible();
  await expect(metrics).toHaveCount(0);
  await expect(action).toHaveCount(0);
  await page.getByRole('link', { name: 'Bestätigtes Beispiel erneut lesen', exact: true }).click();
  await expect(metrics).toBeVisible();
  await expect(action).toHaveCount(1);

  await page.goto('/prototype/home?context=PAPER');
  await expect(page.getByRole('heading', { name: 'Objekt, Version oder Quellkontext nicht verfügbar', exact: true })).toBeVisible();
  await expect(metrics).toHaveCount(0);
  await expect(action).toHaveCount(0);
});

test('320px activity exposes the full unknown operation action and retains filtering and provenance', async ({ page }) => {
  const apiCalls: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/')) apiCalls.push(`${request.method()} ${url.pathname}`);
  });
  await openAtTop(page, '/prototype/activity', 'Aktivität');
  await expect(page.getByRole('heading', { name: 'Offener Übungsauftrag', exact: true })).toBeVisible();
  const entries = page.locator('.timeline li');
  const open = page.getByRole('link', { name: 'Bestehenden Vorgang öffnen', exact: true });
  await expect(open).toBeInViewport({ ratio: 1 });
  expect((await open.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await expect(entries).toHaveCount(3);

  const filter = page.getByLabel('Quelle', { exact: true });
  for (const [source, action] of [
    ['DEMO', 'Analysequelle öffnen'],
    ['RESEARCH', 'Research-Aufgabe öffnen'],
    ['PAPER', 'Bestehenden Vorgang öffnen'],
  ]) {
    await filter.selectOption(source);
    await expect(entries).toHaveCount(1);
    await expect(entries.getByRole('link', { name: action, exact: true })).toBeVisible();
  }
  await filter.selectOption('all');
  await expect(entries).toHaveCount(3);

  await page.getByText('Vorgangsdetails', { exact: true }).click();
  await expect(page.getByText(/2026-11-23T09:00:00Z.*prototype-operation-01/)).toBeVisible();
  await open.tap();
  await expect(page).toHaveURL(/phase=status&status=UNKNOWN/);
  await page.getByRole('button', { name: 'Bestehenden Vorgang erneut prüfen', exact: true }).tap();
  await expect(page.getByText(/Derselbe Vorgang wurde erneut geprüft/)).toBeVisible();
  await page.getByText('Vorgangsdetails', { exact: true }).click();
  await expect(page.getByText(/prototype-operation-01 \/ prototype-key-01/)).toBeVisible();
  await expect(page.getByRole('link', { name: 'Neue Vorschau vorbereiten' })).toHaveCount(0);
  expect(apiCalls).toEqual([]);
});
