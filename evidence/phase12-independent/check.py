# From backend: PYTHONPATH=. ../.venv/bin/python -u ../evidence/phase12-independent/check.py
from tests import conftest as tc
from tests.test_phase1_recheck_fixes import send,pending_snapshot,approve,AS_OF,valid_summary,make_published,process_job,claim_next
from tests.test_phase2_finance import create_source,create_fact,compile_selected_facts
from tests.conftest import post
from app.services import snapshot_service as svc
from app.db import SessionLocal
from app.models import ResearchVersion,Forecast,ValuationSnapshot,Job,Fact,Quote
from sqlalchemy import select,func
from datetime import date,timedelta
from decimal import Decimal
import socket,threading,time,subprocess,os,json
from pathlib import Path
assert tc.engine.url.database==tc.TEST_DB_NAME and tc.TEST_DB_NAME.startswith('yanxu_test_')
for _ in range(2):tc.command.upgrade(tc.Config('alembic.ini'),'head')
def reset():next(tc.clean_db.__wrapped__())
def report(*args):print(*args,flush=True)
def browser(job):
 import uvicorn
 sock=socket.socket();sock.bind(('127.0.0.1',0))
 server=uvicorn.Server(uvicorn.Config(tc.app,log_level='error'))
 thread=threading.Thread(target=server.run,kwargs=dict(sockets=[sock]),daemon=True);thread.start()
 try:
  for _ in range(120):
   if server.started:break
   time.sleep(.04)
  subprocess.run(['node','-e',"""
const {chromium}=require('@playwright/test');
(async()=>{const b=await chromium.launch({headless:true});try{
const page=await b.newPage();page.setDefaultTimeout(6000);
await page.route('**/*',async r=>{const u=new URL(r.request().url()); if(u.origin!==process.env.URL)return r.abort();if(u.pathname.startsWith('/api/'))return r.continue();return r.fulfill({path:process.env.UI+(u.pathname.startsWith('/assets/')?u.pathname:'/index.html')})});
await page.goto(process.env.URL+'/tasks?id='+process.env.JID); await page.locator('.job').first().waitFor();await page.waitForTimeout(300)
console.log('task review link',await page.locator('a[href*="/research/"]').allTextContents())
await page.goto(process.env.URL+'/');console.log('expired pool', (await page.locator('.stock-card').first().innerText()).slice(0,126))
await page.goto(process.env.URL+'/signals');console.log('expired signals',await page.locator('tbody tr').filter({hasText:'综合资格'}).first().innerText())
}finally{await b.close()}})().catch(e=>{console.error(e);process.exitCode=1})
"""],cwd=tc.APP_ROOT/'frontend',env={**os.environ,'PLAYWRIGHT_BROWSERS_PATH':str(tc.APP_ROOT/'var/playwright-browsers'),'URL':f'http://127.0.0.1:{sock.getsockname()[1]}','UI':str(tc.APP_ROOT/'var/phase12-independent-build'),'JID':str(job)},timeout=28,check=False)
 finally:server.should_exit=True;thread.join(4)
with tc.TestClient(tc.app,base_url='http://127.0.0.1:8000',raise_server_exceptions=False) as c:
 c.post('/api/v1/auth/session');reset();v,s=make_published()
 src=create_source(c,s)
 f=create_fact(c,s,src,period_label="2025A",period_start="2024-01-01",period_end="2024-12-31",disclosed_at="2025-01-01T10:00:00+08:00",known_at="2025-01-01T10:00:00+08:00",value="500000000")
 report('source published 2026-03-31 / period dates 2024 / period label 2025A',f.get('verification_status'))
 cfg={'deep':{'hist':{'year':'2025A','revenue':0}}}
 with SessionLocal() as db:
  compile_selected_facts(db,s,[dict(fact_id=f['id'],field_path='deep.hist.revenue')],cfg,date(2025,12,31))
  report('cutoff 2025-12-31 compiled revenue',cfg['deep']['hist']['revenue'])
 late=create_fact(c,s,src,disclosed_at='2027-03-01T09:00:00+08:00',known_at='2027-03-01T10:00:00+08:00')
 res=post(c,f'/api/v1/finance/versions/{v}/facts',{'field_path':'deep.hist.np','fact_id':late['id'],'converted_value':'999','role':'input'})
 report('published 2026-12-13 append future revenue as net profit',res.status_code)
 fact=create_fact(c,s,src,value='110',unit='亿元',period_label='2027A',period_start='2027-01-01',period_end='2027-12-31',disclosed_at='2028-03-01T09:00:00+08:00',known_at='2028-03-01T10:00:00+08:00')
 with SessionLocal() as db:
  for scenario,period,amt in [('base','2027E',100),('bear','bear27',90),('bull','bull27',120)]:
   forecast=Forecast(version_id=v,metric='rev',period=period,scenario=scenario,value=Decimal(amt),unit='CNY 100m',currency='CNY',basis='disclosed')
   db.add(forecast);db.commit()
   r=post(c,'/api/v1/finance/actuals/compare',dict(version_id=str(v),fact_id=fact['id'],forecast_id=str(forecast.id)))
   report('actual 2027A vs',period,r.status_code,r.text[:118])
 reset();v,s=make_published(summary=valid_summary())
 q=pending_snapshot(c,v,s)
 with SessionLocal() as db:j=db.get(ValuationSnapshot,q).job_id
 report('confirmed test',approve(c,q).status_code)
 svc.hong_kong_today=lambda:AS_OF+timedelta(days=1)
 report('expired current',c.get(f'/api/v1/securities/{s}/current').json()['current_is_valid'],'margin pass filter count',c.get('/api/v1/pool?margin_pass=true').json()['count'],'margin signal',[(r['rule'],r['result']) for r in c.get('/api/v1/signals').json()['signals'] if r['rule']=='margin'])
 browser(j)
 svc.hong_kong_today=lambda:AS_OF
 reset();v,s=make_published(summary={'model':'income','price':26.4,'anchor':27.745116,'qualified':False})
 r=send(c,v,s,goal='0.02',margin='0.01')
 report('missing summary thresholds',r.status_code,c.get('/api/v1/versions/'+str(v)).json()['summary']['threshold_sources'])
 if r.status_code==202:
  process_job(*claim_next())
  with SessionLocal() as db:
   row=db.scalar(select(ValuationSnapshot))
   if row:report('frozen target',db.get(ResearchVersion,v).inputs['deep']['holding'].get('target_irr'),'actual computed target and margin',row.summary['target_return'],row.summary['margin_required'])
   else:report(db.get(Job,r.json()['job_id']).error_code)
tc.engine.dispose()
