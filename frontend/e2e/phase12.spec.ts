import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const evidence = process.env.YANXU_E2E_EVIDENCE || '../evidence/phase12-20261213-r1/e2e'
const seedFile = process.env.YANXU_E2E_SEED_FILE
if (!seedFile) throw new Error('YANXU_E2E_SEED_FILE is required')
const seed = JSON.parse(fs.readFileSync(seedFile, 'utf8'))
const results: any = { mode: 'REAL_BROWSER_NEW_VERSION_NO_EXTERNAL_AI', seed, steps: [], ids: {} }
async function job(page: any, id: string) { return (await page.request.get(`/api/v1/jobs/${id}`)).json() }

 test('P12 joint browser snapshot task review finance trace cashflow and actual comparison', async ({ page }) => {
  test.setTimeout(900_000)
  fs.mkdirSync(evidence, { recursive: true })
  await page.request.post('/api/v1/auth/session')
  const before = await (await page.request.get(`/api/v1/versions/${seed.version_id}`)).json()

  await page.goto('/new')
  await page.getByLabel('检索证券').fill('06049')
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await page.locator('.candidate').click()
  await page.getByLabel('任务类型').selectOption('market_snapshot')
  await expect(page.getByLabel('启用该标的当前快照读取')).toBeChecked()
  await expect(page.getByLabel('允许该标的提交行情快照')).toBeChecked()
  results.steps.push('snapshot-mode-read-independently')
  await page.getByLabel('启用该标的当前快照读取').uncheck() // Deliberately do not save this UI-only change.
  await page.getByLabel('价格（HKD）').fill('24.00')
  // Quote freshness is a real rule (quote day must equal the evaluation day), so the
  // dates are derived from "now" instead of a literal that goes stale the next day.
  const hkStamp = (when: Date) => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Hong_Kong', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(when).replace(' ', 'T') + '+08:00'
  const quoteAt = hkStamp(new Date(Date.now() - 3_600_000))
  const quoteDay = quoteAt.slice(0, 10)
  await page.getByLabel('研究截止日').fill(quoteDay)
  await page.getByLabel('报价时间').fill(quoteAt)
  await page.getByLabel('公开来源 URL').fill('https://aka.doubaocdn.com/l/3yTZmAKQaU')
  await page.getByLabel('来源名称').fill('P12 本轮浏览器新生成快照')
  await Promise.all([page.waitForURL(/\/tasks\?id=/), page.getByRole('button', { name: '确认并排队' }).click()])
  const jobId = new URL(page.url()).searchParams.get('id')!
  results.ids.snapshot_job = jobId
  const modeAfterSubmit = await (await page.request.get(`/api/v1/securities/${seed.security_id}/snapshot-mode`)).json()
  expect(modeAfterSubmit.read_enabled).toBe(true)
  expect(modeAfterSubmit.write_enabled).toBe(true)
  results.steps.push('submit-does-not-overwrite-mode')
  await expect.poll(async () => (await job(page, jobId)).state, { timeout: 300_000, intervals: [1000, 2000, 3000] }).toBe('pending_review')
  const pending = await job(page, jobId)
  expect(pending.version_id).toBeNull()
  expect(pending.base_version_id).toBe(seed.version_id)
  expect(pending.snapshot_id).toBeTruthy()
  results.ids.snapshot = pending.snapshot_id

  await page.reload()
  const reviewLink = page.getByRole('link', { name: '复核本次行情快照 →' })
  await expect(reviewLink).toBeVisible()
  await reviewLink.click()
  await expect(page).toHaveURL(new RegExp(`/research/${seed.version_id}\\?snapshot=${pending.snapshot_id}`))
  await expect(page.getByText('任务中心定位', { exact: true })).toBeVisible()
  await page.getByLabel('快照复核理由').fill('P12 浏览器复核：任务定位、报价、门槛和现金流一致')
  const approvalResponse = page.waitForResponse(r => r.url().includes(`/api/v1/snapshots/${pending.snapshot_id}/review`) && r.request().method() === 'POST')
  await page.getByRole('button', { name: '确认当前评估' }).click()
  const approval = await approvalResponse
  const approvalBody = await approval.json()
  expect(approval.ok(), JSON.stringify(approvalBody)).toBeTruthy()
  expect(approvalBody.state).toBe('effective')
  const current = await (await page.request.get(`/api/v1/securities/${seed.security_id}/current`)).json()
  expect(current.current_is_valid).toBe(true)
  expect(Number(current.current.price)).toBeCloseTo(24.00, 8)
  expect(Number(current.current.safety_margin)).toBeCloseTo(0.1350, 3)
  expect(Number(current.current.target_return)).toBeCloseTo(0.10, 8)
  expect(Number(current.current.margin_required)).toBeCloseTo(0.20, 8)
  results.current = { price: current.current.price, safety_margin: current.current.safety_margin,
    target_return: current.current.target_return, margin_required: current.current.margin_required }
  results.steps.push('task-center-to-exact-snapshot-and-confirm')

  const after = await (await page.request.get(`/api/v1/versions/${seed.version_id}`)).json()
  expect(after.content_hash).toBe(before.content_hash)
  expect(after.summary).toEqual(before.summary)
  expect(after.forecasts).toEqual(before.forecasts)
  expect(after.holdings).toEqual(before.holdings)
  expect(after.artifacts).toEqual(before.artifacts)
  results.steps.push('published-version-and-artifacts-unchanged')

  await page.getByRole('tab', { name: '盈利与现金流' }).click()
  await page.getByLabel('复盘对应预测').selectOption(seed.forecast_id)
  await page.getByLabel('已核验实际事实').selectOption(seed.actual_fact_id)
  const compareResponse = page.waitForResponse(r => r.url().endsWith('/api/v1/finance/actuals/compare') && r.request().method() === 'POST')
  await page.getByRole('button', { name: '比较所选预测与实际事实' }).click()
  const compared = await (await compareResponse).json()
  expect(Number(compared.rate)).toBeCloseTo(0.05, 8)
  expect(compared.forecast_id).toBe(seed.forecast_id)
  expect(compared.fact_id).toBe(seed.actual_fact_id)
  await expect(page.locator('table').last()).toContainText('5.00%')
  results.ids.actual_record = compared.id
  results.steps.push('frontend-explicit-forecast-fact-comparison')

  await page.getByRole('tab', { name: '持有期回报' }).click()
  const flows = page.getByRole('table', { name: '逐笔现金流' })
  await expect(flows).toBeVisible()
  expect(await flows.locator('tbody tr').count()).toBeGreaterThan(10)
  await expect(flows).toContainText('buy')
  await expect(flows).toContainText('exit')
  await expect(flows).toContainText('dividend')
  results.steps.push('new-version-normalized-cashflows-visible')

  await page.getByRole('tab', { name: '来源与版本' }).click()
  await expect(page.getByText('版本事实关联与原始披露')).toBeVisible()
  await expect(page.getByText('deep.hist.revenue', { exact: false })).toBeVisible()
  await expect(page.getByText('第 18 页合并利润表', { exact: false })).toBeVisible()
  results.steps.push('version-fact-source-trace-visible')

  await page.goto(`/finance?security=${seed.security_id}&version=${seed.version_id}`)
  await expect(page.getByRole('heading', { name: '财务事实与复盘底座' })).toBeVisible()
  const historicalFact = page.locator('tr').filter({ hasText: 'revenue' }).filter({ hasText: '2025A' }).first()
  await historicalFact.getByRole('button', { name: '查看追溯' }).click()
  await expect(page.locator('.event').last()).toContainText('第 18 页合并利润表')
  await page.getByRole('button', { name: '生成只读候选' }).click()
  await expect(page.getByText(/已核验 \d+ · 待核验 \d+ · 冲突 \d+/)).toBeVisible()
  const linksOf = (body: any) => body.research_facts || []
  const lineageBefore = await (await page.request.get(`/api/v1/finance/versions/${seed.version_id}`)).json()
  const boundFactIds = linksOf(lineageBefore).map((item: any) => String(item.fact_id ?? item.fact?.id ?? item.id))
  const repairBatches: string[] = []
  const repairCreated: number[] = []
  for (let run = 0; run < 2; run++) {
    const repairResponse = page.waitForResponse(r => r.url().endsWith('/api/v1/finance/legacy/repair') && r.request().method() === 'POST')
    await page.getByRole('button', { name: '仅关联已核验候选并记录批次' }).click()
    const repaired = await (await repairResponse).json()
    repairBatches.push(repaired.batch_id)
    repairCreated.push(repaired.created_count)
  }
  // This seed already carried the revenue lineage through the explicit job binding, so
  // the page repair must add nothing and must not fork a second audit batch. The
  // "creates exactly one, then 0 on retry" path is asserted at the API level in
  // test_review_1214.py / test_phase2_finance.py and in the finance browser probe.
  expect(repairCreated).toEqual([0, 0])
  expect(repairBatches[1]).toBe(repairBatches[0])
  const lineageAfter = await (await page.request.get(`/api/v1/finance/versions/${seed.version_id}`)).json()
  const revenueLinks = linksOf(lineageAfter).filter((item: any) => String(item.fact_id ?? item.fact?.id ?? item.id) === seed.hist_fact_id)
  expect(revenueLinks.length).toBe(1)
  expect(String(revenueLinks[0].field_path)).toBe('deep.hist.revenue')
  expect(revenueLinks[0].role).toBe('input')
  expect(linksOf(lineageAfter).map((item: any) => String(item.fact_id ?? item.fact?.id ?? item.id))).toEqual(boundFactIds)
  results.ids.repair_batch = repairBatches[0]
  results.steps.push('frontend-legacy-candidates-and-idempotent-repair')

  await page.goto('/new')
  await page.getByLabel('检索证券').fill('06049')
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await page.locator('.candidate').click()
  await page.getByLabel('任务类型').selectOption('financial_update')
  await page.locator(`[data-fact-binding="${seed.hist_fact_id}"]`).selectOption('deep.hist.revenue')
  await Promise.all([page.waitForURL(/\/tasks\?id=/), page.getByRole('button', { name: '确认并排队' }).click()])
  const compiledJobId = new URL(page.url()).searchParams.get('id')!
  await expect.poll(async () => (await job(page, compiledJobId)).state, { timeout: 300_000 }).toBe('pending_review')
  const compiledJob = await job(page, compiledJobId)
  const compiledVersion = await (await page.request.get(`/api/v1/versions/${compiledJob.version_id}`)).json()
  expect(compiledVersion.inputs.deep.hist.revenue).toBeCloseTo(171.26, 6)
  const compiledFinance = await (await page.request.get(`/api/v1/finance/versions/${compiledJob.version_id}`)).json()
  expect(compiledFinance.research_facts.some((row: any) => row.fact.id === seed.hist_fact_id && row.field_path === 'deep.hist.revenue')).toBeTruthy()
  results.ids.compiled_job = compiledJobId
  results.ids.compiled_version = compiledJob.version_id
  results.steps.push('frontend-selected-fact-compiled-before-model')
  await page.screenshot({ path: path.join(evidence, 'phase12-joint.png'), fullPage: true })
  fs.writeFileSync(path.join(evidence, 'browser-results.json'), JSON.stringify(results, null, 2))
  expect(results.steps.length).toBeGreaterThanOrEqual(9)
})
