import { defineConfig } from '@playwright/test'
const evidence = process.env.YANXU_E2E_EVIDENCE || '../evidence/phase1-20261213-r1/e2e/restart'
export default defineConfig({
  testDir: './e2e', testMatch: 'phase1-restart.spec.ts', timeout: 360_000,
  expect: { timeout: 45_000 }, workers: 1, reporter: [['list'], ['junit', { outputFile: `${evidence}/junit-${process.env.YANXU_RESTART_PHASE || 'unknown'}.xml` }]],
  outputDir: `${evidence}/test-results-${process.env.YANXU_RESTART_PHASE || 'unknown'}`,
  use: { baseURL: process.env.YANXU_E2E_BASE_URL || 'http://127.0.0.1:8001', viewport: { width: 1440, height: 1000 }, screenshot: 'only-on-failure' },
})
