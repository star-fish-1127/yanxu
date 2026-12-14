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
 await p.getByRole('tab',{name:'盈利与现金流'}).click()
 const input=p.getByLabel('实际披露值')
 console.log('input block',await p.locator('.actual-form .event').innerText())
 console.log('verified actual',await p.getByLabel('已核验实际事实').locator('option:checked').innerText())
 for(const value of ['171.26','17126000000']){
  await input.fill(value)
  const [r]=await Promise.all([p.waitForResponse(r=>r.url().endsWith('/actuals')&&r.request().method()==='POST'),p.getByRole('button',{name:'归档实际值并计算偏差'}).click()])
  const data=await r.json()
  console.log('manual',r.status(),value,'submitted fields',Object.keys(r.request().postDataJSON()).join(','),'unit',data.actual_unit,data.unit_status,'normalized',data.actual_normalized_value,'rate',data.rate)
  await p.waitForTimeout(250)
 }
 console.log('UI rows',await p.getByRole('table',{name:'复盘记录'}).innerText())
 await p.goto(origin+'/finance?security='+SID+'&version='+VID)
 await p.getByText('生成只读候选').click()
 await p.getByText(/已核验 \d+ · 待核验 \d+ · 冲突 \d+/).waitFor()
 const [resp]=await Promise.all([p.waitForResponse(r=>r.url().endsWith('/finance/legacy/repair')),p.getByTestId('legacy-repair').click()])
 console.log('batch valid & mismatched',resp.status(),resp.request().postDataJSON().links.map(l=>l.field_path),(await resp.json()).detail)
 }finally{await b.close()}
})().catch(err=>{console.error(err);process.exitCode=1})
