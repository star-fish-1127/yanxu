const {chromium}=require('@playwright/test')
const assert=require('node:assert/strict')
const {URL:origin,MODE,UI,VID,SID}=process.env
;(async()=>{
 const b=await chromium.launch({headless:true})
 try{
 const p=await b.newPage()
 p.setDefaultTimeout(7500)
 p.on('pageerror',err=>console.log('pageerror',err.message))
 await p.route('**/*',async r=>{const u=new URL(r.request().url());if(u.origin!==origin)return r.abort();if(u.pathname.startsWith('/api/'))return r.continue();return r.fulfill({path:UI+(u.pathname.startsWith('/assets/')?u.pathname:'/index.html')})})
 await p.goto(origin+'/research/'+VID)
 await p.getByRole('tab',{name:'盈利与现金流'}).waitFor()
 if(MODE==='research'){
  await p.getByRole('tab',{name:'盈利与现金流'}).click()
  const f=p.getByLabel('复盘对应预测'),a=p.getByLabel('已核验实际事实')
  const opts=await f.locator('option').allTextContents(),facts=await a.locator('option').allTextContents()
  async function submit(button,url){
   const [response]=await Promise.all([p.waitForResponse(r=>r.url().endsWith(url)&&r.request().method()==='POST'),p.getByRole('button',{name:button}).click()])
   const data=await response.json()
   await p.waitForTimeout(160)
   const selected=await f.locator('option:checked').innerText()
   const statusText=(await p.locator('.actual-form span').allTextContents()).join(' ')
   assert.ok([200,201].includes(response.status()),JSON.stringify(data))
   assert.ok(selected.includes(data.scenario),`${selected} != ${data.scenario}`)
   assert.ok(!statusText.includes('复盘待核验'),statusText)
   console.log(selected,button,response.status(),data.detail?.code||[data.scenario,data.difference,data.rate],statusText.slice(0,88))
  }
  for(const [i,name] of opts.entries()){
   if(!/^rev · (2027E|2028E|bear|bull) ·/.test(name))continue
   await f.selectOption({index:i})
   await a.selectOption({index:facts.findIndex(x=>x.includes(name.includes('2027E')?'2027A':'2028A'))})
   await submit('比较所选预测与实际事实','/finance/actuals/compare')
   if(name.includes('2027E')&&name.includes('bull')){
    await p.getByLabel('实际披露值').fill('110')
    await submit('归档实际值并计算偏差','/versions/'+VID+'/actuals')
   }
  }
 }else if(MODE==='finance'){
  // P0-03 on the page: the candidate list must offer the compilable model field and the
  // repair must be idempotent (1 then 0 new links) instead of guessing legacy.<metric>.
  await p.goto(origin+'/finance?security='+SID+'&version='+VID)
  await p.getByRole('heading',{name:'财务事实与复盘底座'}).waitFor()
  await p.getByText('生成只读候选').click()
  await p.getByText(/已核验 \d+ · 待核验 \d+ · 冲突 \d+/).waitFor()
  const panel=p.locator('.card').filter({hasText:'存量只读候选与幂等修复'})
  await panel.getByText('编译字段 deep.hist.revenue').first().waitFor()
  const counts=[]
  for(let run=0;run<2;run++){
   const [response]=await Promise.all([p.waitForResponse(r=>r.url().endsWith('/finance/legacy/repair')&&r.request().method()==='POST'),panel.getByTestId('legacy-repair').click()])
   const body=await response.json()
   assert.equal(response.status(),200,JSON.stringify(body))
   assert.equal(body.created_count,run===0?1:0,JSON.stringify(body))
   assert.equal(body.links_ignored||undefined,undefined)
   counts.push(body.created_count)
  }
  console.log('finance repair idempotent',counts)
  // P0-04 on the page: both review entries declare units and cannot be read as one number.
  await p.goto(origin+'/research/'+VID)
  await p.getByRole('tab',{name:'盈利与现金流'}).click()
  const table=p.getByRole('table',{name:'复盘记录'})
  const text=await table.innerText()
  assert.ok(text.includes('标准比较')&&text.includes('兼容归档'),text)
  assert.ok(text.includes('元')&&text.includes('亿元'),text)
  assert.ok(!/实际规范值\s*偏差/.test(text),'复盘表头仍缺单位')
  // Both entries must agree on the canonical deviation once units are stated explicitly.
  const rows=text.split('\n').filter(x=>x.includes('2025E'))
  assert.equal(rows.length,2,text)
  const canonical=rows.map(x=>(x.match(/-?\d+(?:\.\d+)? 元/g)||[]).slice(-1)[0])
  assert.equal(canonical[0],canonical[1],text)
  assert.ok(rows.every(x=>x.includes('-4.86%')),text)
  console.log('finance units rendered',text.split('\n').filter(x=>x.includes('元')).length)
 }else{
  const banner=await p.locator('.banner').first().innerText()
  assert.ok(MODE==='day0'?banner.includes('当前综合资格未通过'):banner.includes('当前资格不可用'),banner)
  console.log(MODE,'detail banner',banner,'current', (await p.locator('.current-evaluation').innerText()).slice(0,300))
  await p.goto(origin+'/')
  console.log(MODE,'pool',(await p.locator('.stock-card').first().innerText()).slice(0,150))
  await Promise.all([p.waitForResponse(r=>r.url().includes('price_to_line=true')),p.getByLabel('仅价格触线').check()])
  await p.waitForTimeout(180)
  const filtered=await p.locator('.stock-card').count()
  assert.equal(filtered,MODE==='day0'?1:0)
  console.log(MODE,'UI filtered',filtered)
  await p.goto(origin+'/signals')
  const signal=await p.locator('tbody tr').filter({hasText:'价格触线'}).first().innerText()
  assert.ok(MODE==='day0'?signal.includes('通过'):signal.includes('阻断'),signal)
  console.log(MODE,'signal',signal)
 }
 }finally{await b.close()}
})().catch(err=>{console.error(err);process.exitCode=1})
