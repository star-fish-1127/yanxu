"""从临时副本运行。Chrome 独立用户目录，不修改原型和正常浏览器数据。"""
import json, os, subprocess, tempfile, re, hashlib, datetime
from pathlib import Path
root=Path(__file__).resolve().parents[1]
src=root/'prototype/index.html'
chrome=os.environ.get('CHROME','/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
script="""
let steps=[];
try{
function ok(x,label){if(!x)throw Error(label);steps.push(label)}
for(const q of ['网易','00116.HK','116','HK00700','腾讯','青啤','0883','中国移动','06049','中国食品']){
 startNew(q);firstMatch();ok(!!picked,'匹配 '+q);
 document.querySelector('form').requestSubmit();ok(opened&&$('app').innerText.includes('指标表 CSV'),'生成 '+q);
 let files=[];save=(n,t)=>files.push(t);for(let f of ['md','csv','json'])exportStudy(f);
 ok(files.length===3&&files.every(x=>x.includes(opened.name))&&JSON.parse(files[2]).code===opened.code,'导出内容 '+q);
 go(4);openRecord(0);ok($('app').innerText.includes(opened.code),'重开 '+q)
}
for(let i=0;i<6;i++){
 for(let t=0;t<7;t++){go(6,i,t);ok(!/undefined|NaN/.test($('app').innerText),'详情 '+i+'-'+t)}
 go(7,i);ok(Math.abs(model(i).calc(draft()[1])[1]-data[i].v)<.001,'主锚 '+i)
}
go(11);ok($('app').innerText.includes('豆包 CLI'),'配置');
startNew('周生生');firstMatch();queueDemo();ok(page===12&&demoTasks[0].step===0,'排队');
actionDemo('cancel');ok(demoTasks[0].stopped==='已取消','取消');
actionDemo('retry');for(let i=0;i<4;i++)actionDemo('next');actionDemo('fail');
ok(demoTasks[0].stopped==='验收失败','失败');
actionDemo('retry');for(let i=0;i<5;i++)actionDemo('next');ok(demoTasks[0].step===5,'待复核');
actionDemo('next');ok(demoTasks.length===3&&demoTasks[0].step===6,'模拟归档');
document.title='OK '+steps.length
}catch(e){document.title='FAIL '+e.message}
"""
s=src.read_text()
assert s.count('route()</script>')==1
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp)/'test.html'
 p.write_text(s.replace('route()</script>','route();'+script+'</script>'))
 cmd=[chrome,'--headless','--disable-gpu','--no-first-run','--disable-background-networking','--user-data-dir='+tmp+'/profile','--dump-dom',p.as_uri()]
 proc=subprocess.run(cmd,capture_output=True,text=True,timeout=60)
 match=re.search(r'<title>(.*?)</title>',proc.stdout)
 result=dict(timestamp=datetime.datetime.now().astimezone().isoformat(),sha256=hashlib.sha256(src.read_bytes()).hexdigest(),browser_exit=proc.returncode,status=match[1] if match else 'NO_RESULT')
 print(json.dumps(result,ensure_ascii=False))
 if result['status']!='OK 94' or proc.returncode: raise SystemExit(1)
