import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
const evidence = process.env.YANXU_E2E_EVIDENCE || '../evidence/phase1-20261213-r1/e2e'
test('P1-A08 legacy missing thresholds stay unknown and risk/date remain visible', async ({ page }) => {
  const fixture = JSON.parse(fs.readFileSync(path.join(evidence, 'legacy-fixture.json'), 'utf8'))
  await page.request.post('/api/v1/auth/session')
  await page.goto(`/research/${fixture.id}`)
  await expect(page.locator('.current-evaluation')).toContainText('目标年化 未知')
  await expect(page.locator('.current-evaluation')).toContainText('要求安全边际 未知')
  await expect(page.locator('.page-head')).toContainText('2020-01-02')
  await page.getByRole('tab', { name: '信号与阻断' }).click()
  await expect(page.locator('main')).toContainText('旧版阻断信号')
  await expect(page.locator('main')).toContainText('红')
  await expect(page.locator('main')).toContainText('2020-01-02')
  await page.screenshot({ path: path.join(evidence, 'legacy-missing-fields.png'), fullPage: true })
  fs.writeFileSync(path.join(evidence, 'legacy-browser-results.json'), JSON.stringify({
    fixture_id: fixture.id, marker: fixture.marker, target_return: '未知', margin_required: '未知',
    risk_visible: true, date_visible: true,
  }, null, 2))
})
