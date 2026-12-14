from pathlib import Path
base=Path(__file__).with_name("probe.py").read_text().split("with tc.TestClient")[0]
exec(base)
tc.command.upgrade(tc.Config('alembic.ini'),'head')
print("second upgrade head",tc.engine.connect().exec_driver_sql('select version_num from alembic_version').scalar())
with tc.TestClient(tc.app,base_url='http://127.0.0.1:8000') as c:
 c.post('/api/v1/auth/session')
 reset();v,s=make_published();q=row_pending(v,s)
 with SessionLocal() as db:job_id=db.get(ValuationSnapshot,q).job_id
 a=c.get(f'/api/v1/jobs/{job_id}').json()
 print('pending job',a['state'],'version_id',a.get('version_id'),'base version present',bool(a.get('base_version_id')),'snapshot present',bool(a.get('snapshot_id')))
 js=base.split("subprocess.run(['node','-e',")[1].split('"""')[1]
 js=js.split("await page.goto(process.env.URL+'/');")[0]+"""
 await page.goto(process.env.URL+'/tasks?id='+process.env.JID)
 await page.locator('button').filter({hasText:'取消任务'}).first().waitFor()
 console.log('task review link count',await page.locator('a[href*="/research/"]').count(),'task cancel count',await page.locator('button').filter({hasText:'取消任务'}).count())
 await page.goto(process.env.URL+'/new')
 await page.getByLabel('检索证券').fill('06049')
 await page.getByRole('button',{name:'检索',exact:true}).click()
 await page.locator('.candidate').first().click()
 await page.getByLabel('任务类型').selectOption('market_snapshot')
 console.log('displayed flags when both enabled',await page.getByLabel('启用该标的当前快照读取').isChecked(),await page.getByLabel('允许该标的提交行情快照').isChecked())
 await page.getByLabel('价格（HKD）').fill('24.50')
 await page.getByLabel('公开来源 URL').fill('https://example.com/quote')
 await page.getByLabel('来源名称').fill('test')
 const res=page.waitForResponse(r=>r.url().endsWith('/jobs')&&r.request().method()==='POST')
 await page.getByRole('button',{name:'确认并排队'}).click()
 console.log('job status', (await res).status())
 }finally{await b.close()}})().catch(e=>{console.error(e);process.exitCode=1})
 """
 os.environ['JID']=str(job_id)
 exec(base[base.index('def browser():'):].replace(base.split("subprocess.run(['node','-e',")[1].split('"""')[1],js))
 browser()
 with SessionLocal() as db:print('persisted settings after form submission',db.get(Security,s).snapshot_read_enabled,db.get(Security,s).snapshot_write_enabled)
 reset();v,s=make_published();q=row_pending(v,s)
 Clock.day=AS_OF+timedelta(days=1)
 print('confirm after day changed',approve(q).status_code)
tc.engine.dispose()
