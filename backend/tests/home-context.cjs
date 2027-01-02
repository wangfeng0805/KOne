'use strict';
// Exercise the real home composer and the sidebar against the same isolated user and DB.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {launch} = require('../runner/transfer.cjs');

const boot = seed => `
from datetime import timedelta
import socket, uvicorn
from app.main import app
from app.agent import loop
from app.config import require_test_database
from app.db import Base, SessionLocal, engine
from app.api.home_context import HomeTask, HomeFolder, now
from app.models import User, Library
from app.services.auth import ensure_admin
from app.services.delivery import Project, Entry

require_test_database(str(engine.url))
loop.chat_client = lambda: None
Base.metadata.create_all(engine)
with SessionLocal() as db:
    ensure_admin(db)
    owner = db.query(User).filter_by(username='qa_lead').one().id
    db.add(Library(id=1, name='测试组标准产品测试用例库'))
    db.flush()
${seed}
    db.commit()

sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`;

async function runHomeTest(seed, run) {
  const cwd = path.resolve(__dirname, '..');
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'home-context-test-'));
  const env = {...process.env, TMPDIR:tmp, KASIQA_TEST_MODE:'1',
    KASIQA_TEST_USER:'qa_lead', KASIQA_TEST_PASSWORD:'qa_fixture_123'};
  delete env.DATABASE_URL;
  const proc = spawn(env.KASI_PYTHON || 'python3', ['-B','-c',boot(seed)], {cwd, env, stdio:['ignore','pipe','inherit']});
  let browser;
  try {
    const lines=createInterface({input:proc.stdout});
    const [port]=await once(lines,'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin='http://127.0.0.1:'+port;
    browser=await launch(true);
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(8000);
    const errors=[], questions=[];
    page.on('pageerror', e=>errors.push(e.message));
    page.on('response', r=>{if(r.status()>=400)errors.push(r.status()+' '+new URL(r.url()).pathname)});
    page.on('request', r=>{if(r.url()===origin+'/api/home/assistant')questions.push(r.postDataJSON())});
    const login=await page.request.post(origin+'/api/auth/login',{data:{
      username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD}});
    assert.ok(login.ok());
    const {token}=await login.json();
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token);
    await run({page,origin,token,errors,questions});
  } finally {
    await browser?.close();
    if (proc.exitCode===null && proc.signalCode===null && proc.pid){
      proc.kill();
      await once(proc,'exit');
    }
    fs.rmSync(tmp,{recursive:true,force:true});
  }
}

const homeSeed = `
    db.add(Project(id=11, product='会员卡', title='次卡转赠', settings=dict(
        roles={str(owner):['产品','测试']}, pm=owner, modules=['次卡'], project_status='进行中', shared=0)))
    db.flush()
    folder=HomeFolder(owner_id=owner, library_id=1, name='待清理项目')
    db.add(folder)
    db.flush()
    db.add(Entry(id=123, project_id=11, kind='stories', fields=dict(title='次卡跨端转赠', status='开发中',
           priority=2, module='次卡', creator=owner, assignee=owner)))
    for days in (181, 366):
        db.add(HomeTask(id=days, owner_id=owner, library_id=1, title=f'旧任务{days}', updated=now()-timedelta(days=days),
                        folder_id=folder.id if days==366 else None, pinned=days==366,
                        turns=[dict(role='user', text='旧任务的范围')]))
`;

async function main({page,origin,token,errors,questions}) {
    const detail=async key=>{
      const res=await page.request.get(origin+'/api/home/contexts/'+key+'?library_id=1',{
        headers:{Authorization:'Bearer '+token}});
      assert.ok(res.ok());
      return res.json();
    };
    const capture=async name=>{
      if(process.env.KONE_UI_OUTPUT)await page.screenshot({animations:'disabled',path:path.join(process.env.KONE_UI_OUTPUT,'home-context-'+name+'.png')});
    };
    const rail=page.locator('.hcx-rail');
    const home=page.locator('.ai-native-home');
    const input=home.locator('.hc-composer textarea');
    const dialog=page.locator('.hcx-dialog:visible');
    const button=(name,scope=page)=>scope.getByRole('button',{name,exact:true});
    const side=name=>button(name,rail).click();
    const search=rail.getByLabel('搜索任务标题或版本');
    const findTask=async()=>{
      await home.locator('.hc-tools').waitFor();
      assert.equal(await button('历史对话',home.locator('.hc-tools')).count(),0);
      await side('查找任务');
      await search.waitFor();
      assert.ok(await search.evaluate(el=>document.activeElement===el),'查找任务应展开侧栏并聚焦搜索框');
    };
    const click=name=>button(name,dialog).click();
    const close=async()=>{await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'})};
    const row=title=>rail.locator('.hcx-task').filter({hasText:title});
    const menu=page.getByRole('menu',{name:'对话操作'});
    const action=name=>menu.getByRole('menuitem',{name,exact:true});
    const rightClick=async title=>{
      await row(title).click({button:'right'});
      await menu.waitFor();
      assert.equal(await dialog.count(),0,'打开菜单不打开详情');
    };
    const preview=async title=>{
      await row(title).click();
      await dialog.locator('.hcx-preview h2').filter({hasText:title}).waitFor();
    };

    await page.goto(origin);
    await side('收起侧栏');
    await page.reload();
    await findTask();
    await side('常用工具');
    assert.equal(await button('打开历史对话',rail).count(),0);
    await side('打开常用提问');
    await page.locator('.hc-panel:visible').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('.hc-panel:visible').waitFor({state:'hidden'});
    await side('常用工具');
    await rail.getByRole('heading',{name:'最近',exact:true}).waitFor();
    for(const label of ['历史','最近','上一页','下一页']) assert.equal(await button(label,rail).count(),0);
    await rail.locator('.hcx-recent-head').getByText('最长支持一年',{exact:true}).waitFor();
    await preview('旧任务181');
    await click('继续原任务');
    await home.locator('.hc-turn.user').getByText('旧任务的范围',{exact:true}).waitFor();
    assert.equal(questions.length,0);
    await side('新任务');
    await home.locator('.hc-turn.user').waitFor({state:'hidden'});
    await rightClick('旧任务181');
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
    assert.ok(await row('旧任务181').evaluate(el=>document.activeElement===el));
    const expired=await detail('task:366');
    assert.ok(expired.archived && expired.pinned && expired.folder_id && !expired.turns.length);
    assert.equal(await row('旧任务366').count(),0);
    await search.fill('旧任务366');
    await rail.getByText(/没有找到匹配/).waitFor();
    await search.clear();
    await row('旧任务181').waitFor();

    // Select a personal project first. Its membership does not grant new access to the linked project.
    await side('新建项目');
    await dialog.getByLabel('项目名称').fill('会员卡系统');
    await dialog.getByLabel('关联研发项目').selectOption('11');
    await dialog.getByLabel('项目知识').fill('转赠前后核对双方卡包');
    await click('创建项目');
    await rail.locator('.hcx-folder.chosen').getByText('会员卡系统',{exact:true}).waitFor();
    await side('新任务');
    const asked=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant');
    await button('更多操作',home.locator('.ai-native-shortcuts')).click();
    await page.locator('.home-more-menu:visible').getByRole('menuitem',{name:'查研发进度',exact:true}).click();
    const {thread,intent}=await (await asked).json();
    assert.equal(intent,'progress');
    assert.ok(thread.key);
    await home.locator('.desk-result').getByText(/次卡跨端转赠/).first().waitFor();
    await preview('查研发进度');
    await dialog.getByText('转赠前后核对双方卡包',{exact:true}).waitFor();
    await click('编辑任务');
    await dialog.getByLabel('任务标题').fill('次卡转赠回归');
    await dialog.getByLabel('目标版本').fill('V2.6');
    await dialog.getByLabel('上次进度').fill('已确认接收按钮可用');
    await dialog.getByLabel('下一步').fill('核对转赠后的剩余次数');
    await dialog.getByLabel('复用方法').fill('双窗口操作并对照可用次数');
    await click('保存修改');
    await click('置顶');
    await button('取消置顶',dialog).waitFor();
    await capture('detail');
    await close();
    await page.reload();
    await row('次卡转赠回归').waitFor();
    const pin=rail.locator('.hcx-row.pinned').filter({hasText:'次卡转赠回归'});
    await pin.waitFor();
    await capture('desktop');
    await search.fill('不存在的任务');
    await rail.getByText(/没有找到匹配/).waitFor();
    await search.fill('v2.6');
    await input.fill('暂时保留这段输入');
    await preview('次卡转赠回归');
    await dialog.getByText('核对转赠后的剩余次数',{exact:true}).waitFor();
    await click('继续原任务');
    await button('取消',page.locator('.write-confirm:visible')).click();
    assert.equal(await input.inputValue(),'暂时保留这段输入');
    await click('继续原任务');
    await button('清除并切换',page.locator('.write-confirm:visible')).click();
    await home.locator('.hc-turn.user').getByText('查研发进度',{exact:true}).waitFor();
    assert.equal(await input.inputValue(),'');
    assert.equal(questions.length,1,'继续任务不应自动发出提问');

    const follow=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant');
    await input.fill('还有哪些未完成任务？');
    await input.press('Enter');
    const response=await (await follow).json();
    assert.equal(response.thread.key,thread.key);
    assert.equal(questions.at(-1).context.intent,'progress');
    const original=await detail(thread.key);
    assert.equal(original.turns.length,4);
    assert.ok(original.folder_id);
    await preview('次卡转赠回归');
    await click('以此新建');
    assert.equal(await dialog.getByLabel('新目标').inputValue(),'');
    assert.equal(await dialog.getByLabel('目标版本').inputValue(),'');
    assert.equal(await dialog.getByLabel('复用方法').inputValue(),original.method);
    assert.ok(await button('创建新任务',dialog).isDisabled());
    await dialog.getByLabel('新目标').fill('复核新版本转赠');
    await dialog.getByLabel('任务标题').fill('新版转赠复核');
    await dialog.getByLabel('目标版本').fill('V2.7');
    await capture('fork');
    const forked=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/fork'));
    await click('创建新任务');
    const child=await (await forked).json();
    await row('新版转赠复核').waitFor();
    assert.notEqual(child.key,original.key);
    assert.equal(child.source_key,original.key);
    assert.equal(child.folder_id,original.folder_id);
    assert.deepEqual(child.turns,[]);
    assert.deepEqual(child.context,{});
    assert.ok(!child.progress&&!child.next_step&&!child.pinned);
    assert.equal(await input.inputValue(),'复核新版本转赠');
    assert.equal(await home.locator('.hc-turn').count(),0);
    assert.equal(questions.length,2,'新目标需要用户确认后才能提交');
    assert.deepEqual(await detail(thread.key),original);
    assert.ok(!JSON.stringify(await page.evaluate(()=>Object.values(localStorage))).includes(original.method));

    // Menu actions are scoped to the clicked row, not the current composer or earlier preview.
    await rightClick('次卡转赠回归');
    await capture('menu');
    await action('取消置顶').click();
    await pin.waitFor({state:'hidden'});
    assert.equal((await detail(thread.key)).pinned,false);
    await rightClick('次卡转赠回归');
    await action('置顶').click();
    await pin.waitFor();
    assert.equal((await detail(thread.key)).pinned,true);
    await rightClick('新版转赠复核');
    await input.click();
    await menu.waitFor({state:'hidden'});
    await row('新版转赠复核').press('Shift+F10');
    await menu.waitFor();
    await page.keyboard.press('ArrowDown');
    assert.ok(await action('重命名').evaluate(el=>document.activeElement===el));
    await page.keyboard.press('Enter');
    const title=dialog.getByLabel('任务标题');
    assert.equal(await title.inputValue(),'新版转赠复核');
    await title.fill('  ');
    assert.ok(await button('保存修改',dialog).isDisabled());
    await title.fill('  新版转赠复核（会员卡）  ');
    await title.press('Enter');
    await row('新版转赠复核（会员卡）').waitFor();
    await dialog.waitFor({state:'hidden'});
    const renamed=await detail(child.key);
    assert.equal(renamed.title,'新版转赠复核（会员卡）');
    assert.equal(renamed.folder_id,child.folder_id);
    assert.equal(renamed.method,child.method);
    assert.equal(await input.inputValue(),'复核新版本转赠');
    await rightClick('新版转赠复核');
    await action('删除').click();
    await button('取消',page.locator('.write-confirm:visible')).click();
    assert.deepEqual(await detail(child.key),renamed);

    await page.setViewportSize({width:390,height:800});
    await findTask();
    await row('新版转赠复核').waitFor();
    await capture('mobile');
    assert.ok(await rail.evaluate(el=>el.scrollWidth<=el.clientWidth+2));
    await preview('新版转赠复核');
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+2));
    await button('删除个人历史',dialog).waitFor();
    await close();
    await side('对话操作 新版转赠复核（会员卡）');
    await menu.waitFor();
    await side('对话操作 新版转赠复核（会员卡）');
    await menu.waitFor({state:'hidden'});
    await side('对话操作 新版转赠复核（会员卡）');
    await menu.waitFor();
    const rect=await menu.boundingBox();
    assert.ok(rect.x>=0&&rect.y>=0&&rect.x+rect.width<=390&&rect.y+rect.height<=800);
    await action('删除').click();
    await button('确认删除',page.locator('.write-confirm:visible')).click();
    await row('新版转赠复核').waitFor({state:'hidden'});
    await row('次卡转赠回归').waitFor();
    await side('收起侧栏');
    await page.setViewportSize({width:1440,height:960});

    // A hidden record must survive removal of its folder. Unsaved input must survive too.
    await side('待清理项目');
    await side('新任务');
    await input.fill('查研发进度');
    await side('编辑项目 待清理项目');
    await click('删除项目');
    const confirmation=page.locator('.write-confirm:visible');
    await confirmation.getByText(/请先移出近期任务。超出「最近」展示范围的任务会自动移出项目，原任务和业务记录保留。/).waitFor();
    await button('取消',confirmation).hover();
    await capture('delete-folder');
    await button('取消',confirmation).click();
    assert.equal((await detail(expired.key)).folder_id,expired.folder_id);
    await click('删除项目');
    await button('确认删除',confirmation).click();
    await button('待清理项目',rail).waitFor({state:'hidden'});
    const detached=await detail(expired.key);
    assert.ok(detached.archived && detached.pinned && !detached.folder_id && !detached.turns.length);
    assert.equal(detached.title,expired.title);
    assert.equal(await input.inputValue(),'查研发进度');
    const fresh=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant');
    await input.press('Enter');
    assert.equal((await (await fresh).json()).thread.folder_id,0);

    // A second tab removes an empty folder. Drop its stale ID without discarding the draft.
    const headers={Authorization:'Bearer '+token};
    const folders=origin+'/api/home/contexts/folders';
    const transient=await (await page.request.post(folders+'?library_id=1',{
      headers,data:{name:'临时分组'}})).json();
    await side('刷新任务列表');
    await side('临时分组');
    await rail.getByText(/此项目暂无近期任务/).waitFor();
    assert.ok((await page.request.delete(folders+'/'+transient.id+'?library_id=1&revision='+transient.revision,{headers})).ok());
    await input.fill('查研发进度');
    await side('刷新任务列表');
    await button('临时分组',rail).waitFor({state:'hidden'});
    assert.equal(await input.inputValue(),'查研发进度');
    const recovered=page.waitForResponse(origin+'/api/home/assistant');
    await input.press('Enter');
    assert.equal((await (await recovered).json()).thread.folder_id,0);
    assert.deepEqual(errors.splice(0),['404 /api/home/contexts']);

    // Validate wiring of the actual admin dialog as well as the resulting home visibility.
    await button('平台管理').click();
    await button('系统参数配置',page.getByRole('navigation',{name:'平台管理菜单'})).click();
    const settings=page.getByRole('dialog',{name:'系统参数配置'});
    const policy=settings.locator('.k-context-policy');
    const active=policy.getByLabel('活跃上下文天数');
    await active.waitFor();
    assert.equal(await active.inputValue(),'180');
    assert.equal(await policy.getByLabel('完整历史天数').inputValue(),'365');
    assert.equal(await policy.getByLabel('项目知识天数').inputValue(),'0');
    assert.equal(await policy.getByLabel('已审核经验天数').inputValue(),'0');
    await active.fill('400');
    assert.ok(await button('保存策略',policy).isDisabled());
    await active.fill('200');
    await button('保存策略',policy).click();
    await policy.getByText('策略已保存',{exact:true}).waitFor();
    await capture('policy');
    await page.keyboard.press('Escape');
    await settings.waitFor({state:'hidden'});
    await button('首页',page.locator('.workspace-nav')).click();
    await rail.locator('.hcx-recent-head').getByText('最长支持一年',{exact:true}).waitFor();
    await row('旧任务181').waitFor();

    // A local PRD creates one pending QA job. Reopening it via its personal project
    // must restore that same job, without re-uploading or consenting to analysis.
    const qaCalls=[];
    page.on('request',r=>{
      const path=new URL(r.url()).pathname;
      if(path==='/api/chat/stream'||path==='/api/home/documents/test-job')qaCalls.push(path);
    });
    await side('会员卡系统');
    await side('新任务');
    await button('写用例',home.locator('.home-actions')).click();
    const picker=page.locator('.home-picker:visible');
    const name='次卡转赠回归 PRD.md';
    await picker.locator('input[type=file]').setInputFiles({name,mimeType:'text/markdown',
      buffer:Buffer.from('# 次卡转赠\n受赠人确认后，原持有人不能继续核销。')});
    const upload=page.waitForResponse(origin+'/api/home/documents/test-job');
    await button('上传并核对',picker).click();
    const {job_id}=await (await upload).json();
    await page.locator('.local-prd-card:visible').filter({hasText:name}).waitFor();
    const pending=page.locator('[data-case-step="2"] .local-prd-actions:visible');
    await button('确认资料并分析',pending).waitFor();
    await button('首页',page.locator('.workspace-nav')).click();
    await home.waitFor();
    await page.reload();
    await side('会员卡系统');
    await rail.locator('.hcx-folder.chosen').getByText('会员卡系统',{exact:true}).waitFor();
    await rightClick(name);
    assert.ok(await action('删除').isDisabled());
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
    await preview(name);
    const job=await detail('job:'+job_id);
    assert.equal(job.folder_id,original.folder_id);
    assert.equal(job.kind,'job');
    assert.equal(await button('删除个人历史',dialog).count(),0);
    const resumeJob=page.waitForResponse(origin+'/api/jobs/'+job_id);
    await click('继续原任务');
    assert.equal((await (await resumeJob).json()).status,'tasks');
    await button('确认资料并分析',pending).waitFor();
    assert.deepEqual(qaCalls,['/api/home/documents/test-job']);
    assert.deepEqual(errors,[]);
    console.log('PASS home context, project, restore, safe fork, expiry, narrow layout, admin policy, PRD job resume');
}

module.exports = {runHomeTest};
if (require.main===module) runHomeTest(homeSeed, main).catch(e=>{ console.error(e); process.exitCode=1 });
