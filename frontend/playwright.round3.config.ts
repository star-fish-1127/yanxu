import { defineConfig } from '@playwright/test'
const env = (globalThis as { process?: { env?: Record<string,string|undefined> } }).process?.env
const evidence = env?.YANXU_E2E_EVIDENCE || '../evidence/round3/e2e'
export default defineConfig({
  testDir: './e2e',
  testMatch: 'round3.spec.ts',
  timeout: 900_000,
  expect: { timeout: 30_000 },
  workers: 1,
  reporter: [['list'], ['junit',{outputFile:`${evidence}/junit.xml`}], ['html',{outputFolder:`${evidence}/html`,open:'never'}]],
  outputDir: `${evidence}/test-results`,
  use: { baseURL: 'http://127.0.0.1:8001', viewport:{width:1440,height:1000}, screenshot:'only-on-failure', trace:'retain-on-failure', actionTimeout:30_000 },
})
