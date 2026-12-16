import { defineConfig } from './apps/dashboard/node_modules/@playwright/test/index.mjs';

const baseURL = `http://127.0.0.1:${Number(process.env.IEF_E2E_PORT ?? 4200)}`;

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '**/*.spec.ts',
  timeout: 30_000,
  expect: { timeout: 10_000 },
  workers: 1,
  fullyParallel: false,
  reporter: [['list']],
  outputDir: './.tooling/output/playwright',
  use: {
    baseURL,
    browserName: 'chromium',
    screenshot: 'off',
    trace: 'off',
    video: 'off',
  },
  webServer: {
    command: 'node tests/e2e/server.mjs',
    url: `${baseURL}/__test/ready`,
    reuseExistingServer: false,
    timeout: 15_000,
  },
});
