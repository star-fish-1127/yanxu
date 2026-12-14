import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const evidence = process.env.YANXU_E2E_EVIDENCE || '../evidence/phase1-20261213-r1/e2e'
const phase = process.env.YANXU_RESTART_PHASE || 'pre'

async function auth(page: any) { expect((await page.request.post('/api/v1/auth/session')).ok()).toBeTruthy() }
async function job(page: any, id: string) { return (await page.request.get(`/api/v1/jobs/${id}`)).json() }
async function createSnapshot(page: any, price: string, sourceName: string) {
  await page.goto('/new')
  await page.getByLabel('检索证券').fill('06049')
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await page.locator('.candidate').click()
  await page.getByLabel('任务类型').selectOption('market_snapshot')
  await page.getByLabel('启用该标的当前快照读取').check()
  await page.getByLabel('允许该标的提交行情快照').check()
  await page.getByRole('button', { name: '单独保存灰度开关' }).click()
  await page.getByLabel('价格（HKD）').fill(price)
  await page.getByLabel('报价时间').fill('2026-12-13T11:00:00+08:00')
  await page.getByLabel('公开来源 URL').fill('https://aka.doubaocdn.com/l/3yTZmAKQaU')
  await page.getByLabel('来源名称').fill(sourceName)
  await Promise.all([page.waitForURL(/\/tasks\?id=/), page.getByRole('button', { name: '确认并排队' }).click()])
  const jobId = new URL(page.url()).searchParams.get('id')!
  await expect.poll(async () => (await job(page, jobId)).state, { timeout: 300_000 }).toBe('pending_review')
  const pending = await job(page, jobId)
  return { jobId, snapshotId: pending.snapshot_id }
}
async function mode(page: any, securityId: string, enabled: boolean) {
  await page.goto('/')
  return page.evaluate(async ({ securityId, enabled }) => {
    const csrf = document.cookie.split('; ').find(x => x.startsWith('yanxu_csrf='))?.split('=')[1] || ''
    const response = await fetch(`/api/v1/securities/${securityId}/snapshot-mode`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ read_enabled: enabled, write_enabled: enabled }),
    })
    return { status: response.status, body: await response.json() }
  }, { securityId, enabled })
}
function formal(detail: any) {
  const { content_hash, summary, forecasts, valuations, holdings, artifacts, signals } = detail
  return { content_hash, summary, forecasts, valuations, holdings, artifacts, signals }
}

test('P1-A07-A09 real service restart with pending snapshot and kill switch', async ({ page }) => {
  fs.mkdirSync(evidence, { recursive: true })
  await auth(page)
  const versions = (await (await page.request.get('/api/v1/versions?status=published&limit=500')).json()).versions
  const base = versions.filter((row: any) => row.security_name === '保利物业').sort((a: any, b: any) => b.number - a.number)[0]
  expect(base).toBeTruthy()
  const baseId = base.id
  if (phase === 'pre') {
    expect((await mode(page, base.security_id, true)).status).toBe(200)
    const effective = await createSnapshot(page, '24.00', 'P1 真实重启原有有效快照')
    await page.goto(`/research/${baseId}`)
    await page.getByLabel('快照复核理由').fill('真实重启前置有效快照，报价和现金流已复核')
    const approvalResponse = page.waitForResponse(r => r.url().includes(`/api/v1/snapshots/${effective.snapshotId}/review`) && r.request().method() === 'POST')
    await page.getByRole('button', { name: '确认当前评估' }).click()
    const approved = await (await approvalResponse).json()
    expect(approved.state).toBe('effective')
    const pending = await createSnapshot(page, '25.00', 'P1 真实重启待确认任务')
    const detail = await (await page.request.get(`/api/v1/versions/${baseId}`)).json()
    const disabled = await mode(page, base.security_id, false)
    expect(disabled.status).toBe(200)
    const current = await (await page.request.get(`/api/v1/securities/${base.security_id}/current`)).json()
    expect(current.read_enabled).toBe(false)
    expect(current.snapshot).toBeNull()
    expect((await page.request.get(`/api/v1/snapshots/${effective.snapshotId}`)).ok()).toBeTruthy()
    fs.writeFileSync(path.join(evidence, 'restart-pre.json'), JSON.stringify({
      pending_job: pending.jobId, pending_snapshot: pending.snapshotId, effective_snapshot: effective.snapshotId,
      formal: formal(detail), current, disabled: disabled.body,
    }, null, 2))
  } else {
    const pre = JSON.parse(fs.readFileSync(path.join(evidence, 'restart-pre.json'), 'utf8'))
    expect((await job(page, pre.pending_job)).state).toBe('pending_review')
    expect((await (await page.request.get(`/api/v1/snapshots/${pre.pending_snapshot}`)).json()).state).toBe('pending_review')
    const detail = await (await page.request.get(`/api/v1/versions/${baseId}`)).json()
    expect(formal(detail)).toEqual(pre.formal)
    let current = await (await page.request.get(`/api/v1/securities/${base.security_id}/current`)).json()
    expect(current.read_enabled).toBe(false)
    expect(current.snapshot).toBeNull()
    const enabled = await mode(page, base.security_id, true)
    expect(enabled.status).toBe(200)
    current = await (await page.request.get(`/api/v1/securities/${base.security_id}/current`)).json()
    expect(current.read_enabled).toBe(true)
    expect(current.snapshot.id).toBe(pre.effective_snapshot)
    expect(current.snapshot.id).not.toBe(pre.pending_snapshot)
    await page.goto(`/research/${baseId}`)
    await page.getByLabel('快照复核理由').fill('真实重启后待确认记录完整，按验收流程驳回')
    const response = page.waitForResponse(r => r.url().includes(`/api/v1/snapshots/${pre.pending_snapshot}/review`) && r.request().method() === 'POST')
    await page.getByRole('button', { name: '驳回快照' }).click()
    expect((await (await response).json()).state).toBe('rejected')
    const final = await (await page.request.get(`/api/v1/securities/${base.security_id}/current`)).json()
    expect(final.snapshot.id).toBe(pre.effective_snapshot)
    fs.writeFileSync(path.join(evidence, 'restart-post.json'), JSON.stringify({
      pending_job: pre.pending_job, pending_snapshot: pre.pending_snapshot, pending_final_state: 'rejected',
      effective_snapshot: final.snapshot.id, formal: formal(await (await page.request.get(`/api/v1/versions/${baseId}`)).json()),
      enabled: enabled.body, restart_preserved: true,
    }, null, 2))
  }
})
