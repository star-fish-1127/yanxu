# Launch from investment-app via .venv/bin/python. Keep the runner's real baseline read-only.
from pathlib import Path
import json,sys,xml.etree.ElementTree as ET,tempfile
out=Path(__file__).resolve().parent
sys.path.insert(0,str(out.parents[1]/'scripts'))
import test_runner as r
fp,h=r.fingerprints()
l4=next(x for x in r.previous_results() if x['level']=='L4')
print('L4',l4['run_id'],l4['stats'],'fingerprint matches:',fp==l4['fingerprint'])
print('L4 without --no-reuse would return', (r.find_reuse('l4',r.all_tests(),['research','snapshot','forms'],True,fp) or {}).get('run_id'))
print('excluded from fingerprint:', [p for p in ['../网易/网易输入.json','backend/requirements.txt','backend/pyproject.toml','frontend/vite.config.ts','frontend/tsconfig.json','var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json'] if (r.ROOT/p).exists() and p not in h])
for l in ['L1','L2','L3','L4']:
 row=next(x for x in r.previous_results() if x['level']==l)
 print(l,row.get('status'),row.get('duration_seconds'),row.get('stats',{}).get('tests'),row['changed_files'][:4])
xml=ET.parse(r.OUT_ROOT/l4['run_id']/'logs/backend.xml')
for group in ['test_simulation_parity','test_round3_simulations','test_external_cli']:
 items=[c for c in xml.iter('testcase') if group in c.get('classname','')]
 print(group,len(items),round(sum(float(x.get('time')) for x in items),2))
print('actual git detection:',r.changed_from_git())
print('PoolView',r.select_incremental(['frontend/src/views/PoolView.vue']))
print('skill',r.select_incremental(['../.skills/hk-deep-research/scripts/recalc.py']))
def run(*args):
 sys.argv=['test_runner.py',*args]
 rc=r.main()
 x=r.previous_results()[0]
 print('run',args,rc,x['status'],x['selection_reason'],x['scope']['backend_tests'],x['stats'].get('tests'),x.get('reuse'))
 if x['status']!='reused':
  t=ET.parse(r.OUT_ROOT/x['run_id']/'logs/backend.xml')
  print('actual JUnit files:',sorted(set(c.get('classname') for c in t.iter('testcase'))))
 return x
with tempfile.TemporaryDirectory() as d:
 r.OUT_ROOT=Path(d)
 finance='backend/app/services/finance_service.py'
 result=run('l2','--no-reuse','--changed','scripts/test_runner.py','--changed',finance)
 print('subsequent finance-only reuse match:',(r.find_reuse('l2',*r.select_incremental([finance])[:3],fp) or {}).get('run_id'))
with tempfile.TemporaryDirectory() as d:
 r.OUT_ROOT=Path(d)
 p=r.OUT_ROOT/'latest-files.json'
 p.write_text(json.dumps(dict(h,**{finance:'previous-version'})))
 print('before l1 simulated prior hash',json.loads(p.read_text())[finance])
 run('l1','--no-reuse')
 print('after l1 finance marked current',json.loads(p.read_text())[finance]==h[finance])
 run('l2')
