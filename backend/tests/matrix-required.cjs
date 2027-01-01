// AC01. Real delegation, coverage review, save and retry in an isolated test database.
// Only the two source documents and model responses are simulated.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const path = require('node:path');
const {chromium} = require('playwright');

const boot = String.raw`
import json, socket, uvicorn
from types import SimpleNamespace
from app.config import settings, require_test_database
from app.db import engine
require_test_database(str(engine.url))
from app.main import app
from app.agent import loop
from app.services import coverage, qa_model
from app.services.zentao import ZentaoClient

settings.ZENTAO_BASE_URL = 'https://fixture.test/'
settings.ZENTAO_ACCOUNT = settings.ZENTAO_PASSWORD = 'fixture'
holder = '转赠成功后持有人变更为接收人'
remaining = '转赠后剩余次数保持不变'
notice = '转赠操作完成后展示成功提示'
ZentaoClient.login = lambda self: None
ZentaoClient.get_story = lambda self, sid, eid: self._story_out(
    dict(id=sid, title='整卡转赠', spec='会员次卡', verify=holder+'。'+remaining+'。'),
    '会员', '', [self._task_brief(dict(id=88, name='转赠提示'))])
ZentaoClient.get_task = lambda self, tid: dict(id=tid, name='转赠提示', story=4482,
    desc='<p>## 验收标准</p><p>'+notice+'。</p>')

def extract(**kw):
    docs = json.loads(kw['messages'][-1]['content'])['sources']
    # One valid point per document hides the omitted clause from a segment-only check.
    points = [dict(source_id=doc['id'], quote=text, point=text)
              for doc, text in zip(docs, (holder, notice))]
    message = SimpleNamespace(content=json.dumps(dict(points=points)))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])
coverage.llm.chat_client = lambda: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=extract)))

def turn(*args, **kw):
    if kw['card_action']['type'] == 'confirm_generation':
        scopes = kw['card_action']['selected_scopes']
        yield dict(type='card', card=dict(type='case_drafts', items=[dict(title='核对转赠',
            steps=[dict(step='转赠', expected='。'.join(scopes))],
            point_ids=['T01','T02','T03'])]))
loop.run_chat = turn
def answer(task, payload):
    assert task == 'review'
    return dict(results=[dict(draft_id=d['draft_id'],issues=[]) for d in payload['drafts']])
qa_model.ask = answer
sock = socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`;

(async()=>{
  const username='qa_required', password='fixture_123';
  const proc=spawn(process.env.KASI_PYTHON||'python3',['-B','-c',boot],{
    cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:username,KASIQA_TEST_PASSWORD:password}});
  let browser;
  try {
    const stream=require('node:readline').createInterface({input:proc.stdout});
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)});
    const origin='http://127.0.0.1:'+port;
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    const page=await browser.newPage({viewport:{width:1440,height:950}});
    page.setDefaultTimeout(10000);
    const errors=[], submissions=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',req=>{
      if(req.url()===origin+'/api/chat/stream') submissions.push(req.postDataJSON());
    });
    const auth=await page.request.post(origin+'/api/auth/login',{data:{username,password}});
    assert.ok(auth.ok());
    const {token}=await auth.json(), headers={Authorization:'Bearer '+token};
    const assign=await page.request.post(origin+'/api/zentao/delegate',{headers,data:{
      url:'4482', request_id:require('node:crypto').randomUUID().replaceAll('-',''), library_id:1,
      sources:[], include_tasks:true, note:''}});
    assert.equal(assign.status(),202,await assign.text());
    const jobUrl=origin+'/api/jobs/'+(await assign.json()).job_id;
    const job=async()=> (await page.request.get(jobUrl,{headers})).json();
    await page.addInitScript(t=>{
      localStorage.setItem('tc_token',t);
      localStorage.setItem('kasi.uiStyle','ai');
    },token);
    async function open(){
      await page.goto(origin);
      await page.getByRole('button',{name:'展开工作概览'}).click();
      await page.getByRole('button',{name:'数字人管理'}).click();
      await page.locator('.wr-tasks button').filter({hasText:'整卡转赠'}).click();
    }
    const review=page.locator('.cr-review:visible');
    const required=review.getByRole('region',{name:'必测要求'});
    const submit=review.getByRole('button',{name:/^确认测试范围并生成用例/});
    const save=review.getByRole('button',{name:'保存并重新匹配'});
    const text='转赠后剩余次数保持不变';
    await open();
    const before=await job();
    const card=before.messages.flatMap(m=>m.cards).find(c=>c.type==='coverage');
    assert.equal(card.cursor,2);
    assert.equal(card.items.length,2);
    assert.equal(before.status,'coverage','2/2 processed documents must not release a 2/3 matrix');
    assert.match(await review.innerText(),/已处理 2 \/ 2 段/);
    assert.match(await required.innerText(),/必测要求已覆盖 2 \/ 3 条/);
    assert.ok((await required.innerText()).includes(text));
    assert.ok(await submit.isDisabled());
    await review.locator('.cr-reason button').click();
    assert.ok(await required.evaluate(el=>el===document.activeElement));
    const source=page.waitForResponse(jobUrl+'/matrix/parts/0?revision='+card.revision);
    await required.getByRole('button',{name:'查看原文'}).click();
    assert.ok((await source).ok());
    await required.locator('.cr-excerpt').filter({hasText:'转赠成功后持有人变更为接收人'}).waitFor();
    await required.getByRole('button',{name:'补录此条'}).click();
    const added=review.locator('.cr-row[data-point^="new-"]');
    assert.ok((await added.innerText()).includes(text));
    await required.getByRole('button',{name:'定位补录项'}).click();
    assert.equal(await added.count(),1);
    assert.ok(await submit.isDisabled());
    const saved=page.waitForResponse(jobUrl+'/matrix');
    await save.click();
    const result=await saved;
    assert.equal(result.status(),200,await result.text());
    const items=result.request().postDataJSON().items;
    const extra=items.find(r=>r.id.startsWith('new-'));
    assert.equal(extra.required_id,card.required_coverage.missing[0].id);
    assert.equal(extra.expected,extra.point);
    await required.getByText(/必测要求已覆盖 3 \/ 3 条/).waitFor();
    assert.equal(submissions.length,0);
    await open();
    await required.getByText(/必测要求已覆盖 3 \/ 3 条/).waitFor();
    assert.ok(await submit.isEnabled());
    const check=review.getByRole('checkbox',{name:text,exact:true});
    await check.uncheck();
    await required.getByText(/上次保存结果/).waitFor();
    await save.click();
    await required.getByText(/必测要求已覆盖 2 \/ 3 条/).waitFor();
    assert.ok(await submit.isDisabled());
    assert.equal(await required.getByRole('button',{name:'补录此条'}).count(),0);
    await required.getByRole('button',{name:'定位测试点'}).click();
    assert.ok(await check.evaluate(el=>el.closest('.cr-row')===document.activeElement));
    await check.check();
    await save.click();
    await required.getByText(/必测要求已覆盖 3 \/ 3 条/).waitFor();
    assert.equal(await review.locator('.cr-row').count(),3);
    await submit.click();
    await page.locator('.write-confirm').getByRole('button',{name:'取消',exact:true}).click();
    await page.locator('.write-confirm').waitFor({state:'hidden'});
    assert.equal(submissions.length,0);
    // Simulate two activation events before Vue has a chance to disable the action.
    await submit.evaluate(button=>{button.click(); button.click()});
    await page.getByRole('button',{name:'确认执行',exact:true}).click();
    await page.locator('.draft-head .ctitle').filter({hasText:'核对转赠'}).waitFor();
    assert.deepEqual(submissions.map(x=>x.card_action.type),['confirm_coverage']);
    const replay=await page.request.post(origin+'/api/chat/stream',{headers,data:submissions[0]});
    assert.equal(replay.status(),409);
    assert.equal((await job()).status,'drafts');
    assert.equal((await (await page.request.get(origin+'/api/cases',{headers})).json()).total,0);
    assert.deepEqual(errors,[]);
    console.log('PASS AC01: partial delegation, evidence preview, add once, save, reopen, one draft confirmation');
  } finally {
    if(browser) await browser.close();
    if(proc.exitCode===null){proc.kill(); await once(proc,'exit');}
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
