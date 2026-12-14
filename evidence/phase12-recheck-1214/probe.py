# Run from backend with PYTHONPATH=. ../.venv/bin/python -u ../evidence/phase12-recheck-1214/probe.py
from tests import conftest as tc
from tests.test_phase12_remediation import (AS_OF,make_published,valid_summary,create_source,fact_body,post,send,approve,claim_next,process_job,hash_json,DoubaoAgent,SessionLocal,ResearchVersion,ValuationSnapshot,Job,Fact,select,compile_selected_facts,Forecast,ResearchFact)
from tests.test_recheck_1214 import hist_fact
from sqlalchemy import func
from decimal import Decimal
from app.services import time_rules,snapshot_service
from datetime import timedelta,date
from sqlalchemy import text
from pathlib import Path
import os,subprocess,threading,uvicorn,socket,json,copy,sys
from decimal import Decimal
assert tc.engine.url.database==tc.TEST_DB_NAME and tc.TEST_DB_NAME.startswith('yanxu_test_')
tc.command.upgrade(tc.Config('alembic.ini'),'head')
def reset():next(tc.clean_db.__wrapped__())
def day(n):
 time_rules.hong_kong_today=snapshot_service.hong_kong_today=lambda: AS_OF+timedelta(days=n)
def browser(mode,v,sid=None):
 sock=socket.socket();sock.bind(('127.0.0.1',0))
 server=uvicorn.Server(uvicorn.Config(tc.app,log_level='error'))
 thread=threading.Thread(target=server.run,kwargs=dict(sockets=[sock]),daemon=True);thread.start()
 try:
  import time
  for i in range(150):
   if server.started:break
   time.sleep(.04)
  r=subprocess.run(['node','-e',Path(__file__).with_name('forms.js' if mode=='forms' else 'probe.js').read_text()],cwd=tc.APP_ROOT/'frontend',env={**os.environ,'PLAYWRIGHT_BROWSERS_PATH':str(tc.APP_ROOT/'var/playwright-browsers'),'URL':f'http://127.0.0.1:{sock.getsockname()[1]}','UI':os.environ.get('UI',str(tc.APP_ROOT/'frontend/dist')),'MODE':mode,'VID':str(v),'SID':str(sid or '')},timeout=95)
  print('browser',mode,'exit',r.returncode)
  assert r.returncode == 0, f'browser {mode} failed; see captured output above'
 finally:server.should_exit=True;thread.join(4)
def forms(c):
 reset();day(0);v,s=make_published()
 browser('forms',v)
 claimed=claim_next()
 if claimed:
  process_job(*claimed)
  with SessionLocal() as db:
   q=db.scalar(select(ValuationSnapshot))
   if q:
    print('actual thresholds',q.summary['target_return'],q.summary['margin_required'])
    assert Decimal(str(q.summary['target_return'])) == Decimal('0.10')
    assert Decimal(str(q.summary['margin_required'])) == Decimal('0.20')
   else: raise AssertionError('snapshot form did not produce a snapshot')
 reset();v,s=make_published(summary=valid_summary())
 src=create_source(c,s)
 for t in ('2026-03-30T23:30:00Z','2026-03-31T07:30:00+08:00'):
  r=post(c,'/api/v1/finance/facts',fact_body(s,src,disclosed_at=t,known_at='2026-03-31T10:30:00+08:00'))
  print('same-instant control',t,r.status_code,r.json().get('detail',{}).get('code'))
  assert r.status_code == 201, r.text
def facts(c):
 reset();v,s=make_published(summary=valid_summary())
 src=create_source(c,s)
 with SessionLocal() as db:
  inputs=db.get(ResearchVersion,v).inputs; hist=inputs['deep']['hist']
  print('frozen', {k:hist.get(k) for k in ['year','revenue','np']},'DB zone',db.scalar(text('SHOW TIMEZONE')))
 f=post(c,'/api/v1/finance/facts',fact_body(s,src,unit='亿元',value='5')).json()
 url=f'/api/v1/finance/versions/{v}/facts'
 link=dict(fact_id=f['id'],role='input',field_path='deep.hist.np')
 print('ordinary',post(c,url,link).status_code)
 r=post(c,url+'/backfill',dict(**link,expected_input_hash=hash_json(inputs),review_reason='独立测试错误指标'))
 print('backfill revenue 2024A to np',r.status_code,r.text[:330])
 r=post(c,'/api/v1/finance/legacy/repair',dict(version_id=str(v),period_label='2024A',links=[dict(link,field_path='legacy.revenue',converted_value='999')]))
 print('legacy repair',r.status_code)
 print('readback',[(x['field_path'],x['fact']['metric_code'],x['fact']['period_label'],x['converted_value']) for x in c.get(url[:-6]).json()['research_facts']])
 for label,opts in [('non-disclosed',dict(basis='adjusted')),('after HK cutoff',dict(known_at='2026-12-14T00:01:00+08:00',disclosed_at='2026-12-14T00:00:00+08:00'))]:
  r=post(c,'/api/v1/finance/facts',fact_body(s,src,unit='亿元',value='6',**opts))
  if r.status_code!=201: print(label,r.text);continue
  with SessionLocal() as db:
   obj=db.get(Fact,r.json()['id'])
   cfg={'deep':{'hist':{'year':'2024A','revenue':0}}}
   try:
    compile_selected_facts(db,s,[dict(fact_id=obj.id,field_path='deep.hist.revenue')],cfg,AS_OF)
    print(label,'accepted cutoff',AS_OF,'known',obj.known_at,cfg)
   except ValueError as ex: print(label,'rejected',ex)
def finance(c):
 # Review-1214 P0-03/P0-04 as a real browser check: page-submitted repair plus units.
 reset();v,s=make_published(summary=valid_summary())
 src=create_source(c,s)
 f=hist_fact(c,v,s,src)
 with SessionLocal() as db:
  fc=Forecast(version_id=v,metric='rev',period='2025E',scenario='bull',value=Decimal('180'),unit='CNY 100m',currency='CNY',basis='disclosed')
  db.add(fc);db.commit();fid=fc.id
 std=post(c,'/api/v1/finance/actuals/compare',dict(version_id=str(v),forecast_id=str(fid),fact_id=f['id']))
 assert std.status_code==200, std.text
 legacy=post(c,f'/api/v1/versions/{v}/actuals',dict(forecast_id=str(fid),metric='rev',period='2025E',basis='disclosed',value='171.26'))
 assert legacy.status_code==201, legacy.text
 # Same deviation rate through both entries; units now distinguish the two amounts.
 assert std.json()['rate']==legacy.json()['rate'], (std.json(),legacy.json())
 assert legacy.json()['actual_unit']=='亿元' and legacy.json()['normalized_unit']=='元'
 assert std.json()['actual_unit']=='元'
 browser('finance',v,s)
 with SessionLocal() as db:
  assert db.scalar(select(func.count()).select_from(ResearchFact))==1, 'page repair must create exactly one link'
def snapshot(c):
 reset();day(0);v,s=make_published(summary=valid_summary())
 r=send(c,v,s)
 process_job(*claim_next())
 with SessionLocal() as db:
  q=db.scalar(select(ValuationSnapshot)); assert q,db.get(Job,r.json()['job_id']).error_message
  print('snapshot approval',approve(c,q.id).status_code)
 print('identical',r.json(),send(c,v,s,price='24.0',quoted_at='2026-12-13T01:30:00Z').json())
 r=send(c,v,s,goal='0.1',margin='0.2')
 print('equivalent thresholds',r.json())
 claimed=claim_next()
 if claimed:process_job(*claimed)
 j=c.get('/api/v1/jobs/'+r.json()['job_id']).json()
 print('after replay', {k:j.get(k) for k in ('state','snapshot_id','version_id','error_code')})
 for i in [0,1]:
  day(i)
  a=c.get('/api/v1/pool').json()['stocks'][0];b=c.get(f'/api/v1/securities/{s}/current').json()
  print('day',i,[(k,a.get(k),b['current'].get(k)) for k in ('price_to_line','return_pass','margin_pass','qualified','current_is_valid')],'filter',c.get('/api/v1/pool?price_to_line=true').json()['count'])
  browser('expired' if i else 'day0',v)
 day(0)
def research(c):
 reset();day(0)
 frozen=json.loads((tc.APP_ROOT/'var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json').read_text())
 def fixture(self,job_dir,request,run_id,cancelled_file):
  return {'draft':{'ticker':'06049.HK','as_of':AS_OF.isoformat(),'model':'income','analysis':'独立测试，冻结输入','sources':[],'facts':[],'assumptions':[],'gaps':[],'input_config':copy.deepcopy(frozen)}}
 DoubaoAgent.run_research=fixture
 s=c.get('/api/v1/securities?q=06049').json()['candidates'][0]['id']
 r=post(c,'/api/v1/jobs',dict(security_id=s,kind='initial',as_of=AS_OF.isoformat(),engine='doubao',model='income',focus='独立复盘',target_return='0.10',margin_required='0.20'),headers={'Idempotency-Key':'browser-review-1214'})
 process_job(*claim_next())
 with SessionLocal() as db:
  job=db.get(Job,r.json()['job_id']);assert job.state=='pending_review',job.error_message
  v=job.version_id
 print('years',frozen['deep'].get('years'))
 for y in [2027,2028]:
  src=create_source(c,s,published_at=f'{y+1}-03-01')
  t=f'{y+1}-03-01T09:00:00+08:00'
  res=post(c,'/api/v1/finance/facts',fact_body(s,src,period_label=f'{y}A',period_start=f'{y}-01-01',period_end=f'{y}-12-31',unit='亿元',value='110',disclosed_at=t,known_at=t))
  assert res.status_code==201,res.text
 def getdata():return c.get(f'/api/v1/finance/versions/{v}').json()
 print('worker rev',[(x['source_key'],x['period'],x['scenario'],x['period_status'],x['value']) for x in getdata()['forecasts'] if x['metric']=='rev'])
 browser('research',v)
 records=getdata()['actual_records']
 print('stored comparisons',[(x['period'],x['scenario'],x['rate'],x['comparison_status']) for x in records])
 compared=[x for x in records if x['comparison_status']=='compared']
 assert len(compared)==7, records  # six fact comparisons + one explicit archive comparison
 assert len({x['forecast_id'] for x in compared})==6, records
 assert {(x['period'],x['scenario']) for x in compared}=={(p,s) for p in ('2027E','2028E') for s in ('base','bear','bull')}, records
 assert all(x['rate'] is not None for x in compared), records
with tc.TestClient(tc.app,base_url='http://127.0.0.1:8000') as c:
 c.post('/api/v1/auth/session')
 for fn in (facts,research,snapshot,forms,finance):
  if len(sys.argv)==1 or fn.__name__ in sys.argv:fn(c)
tc.engine.dispose()
