"""Run with cd backend && PYTHONPATH=. ../.venv/bin/python ../evidence/phase1-recheck/probe.py"""
from tests import conftest as tc
from tests.test_phase1_snapshots import *
from app.services import snapshot_service as svc
from pathlib import Path
import subprocess,os,uvicorn,socket,time
assert tc.engine.url.database==tc.TEST_DB_NAME and tc.TEST_DB_NAME.startswith('yanxu_test_')
tc.command.upgrade(tc.Config('alembic.ini'),'head')
class Clock(date):
    day=AS_OF
    @classmethod
    def today(cls):return cls.day
svc.date=Clock
def reset(): next(tc.clean_db.__wrapped__())
def send(v,s,price='24.00',day='2026-12-13',quoted=None,goal='0.10',margin='0.20'):
 p=snapshot_payload(v,s,price)
 p.update(as_of=day,target_return=goal,margin_required=margin)
 if quoted:p['quote']['quoted_at']=quoted
 return post(c,'/api/v1/jobs',p,headers={'Idempotency-Key':str(uuid.uuid4())})
def mode(s,b):
 return post(c,f'/api/v1/securities/{s}/snapshot-mode',dict(read_enabled=b,write_enabled=b)).status_code
def row_pending(v,s):
 r=send(v,s)
 with SessionLocal() as db:
  job=db.get(Job,r.json()['job_id']); job.state='pending_review'
  row=ValuationSnapshot(version_id=v,security_id=s,quote_id=job.request['quote_id'],job_id=job.id,as_of=AS_OF,input_hash=uuid.uuid4().hex,formula_version='test',skill_hash='a'*64,state='pending_review',summary=valid_summary())
  db.add(row);db.commit()
  return row.id
def approve(q):return post(c,f'/api/v1/snapshots/{q}/review',dict(action='approve',expected_revision=1,reason='test'))
def browser():
 sock=socket.socket();sock.bind(('127.0.0.1',0))
 server=uvicorn.Server(uvicorn.Config(tc.app,log_level='error'))
 thread=threading.Thread(target=server.run,kwargs=dict(sockets=[sock]),daemon=True);thread.start()
 try:
  for _ in range(100):
   if server.started:break
   time.sleep(.04)
  subprocess.run(['node','-e',"""
const {chromium}=require('@playwright/test');
(async()=>{const b=await chromium.launch({headless:true});try{
const page=await b.newPage();page.setDefaultTimeout(6500);
await page.route('**/*',async r=>{const u=new URL(r.request().url()); if(u.origin!==process.env.URL)return r.abort();if(u.pathname.startsWith('/api/'))return r.continue();return r.fulfill({path:process.env.UI+(u.pathname.startsWith('/assets/')?u.pathname:'/index.html')})});
await page.goto(process.env.URL+'/'); const pool=page.locator('.stock-card').first(); console.log('Browser pool',(await pool.innerText()).slice(0,160));
await page.goto(process.env.URL+'/signals'); console.log('Browser signal',await page.locator('tbody tr').filter({hasText:'综合资格'}).first().innerText())
}finally{await b.close()}})().catch(e=>{console.error(e);process.exitCode=1})
"""],cwd=tc.APP_ROOT/'frontend',env={**os.environ,'PLAYWRIGHT_BROWSERS_PATH':str(tc.APP_ROOT/'var/playwright-browsers'),'URL':f'http://127.0.0.1:{sock.getsockname()[1]}','UI':str(tc.APP_ROOT/'var/phase1-recheck-build')},timeout=27,check=False)
 finally:server.should_exit=True;thread.join(4)
with tc.TestClient(tc.app,base_url='http://127.0.0.1:8000') as c:
 c.post('/api/v1/auth/session')
 reset();v,s=make_published(summary=valid_summary())
 print('no snapshot: pool.qualified',c.get('/api/v1/pool').json()['stocks'][0]['qualified'])
 q=row_pending(v,s)
 print('mode off',mode(s,False),'approve while off',approve(q).status_code)
 mode(s,True)
 Clock.day=AS_OF+timedelta(days=1)
 print('expired pool',c.get('/api/v1/pool').json()['stocks'][0]['qualified'],'signal',[(i['rule'],i['result']) for i in c.get('/api/v1/signals').json()['signals'] if i['rule']=='qualified'])
 print('CSV:',c.get('/api/v1/pool/export.csv').content.decode('utf-8-sig').splitlines()[0])
 browser()
 Clock.day=AS_OF
 reset();v,s=make_published();print('future as_of and quote',send(v,s,day='2026-12-15',quoted='2026-12-15T09:30:00+08:00').status_code)
 reset();v,s=make_published();print('quote before research (Dec 1), override both thresholds:',send(v,s,quoted='2026-12-01T09:30:00+08:00',goal='0.02',margin='0.01').status_code)
 reset();v,s=make_published();r=send(v,s);post(c,'/api/v1/jobs/'+r.json()['job_id']+'/cancel',{})
 r2=send(v,s,price='24.0',quoted='2026-12-13T01:30:00+00:00')
 with SessionLocal() as db: print('equivalent quote records',db.scalar(select(func.count()).select_from(Quote)),r2.status_code)
 reset();v,s=make_published();r=send(v,s,goal='0.02',margin='0.01')
 if r.status_code==202:
  process_job(*claim_next())
  with SessionLocal() as db:
   a=db.scalar(select(ValuationSnapshot));print('real calculation',a.summary['target_return'],a.summary['margin_required'],'eval',a.as_of,'quote',db.get(Quote,a.quote_id).quoted_at,'first cashflow',a.summary['cashflows']['base'][0])
   sid=a.id
  print('reject',post(c,f'/api/v1/snapshots/{sid}/review',dict(action='reject',expected_revision=1,reason='test')).status_code)
  retry=post(c,'/api/v1/jobs/'+r.json()['job_id']+'/retry',{})
  print('retry status',retry.status_code)
  if retry.status_code==202:
   process_job(*claim_next())
   with SessionLocal() as db:
    j=db.get(Job,retry.json()['job_id']); print('retry terminal',j.state,j.error_code,str(j.error_message)[:145])
tc.engine.dispose()
