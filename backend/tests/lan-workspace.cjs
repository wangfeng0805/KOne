// Real HTTP UI and outbound WebSocket. Only DNS, OS selection and native approval use fixtures.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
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
for name in ('KasiOne-Setup.exe','KasiOne-AppleSilicon.dmg'):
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
   await click('个人设置');
   await page.getByRole('menuitem',{name:'工具下载',exact:true}).click();
   const tools=page.getByRole('dialog',{name:'工具下载'});
   const links=tools.getByRole('link');
   await tools.getByRole('link',{name:/Windows/}).waitFor();
   assert.equal(await links.count(),3);
   if(env.KONE_UI_OUTPUT)await page.screenshot({path:path.join(env.KONE_UI_OUTPUT,'downloads.png')});
   for(const [label,file] of [[/Windows/,'KasiOne-Setup.exe'],[/Mac/,'KasiOne-AppleSilicon.dmg'],[/语雀助手/,'kasiqa-yuque-extension.zip']]){
     const download=page.waitForEvent('download');
     await tools.getByRole('link',{name:label}).click();
     const item=await download;
     assert.equal(item.suggestedFilename(),file);
     const saved=await item.path();
     if(file.endsWith('.zip')){
       execFileSync(env.KASI_PYTHON||'python3',['-c',`
from zipfile import ZipFile
import json,sys
with ZipFile(sys.argv[1]) as package, ZipFile(sys.argv[2]) as base:
    assert package.testzip() is None
    assert json.loads(package.read('chrome-yuque/workbench.json'))=={'origin':sys.argv[3]}
    assert all(package.read(name)==base.read(name) for name in base.namelist())
`,saved,path.join(__dirname,'../../frontend',file),origin]);
     }else assert.equal(fs.readFileSync(saved,'utf8'),'fixture');
   }
   await page.setViewportSize({width:360,height:680});
   assert(await tools.evaluate(el=>el.scrollWidth<=el.clientWidth));
   await click('设备管理',tools);
   await click('关闭',page.locator('.lan-modal[open]'));
   await page.setViewportSize({width:1366,height:900});
   await click('新建项目',page.locator('.hcx-rail'));
   const dlg=page.locator('.hcx-dialog:visible');
   await dlg.getByLabel('项目名称').fill('内网样例');
   await click('创建并添加资料',dlg);
   await click('添加文件夹',dlg);
   const chooser=dlg.getByLabel('选择安装系统');
   assert.equal(await chooser.locator('option').count(),2);
   for(const os of ['windows','mac-arm64']){
     await chooser.selectOption(os);
     const link=dlg.getByRole('link',{name:/下载本地助手/});
     await link.waitFor();
     assert.equal(await link.getAttribute('href'),'/api/workspace-device/installers/'+os);
   }
   assert(await dlg.getByRole('radio',{name:'每次确认',exact:true}).isChecked());
   await dlg.getByRole('radio',{name:'持续授权',exact:true}).check();
   if(env.KONE_UI_OUTPUT)await page.screenshot({path:path.join(env.KONE_UI_OUTPUT,'choose-mode.png')});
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
 config=lan.bind(link,lambda user,code,continuous:user=='tester' and continuous)
 lan.write_config(config,tmp/'binding')
config=json.loads((tmp/'binding').read_text())
print(config['code'],flush=True)
def review(scope,content):
 with (tmp/'prompts').open('a') as log:
  print('mode' if content.startswith('开启持续授权') else 'ai' if '所选资料用于分析' in content else 'read',file=log)
 return content.startswith('开启持续授权') or '所选资料用于分析' not in content
device=lan.LanDevice(config['origin'],tmp/'cache',review,picker=lambda _:str(docs))
from runner.workspace_update import Updater
updater=Updater(config['origin'],'lan',lambda *_:None)
updater.available={'version':'0.4.0'}
updater.state='available'
# Keep real encrypted command handling and restart the test helper on demand.
updater.stage=lambda data:(tmp/'restart').touch()
if (tmp/'restart').exists():
 import runner.workspace_update as versions
 versions.VERSION='0.4.0'
 updater.available=None
 updater.state='current'
lan.listen(device,config,threading.Event(),tmp/'binding',updater=updater)`;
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
   const prompts=()=>fs.existsSync(path.join(tmp,'prompts'))?fs.readFileSync(path.join(tmp,'prompts'),'utf8').trim().split(/\s+/):[];
   const local=page.locator('.hl-results');
   await click('查看原文',local);
   await local.locator('pre').waitFor();
   assert.deepEqual(prompts(),[]);
   await local.getByRole('checkbox').first().check();
   let asks=0;
   page.on('request',r=>{if(r.url().endsWith('/ask'))asks++});
   await click('确认发送给 AI',local);
   await local.getByText(/本次未发送给 AI/).waitFor();
   assert.equal(await local.locator('.hl-source').count(),1);
   assert.deepEqual(prompts(),['ai']);
   assert.equal(asks,0);
   await click('个人设置');
   await page.getByText('设备管理',{exact:true}).first().click();
   const modal=page.locator('.lan-modal[open]');
   await click('改为每次确认',modal);
   await modal.getByRole('button',{name:'开启持续授权'}).waitFor();
   await click('关闭',modal);
   await box.fill('在本机查会员退款');await box.press('Enter');
   await page.getByText(/LAN_SAMPLE/).first().waitFor();
   assert.deepEqual(prompts(),['ai','read']);
   await click('个人设置');
   await page.getByText('设备管理',{exact:true}).first().click();
   await click('开启持续授权',modal);
   await modal.getByRole('button',{name:'改为每次确认'}).waitFor();
   assert.deepEqual(prompts(),['ai','read','mode']);
   if(env.KONE_UI_OUTPUT)await page.screenshot({path:path.join(env.KONE_UI_OUTPUT,'modes.png')});
   await click('重命名',modal);
   await modal.getByLabel('设备名称').fill('研发电脑');
   await click('保存名称',modal);
   await modal.getByText('研发电脑',{exact:true}).waitFor();
   await click('一键更新',modal);
   await modal.getByText(/正在下载并校验/).waitFor();
   assert(fs.existsSync(path.join(tmp,'restart')));
   first.proc.kill();
   await modal.getByText('离线',{exact:true}).first().waitFor();
   await modal.getByText(/正在重启并重新连接/).waitFor();
   await start(native);
   await modal.getByText(/已更新至 0.4.0，已连接/).waitFor();
   await modal.getByRole('button',{name:'改为每次确认'}).waitFor();
   await modal.getByText('在线',{exact:true}).first().waitFor();
   await click('关闭',modal);
   await box.fill('在本机查会员退款');await box.press('Enter');
   await page.getByText(/LAN_SAMPLE/).first().waitFor();
   assert.deepEqual(prompts(),['ai','read','mode']);
   await click('个人设置');
   await page.getByText('设备管理',{exact:true}).first().click();
   await click('解绑',modal);await click('确认解绑',modal);
   await modal.getByText('研发电脑',{exact:true}).waitFor({state:'hidden'});
   await click('关闭',modal);
   assert.equal(await page.getByText(/LAN_SAMPLE/).count(),0);
   assert.deepEqual(errors,[]);
   console.log('PASS HTTP LAN pair, native WS, both read modes, picker resume, AI denial, recall, rename, update, offline, reconnect, revoke');
 }catch(e){
   if(page&&env.KONE_UI_OUTPUT)await page.screenshot({path:path.join(env.KONE_UI_OUTPUT,'lan-error.png')});
   console.error(errors);throw e;
 }finally{
   if(browser)await browser.close();
   for(const p of children)if(p.exitCode===null&&!p.signalCode){p.kill();await once(p,'exit')}
   fs.rmSync(tmp,{recursive:true,force:true});
 }
})().catch(e=>{console.error(e);process.exitCode=1});
