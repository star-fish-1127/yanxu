import { test,expect,Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const evidence=process.env.YANXU_E2E_EVIDENCE||'../evidence/round3/e2e'
const results:any={agent_mode:'CONTROLLED_FIXTURE_NOT_REAL_DOUBAO',steps:[],ids:{}}
async function job(page:Page,id:string){const r=await page.request.get(`/api/v1/jobs/${id}`);expect(r.ok()).toBeTruthy();return r.json()}
async function waitState(page:Page,id:string,state:string){await expect.poll(async()=>{try{return (await job(page,id)).state}catch{return ''}},{timeout:300_000,intervals:[1000,2000,3000]}).toBe(state);return job(page,id)}
async function submit(page:Page){await Promise.all([page.waitForURL(/\/tasks\?id=/),page.getByRole('button',{name:'确认并排队'}).click()]);return new URL(page.url()).searchParams.get('id')!}
async function retry(page:Page,id:string){await page.goto(`/tasks?id=${id}`);const response=page.waitForResponse(r=>r.url().includes(`/api/v1/jobs/${id}/retry`)&&r.request().method()==='POST');await page.getByRole('button',{name:'重试新任务'}).click();return (await (await response).json()).job_id as string}
async function selectSecurity(page:Page){await page.goto('/new');await page.getByLabel('检索证券').fill('98765');await page.getByRole('button',{name:'检索',exact:true}).click();await page.locator('.candidate').click();await expect(page.getByRole('button',{name:'确认并排队'})).toBeVisible()}
async function openVersion(page:Page,id:string){const data=await job(page,id);expect(data.version_id).toBeTruthy();await page.goto(`/research/${data.version_id}`);await expect(page.locator('.page-head')).toContainText('第三轮浏览器固定证券');return data.version_id as string}
async function publish(page:Page,versionId:string,reason:string){await page.getByPlaceholder('记录证据、模型和成果的复核结论').fill(reason);await page.getByRole('button',{name:'通过并发布'}).click();await expect(page.locator('.page-head')).toContainText('已发布');const r=await page.request.get(`/api/v1/versions/${versionId}`);expect((await r.json()).status).toBe('published')}
async function verifySignals(page:Page){await page.getByRole('tab',{name:'信号与阻断'}).click();const rows=page.locator('tbody tr');expect(await rows.count()).toBeGreaterThan(0);for(let i=0;i<await rows.count();i++){const cells=rows.nth(i).locator('td');expect(await cells.count()).toBe(7);for(let j=0;j<7;j++)expect((await cells.nth(j).innerText()).trim()).not.toBe('')}await expect(page.locator('body')).not.toContainText('undefined');await expect(page.locator('body')).not.toContainText('NaN')}

test('R3-E2E isolated create-reject-rework-update-review-model-archive',async({page})=>{
  test.setTimeout(3_600_000)
  await page.request.post('/api/v1/auth/session')
  await page.goto('/new')
  await page.getByLabel('检索证券').fill('98765');await page.getByRole('button',{name:'检索',exact:true}).click()
  await page.locator('details.manual').click();await page.getByLabel('建档公司名称').fill('第三轮浏览器固定证券');await page.getByLabel('建档港股代码').fill('98765');await page.getByRole('button',{name:'创建未核验草稿'}).click()
  await page.locator('.candidate').click();await page.getByLabel('身份来源名称').fill('固定身份来源');await page.getByLabel('身份来源定位').fill('98765.HK 身份行');await page.getByLabel('身份来源 URL').fill('https://example.com/round3/security');await page.getByRole('button',{name:'确认身份并登记来源'}).click()
  await expect(page.getByRole('button',{name:'确认并排队'})).toBeVisible();await page.getByLabel('目标年化',{exact:true}).fill('0.15');await page.getByLabel('要求安全边际',{exact:true}).fill('0.30')
  const needsJob=await submit(page);results.ids.needs_job=needsJob;await waitState(page,needsJob,'needs_data');await expect(page.locator('body')).toContainText('待补资料');results.steps.push('create-verify-needs-data')
  const firstJob=await retry(page,needsJob);results.ids.first_job=firstJob;await waitState(page,firstJob,'pending_review');const firstVersion=await openVersion(page,firstJob);results.ids.rejected_version=firstVersion
  await verifySignals(page);await page.getByRole('tab',{name:'盈利与现金流'}).click();await expect(page.getByRole('table',{name:'历史同期趋势'})).toBeVisible();results.steps.push('new-contract-and-history')
  await page.getByPlaceholder('记录证据、模型和成果的复核结论').fill('浏览器退回：要求按同一首次研究链路重做');await page.getByRole('button',{name:'退回',exact:true}).click();await expect(page.locator('.page-head')).toContainText('已退回');results.steps.push('first-version-rejected')

  const reworkJob=await retry(page,firstJob);results.ids.rework_job=reworkJob;await waitState(page,reworkJob,'pending_review');const reworkVersion=await openVersion(page,reworkJob);results.ids.rework_version=reworkVersion
  await publish(page,reworkVersion,'浏览器复核：重做成果完整，批准发布');results.steps.push('rework-published')

  await selectSecurity(page);await page.getByLabel('任务类型').selectOption('financial_update');await page.getByLabel('目标年化',{exact:true}).fill('0.15');await page.getByLabel('要求安全边际',{exact:true}).fill('0.30')
  const updateJob=await submit(page);results.ids.update_job=updateJob;await waitState(page,updateJob,'pending_review');const updateVersion=await openVersion(page,updateJob);results.ids.update_version=updateVersion
  await page.getByRole('tab',{name:'盈利与现金流'}).click();await expect(page.getByRole('table',{name:'历史同期趋势'})).toContainText('2026A');await expect(page.getByRole('table',{name:'历史同期趋势'})).toContainText('173')
  await page.getByLabel('实际披露值').fill('123.45');await page.getByRole('button',{name:'归档实际值并计算偏差'}).click();await expect(page.locator('.actual-form')).toContainText('实际值已归档')
  await verifySignals(page);await publish(page,updateVersion,'浏览器复核：跨期数据、预测和完整成果一致');results.steps.push('cross-period-published-and-actual')
  const before=await (await page.request.get(`/api/v1/versions/${updateVersion}`)).json();results.ids.published_content_hash=before.content_hash

  for(const [action,label] of [['approve','确认独立复核'],['reject','驳回独立复核']] as const){
    await selectSecurity(page);await page.getByLabel('任务类型').selectOption('review');const reviewJob=await submit(page);await waitState(page,reviewJob,'pending_review');await page.goto(`/research/${updateVersion}`);await page.getByRole('tab',{name:'来源与版本'}).click();await page.getByLabel('独立复核理由').fill(`浏览器${label}：独立记录可追溯`);await page.getByRole('button',{name:label,exact:true}).click();await expect(page.locator('body')).toContainText(action==='approve'?'independent_approved':'independent_rejected');results.steps.push(`independent-${action}`)
  }
  const after=await (await page.request.get(`/api/v1/versions/${updateVersion}`)).json();expect(after.content_hash).toBe(before.content_hash);expect(after.summary).toEqual(before.summary)

  await page.goto(`/model?version=${updateVersion}`);await page.getByLabel('2027E 派息率').fill('0.40');await page.getByLabel('试算目标年化').fill('0.15');await page.getByLabel('试算安全边际').fill('0.30');await page.getByLabel('试算汇率').fill('0.90');await page.getByLabel('同时计算 5×5 热力图（25 次真实重算，耗时较长）').check()
  const simulationResponse=page.waitForResponse(r=>r.url().endsWith('/api/v1/simulations')&&r.request().method()==='POST',{timeout:3_000_000});await page.getByRole('button',{name:'运行三情景试算'}).click();const simulation=await (await simulationResponse).json();expect(simulation.heatmap.values[2][2]).toBeCloseTo(simulation.scenarios.base.anchor,10);expect(simulation.scenarios.base.target_return).toBe(0.15);expect(simulation.scenarios.base.margin_required).toBe(0.30);await expect(page.locator('.banner').last()).toContainText('实际生效：目标 15.00%');results.ids.simulation=simulation.id;results.steps.push('current-input-heatmap-center')

  await page.goto(`/research/${updateVersion}`);await page.getByRole('tab',{name:'成果与验收'}).click();const downloadEvent=page.waitForEvent('download');await page.locator('a[href*="/artifacts/"]').first().click();const download=await downloadEvent;await download.saveAs(path.join(evidence,'downloads',download.suggestedFilename()));results.steps.push('artifact-download')
  await page.goto('/archives');await page.getByLabel('检索研究档案').fill('98765.HK');await expect(page.locator('tbody')).toContainText('第三轮浏览器固定证券');await expect(page.locator('tbody')).toContainText('V4');results.steps.push('archive-search')
  await page.goto('/');await page.getByLabel('目标年化通过').check();await expect(page.locator('body')).not.toContainText('第三轮浏览器固定证券');await page.getByLabel('目标年化通过').uncheck();await page.getByLabel('安全边际通过').check();await expect(page.locator('body')).not.toContainText('第三轮浏览器固定证券');results.steps.push('pool-filters')

  const versions=await (await page.request.get('/api/v1/versions?status=published&limit=500')).json();const legacy=versions.versions.find((v:any)=>v.security_name==='保利物业'&&v.summary?.lights?.length);expect(legacy).toBeTruthy();await page.goto(`/research/${legacy.id}`);await verifySignals(page);results.ids.legacy_version=legacy.id;results.steps.push('legacy-contract-compatible')
  await page.screenshot({path:path.join(evidence,'final-legacy-signals.png'),fullPage:true});await page.goto(`/research/${updateVersion}`);await page.screenshot({path:path.join(evidence,'final-new-version.png'),fullPage:true})
  fs.mkdirSync(evidence,{recursive:true});fs.writeFileSync(path.join(evidence,'browser-results.json'),JSON.stringify(results,null,2));expect(results.steps.length).toBeGreaterThanOrEqual(12)
})
