'use strict';
// Isolated workbench + loopback helper. Only the native selectors and model transport are fixtures.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {launch} = require('../runner/transfer.cjs');

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(),'kone-personal-'));
  const env = {...process.env, TMPDIR:tmp, KASIQA_TEST_MODE:'1',
    KASIQA_TEST_USER:'owner', KASIQA_TEST_PASSWORD:'fixture_owner_123'};
  delete env.DATABASE_URL;
  const procs=[], errors=[], sent=[], actions=[];
  let browser,page;
  async function start(code,...args){
    const proc=spawn(env.KASI_PYTHON||'python3',['-B','-c',code,...args],
      {cwd:path.join(__dirname,'..'),env,stdio:['ignore','pipe','inherit']});
    procs.push(proc);
    const lines=createInterface({input:proc.stdout});
    const [line]=await Promise.race([once(lines,'line',{signal:AbortSignal.timeout(20000)}),
      once(proc,'exit').then(()=>{throw Error('Service exited during startup')})]);
    return line;
  }
  const capture=async name=>{
    if(env.KONE_UI_OUTPUT && page)await page.screenshot({animations:'disabled',path:path.join(env.KONE_UI_OUTPUT,name+'.png')});
  };
  try{
    const port=await start(`
import socket, uvicorn
from app.main import app
from app.config import settings, require_test_database
from app.db import engine, Base
from app.services import ollama
require_test_database(str(engine.url))
Base.metadata.create_all(engine)
settings.LOCAL_CHAT_MODEL = 'test-home'
settings.AI_ALLOW_CLOUD_DATA = False
def provider(payload):
    assert 'CARD_A' in str(payload) and 'CARD_B' not in str(payload)
    return {'message':{'content':'请核对转赠后原卡的核销限制 [1]。'}}
ollama._send = provider
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`);
    assert.ok(Number(port));
    const origin='http://127.0.0.1:'+port;
    const write=(file,text)=>fs.writeFileSync(path.join(tmp,file),text);
    for(const dir of ['规则','设计'])fs.mkdirSync(path.join(tmp,dir));
    write('单选甲.md','次卡转赠后原持有人不可核销 CARD_A');
    write('单选乙.md','次卡转赠上限为一次 CARD_B');
    write('未选择.md','次卡转赠 CARD_PRIVATE');
    write('规则/限制.txt','次卡转赠成功后立即更新持有人 CARD_C');
    write('设计/接口.txt','次卡转赠采用幂等请求 CARD_D');
    const ready=await start(`
from pathlib import Path
import sys,os
from runner.workspace_device import Device, Handler, ThreadingHTTPServer
from runner.workspace_update import Updater
tmp=Path(os.environ['TMPDIR'])
dirs=iter(['规则','设计'])
def files(title):
    assert '会员卡相关' in title
    return [tmp/'单选甲.md',tmp/'单选乙.md']
agent=Updater(sys.argv[1],sys.argv[1],lambda *_:None)
agent.available={'version':'0.4.0'}
agent.state='available'
def stage(data):
    import runner.workspace_update as versions
    versions.VERSION=data['version']
    agent.state='current'
    agent.available=None
agent.stage=stage
class TestServer(ThreadingHTTPServer):
    @property
    def updater(self):
        return agent if (tmp/'modern').exists() else None
with TestServer(('127.0.0.1',0),Handler) as server:
    server.device=Device(sys.argv[1],tmp/'index',picker=lambda _:tmp/next(dirs),file_picker=files)
    print('127.0.0.1:'+str(server.server_port),flush=True)
    server.serve_forever()
`,origin);
    const helper='http://'+ready.match(/127\.0\.0\.1:\d+/g).at(-1);
    browser=await launch(true);
    const context=await browser.newContext({viewport:{width:1420,height:960}});
    await require('./workspace-bridge.cjs')(context,helper);
    page=await context.newPage();
    let offline=true;
    await page.route(helper+'/challenge',route=>offline?route.abort():route.continue());
    await page.route('**/api/workspace-device/installers',route=>route.fulfill({json:['windows','mac-arm64']}));
    page.setDefaultTimeout(8000);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',r=>{
      const u=new URL(r.url());
      if(u.origin===helper&&r.method()==='POST'){
        if(r.headers().authorization)errors.push('session token on helper');
        if(u.pathname==='/execute')actions.push(r.postDataJSON().action);
      }else if(u.origin===origin){
        if(u.pathname.endsWith('/ask'))sent.push(r.postDataJSON());
        else if(/CARD_|单选甲|单选乙|未选择.md|本机查/.test(decodeURI(u.href)+(r.postData()||'')))errors.push('unconfirmed upload '+u.pathname);
      }
    });
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD}});
    const {token}=await login.json();
    assert.ok(token);
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token);
    const dialog=page.locator('.hcx-dialog:visible'), rail=page.locator('.hcx-rail');
    const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
    const click=(name,root=dialog)=>button(name,root).click();
    const side=name=>click(name,rail);
    const send=async text=>{
      const box=page.locator('.hc-composer textarea');
      await box.fill(text);await box.press('Enter');
    };
    const card=page.locator('.hl-results').last();
    const project='会员卡相关';
    await page.goto(origin);
    await side('新建项目');
    await dialog.getByLabel('项目名称').fill(project);
    assert.equal(await dialog.getByLabel('关联研发项目').inputValue(),'0');
    await click('创建并添加资料');
    const setup=dialog.locator('.wd-install');
    await setup.getByRole('link',{name:/下载本地助手/}).waitFor();
    assert.doesNotMatch(await setup.innerText(),/python3|tkinter|pip install/i);
    await setup.getByRole('combobox').selectOption('windows');
    assert.match(await setup.getByRole('link').getAttribute('href'),/installers\/windows$/);
    await click('添加文件夹');
    await setup.getByText(/连接后将继续添加文件夹/).waitFor();
    await click('取消继续');
    assert.equal(await setup.getByText(/连接后将继续/).count(),0);
    await click('添加文件');
    await setup.getByText(/连接后将继续添加文件/).waitFor();
    await capture('install');
    offline=false;
    await dialog.getByText('单选甲.md',{exact:true}).waitFor();
    await dialog.getByText('单选乙.md',{exact:true}).waitFor();
    await click('添加文件夹');
    await dialog.getByText('规则',{exact:true}).waitFor();
    await click('添加文件夹');
    await dialog.getByText('设计',{exact:true}).waitFor();
    assert.equal(actions.filter(a=>a==='choose').length,2);
    await capture('personal-sources');
    await dialog.getByText('安装与连接帮助',{exact:true}).click();
    await setup.getByRole('link').waitFor();
    await setup.getByText(/旧版需手动更新一次/).waitFor();
    write('modern','yes');
    await click('一键更新',setup);
    await setup.getByText(/已更新至 0.4.0，已连接/).waitFor();
    await click('检查更新',setup);
    await setup.getByText(/正在检查版本/).waitFor();
    await dialog.getByText('安装与连接帮助',{exact:true}).click();
    await click('保存项目');
    await side('新任务');
    const question='次卡转赠后还可以核销吗？';
    await send(question);
    for(const code of ['A','B','C','D'])await card.getByText(new RegExp('CARD_'+code)).first().waitFor();
    assert.doesNotMatch(await card.innerText(),/PRIVATE/);
    assert.equal(sent.length,0);
    await capture('personal-recall');
    const first=card.locator('.hl-source').filter({hasText:'CARD_A'});
    await click('查看原文',first);
    await first.locator('pre').waitFor();
    await first.getByRole('checkbox').check();
    await card.getByLabel('本次允许云端模型').check();
    await card.getByLabel('本次允许云端模型').uncheck();
    await click('确认发送给 AI',card);
    await card.getByText(/请核对转赠后原卡/).waitFor();
    assert.equal(sent.length,1);
    assert.equal(sent[0].allow_cloud,false);
    assert.equal(sent[0].excerpts.length,1);
    assert.doesNotMatch(JSON.stringify(sent[0]),/CARD_B|单选甲|会员卡相关/);
    await page.reload();
    const row=rail.locator('.hcx-task').filter({hasText:question});
    await row.click();
    assert.doesNotMatch(await dialog.innerText(),/CARD_|单选甲/);
    await click('继续原任务');
    await page.locator('.hc-current').getByText(/已恢复历史/).waitFor();
    write('单选甲.md','次卡转赠后原持有人不可核销 CARD_REFRESH');
    await send('那还有限制吗？');
    await card.getByText(/CARD_REFRESH/).first().waitFor();
    assert.equal(await button(project,rail).getAttribute('aria-pressed'),'true','恢复原对话后，新任务仍属当前项目');
    const updated=card.locator('.hl-source').filter({hasText:'CARD_REFRESH'});
    await updated.getByRole('checkbox').check();
    assert.ok(!await card.getByLabel('本次允许云端模型').isChecked());
    write('单选甲.md','次卡转赠后原持有人不可核销 CARD_NEWER');
    await click('确认发送给 AI',card);
    await card.getByText(/重新检索|已更新/).first().waitFor();
    assert.equal(sent.length,1,'stale excerpts must not be submitted');
    await side('编辑项目 '+project);
    const peer=await context.newPage();
    await peer.goto(origin);
    await button(project,peer.locator('.hcx-rail')).click();
    const peerBox=peer.locator('.hc-composer textarea');
    await peerBox.fill('在本机查次卡转赠');
    await peerBox.press('Enter');
    await peer.locator('.hl-results').getByText(/CARD_NEWER/).waitFor({timeout:6000});
    await click('移除',dialog.locator('.hl-root').filter({hasText:'单选甲'}));
    await click('确认移除');
    await dialog.getByText('单选甲.md',{exact:true}).waitFor({state:'hidden'});
    await peer.locator('.hl-results').waitFor({state:'hidden',timeout:6000});
    await peer.close();
    await click('保存项目');
    await side('新任务');
    await send('在本机查次卡转赠');
    await card.getByText(/CARD_B/).first().waitFor();
    assert.doesNotMatch(await page.locator('.ai-native-home').innerText(),/CARD_NEWER|CARD_REFRESH/);
    assert.ok(fs.existsSync(path.join(tmp,'单选甲.md')));
    await side('新建项目');
    await dialog.getByLabel('项目名称').fill('其他项目');
    await click('创建项目');
    await side('新任务');
    await send('在本机查次卡转赠');
    await page.locator('.ai-native-home').getByText(/未添加|未找到|暂无本地资料/).first().waitFor();
    assert.doesNotMatch(await page.locator('.ai-native-home').innerText(),/CARD_/);
    await side(project);
    await side('新任务');
    await send('次卡转赠怎么处理');
    await card.getByText(/CARD_B/).first().waitFor();
    await side('编辑项目 其他项目');
    await click('保存项目');
    await dialog.waitFor({state:'hidden'});
    assert.equal(await button(project,rail).getAttribute('aria-pressed'),'true','编辑其他项目不能改变当前对话的资料范围');
    const task=rail.locator('.hcx-task').filter({hasText:'次卡转赠怎么处理'});
    const menu=page.getByRole('menu',{name:'对话操作'});
    const act=async text=>{await task.click({button:'right'});await menu.getByRole('menuitem',{name:text,exact:true}).click()};
    await task.click({button:'right'});
    await menu.waitFor();
    await capture('personal-menu');
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
    await act('置顶');
    const pinned=rail.locator('.hcx-row.pinned').filter({hasText:'次卡转赠怎么处理'});
    await pinned.waitFor();
    await act('取消置顶');
    await pinned.waitFor({state:'hidden'});
    await act('重命名');
    await dialog.getByLabel('任务标题').fill('会员卡核销边界');
    await click('保存修改');
    const renamed=rail.locator('.hcx-task').filter({hasText:'会员卡核销边界'});
    await renamed.click({button:'right'});
    await menu.getByRole('menuitem',{name:'删除'}).click();
    await click('确认删除',page.locator('.write-confirm:visible'));
    await renamed.waitFor({state:'hidden'});
    // Same display name in the same library, but a separate user and no team role.
    const credentials={username:'viewer',password:'viewer_test_123'};
    const added=await page.request.post(origin+'/api/users',{headers:{Authorization:'Bearer '+token},
      data:{...credentials,display_name:'研发',role:'member',jobs:['DEV']}});
    assert.ok(added.ok());
    const guest=await browser.newPage();
    await require('./workspace-bridge.cjs')(guest.context(),helper);
    guest.setDefaultTimeout(8000);
    const guestToken=(await (await guest.request.post(origin+'/api/auth/login',{data:credentials})).json()).token;
    await guest.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},guestToken);
    await guest.goto(origin);
    await click('新建项目',guest.locator('.hcx-rail'));
    const guestDialog=guest.locator('.hcx-dialog:visible');
    await guestDialog.getByLabel('项目名称').fill(project);
    await click('创建并添加资料',guestDialog);
    // A fresh account connects automatically without inheriting the owner's data.
    await guestDialog.getByText('已连接',{exact:true}).waitFor();
    assert.equal(await guestDialog.locator('.hl-root').count(),0);
    await guest.close();
    await side('编辑项目 '+project);
    await dialog.getByLabel('自动检索').uncheck();
    await click('保存项目');
    await side('新任务');
    const count=actions.filter(a=>a==='recall').length;
    await send('查研发进度');
    await page.locator('.hc-turn .desk-result').last().waitFor();
    assert.equal(actions.filter(a=>a==='recall').length,count);
    await click('新对话',page.locator('.hc-composer'));
    await send('在本机查次卡转赠测试用例提取规则');
    await card.getByText(/CARD_B/).first().waitFor();
    assert.equal(actions.filter(a=>a==='recall').length,count+1);
    assert.doesNotMatch(JSON.stringify(await page.evaluate(()=>Object.values(localStorage))),/CARD_|单选甲/);
    await side('编辑项目 '+project);
    await click('全部移除');
    await click('确认移除');
    await dialog.locator('.hl-root').first().waitFor({state:'hidden'});
    assert.deepEqual(errors,[]);
    assert.equal(sent.length,1);
    console.log('PASS 会员卡相关 · independent personal project, 2 files / 2 folders, scoped recall, single-turn consent, reload, stale rejection, revocation, pin/unpin and privacy');
  }catch(e){console.error({actions,errors});await capture('personal-failure');throw e}
  finally{
    if(browser)await browser.close();
    for(const proc of procs.reverse()){
      if(proc.exitCode!==null||proc.signalCode)continue;
      const stop=once(proc,'exit');proc.kill('SIGTERM');await stop;
    }
    fs.rmSync(tmp,{recursive:true,force:true});
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});
