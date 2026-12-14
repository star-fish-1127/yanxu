import { test,expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const evidence=process.env.YANXU_E2E_EVIDENCE||'../evidence/round3/e2e/pool-final'
const cases=[
  {label:'目标年化通过',key:'return_pass'},
  {label:'安全边际通过',key:'margin_pass'},
  {label:'基本面通过',key:'fundamental_pass'},
  {label:'证据有效',key:'evidence_pass'},
] as const

test('R3-E2E-POOL all qualification filters and CSV use the same API contract',async({page})=>{
  await page.request.post('/api/v1/auth/session')
  const versions=await (await page.request.get('/api/v1/versions?status=published&limit=500')).json()
  const current=versions.versions.filter((v:any)=>v.security_name==='第三轮浏览器固定证券').sort((a:any,b:any)=>b.number-a.number)[0]
  expect(current).toBeTruthy()
  const detail=await (await page.request.get(`/api/v1/versions/${current.id}`)).json()
  const results:any={version_id:current.id,checks:[]}
  fs.mkdirSync(evidence,{recursive:true})
  for(const [index,item] of cases.entries()){
    const staleResponse=index===0?page.waitForResponse(r=>r.url().endsWith('/api/v1/pool?include_demo=false')):null
    if(index===0)await page.route('**/api/v1/pool?include_demo=false',async route=>{await new Promise(resolve=>setTimeout(resolve,400));await route.continue()})
    await page.goto('/')
    const checkbox=page.getByLabel(item.label,{exact:true})
    const refreshed=page.waitForResponse(r=>r.url().includes('/pool?')&&r.url().includes(`${item.key}=true`))
    await checkbox.check()
    await refreshed
    if(staleResponse){await staleResponse;await page.unroute('**/api/v1/pool?include_demo=false')}
    const query=`include_demo=false&${item.key}=true`
    const pool=await (await page.request.get(`/api/v1/pool?${query}`)).json()
    const expected=Boolean(detail.summary[item.key])
    expect(pool.stocks.some((v:any)=>v.id===current.id)).toBe(expected)
    const cards=page.locator('.stock-card')
    await expect(cards).toHaveCount(pool.stocks.length)
    await expect(page.locator('.stock-title').filter({hasText:'第三轮浏览器固定证券'})).toHaveCount(expected?1:0)
    const uiTexts=await page.locator('.stock-card .stock-title').allInnerTexts()
    pool.stocks.forEach((stock:any,index:number)=>expect(uiTexts[index]).toContain(stock.ticker))
    const downloadEvent=page.waitForEvent('download')
    await page.getByRole('button',{name:'导出 CSV'}).click()
    const download=await downloadEvent
    const target=path.join(evidence,`${item.key}.csv`)
    await download.saveAs(target)
    const csv=fs.readFileSync(target,'utf-8').replace(/^\uFEFF/,'').trim().split(/\r?\n/)
    expect(csv.length-1).toBe(pool.stocks.length)
    pool.stocks.forEach((stock:any,index:number)=>expect(csv[index+1]).toContain(stock.ticker))
    expect(csv.some(row=>row.includes('第三轮浏览器固定证券'))).toBe(expected)
    results.checks.push({filter:item.key,expected_new_version_present:expected,api_count:pool.stocks.length,ui_count:uiTexts.length,csv_count:csv.length-1,csv:path.basename(target)})
  }
  fs.writeFileSync(path.join(evidence,'pool-filter-results.json'),JSON.stringify(results,null,2))
})
