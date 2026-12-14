import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const evidence = process.env.YANXU_E2E_EVIDENCE || '../evidence/phase1-20261213-r1/e2e'
const results: any = { mode: 'REAL_SKILL_NO_AI_NO_FIXTURE', steps: [], ids: {}, requests: {} }
async function job(page: any, id: string) {
  const response = await page.request.get(`/api/v1/jobs/${id}`)
  expect(response.ok()).toBeTruthy()
  return response.json()
}
async function waitState(page: any, id: string, state: string) {
  await expect.poll(async () => { try { return (await job(page, id)).state } catch { return '' } },
    { timeout: 300_000, intervals: [1000, 2000, 3000] }).toBe(state)
  return job(page, id)
}

test('P1-A08 newly generated snapshot, current read contract and uncached model workbench', async ({ page }) => {
  test.setTimeout(1_800_000)
  fs.mkdirSync(path.join(evidence, 'downloads'), { recursive: true })
  await page.request.post('/api/v1/auth/session')
  const versions = await (await page.request.get('/api/v1/versions?status=published&limit=500')).json()
  const base = versions.versions.filter((row: any) => row.security_name === '保利物业')
    .sort((a: any, b: any) => b.number - a.number)[0]
  expect(base).toBeTruthy()
  results.ids.base_version = base.id
  const before = await (await page.request.get(`/api/v1/versions/${base.id}`)).json()
  results.ids.base_content_hash = before.content_hash

  await page.goto('/new')
  await page.getByLabel('检索证券').fill('06049')
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await page.locator('.candidate').click()
  await page.getByLabel('任务类型').selectOption('market_snapshot')
  await page.getByLabel('启用该标的当前快照读取').check()
  await page.getByLabel('允许该标的提交行情快照').check()
  await page.getByRole('button', { name: '单独保存灰度开关' }).click()
  await page.getByLabel('价格（HKD）').fill('24.00')
  await page.getByLabel('报价时间').fill('2026-12-13T09:30:00+08:00')
  await page.getByLabel('公开来源 URL').fill('https://aka.doubaocdn.com/l/3yTZmAKQaU')
  await page.getByLabel('来源名称').fill('P1 浏览器隔离副本验收报价')
  await Promise.all([page.waitForURL(/\/tasks\?id=/), page.getByRole('button', { name: '确认并排队' }).click()])
  const jobId = new URL(page.url()).searchParams.get('id')!
  results.ids.snapshot_job = jobId
  const pending = await waitState(page, jobId, 'pending_review')
  expect(pending.version_id).toBeNull()
  expect(pending.snapshot_id).toBeTruthy()
  results.ids.snapshot = pending.snapshot_id
  results.steps.push('new-snapshot-real-skill-no-ai')

  await page.goto(`/research/${base.id}`)
  await expect(page.locator('.current-evaluation')).toContainText(pending.snapshot_id)
  await page.getByLabel('快照复核理由').fill('浏览器复核：报价、主锚、现金流和正式发布隔离一致')
  const confirmResponse = page.waitForResponse(r => r.url().includes(`/api/v1/snapshots/${pending.snapshot_id}/review`) && r.request().method() === 'POST')
  await page.getByRole('button', { name: '确认当前评估' }).click()
  expect((await (await confirmResponse).json()).state).toBe('effective')
  await expect(page.locator('.current-evaluation')).toContainText('当前评估')
  await expect(page.locator('.current-evaluation')).toContainText('24.00')
  await expect(page.locator('.current-evaluation')).toContainText('26.40')
  await expect(page.locator('.current-evaluation')).toContainText(jobId)
  const current = await (await page.request.get(`/api/v1/securities/${base.security_id}/current`)).json()
  expect(Number(current.published.price)).toBeCloseTo(26.40, 8)
  expect(Number(current.current.price)).toBeCloseTo(24.00, 8)
  expect(Number(current.current.safety_margin)).toBeCloseTo(0.1350, 3)
  expect(current.snapshot.id).toBe(pending.snapshot_id)
  expect(current.snapshot.state).toBe('effective')
  results.current = { published: current.published.price, current: current.current.price,
    safety_margin: current.current.safety_margin, validity: current.snapshot.validity }
  results.steps.push('manual-confirm-published-and-current-side-by-side')

  await page.goto('/new')
  await page.getByLabel('检索证券').fill('06049')
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await page.locator('.candidate').click()
  await page.getByLabel('任务类型').selectOption('market_snapshot')
  await page.getByLabel('启用该标的当前快照读取').check()
  await page.getByLabel('允许该标的提交行情快照').check()
  await page.getByRole('button', { name: '单独保存灰度开关' }).click()
  await page.getByLabel('价格（HKD）').fill('23.50')
  await page.getByLabel('报价时间').fill('2026-12-13T10:30:00+08:00')
  await page.getByLabel('公开来源 URL').fill('https://aka.doubaocdn.com/l/3yTZmAKQaU')
  await page.getByLabel('来源名称').fill('P1 浏览器驳回路径复核')
  await Promise.all([page.waitForURL(/\/tasks\?id=/), page.getByRole('button', { name: '确认并排队' }).click()])
  const rejectedJobId = new URL(page.url()).searchParams.get('id')!
  const rejectedPending = await waitState(page, rejectedJobId, 'pending_review')
  results.ids.rejected_job = rejectedJobId
  results.ids.rejected_snapshot = rejectedPending.snapshot_id
  await page.goto(`/research/${base.id}`)
  await page.getByLabel('快照复核理由').fill('浏览器复核：验证驳回不改变既有有效快照')
  const rejectResponse = page.waitForResponse(r => r.url().includes(`/api/v1/snapshots/${rejectedPending.snapshot_id}/review`) && r.request().method() === 'POST')
  await page.getByRole('button', { name: '驳回快照' }).click()
  expect((await (await rejectResponse).json()).state).toBe('rejected')
  const afterReject = await (await page.request.get(`/api/v1/securities/${base.security_id}/current`)).json()
  expect(afterReject.snapshot.id).toBe(pending.snapshot_id)
  expect(Number(afterReject.current.price)).toBeCloseTo(24.00, 8)
  results.steps.push('new-snapshot-rejected-without-replacing-effective')

  const after = await (await page.request.get(`/api/v1/versions/${base.id}`)).json()
  expect(after.content_hash).toBe(before.content_hash)
  expect(after.summary).toEqual(before.summary)
  expect(after.forecasts).toEqual(before.forecasts)
  expect(after.valuations).toEqual(before.valuations)
  expect(after.holdings).toEqual(before.holdings)
  expect(after.artifacts).toEqual(before.artifacts)
  expect(after.signals).toEqual(before.signals)
  results.steps.push('formal-version-model-artifacts-unchanged')

  await page.goto('/')
  const stock = page.locator('.stock-card').filter({ hasText: '保利物业' }).first()
  await expect(stock).toContainText('24.00')
  await expect(stock).toContainText('评估日 2026-12-13')
  const pool = await (await page.request.get('/api/v1/pool')).json()
  const poolRow = pool.stocks.find((row: any) => row.id === base.id)
  expect(Number(poolRow.price)).toBeCloseTo(24.00, 8)
  expect(poolRow.current_source).toBe('valuation_snapshot')
  const csv = await (await page.request.get('/api/v1/pool/export.csv')).text()
  expect(csv).toContain('06049.HK')
  expect(csv).toContain('valuation_snapshot')
  expect(csv).toContain('2026-12-13')
  fs.writeFileSync(path.join(evidence, 'pool-export.csv'), csv)
  const signals = await (await page.request.get('/api/v1/signals')).json()
  const ownSignals = signals.signals.filter((row: any) => row.version_id === base.id)
  expect(ownSignals.length).toBeGreaterThan(0)
  expect(ownSignals.every((row: any) => row.snapshot_id === pending.snapshot_id)).toBeTruthy()
  results.steps.push('pool-signals-csv-use-same-current-state')

  await page.goto(`/research/${base.id}`)
  await page.getByRole('tab', { name: '成果与验收' }).click()
  const downloadEvent = page.waitForEvent('download')
  await page.locator('a[href*="/artifacts/"]').first().click()
  const download = await downloadEvent
  await download.saveAs(path.join(evidence, 'downloads', download.suggestedFilename()))
  results.steps.push('original-artifact-download')
  await page.screenshot({ path: path.join(evidence, 'snapshot-current.png'), fullPage: true })

  await page.route(`**/api/v1/versions/${base.id}`, async route => {
    await new Promise(resolve => setTimeout(resolve, 1500))
    await route.continue()
  })
  await page.goto(`/model?version=${base.id}`, { waitUntil: 'domcontentloaded' })
  await page.getByLabel('试算目标年化').fill('0.15')
  await page.getByLabel('试算汇率').fill('0.90')
  await expect(page.getByLabel('2027E 派息率')).toBeVisible()
  await expect(page.getByLabel('试算目标年化')).toHaveValue('0.15')
  await expect.poll(async () => Number(await page.getByLabel('试算汇率').inputValue())).toBe(0.90)
  await page.getByLabel('2027E 派息率').fill('0.40')
  await expect(page.getByLabel('试算目标年化')).toHaveValue('0.15')
  await expect.poll(async () => Number(await page.getByLabel('试算汇率').inputValue())).toBe(0.90)
  results.steps.push('slow-response-does-not-overwrite-current-input')

  let responsePromise = page.waitForResponse(r => r.url().endsWith('/api/v1/simulations') && r.request().method() === 'POST', { timeout: 600_000 })
  await page.getByRole('button', { name: '运行三情景试算' }).click()
  let simulationResponse = await responsePromise
  results.requests.simulation = simulationResponse.request().postDataJSON()
  expect(Number(results.requests.simulation.target_return)).toBe(0.15)
  expect(Number(results.requests.simulation.fx_rate)).toBe(0.90)
  expect(Number(results.requests.simulation.drivers.payout.base)).toBe(0.40)
  let simulation = await simulationResponse.json()
  expect(simulation.deduplicated).toBe(false)
  expect(simulation.scenarios.base.target_return).toBe(0.15)
  expect(simulation.scenarios.base.caliber.fx).toBe(0.90)
  results.ids.simulation = simulation.id
  results.steps.push('uncached-non-default-request-and-response')
  fs.writeFileSync(path.join(evidence, 'browser-results.json'), JSON.stringify(results, null, 2))

  await page.getByLabel('同时计算 5×5 热力图（25 次真实重算，耗时较长）').check()
  responsePromise = page.waitForResponse(r => r.url().endsWith('/api/v1/simulations') && r.request().method() === 'POST', { timeout: 1_800_000 })
  await page.getByRole('button', { name: '运行三情景试算' }).click()
  simulationResponse = await responsePromise
  results.requests.heatmap = simulationResponse.request().postDataJSON()
  simulation = await simulationResponse.json()
  expect(simulation.deduplicated).toBe(false)
  expect(simulation.heatmap.values).toHaveLength(5)
  expect(simulation.heatmap.values.every((row: any[]) => row.length === 5)).toBeTruthy()
  expect(simulation.heatmap.values[2][2]).toBeCloseTo(simulation.scenarios.base.anchor, 10)
  expect(simulation.heatmap.x[2]).toBeCloseTo(0.40, 10)
  expect(simulation.scenarios.base.target_return).toBe(0.15)
  results.ids.heatmap_simulation = simulation.id
  results.steps.push('browser-heatmap-center-current-base')
  await expect(page.locator('.banner').last()).toContainText('实际生效：目标 15.00%')
  await page.screenshot({ path: path.join(evidence, 'model-current-input.png'), fullPage: true })

  const other = versions.versions.find((row: any) => row.id !== base.id && row.security_name === '网易')
  expect(other).toBeTruthy()
  await page.goto(`/model?version=${base.id}`, { waitUntil: 'domcontentloaded' })
  const versionSelect = page.locator('.form-field.full select')
  await versionSelect.selectOption(other.id)
  await expect(versionSelect).toHaveValue(other.id)
  await expect.poll(async () => Number(await page.getByLabel('试算目标年化').inputValue())).toBe(0.1)
  await expect(page.getByLabel('净现金计入比例')).toBeVisible()
  expect(results.ids.base_version).not.toBe(other.id)
  results.steps.push('late-base-response-cannot-overwrite-switched-version')

  fs.writeFileSync(path.join(evidence, 'browser-results.json'), JSON.stringify(results, null, 2))
  expect(results.steps.length).toBeGreaterThanOrEqual(8)
})
