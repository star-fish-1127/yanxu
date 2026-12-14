import { defineConfig } from '@playwright/test'
const evidence = process.env.YANXU_E2E_EVIDENCE || '../evidence/phase1-20261213-r1/e2e'
export default defineConfig({
  testDir: './e2e', testMatch: 'phase1-legacy.spec.ts', timeout: 120_000, workers: 1,
  reporter: [['list'], ['junit', { outputFile: `${evidence}/legacy-junit.xml` }]],
  outputDir: `${evidence}/legacy-test-results`,
  use: { baseURL: process.env.YANXU_E2E_BASE_URL || 'http://127.0.0.1:8001', viewport: { width: 1440, height: 1000 }, screenshot: 'only-on-failure' },
})
