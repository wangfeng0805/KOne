// Real HTTP UI and outbound WebSocket. Only DNS, OS selection and native approval use fixtures.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {createInterface}=require('node:readline');
const {once}=require('node:events');
(async()=>{
 const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'lan-test-'));
 const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'tester',KASIQA_TEST_PASSWORD:'fixture_only_123'};
 delete env.DATABASE_URL;
 const children=[],errors=[];
 let browser,page;
 async function start(code,input=''){
   const proc=spawn(env.KASI_PYTHON||'python3',['-B','-c',code],{cwd:path.join(__dirname,'..'),env,stdio:['pipe','pipe','inherit']});
   children.push(proc);
   const output=createInterface({input:proc.stdout});
   proc.stdin.end(input);
   const [line]=await Promise.race([once(output,'line',{signal:AbortSignal.timeout(20000)}),
     once(proc,'exit').then(()=>{throw Error('Test process stopped')})]);
   return {line,proc};
 }
 try{
   const {line}=await start(`
import socket,uvicorn
from app.main import app
from app.config import settings,require_test_database
from app.db import engine
from pathlib import Path
require_test_database(str(engine.url))
p=Path(settings.DATA_DIR)/'workspace-installers'
p.mkdir()
for name in ('KasiOne-Setup.exe','KasiOne-AppleSilicon.dmg','KasiOne-Intel.dmg'):
    (p/name).write_bytes(b'fixture')
s=socket.socket()
s.bind(('127.0.0.1',0))
print(s.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[s])`);
   const origin='http://work.kasi.test:'+line;
   browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE,
     args:['--no-proxy-server','--host-resolver-rules=MAP work.kasi.test 127.0.0.1']});
   page=await browser.newPage({viewport:{width:1366,height:900}});
   page.setDefaultTimeout(10000);
   page.on('pageerror',e=>errors.push(e.message));
   page.on('request',r=>{if(r.url().includes('17863'))errors.push('LAN page attempted loopback')});
   const login=await page.request.post('http://127.0.0.1:'+line+'/api/auth/login',{data:{username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD}});
   const {token}=await login.json();assert(token);
   await page.addInitScript(token=>{localStorage.setItem('tc_token',token);localStorage.setItem('kasi.uiStyle','ai')},token);
   await page.goto(origin);
   assert.equal(await page.evaluate(()=>window.isSecureContext),false);
   const click=(name,root=page)=>root.getByRole('button',{name,exact:true}).click();
   await click('新建项目',page.locator('.hcx-rail'));
   const dlg=page.locator('.hcx-dialog:visible');
   await dlg.getByLabel('项目名称').fill('内网样例');
   await click('创建并添加资料',dlg);
   await click('添加文件夹',dlg);
   const chooser=dlg.getByLabel('选择安装系统');
   for(const os of ['windows','mac-intel','mac-arm64']){
     await chooser.selectOption(os);
     const link=dlg.getByRole('link',{name:/下载本地助手/});
     await link.waitFor();
     assert.equal(await link.getAttribute('href'),'/api/workspace-device/installers/'+os);
   }
   await click('生成绑定信息',dlg);
   const link=await dlg.getByLabel('一次性绑定信息').inputValue();
   assert(link.startsWith('KASI1 '+origin+' '));
   const native=`
import os,sys,threading,socket,json
from pathlib import Path
from runner import workspace_lan as lan
tmp=Path(os.environ['TMPDIR'])
docs=tmp/'样例'
docs.mkdir(exist_ok=True)
(docs/'规则.md').write_text('会员退款 LAN_SAMPLE',encoding='utf8')
orig=socket.getaddrinfo
dial=socket.create_connection
socket.getaddrinfo=lambda host,*args,**kw: orig('10.1.1.1' if host=='work.kasi.test' else host,*args,**kw)
socket.create_connection=lambda addr,*args,**kw:dial(('127.0.0.1',addr[1]),*args,**kw)
link=sys.stdin.read()
if link:
 config=lan.bind(link,lambda user,code,continuous:user=='tester')
 lan.write_config(config,tmp/'binding')
config=json.loads((tmp/'binding').read_text())
print(config['code'],flush=True)
device=lan.LanDevice(config['origin'],tmp/'cache',lambda *_:True,picker=lambda _:str(docs))
lan.listen(device,config,threading.Event(),tmp/'binding')`;
   const first=await start(native,link);
   await dlg.getByText(first.line,{exact:true}).waitFor();
   if(env.KONE_UI_OUTPUT)await page.screenshot({path:path.join(env.KONE_UI_OUTPUT,'pair.png')});
   await click('确认绑定',dlg);
   await dlg.locator('.hl-root').waitFor();
   assert.doesNotMatch(await dlg.innerText(),/LAN_SAMPLE|规则.md/);
   await click('保存项目',dlg);
   await click('新任务',page.locator('.hcx-rail'));
   const box=page.locator('.hc-composer textarea');
   await box.fill('在本机查会员退款');await box.press('Enter');
   await page.getByText(/LAN_SAMPLE/).first().waitFor();
   await click('个人设置');
   await page.getByText('设备管理',{exact:true}).first().click();
   const modal=page.locator('.lan-modal[open]');
   await click('重命名',modal);
   await modal.getByLabel('设备名称').fill('研发电脑');
   await click('保存名称',modal);
   await modal.getByText('研发电脑',{exact:true}).waitFor();
   first.proc.kill();
   await modal.getByText('离线',{exact:true}).first().waitFor();
   await start(native);
   await modal.getByText('在线',{exact:true}).first().waitFor();
   await click('解绑',modal);await click('确认解绑',modal);
   await modal.getByText('研发电脑',{exact:true}).waitFor({state:'hidden'});
   await click('关闭',modal);
   assert.equal(await page.getByText(/LAN_SAMPLE/).count(),0);
   assert.deepEqual(errors,[]);
   console.log('PASS HTTP LAN pair, native WS, picker resume, recall, rename, offline, reconnect, revoke');
 }catch(e){
   if(page&&env.KONE_UI_OUTPUT)await page.screenshot({path:path.join(env.KONE_UI_OUTPUT,'lan-error.png')});
   console.error(errors);throw e;
 }finally{
   if(browser)await browser.close();
   for(const p of children)if(p.exitCode===null&&!p.signalCode){p.kill();await once(p,'exit')}
   fs.rmSync(tmp,{recursive:true,force:true});
 }
})().catch(e=>{console.error(e);process.exitCode=1});
