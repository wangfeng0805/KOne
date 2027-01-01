// Isolated end-to-end test. Only ZenTao extraction and the AI responses are simulated.
const assert = require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), os=require('node:os');
const {chromium}=require('playwright');
const {once}=require('node:events');
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kasiqa-delegate-'));
const boot=String.raw`
import json, socket, threading, uvicorn
from types import SimpleNamespace
from app.config import settings, require_test_database
from app.db import engine
require_test_database(str(engine.url))
from app.main import app
from app.agent import loop
from app.services import coverage, qa_model
from app.services.zentao import ZentaoClient
settings.ZENTAO_BASE_URL='https://test.chandao.net/'
settings.ZENTAO_ACCOUNT=settings.ZENTAO_PASSWORD='fixture'
ready = threading.Event()
@app.post('/fixture/release')
def release():
    ready.set()
def read(self,sid,eid):
    assert ready.wait(12)
    if int(sid)==4483:
        return self._story_out(dict(id=sid,title='核对场次范围',spec='展示可用场次'),'场次管理','',[])
    return self._story_out(dict(id=sid,title='查看场次',spec='展示可用场次',verify='支持按日期筛选'),'场次管理','',[])
ZentaoClient.login=lambda self:None
ZentaoClient.get_story=read
def extract(**kw):
    doc, = json.loads(kw['messages'][-1]['content'])['sources']
    points = [dict(source_id=doc['id'],quote='展示可用场次',point='展示可用场次',clarify='查看场次' in doc['title'])]
    if '支持按日期筛选' in doc['text']:
        points.append(dict(source_id=doc['id'],quote='支持按日期筛选',point='支持按日期筛选'))
    message = SimpleNamespace(content=json.dumps(dict(points=points)))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])
coverage.llm.chat_client=lambda:SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=extract)))
def turn(*args,**kw):
    if kw['card_action']['type']=='confirm_generation':
        yield dict(type='card',card=dict(type='case_drafts',items=[
            dict(title='检查场次',product='场次管理',steps=[dict(step='按日期查询',expected='支持按日期筛选。仅展示该日期可用场次')],point_ids=['T01','T02'])]))
loop.run_chat=turn
def answer(task,payload):
    if task=='resolve':
        source=next(s['id'] for s in payload['sources'] if '展示可用场次' in s['text'])
        return dict(decisions=[dict(id='T01',action='新增',source=source,quote='展示可用场次')])
    assert task=='review'
    return dict(results=[dict(draft_id=d['draft_id'],issues=[]) for d in payload['drafts']])
qa_model.ask=answer
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`;
(async()=>{
  const user='qa_delegate', password='fixture_123';
  const proc=require('node:child_process').spawn(process.env.KASI_PYTHON||'python3',['-c',boot],{
    cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:user,KASIQA_TEST_PASSWORD:password}});
  let browser;
  try{
    const stream=require('node:readline').createInterface({input:proc.stdout});
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin='http://127.0.0.1:'+port;
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    const page=await browser.newPage({viewport:{width:1440,height:950}});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url());});
    page.setDefaultTimeout(10000);
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:user,password}});
    assert.equal(login.status(),200);
    const token=(await login.json()).token, headers={Authorization:'Bearer '+token};
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai');},token);
    const button=name=>page.getByRole('button',{name,exact:true});
    await page.goto(origin);
    const home=page.locator('.ai-native-home'), report=home.locator('.work-report');
    await button('展开工作概览').click();
    await home.locator('textarea').fill('禅道需求 #4482 创建用例');
    await home.locator('button[type=submit]').click();
    await button('交给数字员工').click();
    await page.getByRole('checkbox',{name:/历史用例库/}).uncheck();
    await page.getByRole('checkbox',{name:/公司知识库/}).uncheck();
    const response=page.waitForResponse(origin+'/api/zentao/delegate');
    await button('确认委派').click();
    const assigned=await response;
    assert.equal(assigned.status(),202);
    const id=(await assigned.json()).job_id;
    await report.locator('.wr-progress').getByText(/4482/).waitFor();
    assert.equal(await report.locator('.wr-tasks button').count(),0);
    await page.request.post(origin+'/fixture/release');
    // No manual refresh or chat interaction. The homepage must discover the draft itself.
    const todo=report.locator('.wr-tasks button').filter({hasText:'查看场次'});
    await todo.waitFor();
    assert.match(await todo.innerText(),/1 条待审核/);
    assert.equal(await report.locator('.wr-progress').count(),0);
    const job=async()=> (await page.request.get(origin+'/api/jobs/'+id,{headers})).json();
    const pending=await job();
    assert.equal(pending.status,'drafts');
    assert.match(await todo.innerText(),/自检通过/);
    const cards=pending.messages.flatMap(m=>m.cards);
    assert.equal(cards.find(c=>c.type==='coverage').auto_decisions[0].answer,'新增');
    assert.equal(cards.find(c=>c.type==='case_drafts').self_review.status,'passed');
    assert.equal(pending.delegation.employee,'kasiqa');
    assert.deepEqual(pending.delegation.sources,[]);
    assert.equal((await (await page.request.get(origin+'/api/cases',{headers})).json()).total,0);

    // Reassign the reviewed draft in place, then continue the original conversation.
    assert.equal(pending.worker_name,'小卡 01');
    await report.locator('.wr-task-row').filter({hasText:'查看场次'}).locator('.wr-assign').click();
    const handoff=page.locator('.wr-handoff');
    const target=handoff.getByRole('radio',{name:'小卡 02',exact:true});
    await target.check();
    const workerId=await target.inputValue();
    await handoff.getByRole('button',{name:'确认转派'}).click();
    await todo.getByText('小卡 02',{exact:true}).waitFor();
    const moved=await job();
    assert.equal(moved.id,id);
    assert.equal(moved.worker_id,workerId);
    assert.equal(moved.status,pending.status);
    assert.deepEqual(moved.messages,pending.messages);
    assert.deepEqual(moved.delegation,{...pending.delegation,worker_id:workerId});
    await todo.click();
    await page.locator('.ai-head b').filter({hasText:'小卡 02'}).waitFor();
    await page.locator('.draft-head .ctitle').filter({hasText:'检查场次'}).waitFor();
    await page.locator('.draft-review').getByText(/小卡自检 · 已通过/).waitFor();
    await page.getByText('逐条断言 1 / 1').waitFor();
    await page.locator('.draft-proof summary').click();
    await page.getByText(/第 1 步预期.*仅展示该日期可用场次/).waitFor();
    await button('采纳').click();
    await button('确认执行').click();
    await page.locator('.draft-head a').waitFor();
    assert.equal((await job()).status,'completed');
    await page.reload();
    await button('展开工作概览').click();
    await button('数字人管理').click();
    await button('查看小卡 02').click();
    await report.getByText(/今日已完成（1）/).waitFor();
    assert.equal(await report.getByText(/我的待办/).count(),0);

    // The same model can extract a valid citation without an independent acceptance list.
    // The assigned task must then stay in the work report until a person reviews its scope.
    const assignedScope=await page.request.post(origin+'/api/zentao/delegate',{headers,data:{
      url:'4483',request_id:require('node:crypto').randomUUID().replaceAll('-',''),library_id:1,
      sources:[],include_tasks:true,note:''}});
    assert.equal(assignedScope.status(),202,await assignedScope.text());
    const scopeUrl=origin+'/api/jobs/'+(await assignedScope.json()).job_id;
    await page.reload();
    await button('展开工作概览').click();
    await button('数字人管理').click();
    await report.locator('.wr-tasks button').filter({hasText:'核对场次范围'}).click();
    const review=page.locator('.cr-review:visible');
    const scope=review.getByRole('region',{name:'资料核对'});
    await scope.getByText(/核对范围/).first().waitFor();
    assert.ok(await review.locator('.cr-submit button').isDisabled());
    assert.equal(await scope.getByRole('button',{name:'缩小批次重试'}).count(),0);
    await scope.getByRole('button',{name:'核对已有结果'}).click();
    await scope.getByLabel('核对依据').fill('已对照原文，范围限于展示可用场次');
    await scope.getByRole('button',{name:'确认核对'}).click();
    await scope.waitFor({state:'hidden'});
    assert.ok(await review.locator('.cr-submit button').isEnabled());
    const afterAck=await (await page.request.get(scopeUrl,{headers})).json();
    assert.equal(afterAck.status,'coverage');
    assert.ok(!afterAck.messages.flatMap(m=>m.cards).some(c=>c.type==='case_drafts'));
    assert.equal((await (await page.request.get(origin+'/api/cases',{headers})).json()).total,1);
    assert.deepEqual(errors,[]);
    console.log('PASS: delegated Story → automatic draft review → transfer → manual acceptance, missing scope → manual audit');
  } finally {
    if(browser)await browser.close();
    if(proc.exitCode===null){proc.kill();await once(proc,'exit');}
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
