import json,sys,os
from pathlib import Path
p=Path(__file__).resolve().parent
sys.path.insert(0,str(p.parents[1]/'scripts'))
import test_runner as r
from uuid import uuid4
r.OUT_ROOT=r.ROOT/'var/test-runs'/('independent-'+uuid4().hex[:10])
r.OUT_ROOT.mkdir()
print('isolated directory',r.OUT_ROOT)
state=r.OUT_ROOT/'latest-files.json'
fp,hashes=r.fingerprints()
finance='backend/app/services/finance_service.py'
runner='scripts/test_runner.py'
state.write_text(json.dumps(dict(hashes,**{finance:'old',runner:'old'})))
for level in ['l1','l2']:
 sys.argv=['test_runner.py',level]
 rc=r.main()
 x=r.previous_results()[0]
 print('level',level,rc,x['changed_files'],x['stats'],x['scope']['backend_test_files'],'pending finance',json.loads(state.read_text())[finance]!=hashes[finance])
 print('issues',x['failures'][:1])
 dest=p/level
 dest.mkdir(exist_ok=True)
 for log in ['logs/backend.xml','logs/backend.log','result.json']:
  src=r.OUT_ROOT/x['run_id']/log
  if src.is_file():(dest/src.name).write_bytes(src.read_bytes())
