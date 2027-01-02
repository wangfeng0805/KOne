// Real workbench, server and temporary SQLite. The local model waits for an explicit test signal.
const assert = require('node:assert/strict');
const path = require('node:path');
const {once} = require('node:events');
const {chromium} = require('playwright');
const boot = String.raw`
import json, socket, threading, uvicorn
from contextlib import asynccontextmanager
from types import SimpleNamespace
from app.main import app, lifespan
from app.ai_platform.gateway import track
from app.config import settings, require_test_database
from app.db import SessionLocal
from app.models import Attachment
from app.services import jobs, coverage, matrix
require_test_database(settings.DATABASE_URL)
wait = threading.Event()
started = threading.Event()
calls = []
def model(**kwargs):
    source = json.loads(kwargs["messages"][-1]["content"])["sources"][0]
    quote = source["text"].split("。")[0]
    calls.append(quote)
    if len(calls)==2:
        started.set()
        assert wait.wait(25)
    result = {"points":[dict(source_id=source["id"], quote=quote, point=quote)]}
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))],
                           usage=SimpleNamespace(prompt_tokens=283,completion_tokens=27))
coverage.llm.chat_client=lambda:SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=model)))

@app.get("/fixture/ready")
def ready():
    return started.wait(6)
@app.post("/fixture/release")
def release():
    wait.set()
    return True

@asynccontextmanager
async def with_sample(app):
    async with lifespan(app):
        owner=settings.ADMIN_USER
        with SessionLocal() as db:
            text="。".join(f"核对停车缴费记录{i}" for i in range(78))
            doc=Attachment(source_type="zentao_story",filename="停车缴费",stored_path="local",
                           extracted_text=text,uploaded_by=owner)
            db.add(doc)
            db.flush()
            job=jobs.create(db,owner,"停车缴费模拟需求","coverage",[doc.id])
            job.state.update(library_id=1,confirmed={},message="提取测试点")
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
    const errors=[],starts=[];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('request',req=>{
      if(req.method()==='POST' && req.url().endsWith('/matrix/analysis')) starts.push(req.url());
    });
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:'qa_test',password:'qa_fixture_123'}});
    assert.ok(login.ok());
    await page.addInitScript(t=>localStorage.setItem('tc_token',t),(await login.json()).token);
    async function open(){
      await page.goto(origin);
      await page.getByRole('button',{name:'打开小卡助手'}).click();
      await page.locator('.job-row').filter({hasText:'停车缴费模拟需求'}).click();
    }
    const panel=page.locator('.cr-analysis:visible');
    const button=name=>panel.getByRole('button',{name,exact:true});
    const shot=async name=>{
      if(process.env.KASI_SHOTS) await panel.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png')});
    };
    await open();
    await button('自动分批分析').click();
    assert.equal(await (await page.request.get(origin+'/fixture/ready')).json(),true);
    await open();
    await button('暂停分析').waitFor();
    const timeline=panel.locator('.jp-timeline');
    await timeline.locator('.jp-label').filter({hasText:/^测试点提取$/}).first().waitFor();
    assert.match(await timeline.innerText(),/资料分段/);
    await shot('running');
    await button('暂停分析').click();
    await button('正在暂停').waitFor();
    await page.request.post(origin+'/fixture/release');
    await button('继续分析').waitFor();
    assert.match(await panel.innerText(),/50%/);
    assert.equal(await timeline.getByRole('button').getAttribute('aria-expanded'),'false');
    await timeline.getByRole('button').click();
    assert.match(await timeline.innerText(),/本批提取完成/);
    await shot('paused');
    await button('继续分析').click();
    await panel.getByText('分析完成',{exact:true}).waitFor();
    await timeline.getByRole('button').click();
    assert.equal(await timeline.locator('.jp-label').filter({hasText:'本批提取完成'}).count(),3);
    await shot('completed');
    const text=await panel.innerText();
    assert.match(text,/100%/);
    assert.match(text,/已完成\s*\d+\s*批/);
    assert.doesNotMatch(text,/模型调用|Token|向量/);
    assert.equal(await page.locator('.cr-row:visible').count(),4);
    assert.equal(starts.length,2);
    assert.deepEqual(errors,[]);
    console.log('PASS real server: automatic batches, reopen, pause, resume, counts and final review');
  } finally {
    if(browser) await browser.close();
    if(server.exitCode===null){server.kill(); await once(server,'exit');}
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
