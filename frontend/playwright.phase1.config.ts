import { defineConfig } from '@playwright/test'
const evidence = process.env.YANXU_E2E_EVIDENCE || '../evidence/phase1-20261213-r1/e2e'
export default defineConfig({
  testDir: './e2e', testMatch: 'phase1.spec.ts', timeout: 3_600_000,
  expect: { timeout: 45_000 }, workers: 1,
  reporter: [['list'], ['junit', { outputFile: `${evidence}/junit.xml` }], ['html', { outputFolder: `${evidence}/html`, open: 'never' }]],
  outputDir: `${evidence}/test-results`,
  use: { baseURL: 'http://127.0.0.1:8001', viewport: { width: 1440, height: 1100 },
    screenshot: 'only-on-failure', trace: 'retain-on-failure', actionTimeout: 45_000 },
})
