// Real FastAPI + SQLite + Chromium. Only the ZenTao responses are fixtures.
const assert=require('node:assert/strict')
const fs=require('node:fs'), path=require('node:path'), os=require('node:os')
const {chromium}=require('playwright'), {once}=require('node:events')
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kasiqa-task-read-'))
const boot=String.raw`
import socket, threading, uvicorn
from collections import Counter
from app.config import settings, require_test_database
from app.db import engine
require_test_database(str(engine.url))
from app.main import app
from app.services.zentao import ZentaoClient
settings.ZENTAO_BASE_URL='https://fixture.chandao.net/'
settings.ZENTAO_ACCOUNT=settings.ZENTAO_PASSWORD='fixture'
calls, gate = Counter(), threading.Event()
@app.post('/fixture/release')
def release():
    gate.set()
@app.get('/fixture/calls')
def counts():
    return calls
ZentaoClient.login=lambda self:None
ZentaoClient.get_story=lambda self,sid,eid:self._story_out(
    dict(id=sid,title='停车场对接',spec='需求',files=[dict(id=1,title='对接文档.docx',size=10600000)]),
    '', '', [self._task_brief(dict(id=i,name='任务 '+str(i))) for i in range(4443,4431,-1)])
def task(self,tid):
    calls[tid]+=1
    if tid==4443:
        assert gate.wait(25)
    if tid==4441 and calls[tid]==1:
        raise ValueError('DO_NOT_RENDER')
    return dict(id=tid,story=1225,name='任务 '+str(tid),desc='核对出入口')
ZentaoClient.get_task=task
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`
;(async()=>{
  const user='qa_tasks',password='qa_fixture_123'
  const child=require('node:child_process').spawn(process.env.KASI_PYTHON||'python3',['-c',boot],{
    cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:user,KASIQA_TEST_PASSWORD:password}})
  let browser
  try{
    const lines=require('node:readline').createInterface({input:child.stdout})
    const [port]=await once(lines,'line',{signal:AbortSignal.timeout(20000)})
    assert.ok(Number(port))
    const origin='http://127.0.0.1:'+port
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
    const page=await browser.newPage({viewport:{width:1440,height:900}})
    page.setDefaultTimeout(11000)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())})
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:user,password}})
    assert.equal(login.status(),200)
    const token=(await login.json()).token, headers={Authorization:'Bearer '+token}
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token)
    const button=name=>page.getByRole('button',{name,exact:true})
    await page.goto(origin)
    const home=page.locator('.ai-native-home textarea')
    await home.fill('为禅道需求 #1225 编写用例')
    await home.press('Enter')
    await button('自己测试').click()
    await button('确认读取关联任务（12）').click()
    const launch=page.waitForResponse(origin+'/api/zentao/tasks')
    await page.locator('.write-confirm:visible').getByText('确认执行',{exact:true}).click()
    const res=await launch
    assert.equal(res.status(),202)
    const id=res.request().postDataJSON().job_id
    const stored=async()=>{
      const job=await (await page.request.get(origin+'/api/jobs/'+id,{headers})).json()
      return job.messages.flatMap(m=>m.cards).find(c=>c.type==='zentao_story')
    }
    const panel=page.locator('.task-materials .task-read')
    await panel.getByText(/已完成\s*11\s*\/\s*12/).waitFor()
    assert.match(await panel.innerText(),/正在读取 #4443/)
    assert.equal((await stored())._phase,'reading')
    assert.ok(await button('新对话').isEnabled())
    if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,'task-live.png')})
    await button('AI 处理过程').click()
    await page.locator('.aia-drawer').getByText(/正在读取 #4443/).waitFor()
    if(process.env.KASI_SHOTS){
      await page.locator('.aia-drawer').screenshot({path:path.join(process.env.KASI_SHOTS,'task-drawer.png')})
    }
    await page.keyboard.press('Escape')
    await page.request.post(origin+'/fixture/release')
    const retry=panel.getByRole('button',{name:'重试',exact:true})
    await retry.waitFor()
    assert.equal(await retry.count(),1)
    const partial=await stored()
    assert.equal(partial.task_read.status,'partial')
    assert.equal(partial.taskSources.filter(s=>s.status==='ok').length,11)
    assert.equal(partial.taskSources.find(s=>s.status==='failed').task_id,4441)
    assert.doesNotMatch(await panel.innerText(),/DO_NOT_RENDER/)
    if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,'task-partial.png')})
    await retry.click()
    await retry.waitFor({state:'hidden'})
    await panel.getByText(/本次处理完成/).waitFor()
    const done=await stored()
    assert.equal(done.task_read.status,'done')
    assert.equal(done.taskSources.filter(s=>s.status==='ok').length,12)
    assert.equal(new Set(done.attachment_ids).size,13)
    assert.equal(done.sources[0].files[0].status,'pending')
    const calls=await (await page.request.get(origin+'/fixture/calls')).json()
    assert.equal(calls[4441],2)
    assert.equal(Object.values(calls).reduce((a,b)=>a+b,0),13)
    assert.deepEqual(errors,[])
    console.log('PASS #1225 FastAPI/SQLite, 11 saved + 1 failed → 12 saved, 13 total ZenTao reads, attachment untouched')
  } finally {
    if(browser)await browser.close()
    if(child.exitCode===null){child.kill();await once(child,'exit')}
    fs.rmSync(tmp,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
