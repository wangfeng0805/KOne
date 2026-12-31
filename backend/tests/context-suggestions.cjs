'use strict';
// Run the real composer, history rail and API against a disposable SQLite database.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {launch} = require('../runner/transfer.cjs');

const boot = `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import Base, SessionLocal, engine
from app.api.home_context import HomeTask, HomeFolder, now
from app.models import User, Library, TestCase
from app.services import test_plans
from app.services.auth import ensure_admin
from app.services.delivery import Project, Entry
from app.services.execution_assets import ExecutionAsset
from app.services.execution_center import ExecutionBatch, ExecutionRun

require_test_database(str(engine.url))
Base.metadata.create_all(engine)
with SessionLocal() as db:
    ensure_admin(db)
    owner = db.query(User).filter_by(username='qa_lead').one().id
    scope = dict(owner_id=owner, library_id=1)
    db.add(Library(id=1, name='测试组标准产品测试用例库'))
    db.add(Project(id=11, product='会员卡', title='次卡转赠', settings=dict(
        roles={str(owner):['产品','测试']}, pm=owner, modules=['次卡'], project_status='进行中', shared=0)))
    db.flush()
    db.add(Entry(id=123, project_id=11, kind='stories', fields=dict(title='次卡跨端转赠', status='开发中',
                 priority=2, module='次卡', creator=owner, assignee=owner)))
    db.add(HomeFolder(**scope, id=1, name='会员卡系统', project_id=11, knowledge='会员卡次卡转赠须由受赠人确认'))
    db.add(HomeFolder(**scope, id=2, name='其他项目', knowledge='其他项目的会员卡次卡转赠约定'))
    db.flush()
    db.add(HomeTask(**scope, id=1, folder_id=1, title='会员卡次卡转赠回归', method='双窗口对照双方卡包与剩余次数',
                    turns=[dict(role='user', text='仅原任务可见的对话')], progress='已验收', pinned=True))
    db.add(HomeTask(**scope, id=2, folder_id=1, title='多端核验步骤', method='对照会员卡次卡转赠前后的持有人'))
    db.add(HomeTask(**scope, id=3, folder_id=1, title='座位锁定排查', method='检查锁座倒计时'))
    db.add(HomeTask(**scope, id=4, folder_id=2, title='其他项目的会员卡次卡转赠回归', method='仅供其他项目参考'))

    db.add(HomeTask(**scope, id=5, folder_id=1, title='会员卡次卡转赠审核', method='核对授权范围'))

    # Three approved rules + project notes + three matching tasks exercise the six-item limit.
    batch = ExecutionBatch(**scope, name='转赠验收', project='次卡转赠', plan_id=10, version='V1', environment='UAT')
    db.add(batch)
    for title, assertion in [('归属核验','持有人变为受赠人'), ('次数核验','剩余次数不变'), ('卡号核验','原卡号不变')]:
        case = TestCase(library_id=1, product='会员卡', module_name='次卡', title='会员卡次卡转赠后'+title,
                        steps=[dict(step='完成转赠', expected=assertion)])
        db.add(case)
        db.flush()
        run = ExecutionRun(batch_id=batch.id, case_id=case.id, case_revision=case.revision, case_title=case.title,
                           product=case.product, module_name=case.module_name, priority=case.priority, pilot=False,
                           version=batch.version, environment=batch.environment, state='done', outcome='passed',
                           steps=test_plans._snapshot(batch, case, None)['steps'],
                           evidence=[dict(kind='manual', ok=True, detail='测试记录')])
        db.add(run)
        db.flush()
        db.add(ExecutionAsset(run_id=run.id, kind='rule', status='approved', reviewed_by='qa_lead', reviewed_at=now(),
               content=dict(condition='会员卡次卡转赠', boundary='仅整卡', assertions=assertion)))
    db.commit()

sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`;

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kone-suggestions-'));
  const env = {...process.env, TMPDIR:tmp, KASIQA_TEST_MODE:'1',
    KASIQA_TEST_USER:'qa_lead', KASIQA_TEST_PASSWORD:'qa_fixture_123'};
  delete env.DATABASE_URL;
  const proc = spawn(env.KASI_PYTHON || 'python3', ['-B','-c',boot], {
    cwd:path.resolve(__dirname,'..'), env, stdio:['ignore','pipe','inherit']});
  let browser;
  try {
    const lines = createInterface({input:proc.stdout});
    const [port] = await once(lines,'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin = 'http://127.0.0.1:'+port;
    const base = origin+'/api/home/contexts';
    const library = '?library_id=1';
    const suggest = base+'/suggestions'+library;
    const reuse = base+'/reuse'+library;
    const assistant = origin+'/api/home/assistant';
    browser = await launch(true);
    const desktop = {width:1440,height:960};
    const page = await browser.newPage({viewport:desktop});
    page.setDefaultTimeout(8000);
    const errors = [], writes = [];
    page.on('pageerror', e=>errors.push(e.message));
    page.on('response', r=>{if(r.status()>=400)errors.push(r.status()+' '+new URL(r.url()).pathname)});
    page.on('request', r=>{
      if(['GET','HEAD'].includes(r.method()) || (r.method()==='POST' && r.url()===suggest))return;
      writes.push(r.method()+' '+decodeURIComponent(new URL(r.url()).pathname));
    });
    const login = await page.request.post(origin+'/api/auth/login',{data:{
      username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD}});
    assert.ok(login.ok());
    const {token} = await login.json();
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token);
    const read = async (suffix='')=>{
      const response = await page.request.get(base+suffix+library,{headers:{Authorization:'Bearer '+token}});
      assert.ok(response.ok());
      return response.json();
    };
    const capture = async name=>{
      if(env.KONE_UI_OUTPUT)await page.screenshot({animations:'disabled',path:path.join(env.KONE_UI_OUTPUT,'context-'+name+'.png')});
    };
    const rail = page.locator('.hcx-rail');
    const home = page.locator('.ai-native-home');
    const input = home.locator('.hc-composer textarea');
    const dialog = page.locator('.hcx-dialog:visible');
    const button = (name,scope=home)=>scope.getByRole('button',{name,exact:true});
    const preview = async title=>{
      await rail.getByTitle(title,{exact:true}).click();
      await dialog.locator('.hcx-preview h2').filter({hasText:title}).waitFor();
    };
    const candidates = home.locator('.hcs-suggestions');
    const chosen = home.locator('.hcs-references');
    const item = (kind,title)=>candidates.locator('.hcs-item[data-kind="'+kind+'"]').filter({hasText:title});
    const waitForGoal = text=>page.waitForResponse(r=>r.url()===suggest && r.request().method()==='POST' &&
      r.request().postDataJSON().goal===text);
    const goal = '查会员卡次卡转赠的研发进度';
    const oldGoal = '查座位锁定排查';
    const original = await read('/task:1');
    const initial = await read();
    await page.goto(origin);
    await button('会员卡系统',rail).waitFor();
    const acrossProjects=waitForGoal('次卡转赠');
    await input.fill('次卡转赠');
    const global=await acrossProjects;
    assert.equal(global.request().postDataJSON().folder_id,0);
    const suggested=(await global.json()).items;
    for(const kind of ['task','knowledge','experience']){
      const group=suggested.filter(i=>i.kind===kind);
      assert.ok(group.length>0 && group.length<=3);
      assert.ok(group.some(i=>i.reason.includes('次卡转赠')));
    }
    assert.ok(suggested.some(i=>i.project==='其他项目'));
    await input.clear();
    await candidates.waitFor({state:'hidden'});
    await button('会员卡系统',rail).click();
    await button('新任务',rail).click();
    const knowledge = item('knowledge','会员卡');
    await knowledge.locator('summary').click();
    assert.equal(await candidates.locator('.hcs-item').count(),1);
    assert.match(await knowledge.innerText(),/须由受赠人确认/);
    assert.ok(await knowledge.getByRole('checkbox').isDisabled());
    assert.ok(await button('确认复用').isDisabled(),'空目标只可预览');

    // Hold only the earlier goal. Its response must not replace the newer selection.
    let release;
    const hold = new Promise(resolve=>{release=resolve});
    await page.route(suggest,async route=>{
      if(route.request().postDataJSON().goal===oldGoal)await hold;
      await route.continue();
    });
    const older = page.waitForRequest(r=>r.url()===suggest && r.postDataJSON().goal===oldGoal);
    await input.fill(oldGoal);
    const previous = await older;
    const latest = waitForGoal(goal);
    await input.fill(goal);
    const match = await latest;
    assert.equal(match.request().postDataJSON().folder_id,1);
    const {items} = await match.json();
    assert.doesNotMatch(JSON.stringify(items),/其他项目|仅原任务可见的对话/);
    assert.ok(items.every(i=>i.reason));
    const source = item('task',original.title);
    await source.waitFor();
    await item('task','多端核验步骤').waitFor();
    await knowledge.waitFor();
    const experience = item('experience','会员卡次卡转赠后归属核验');
    await experience.locator('summary').click();
    assert.match(await experience.innerText(),/持有人变为受赠人/);
    assert.equal(await candidates.locator('input:checked').count(),0);
    assert.ok(await button('确认复用').isDisabled());
    await source.locator('summary').click();
    assert.ok((await source.innerText()).includes(original.method));
    const checkbox = source.getByRole('checkbox');
    await checkbox.check();
    release();
    await (await previous.response())?.finished();
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    assert.ok(await checkbox.isChecked(),'过期响应不得清空当前勾选');
    assert.doesNotMatch(await candidates.innerText(),/座位锁定排查|其他项目/);
    await page.unroute(suggest);

    const boxes = candidates.getByRole('checkbox');
    assert.equal(await boxes.count(),7);
    for(let i=0;i<6;i++)await boxes.nth(i).check();
    assert.equal(await candidates.locator('input:checked').count(),6);
    assert.ok(await boxes.last().isDisabled());
    await button('忽略推荐').click();
    await candidates.waitFor({state:'hidden'});
    assert.equal(await input.inputValue(),goal);
    assert.deepEqual(await read(),initial);
    assert.deepEqual(writes,[]);
    await button('查看推荐').click();
    await checkbox.waitFor();
    assert.ok(!await checkbox.isChecked());
    await capture('suggestions-desktop');
    await page.setViewportSize({width:390,height:844});
    await checkbox.check();
    for(const panel of [candidates, candidates.locator('.hcs-list'), button('确认复用')]){
      assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+2 &&
        el.getBoundingClientRect().left>=0 && el.getBoundingClientRect().right<=innerWidth+1));
    }
    await candidates.scrollIntoViewIfNeeded();
    await capture('suggestions-mobile');
    assert.ok(await button('确认复用').evaluate(el=>{
      const box=el.getBoundingClientRect();
      return [box.left+10,box.right-10].every(x=>el.contains(document.elementFromPoint(x,box.top+box.height/2)));
    }),'窄屏下悬浮入口不得挡住确认按钮');

    const saving = page.waitForResponse(reuse);
    await button('确认复用').click();
    const saved = await saving;
    const request = saved.request().postDataJSON();
    const picked = items.find(i=>i.kind==='task' && i.title===original.title);
    assert.equal(request.confirmed,true);
    assert.deepEqual(request.selected,[{id:picked.id,stamp:picked.stamp}]);
    const draft = await saved.json();
    await chosen.waitFor();
    assert.notEqual(draft.key,original.key);
    assert.equal(draft.folder_id,1);
    assert.equal(draft.draft,goal);
    assert.equal(draft.unavailable,0);
    assert.deepEqual(draft.references.map(r=>r.title),[original.title]);
    assert.deepEqual(draft.turns,[]);
    assert.deepEqual(draft.context,{});
    assert.ok(!draft.progress && !draft.pinned);
    assert.equal(await input.inputValue(),goal);
    assert.equal((await read()).total,initial.total+1);
    assert.deepEqual(await read('/'+draft.key),draft);
    assert.deepEqual(writes,['POST /api/home/contexts/reuse']);
    await chosen.locator('summary').click();
    await button('插入输入框',chosen).click();
    await page.waitForFunction(method=>document.querySelector('.hc-composer textarea').value.includes(method),original.method);
    const inserted = await input.inputValue();
    assert.ok(inserted.includes(goal) && inserted.includes(original.method));
    assert.doesNotMatch(inserted,/仅原任务可见的对话|持有人变为受赠人/);
    assert.equal((await read('/'+draft.key)).draft,goal,'插入不自动保存或提交');

    await page.setViewportSize(desktop);
    await page.reload();
    await preview(draft.title);
    await button('继续原任务',dialog).click();
    await dialog.waitFor({state:'hidden'});
    await chosen.locator('summary').filter({hasText:original.title}).click();
    await button('插入输入框',chosen).waitFor();
    assert.equal(await input.inputValue(),goal);
    assert.equal(await home.locator('.hc-turn').count(),0);
    await capture('references');
    const answering = page.waitForResponse(assistant);
    await input.press('Enter');
    const answer = await answering;
    assert.equal(answer.request().postDataJSON().question,goal);
    const {intent,thread} = await answer.json();
    assert.equal(intent,'progress');
    assert.equal(thread.key,draft.key);
    assert.deepEqual(thread.references,draft.references);
    assert.equal(thread.unavailable,0);
    await home.locator('.desk-result').getByText(/次卡跨端转赠/).first().waitFor();
    const after = await read('/'+draft.key);
    assert.deepEqual(after.references,draft.references);
    assert.equal(after.turns.length,2);
    assert.equal(after.turns[0].text,goal);

    // Forking must recommend against the new goal and keep changes on that draft alone.
    await preview(original.title);
    await button('以此新建',dialog).click();
    await dialog.getByLabel('新目标').fill(oldGoal);
    await dialog.getByLabel('目标版本').fill('V2');
    const forking = page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/fork'));
    const refreshed = waitForGoal(oldGoal);
    await button('创建新任务',dialog).click();
    const fork = await (await forking).json();
    const query = (await refreshed).request().postDataJSON();
    assert.equal(query.key,fork.key);
    assert.equal(query.version,'V2');
    assert.equal(query.exclude_key,original.key);
    assert.equal(await input.inputValue(),oldGoal);
    const seat = item('task','座位锁定排查').getByRole('checkbox');
    await seat.check();
    const note = knowledge.getByRole('checkbox');
    await note.check();
    assert.equal(await source.count(),0);
    const attach = page.waitForResponse(reuse);
    await button('确认复用').click();
    const attached = await (await attach).json();
    assert.equal(attached.key,fork.key);
    assert.deepEqual(attached.references.map(r=>r.kind).sort(),['knowledge','task']);
    await chosen.locator('.hcs-item').filter({hasText:'座位锁定排查'}).waitFor();
    await button('查看推荐').click();
    await seat.waitFor();
    assert.ok(await seat.isChecked() && await note.isChecked());
    await note.uncheck();
    const edit = page.waitForResponse(reuse);
    await button('确认复用').click();
    const edited = await (await edit).json();
    assert.equal(edited.key,fork.key);
    assert.deepEqual(edited.references.map(r=>r.title),['座位锁定排查']);
    await chosen.locator('summary').click();

    // A second tab edits this source after it was expanded. A stale reference cannot be inserted.
    const change = await page.request.put(base+'/task:3'+library,{
      headers:{Authorization:'Bearer '+token}, data:{revision:(await read('/task:3')).revision,method:'重新核对锁座时限'}});
    assert.ok(change.ok());
    await button('插入输入框',chosen).click();
    await chosen.getByText(/失效|无权/).waitFor();
    await capture('stale-reference');
    assert.equal(await input.inputValue(),oldGoal);
    assert.doesNotMatch(await chosen.innerText(),/检查锁座倒计时|重新核对锁座时限/);
    assert.equal((await read('/'+fork.key)).unavailable,1);
    await button('查看推荐').click();
    await seat.waitFor();
    assert.ok(!await seat.isChecked(),'变化后的内容须重新勾选');
    const remove = page.waitForResponse(reuse);
    await button('确认取消复用').click();
    assert.deepEqual((await (await remove).json()).references,[]);
    await chosen.locator('.hcs-item').waitFor({state:'hidden'});
    const cleared = await read('/'+fork.key);
    assert.deepEqual(cleared.references,[]);
    assert.equal(cleared.unavailable,0);
    assert.equal((await read()).total,initial.total+2);
    assert.deepEqual(await read('/'+draft.key),after);
    assert.deepEqual(await read('/'+original.key),original);
    assert.deepEqual(writes,[
      'POST /api/home/contexts/reuse', 'POST /api/home/contexts/'+draft.key+'/resume', 'POST /api/home/assistant',
      'POST /api/home/contexts/'+original.key+'/fork',
      'POST /api/home/contexts/reuse', 'POST /api/home/contexts/reuse', 'POST /api/home/contexts/reuse'
    ]);
    assert.deepEqual(errors,[]);
    console.log('PASS context suggestions, project scope, delayed reply, ignore, confirm, insert, restore, submit, fork, stale source and remove');
  } finally {
    await browser?.close();
    if (proc.exitCode===null && proc.signalCode===null && proc.pid){
      proc.kill();
      await once(proc,'exit');
    }
    fs.rmSync(tmp,{recursive:true,force:true});
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});
