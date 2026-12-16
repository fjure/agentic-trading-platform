import { expect, test, type Page } from '../../apps/dashboard/node_modules/@playwright/test/index.mjs';

const strategyPath = '/prototype/strategies/trend-long-flat?version=1';

async function settleRouterScroll(page: Page) {
  await page.evaluate(() => new Promise<void>(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  }));
}

for (const viewport of [{ width: 390, height: 844 }, { width: 320, height: 740 }]) {
  test.describe(`mobile strategy at ${viewport.width} × ${viewport.height}`, () => {
    test.use({ viewport, isMobile: true, hasTouch: true, reducedMotion: 'reduce' });

    test('keyboard activation reveals and focuses the requested strategy section', async ({ page }) => {
      const apiCalls: string[] = [];
      page.on('request', request => {
        const path = new URL(request.url()).pathname;
        if (path.startsWith('/api/')) apiCalls.push(`${request.method()} ${path}`);
      });

      await page.goto(strategyPath);
      await expect(page.getByRole('heading', { name: 'Strategie verstehen', exact: true })).toBeFocused();

      await page.getByRole('link', { name: 'Historische Ergebnisse ansehen', exact: true }).press('Enter');
      await expect(page).toHaveURL(/[?&]phase=evidence(?:&|$)/);
      const evidence = page.getByRole('heading', { name: 'Historische Ergebnisse', exact: true });
      await expect(evidence).toBeFocused();
      await settleRouterScroll(page);
      await expect(evidence).toBeInViewport({ ratio: 1 });

      await page.getByRole('link', { name: 'Eignung für das Übungskonto prüfen', exact: true }).press('Enter');
      await expect(page).toHaveURL(/[?&]phase=eligibility(?:&|$)/);
      const eligibility = page.getByRole('heading', { name: 'Eignung für das Übungskonto', exact: true });
      await expect(eligibility).toBeFocused();
      await settleRouterScroll(page);
      await expect(eligibility).toBeInViewport({ ratio: 1 });
      await expect(evidence).toBeVisible();

      const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(scrollWidth).toBeLessThanOrEqual(viewport.width);
      expect(apiCalls).toEqual([]);
    });
  });
}

test('versioned direct links retain the source dates behind the historical summary', async ({ page }) => {
  await page.goto(`${strategyPath}&phase=evidence`);
  await expect(page.getByRole('heading', { name: 'Historische Ergebnisse', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Eignung für das Übungskonto', exact: true })).toHaveCount(0);
  const results = page.getByRole('region', { name: 'Historische Ergebnisse', exact: true });
  await expect(results.getByText(/1\. Januar bis zum 31\. Dezember 2025/)).toBeVisible();
  const exactDate = results.getByText('2025-01-01T00:00:00Z', { exact: true });
  await expect(exactDate).toBeHidden();
  await results.getByText('Daten und Testabschnitte', { exact: true }).click();
  await expect(exactDate).toBeVisible();

  await page.goto(`${strategyPath}&phase=eligibility`);
  await expect(page.getByRole('heading', { name: 'Historische Ergebnisse', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Eignung für das Übungskonto', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/version=1&phase=eligibility$/);
});
