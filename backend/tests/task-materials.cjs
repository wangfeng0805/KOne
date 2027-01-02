// AC02–04 / AC07–10. Exercise the workbench and API with synthetic documents in a temporary database.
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

from app.ai_platform.records import Run
from app.services import task_materials, draft_assertions

@asynccontextmanager
async def with_sample(app):
    async with lifespan(app):
        owner=settings.ADMIN_USER
        with SessionLocal() as db:
            docs=[Attachment(filename=f"报名附件{i}.txt",stored_path="fixture",uploaded_by=owner,
                             extracted_text="内容" if i!=2 else "") for i in range(1,22)]
            db.add_all(docs)
            db.flush()
            job=jobs.create(db,owner,"未读取的文件","decision",[d.id for d in docs])
            job.state.update(library_id=1,module_id=None,message="查缺漏")
            _,message,cards=jobs.decision(db,job,lambda _:None,docs)
            jobs.append(job,message,cards)
            quote="整卡转赠后剩余次数保持不变"
            doc=Attachment(filename="转赠约定",stored_path="fixture",uploaded_by=owner,
                           extracted_text="## 验收标准\n"+quote+"。")
            db.add(doc)
            db.flush()
            job=jobs.create(db,owner,"转赠草稿复核","drafts",[doc.id])
            job.state.update(library_id=1,module_id=None,confirmed={},message="生成草稿",
                             input_version=task_materials.revision(task_materials.read(db,[doc])))
            jobs.append(job,job.title,[dict(type="local_prd",filename=doc.filename,preview="",characters=0,_phase="done")])
            start=doc.extracted_text.index(quote)
            def extract(*args,**kw):
                return [dict(point=quote,source=doc.filename,action="新增",selected=True,
                             dimension="功能",_citation=[doc.id,start,start+len(quote)])]
            scope=matrix.draft_card(db,job,extract)
            scope["_submitted"]=True
            jobs.append(job,"已确认",[scope])
            draft=dict(draft_id="d1",point_ids=["T01"],priority=2,title="整卡转赠",product="会员",
                       steps=[dict(step="提交整卡转赠",expected="转赠成功")],precondition="剩余 10 次")
            draft_assertions.annotate(draft_assertions.requirements(db,job,scope),draft)
            card=dict(type="case_drafts",items=[draft],attachment_ids=[doc.id])
            draft_assertions.summarize(card)
            jobs.append(job,"请核对预期",[card])
            for count in [None,5000]:
                db.add(Run(actor=owner,trace=job.id,agent="kasiqa",task="generate",prompt="fixture",
                           model="fixture",provider="local",status="ok" if count else "error",
                           elapsed_ms=3,input_tokens=count,output_tokens=6 if count else None,citations=[]))
            # An interface clause has no acceptance heading, but its prohibition is directly cited.
            quote="扫码输车牌匹配不到入场记录禁止出场"
            start=0
            doc=Attachment(filename="出场规则",stored_path="fixture",uploaded_by=owner,extracted_text=quote)
            db.add(doc)
            db.flush()
            job=jobs.create(db,owner,"出场等义核对","drafts",[doc.id])
            job.state.update(library_id=1,module_id=None,confirmed={},message="生成草稿",
                             input_version=task_materials.revision(task_materials.read(db,[doc])))
            jobs.append(job,job.title,[dict(type="local_prd",filename=doc.filename,preview="",characters=0,_phase="done")])
            scope=matrix.draft_card(db,job,extract)
            scope["_submitted"]=True
            jobs.append(job,"已确认",[scope])
            draft=dict(draft_id="d4",point_ids=["T01"],priority=2,title="出场提醒",product="停车",
                       steps=[dict(step="扫码输入车牌",expected="当扫码输车牌匹配不到入场记录时，系统禁止出场")])
            draft_assertions.annotate(draft_assertions.requirements(db,job,scope),draft)
            card=dict(type="case_drafts",items=[draft],attachment_ids=[doc.id])
            draft_assertions.summarize(card)
            jobs.append(job,"请核对预期",[card])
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
    const errors=[];
    page.on('pageerror',err=>errors.push(err.message));
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:'qa_test',password:'qa_fixture_123'}});
    assert.ok(login.ok());
    await page.addInitScript(t=>localStorage.setItem('tc_token',t),(await login.json()).token);
    const button=name=>page.getByRole('button',{name,exact:true});
    const open=async title=>{
      await page.goto(origin);
      await button('打开小卡助手').click();
      await page.locator('.job-row').filter({hasText:title}).click();
    };
    await open('未读取的文件');
    const list=page.locator('.material-list');
    await list.getByText(/未读 全部正文/).waitFor();
    assert.match(await list.innerText(),/未读全 1 份/);
    assert.equal(await list.locator('li').count(),20);
    await button('加载更多资料').click();
    await list.getByText('报名附件21.txt').waitFor();
    assert.equal(await list.locator('li').count(),21);
    assert.ok(await button('确认范围并分析测试点').isDisabled());
    await open('转赠草稿复核');
    await page.getByText('逐条断言 0 / 1').waitFor();
    const proof=page.locator('.draft-proof');
    assert.match(await proof.innerText(),/T01 · 整卡转赠后剩余次数保持不变/);
    await button('任务用量').click();
    const usage=page.locator('.task-usage');
    await usage.getByText(/已调用 2 次/).waitFor();
    assert.match(await usage.innerText(),/用量未知 1 次 · 未定价 1 次/);
    await button('近日统计').click();
    await usage.getByText(/失败率 50.0%/).waitFor();
    await usage.getByRole('button',{name:'关闭',exact:true}).last().click();
    const result=page.waitForResponse(r=>r.url().endsWith('/rating') && r.request().method()==='PUT');
    await button('4 分').click();
    const response=await result;
    assert.equal(response.status(),200);
    assert.equal(response.request().postDataJSON().expected_revision,1);
    await button('采纳').click();
    const denied=page.waitForResponse(r=>r.url().endsWith('/drafts/accept'));
    await button('确认执行').click();
    assert.equal((await denied).status(),409);
    await open('转赠草稿复核');
    await page.getByText('逐条断言 0 / 1').waitFor();
    assert.equal(await button('4 分').getAttribute('aria-pressed'),'true');
    await button('编辑后采纳').click();
    await page.locator('.case-editor').getByPlaceholder('标准预期').first().fill('转赠成功。整卡转赠后剩余次数保持不变');
    await button('保存并入库').click();
    const accepted=page.waitForResponse(r=>r.url().endsWith('/drafts/accept'));
    await button('确认执行').click();
    const saved=await accepted;
    assert.equal(saved.status(),200,await saved.text());
    assert.equal((await saved.json()).created.length,1);
    await page.getByText('逐条断言 1 / 1').waitFor();
    await open('转赠草稿复核');
    await page.getByText('逐条断言 1 / 1').waitFor();
    await page.locator('.draft-proof summary').click();
    await page.getByText(/第 1 步预期.*整卡转赠后剩余次数保持不变/).waitFor();
    assert.equal(await button('采纳').count(),0);
    await open('出场等义核对');
    await page.getByText('逐条断言 0 / 1').waitFor();
    await button('编辑后采纳').click();
    await page.locator('.case-editor').getByPlaceholder('等义核准依据').fill('核对接口规范，未匹配入场记录时禁止出场');
    await button('保存并入库').click();
    const reviewed=page.waitForResponse(r=>r.url().endsWith('/drafts/accept'));
    await button('确认执行').click();
    const checked=await reviewed;
    assert.equal(checked.status(),200,await checked.text());
    const [review]=(await checked.json()).proofs.d4;
    assert.equal(review.origin,'citation');
    assert.equal(review.review.reviewer,'qa_test');
    await open('出场等义核对');
    await page.getByText('逐条断言 1 / 1').waitFor();
    await page.locator('.draft-proof summary').click();
    await page.getByText(/核准依据.*未匹配入场记录时禁止出场/).waitFor();
    assert.deepEqual(errors,[]);
    console.log('PASS material gaps and pagination, task usage and distribution, versioned rating, missing assertion blocked after reload');
  } finally {
    if(browser) await browser.close();
    if(server.exitCode===null){server.kill();await once(server,'exit');}
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
