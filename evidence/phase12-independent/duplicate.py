from tests import conftest as tc
from tests.test_phase1_recheck_fixes import send,AS_OF,make_published,process_job,claim_next,approve
from app.db import SessionLocal
from app.models import ValuationSnapshot,Job,Quote
from sqlalchemy import select
assert tc.engine.url.database==tc.TEST_DB_NAME and tc.TEST_DB_NAME.startswith("yanxu_test_")
tc.command.upgrade(tc.Config('alembic.ini'),'head')
next(tc.clean_db.__wrapped__())
with tc.TestClient(tc.app,base_url="http://127.0.0.1:8000") as c:
 c.post('/api/v1/auth/session')
 v,s=make_published()
 for price,at in [('24.00','2026-12-13T09:30:00+08:00'),('24.0','2026-12-13T01:30:00Z')]:
  r=send(c,v,s,price=price,quoted_at=at)
  print('request',price,at,r.status_code,r.text)
  if r.status_code!=202:continue
  claimed=claim_next()
  if claimed:process_job(*claimed)
  with SessionLocal() as db:
   j=db.get(Job,r.json()['job_id']); row=db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id==j.id))
   print('worker',j.state,str(j.error_message)[:146])
   if row and row.state=='pending_review':
    ap=approve(c,row.id)
    print('approve',ap.status_code,ap.text[:160])
  with SessionLocal() as db: print('quotes',[(str(q.id),q.source_status) for q in db.scalars(select(Quote)).all()])
  print('current valid',c.get(f'/api/v1/securities/{s}/current').json().get('current_is_valid'))
tc.engine.dispose()
