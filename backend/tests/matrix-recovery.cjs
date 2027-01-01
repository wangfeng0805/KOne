// AC05/06. Exercise the workbench and API with synthetic documents in a temporary database.
const assert = require('node:assert/strict');
const path = require('node:path');
const {once} = require('node:events');
const {chromium} = require('playwright');
const boot = String.raw`
import json, socket, uvicorn
from contextlib import asynccontextmanager
from types import SimpleNamespace
from app.main import app, lifespan
from app.ai_platform.gateway import track
from app.config import settings, require_test_database
from app.db import SessionLocal
from app.models import Attachment
from app.services import jobs, coverage, matrix
require_test_database(settings.DATABASE_URL)

calls = []
def model(**kwargs):
    sources = json.loads(kwargs["messages"][-1]["content"])["sources"]
    calls.append([s["title"] for s in sources])
    points = []
    if len(sources) == 1:
        source, = sources
        quote = source["text"].splitlines()[-1].rstrip("。")
        points.append(dict(source_id=source["id"], quote=quote, point=quote))
    result = SimpleNamespace(content=json.dumps(dict(points=points)))
    return SimpleNamespace(choices=[SimpleNamespace(message=result)],
                           usage=SimpleNamespace(prompt_tokens=283, completion_tokens=27))
coverage.llm.chat_client=lambda:SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=model)))

@app.get("/fixture/calls")
def model_calls():
    return calls

@app.post("/fixture/change-source")
def change_source():
    with SessionLocal() as db:
        doc=db.query(Attachment).filter_by(filename="转赠数量").order_by(Attachment.id).first()
        doc.extracted_text=doc.extracted_text.replace("保持不变","立即清零")
        db.commit()

@asynccontextmanager
async def with_sample(app):
    async with lifespan(app):
        owner=settings.ADMIN_USER
        with SessionLocal() as db:
            for title in ["人工核对模拟需求","分段重试模拟需求"]:
                docs=[Attachment(source_type="zentao_story",filename=name,stored_path="local",
                                 extracted_text="## 验收标准\n"+text,uploaded_by=owner)
                      for name,text in [("转赠数量","转赠后剩余次数保持不变。"),("转赠提示","转赠成功时显示提示。")]]
                db.add_all(docs)
                db.flush()
                job=jobs.create(db,owner,title,"coverage",[doc.id for doc in docs])
                job.state.update(library_id=1,confirmed={},message="提取测试点")
                jobs.append(job,title,[dict(type="local_prd",filename=title,preview="",characters=0,_phase="done")])
                with track(owner,job.id):
                    jobs.append(job,"核对测试点",[matrix.draft_card(db,job,jobs.build_coverage)])
                    db.commit()
        yield
app.router.lifespan_context=with_sample
sock=socket.socket()
sock.bind(("127.0.0.1",0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level="warning")).run(sockets=[sock])
`;
(async()=>{
  const server=require('node:child_process').spawn(process.env.KASI_PYTHON||'python3',['-B','-c',boot],{
    cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'qa_test',KASIQA_TEST_PASSWORD:'qa_fixture_123'}});
  let browser;
  try {
    const stream=require('node:readline').createInterface({input:server.stdout});
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)});
    const origin='http://127.0.0.1:'+port;
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(8000);
    const errors=[],actions=[],submits=[];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('request',req=>{
      if(req.method()!=='POST') return;
      if(req.url().endsWith('/matrix/recovery')) actions.push(req.postDataJSON());
      if(/chat\/stream|drafts\/accept/.test(req.url())) submits.push(req.url());
    });
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:'qa_test',password:'qa_fixture_123'}});
    assert.ok(login.ok());
    await page.addInitScript(t=>localStorage.setItem('tc_token',t),(await login.json()).token);
    const review=page.locator('.cr-review:visible');
    const panel=review.getByRole('region',{name:'资料核对'});
    const progress=review.getByRole('region',{name:'资料分析'});
    const submit=review.locator('.cr-submit button');
    const button=name=>panel.getByRole('button',{name,exact:true});
    const open=async title=>{
      await page.goto(origin);
      await page.getByRole('button',{name:'打开小卡助手'}).click();
      await page.locator('.job-row').filter({hasText:title}).click();
      await submit.waitFor();
    };
    const calls=async()=> (await page.request.get(origin+'/fixture/calls')).json();
    await open('人工核对模拟需求');
    assert.match(await review.innerText(),/必测要求已覆盖 2 \/ 2/);
    assert.ok(await submit.isDisabled(),'rule fallback must block generation even when all clauses are present');
    assert.match(await progress.innerText(),/已处理 2 \/ 2/);
    assert.match(await progress.innerText(),/模型完成\s*0/);
    assert.match(await progress.innerText(),/规则回退\s*2/);
    assert.match(await progress.innerText(),/未处理\s*0/);
    assert.doesNotMatch(await progress.innerText(),/分析完成/);
    assert.match(await panel.innerText(),/第 1 段.*转赠数量/);
    assert.match(await panel.innerText(),/第 2 段.*转赠提示/);
    await review.locator('.cr-reason button').click();
    assert.equal(await panel.evaluate(el=>el===document.activeElement),true);
    await button('查看原文').first().click();
    await panel.locator('.cr-excerpt').filter({hasText:'转赠后剩余次数保持不变'}).waitFor();
    await button('核对已有结果').click();
    const basis=panel.getByLabel('核对依据');
    await basis.fill('  ');
    assert.ok(await button('确认核对').isDisabled());
    await basis.fill('仅作取消测试');
    await button('取消').click();
    assert.deepEqual(actions,[]);
    await button('核对已有结果').click();
    await basis.fill('  已对照数量及提示的验收原文  ');
    await button('确认核对').evaluate(el=>{el.click();el.click()});
    await panel.waitFor({state:'hidden'});
    assert.equal(actions.length,1);
    assert.equal(actions[0].action,'ack');
    assert.equal(actions[0].basis,'已对照数量及提示的验收原文');
    assert.equal(actions[0].items.length,2);
    assert.ok(await submit.isEnabled());
    await open('人工核对模拟需求');
    assert.ok(await submit.isEnabled());
    assert.match(await progress.innerText(),/人工核对\s*2/);
    assert.match(await progress.innerText(),/模型完成\s*0/);
    await review.locator('.cr-row input[type=checkbox]').first().uncheck();
    assert.ok(await submit.isDisabled());
    assert.match(await review.locator('.cr-reason').innerText(),/核对后.*保存并重新匹配/);
    await review.getByRole('button',{name:'保存并重新匹配'}).click();
    await panel.waitFor();
    assert.match(await review.innerText(),/必测要求已覆盖 1 \/ 2/);
    await button('核对已有结果').click();
    await basis.fill('按新勾选重新核对，保留未选项');
    await button('确认核对').click();
    await panel.waitFor({state:'hidden'});
    assert.equal(actions.length,2);
    assert.equal(actions[1].items[0].selected,false);
    assert.ok(await submit.isDisabled(),'AC01 missing clauses still block generation after manual recovery');
    assert.match(await review.locator('.cr-reason').innerText(),/必测要求未覆盖/);
    assert.ok((await page.request.post(origin+'/fixture/change-source')).ok());
    await page.reload();
    await page.getByRole('button',{name:'打开小卡助手'}).click();
    await page.locator('.job-row').filter({hasText:'人工核对模拟需求'}).click();
    await panel.getByText(/请重新读取资料/).waitFor();
    assert.equal(await panel.getByRole('button').count(),0);
    assert.equal(await submit.count(),0);
    await review.locator('.cr-source summary').click();
    assert.equal(await review.getByRole('button',{name:'查看原文'}).count(),0);

    await open('分段重试模拟需求');
    const checkbox=review.locator('.cr-row input[type=checkbox]').first();
    await checkbox.uncheck();
    assert.ok(await button('核对已有结果').isDisabled());
    assert.ok(await button('缩小批次重试').first().isDisabled());
    assert.match(await panel.innerText(),/保存并重新匹配/);
    assert.equal(actions.length,2);
    await open('分段重试模拟需求');
    await button('缩小批次重试').last().click();
    await progress.getByText(/模型完成\s*1/).first().waitFor();
    assert.equal(actions.length,3);
    assert.equal(actions[2].action,'retry');
    assert.equal(actions[2].part_index,1);
    assert.ok(await submit.isDisabled());
    assert.equal(await button('缩小批次重试').count(),1);
    assert.match(await panel.innerText(),/第 1 段.*转赠数量/);
    assert.doesNotMatch(await panel.innerText(),/转赠提示/);
    await button('缩小批次重试').click();
    await progress.getByText(/模型完成\s*2/).first().waitFor();
    assert.equal(actions.length,4);
    assert.equal(actions[3].part_index,0);
    assert.ok(await submit.isEnabled());
    assert.deepEqual((await calls()).map(c=>c.length),[2,2,1,1]);
    assert.deepEqual(submits,[]);
    assert.deepEqual(errors,[]);
    console.log('PASS matrix recovery: blocked fallback, preview, manual audit, reload, unsaved edits, isolated retries');
  } finally {
    if(browser) await browser.close();
    if(server.exitCode===null){server.kill();await once(server,'exit');}
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
