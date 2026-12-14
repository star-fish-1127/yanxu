import { test, expect } from '@playwright/test'
import path from 'node:path'

const V1 = '8dd72e55-a49e-4109-becf-a82b1f7b9bce'
const V2 = '157b23f4-4a55-46bf-ab24-dfc426372003'
const shots = path.resolve(process.cwd(), '../evidence/screenshots')
const downloads = path.resolve(process.cwd(), '../evidence/downloads')

test('股票池默认五套正式成果，演示样本隔离', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.stock-card')).toHaveCount(5)
  await expect(page.getByRole('link', { name: '保利物业', exact: true })).toBeVisible()
  await expect(page.getByText('中海油', { exact: true })).toHaveCount(0)
  await page.getByLabel('显示演示/合成样本').check()
  await expect(page.locator('.stock-card')).toHaveCount(7)
  await page.getByLabel('显示演示/合成样本').uncheck()
  await expect(page.locator('.stock-card')).toHaveCount(5)
  await page.screenshot({ path: `${shots}/01-pool.png`, fullPage: true })
})

test('研究七页签与真实 Word 下载', async ({ page }) => {
  await page.goto(`/research/${V1}`)
  const tabs = ['总览', '盈利与现金流', '估值与预测', '持有期回报', '信号与阻断', '成果与验收', '来源与版本']
  for (const name of tabs) await expect(page.getByRole('tab', { name, exact: true })).toBeVisible()
  await page.getByRole('tab', { name: '成果与验收' }).click()
  await expect(page.getByText('legacy_recalc', { exact: true })).toBeVisible()
  const waiting = page.waitForEvent('download')
  await page.getByRole('link', { name: '保利物业深度研究报告.docx', exact: true }).click()
  const download = await waiting
  await download.saveAs(`${downloads}/e2e-保利物业深度研究报告.docx`)
  expect(download.suggestedFilename()).toBe('保利物业深度研究报告.docx')
  await page.screenshot({ path: `${shots}/02-research-artifacts.png`, fullPage: true })
})

test('估值实验室调用后端精确计算', async ({ page }) => {
  await page.goto('/lab')
  await page.getByRole('button', { name: '计算', exact: true }).click()
  await expect(page.getByText('20.00%', { exact: true })).toBeVisible()
  await expect(page.getByText('25.00%', { exact: true })).toBeVisible()
  await expect(page.getByText('80.00 HKD', { exact: true })).toBeVisible()
})

test('三情景和 5×5 中心格来自真实重算且已归档', async ({ page }) => {
  test.setTimeout(3_600_000)
  await page.goto(`/model?version=${V1}`)
  await expect(page.getByRole('spinbutton').first()).toHaveValue('0.5')
  await page.getByLabel('同时计算 5×5 热力图（25 次真实重算，耗时较长）').check()
  const response = page.waitForResponse(r => r.url().endsWith('/api/v1/simulations') && r.request().method() === 'POST', { timeout: 3_000_000 })
  await page.getByRole('button', { name: '运行三情景试算' }).click()
  expect((await response).ok()).toBeTruthy()
  await expect(page.getByText(/试算 ID/)).toBeVisible()
  await expect(page.getByText('24.20 HKD', { exact: true })).toBeVisible()
  await expect(page.getByText('27.75 HKD', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('30.91 HKD', { exact: true })).toBeVisible()
  const table = page.getByRole('table')
  await expect(table.locator('tr')).toHaveCount(6)
  await expect(table.locator('tr').nth(3).locator('th,td').nth(3)).toHaveText('27.75')
  await page.screenshot({ path: `${shots}/03-model-heatmap.png`, fullPage: true })
})

test('豆包诊断与真实任务事件均不伪造成功', async ({ page }) => {
  await page.goto('/agents')
  await page.getByRole('button', { name: '仅诊断安装与帮助' }).click()
  await expect(page.getByText(/doubao 2\.40\.2/)).toBeVisible()
  await expect(page.getByText('自动回退：无', { exact: false })).toBeVisible()
  await page.goto('/tasks?id=18ca4843-b067-4704-97db-1eba5b8a6e81')
  await expect(page.getByText(/auth_required/)).toBeVisible()
  await expect(page.getByText('#4 失败', { exact: true })).toBeVisible()
})

test('繁体别名检索与三十条术语', async ({ page }) => {
  await page.goto('/new')
  await page.getByPlaceholder('例如 06049 或 保利物業').fill('保利物業')
  await page.getByRole('button', { name: '检索', exact: true }).click()
  await expect(page.getByText('保利物业', { exact: true })).toBeVisible()
  await page.goto('/glossary')
  await expect(page.locator('.grid-2 .card')).toHaveCount(30)
})

test('六份研究七页签均可打开且无未渲染值', async ({ page }) => {
  await page.goto('/')
  const response = await page.request.get('/api/v1/pool?include_demo=true')
  const stocks = (await response.json()).stocks.filter((row: any) => row.security_name !== '示例收息公司')
  expect(stocks).toHaveLength(6)
  const tabs = ['总览', '盈利与现金流', '估值与预测', '持有期回报', '信号与阻断', '成果与验收', '来源与版本']
  for (const stock of stocks) {
    await page.goto(`/research/${stock.id}`)
    for (const name of tabs) {
      await page.getByRole('tab', { name, exact: true }).click()
      const content = await page.locator('main').innerText()
      expect(content).not.toContain('undefined')
      expect(content).not.toContain('NaN')
    }
  }
})

test('股票池筛选与 CSV 导出顺序一致', async ({ page }) => {
  await page.goto('/')
  const query = 'include_demo=false&price_to_line=true&sort=price&order=asc'
  const response = await page.request.get(`/api/v1/pool?${query}`)
  const stocks = (await response.json()).stocks
  const csv = await (await page.request.get(`/api/v1/pool/export.csv?${query}`)).text()
  const lines = csv.trim().split(/\r?\n/)
  expect(lines).toHaveLength(stocks.length + 1)
  stocks.forEach((stock: any, index: number) => expect(lines[index + 1]).toContain(stock.ticker))
})

test('增长型网易三情景真实重算', async ({ page }) => {
  test.setTimeout(3_600_000)
  await page.goto('/model?version=9ba23355-181d-4830-b62e-fabfd6de25a5')
  await expect(page.getByRole('spinbutton').first()).not.toHaveValue('')
  const initialResponse = page.waitForResponse(r => r.url().endsWith('/api/v1/simulations') && r.request().method() === 'POST', { timeout: 3_000_000 })
  await page.getByRole('button', { name: '运行三情景试算' }).click()
  expect((await initialResponse).ok()).toBeTruthy()
  await expect(page.getByText(/试算 ID/)).toBeVisible()
  await expect(page.locator('.grid-3 > .card')).toHaveCount(3)
  await expect(page.getByText('主锚', { exact: true })).toHaveCount(3)
  await page.getByRole('spinbutton').first().fill('0.8')
  const updatedResponse = page.waitForResponse(r => r.url().endsWith('/api/v1/simulations') && r.request().method() === 'POST', { timeout: 3_000_000 })
  await page.getByRole('button', { name: '运行三情景试算' }).click()
  expect((await updatedResponse).ok()).toBeTruthy()
  await expect(page.locator('.grid-3 > .card').nth(1)).toContainText('163.65 HKD')
})

test('周期型演示版本仅隔离试算', async ({ page }) => {
  test.setTimeout(3_600_000)
  await page.goto('/model?version=f50e9e0e-579e-446f-b87a-b34641f62f2a')
  await expect(page.getByRole('spinbutton').first()).not.toHaveValue('')
  const response = page.waitForResponse(r => r.url().endsWith('/api/v1/simulations') && r.request().method() === 'POST', { timeout: 3_000_000 })
  await page.getByRole('button', { name: '运行三情景试算' }).click()
  expect((await response).ok()).toBeTruthy()
  await expect(page.getByText(/试算 ID/)).toBeVisible()
  await expect(page.locator('.grid-3 > .card')).toHaveCount(3)
  await expect(page.getByText('已保存，未覆盖正式版本。')).toBeVisible()
})

test('信号页使用最新发布版本', async ({ page }) => {
  await page.goto('/signals')
  await expect(page.locator('.data-table tbody tr')).toHaveCount(30)
  await expect(page.locator('a[href*="/research/157b23f4-4a55-46bf-ab24-dfc426372003"]')).toHaveCount(6)
})

test('档案抽屉展示真实文件和哈希', async ({ page }) => {
  await page.goto('/archives')
  await page.getByRole('button', { name: '查看文件' }).first().click()
  await expect(page.getByRole('heading', { name: /保利物业 · V2/ })).toBeVisible()
  await expect(page.getByRole('link', { name: '保利物业深度研究报告.docx', exact: true })).toBeVisible()
  await expect(page.locator('.el-drawer .code').first()).not.toBeEmpty()
})

test('V1 与 V2 比较只呈现真实价格变化', async ({ page }) => {
  await page.goto('/compare')
  const selects = page.locator('.form-field select')
  await selects.nth(0).selectOption({ label: '保利物业' })
  await selects.nth(1).selectOption(V1)
  await selects.nth(2).selectOption(V2)
  await page.getByRole('button', { name: '开始比较' }).click()
  const price = page.getByRole('row', { name: /股价/ })
  await expect(price).toContainText('25.92')
  await expect(price).toContainText('26.40')
  await expect(price).toContainText('0.4800')
})

test('真实 V2 四项验收与人工发布门禁', async ({ page }) => {
  await page.goto(`/research/${V2}`)
  await page.getByRole('tab', { name: '成果与验收' }).click()
  for (const name of ['verify_tracker', 'verify_deep_acceptance', 'verify_report', 'verify_holding']) {
    await expect(page.getByText(name, { exact: true })).toBeVisible()
  }
  await expect(page.locator('.tag.success', { hasText: 'passed' })).toHaveCount(4)
  if (await page.getByText('待人工复核', { exact: true }).isVisible()) {
    await page.locator('textarea').fill('联调复核：真实 Wind 2026-12-11 收盘价 26.40；四项 Skill 验收通过；成果哈希与报告口径一致。')
    page.once('dialog', dialog => dialog.accept())
    await page.getByRole('button', { name: '通过并发布' }).click()
  }
  await expect(page.getByText('已发布', { exact: true })).toBeVisible()
  await page.getByRole('tab', { name: '来源与版本' }).click()
  await expect(page.getByText(/联调复核：真实 Wind/)).toBeVisible()
  await page.screenshot({ path: `${shots}/04-v2-published.png`, fullPage: true })
})
