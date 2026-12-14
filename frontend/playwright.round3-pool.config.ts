import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir:'./e2e',testMatch:'round3-pool.spec.ts',timeout:300000,workers:1,
  outputDir:'../evidence/round3/e2e/pool-final-test-results',
  reporter:[['list']],
  use:{baseURL:'http://127.0.0.1:8001',browserName:'chromium',headless:true,screenshot:'only-on-failure',trace:'retain-on-failure',actionTimeout:30000},
})
