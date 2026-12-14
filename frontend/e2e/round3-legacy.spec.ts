import { test,expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const evidence=process.env.YANXU_E2E_EVIDENCE||'../evidence/round3/e2e'

test('R3-E2E-LEGACY seven tabs and complete signal contracts for imported reports',async({page})=>{
  test.setTimeout(300_000)
  await page.request.post('/api/v1/auth/session')
  const versions=await (await page.request.get('/api/v1/versions?status=published&limit=500')).json()
  const unique=new Map<string,any>()
  for(const version of versions.versions){
    if(version.security_name==='第三轮浏览器固定证券')continue
    if(version.summary?.lights?.length&&!unique.has(version.security_id))unique.set(version.security_id,version)
  }
  expect(unique.size).toBeGreaterThanOrEqual(6)
  const checked:any[]=[]
  for(const version of unique.values()){
    await page.goto(`/research/${version.id}`)
    for(const name of ['总览','盈利与现金流','估值与预测','持有期回报','信号与阻断','成果与验收','来源与版本']){
      await page.getByRole('tab',{name,exact:true}).click()
      await expect(page.getByRole('tab',{name,exact:true})).toHaveAttribute('aria-selected','true')
      await expect(page.locator('body')).not.toContainText('undefined')
      await expect(page.locator('body')).not.toContainText('NaN')
    }
    await page.getByRole('tab',{name:'盈利与现金流',exact:true}).click()
    await expect(page.getByRole('table',{name:'历史同期趋势'})).toBeVisible()
    await page.getByRole('tab',{name:'信号与阻断',exact:true}).click()
    const rows=page.locator('tbody tr')
    expect(await rows.count()).toBeGreaterThan(0)
    for(let i=0;i<await rows.count();i++){
      const cells=rows.nth(i).locator('td');expect(await cells.count()).toBe(7)
      for(let j=0;j<7;j++)expect((await cells.nth(j).innerText()).trim()).not.toBe('')
    }
    if(version.summary.blocking_reasons?.length){
      const risk=page.locator('.banner.danger').filter({hasText:'关键风险'})
      await expect(risk).toBeVisible();expect((await risk.innerText()).trim()).not.toBe('')
    }
    checked.push({id:version.id,name:version.security_name,tabs:7,lights:await rows.count()})
  }
  await page.screenshot({path:path.join(evidence,'legacy-seven-tabs-matrix.png'),fullPage:true})
  fs.writeFileSync(path.join(evidence,'legacy-browser-results.json'),JSON.stringify({count:checked.length,checked},null,2))
})
