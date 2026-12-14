from pathlib import Path
import json,sys,xml.etree.ElementTree as ET
from collections import Counter
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base.parents[1]/'scripts'))
import test_runner as r
def read(path):return json.loads(path.read_text())
pack=r.ROOT/'evidence/final-1214-l4'
release=read(pack/'result.json')
orig=r.OUT_ROOT/release['run_id']
fp,h=r.fingerprints()
old=read(r.OUT_ROOT/'latest-files.json')
print('hash delta',sorted(k for k in set(old)|set(h) if old.get(k)!=h.get(k)))
print('result matches original',release==read(orig/'result.json'),'hash current',fp,'release',release['fingerprint'])
print('listed logs differ from originals',[p.name for p in (orig/'logs').glob('*') if not (pack/'raw'/p.name).is_file() or r.digest(p)!=r.digest(pack/'raw'/p.name)])
for l,path in [('release',pack/'raw'),('L1',base/'l1'),('L2',base/'l2')]:
 stats,files=r.junit_report(path/'backend.xml')
 print(l,stats,'files',len(files),'actual',len(list(ET.parse(path/'backend.xml').iter('testcase'))),'missing',set((release if l=='release' else read(path/'result.json'))['scope']['backend_tests'])-files)
for x in ('PoolView','SignalsView','FinanceView','NewResearch','ResearchDetail'):
 print(x,r.select_incremental(['frontend/src/views/'+x+'.vue'])[:2])
print('missing fingerprint', [n for n in ('scripts/phase12_e2e_server.py','scripts/phase12_migration_acceptance.py') if n not in h])
for test in ('test_round3_concurrency.py','test_simulation_parity.py','test_phase1_snapshots.py'):
 print('cache decision on recorded L4 scope',test,{level:bool(r.find_reuse(level,[test],[],True,release['fingerprint'])) for level in ('l2','l4')})
mixed=read(base/'l2/result.json')
r.OUT_ROOT=Path((base/'mixed.log').read_text().splitlines()[0].split('directory ')[1])
assert r.OUT_ROOT.name.startswith('independent-')
print('previous success pending',[x for x in mixed['changed_files'] if read(r.OUT_ROOT/'latest-files.json').get(x)!=h[x]])
print('next default L2 current cache decision',bool(r.find_reuse('l2',mixed['scope']['planned_backend_tests'],[],True,fp)))
# Replay two cache lookups in memory only, no changes to the acceptance baseline.
reused=dict(mixed,status='reused')
r.previous_results=lambda:[reused,mixed]
print('immediately after reuse same selection',bool(r.find_reuse('l2',mixed['scope']['planned_backend_tests'],[],True,fp)))
print('finance plan after reuse',r.select_incremental(['backend/app/services/finance_service.py']))
