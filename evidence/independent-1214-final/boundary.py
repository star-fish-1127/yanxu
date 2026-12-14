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
with tc.TestClient(tc.app,base_url='http://127.0.0.1:8000') as c:
 c.post('/api/v1/auth/session')
 reset();v,s=make_published(summary=valid_summary());src=create_source(c,s)
 f=hist_fact(c,v,s,src)
 mismatch=hist_fact(c,v,s,src,metric_code='net_profit',value='77')
 with SessionLocal() as db:
  print('frozen np',db.get(ResearchVersion,v).inputs['deep']['hist']['np'])
  fc=Forecast(version_id=v,metric='rev',period='2025E',scenario='bull',value=Decimal('180'),unit='CNY 100m',currency='CNY',basis='disclosed')
  db.add(fc);db.commit();fid=fc.id
 url='/api/v1/finance/actuals/compare'
 std=post(c,url,dict(version_id=str(v),forecast_id=str(fid),fact_id=f['id']))
 print('standard',std.status_code,std.json()['actual_normalized_value'],std.json()['rate'])
 browser('independent',v,s)
 with SessionLocal() as db: print('saved links',db.scalar(select(func.count()).select_from(ResearchFact)))
 h=hist_fact(c,v,s,src,currency='HKD',original_currency='HKD')
 with SessionLocal() as db:
  fc=Forecast(version_id=v,metric='rev',period='2025E',scenario='bear',value=Decimal('181'),unit='亿元',currency='HKD',basis='disclosed')
  db.add(fc);db.commit();fid=fc.id
 r=post(c,url,dict(version_id=str(v),forecast_id=str(fid),fact_id=h['id']))
 print('HKD standard',r.status_code,r.json().get('normalized_currency'))
 assert r.status_code==200,r.text
 assert tc.engine.url.database==tc.TEST_DB_NAME and tc.TEST_DB_NAME.startswith('yanxu_test_')
 tc.command.downgrade(tc.Config('alembic.ini'),'20261213_0006')
 tc.command.upgrade(tc.Config('alembic.ini'),'head')
 with SessionLocal() as db:
  print('after 0006->0007 fact currency, record currency, unit status',db.execute(text("select f.currency, a.normalized_currency, a.unit_status from actual_record a join fact f on a.fact_id=f.id order by 1")).all())
tc.engine.dispose()
