import { defineConfig } from '@playwright/test'

const runtimeEnv = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env
const evidence = runtimeEnv?.YANXU_E2E_EVIDENCE || '../evidence/e2e'

export default defineConfig({
  testDir: './e2e',
  timeout: 120_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [
    ['list'],
    ['junit', { outputFile: `${evidence}/junit.xml` }],
    ['html', { outputFolder: `${evidence}/html`, open: 'never' }],
  ],
  outputDir: `${evidence}/test-results`,
  use: {
    baseURL: runtimeEnv?.YANXU_E2E_BASE_URL || 'http://127.0.0.1:8000',
    viewport: { width: 1440, height: 1000 },
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
})
