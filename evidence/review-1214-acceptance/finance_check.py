# Run from backend with PYTHONPATH=. ../.venv/bin/python -u ../evidence/review-1214-acceptance/finance_check.py
from tests import conftest as tc
from tests.test_recheck_1214 import hist_fact, make_published, create_source, valid_summary, post
from app.models import Forecast
from app.db import SessionLocal
import os,socket,uvicorn,threading,subprocess,time
assert tc.engine.url.database==tc.TEST_DB_NAME and tc.TEST_DB_NAME.startswith('yanxu_test_')
tc.command.upgrade(tc.Config('alembic.ini'),'head')
next(tc.clean_db.__wrapped__())
with tc.TestClient(tc.app,base_url="http://127.0.0.1:8000") as c:
 c.post('/api/v1/auth/session')
 v,s=make_published(summary=valid_summary())
 f=hist_fact(c,v,s,create_source(c,s))
 print('matching frozen fact',f['metric_code'],f['period_label'],f['value'],f['original_unit'])
 with SessionLocal() as db:
  fc=Forecast(version_id=v,metric='rev',period='2025E',scenario='bull',value=180,unit='CNY 100m',currency='CNY',basis='disclosed')
  db.add(fc);db.commit()
 r=post(c,'/api/v1/finance/actuals/compare',dict(version_id=str(v),forecast_id=str(fc.id),fact_id=f['id']))
 print('standard',r.status_code)
 r=post(c,f'/api/v1/versions/{v}/actuals',dict(forecast_id=str(fc.id),metric='rev',period='2025E',basis='disclosed',value='171.26'))
 print('compatibility',r.status_code)
 url=f'/api/v1/finance/versions/{v}'
 for a in c.get(url).json()['actual_records']:
  print('readback',[(k,a.get(k)) for k in ['scenario','comparison_status','actual_normalized_value','difference','rate','actual_unit','actual_currency','normalized_unit','entry_type','unit_status']])
 sock=socket.socket();sock.bind(('127.0.0.1',0));server=uvicorn.Server(uvicorn.Config(tc.app,log_level='error'))
 thread=threading.Thread(target=server.run,kwargs=dict(sockets=[sock]),daemon=True);thread.start()
 try:
  for _ in range(150):
   if server.started:break
   time.sleep(.04)
  subprocess.run(['node','-e',"""
const {chromium}=require('@playwright/test')
;(async()=>{const b=await chromium.launch({headless:true});try{
const p=await b.newPage();p.setDefaultTimeout(6500)
const {UI,ORIGIN,VID,SID}=process.env
await p.route('**/*',r=>{const u=new URL(r.request().url());if(u.origin!==ORIGIN)return r.abort();if(u.pathname.startsWith('/api/'))return r.continue();return r.fulfill({path:UI+(u.pathname.startsWith('/assets/')?u.pathname:'/index.html')})})
await p.goto(ORIGIN+'/research/'+VID)
await p.getByRole('tab',{name:'盈利与现金流'}).click()
console.log('displayed records',await p.locator('table').filter({hasText:'实际规范值'}).innerText())
await p.goto(ORIGIN+'/finance?security='+SID+'&version='+VID)
await p.locator('[aria-label="事实关联版本"] option').first().waitFor({state:'attached'})
await p.getByText('生成只读候选').click()
const [r]=await Promise.all([p.waitForResponse(x=>x.url().endsWith('/finance/legacy/repair')),p.getByText('仅关联已核验候选并记录批次').click()])
console.log('browser repair',r.request().postDataJSON().links[0].field_path,r.status(),await r.json())
}finally{await b.close()}})().catch(e=>{console.error(e);process.exitCode=1})
"""],cwd=tc.APP_ROOT/'frontend',env={**os.environ,'PLAYWRIGHT_BROWSERS_PATH':str(tc.APP_ROOT/'var/playwright-browsers'),'ORIGIN':f'http://127.0.0.1:{sock.getsockname()[1]}','UI':str(tc.APP_ROOT/'var/review-1214-ui'),'SID':str(s),'VID':str(v)},check=True,timeout=28)
 finally:server.should_exit=True;thread.join(4)
 def repair(path,role):
  r=post(c,'/api/v1/finance/legacy/repair',dict(version_id=str(v),period_label=f['period_label'],links=[dict(fact_id=f['id'],role=role,field_path=path,converted_value='999')]))
  print('control',path,role,r.status_code,r.json().get('created_count'))
 repair('deep.hist.revenue','input')
 repair('deep.hist.np','actual')
 repair('legacy.revenue','assumption')
 print('stored',[(x['field_path'],x['role'],x['fact']['metric_code'],x['converted_value']) for x in c.get(url).json()['research_facts']])
tc.engine.dispose()
