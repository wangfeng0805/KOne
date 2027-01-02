// Real authenticated workbench on a disposable server. Only the model provider is simulated.
const assert=require('node:assert/strict'), fs=require('node:fs'), os=require('node:os'), path=require('node:path')
const {chromium}=require('playwright'),{spawn}=require('node:child_process'),{once}=require('node:events')
const server=`
import socket, uvicorn, threading
from types import SimpleNamespace as NS
from app.main import app
from app.config import require_test_database
from app.db import Base,engine,SessionLocal
from app.models import Run
from app.services.auth import ensure_admin
from app.ai_platform import gateway,model_settings
require_test_database(str(engine.url))
Base.metadata.create_all(engine)
with SessionLocal() as db:
    ensure_admin(db)
    for i in range(55):
        db.add(Run(actor='activity_demo',agent='kasiqa',task='coverage',prompt='SECRET',
            trace='SECRET',citations=['SECRET'],status='ok' if i else 'error',
            model='qwen3:8b',elapsed_ms=1610,provider='local',input_tokens=1137,output_tokens=83))
    db.commit()
begun, resume, answered = threading.Event(), threading.Event(), threading.Event()
@app.get('/fixture/started')
def started():
    return begun.wait(5)
@app.post('/fixture/resume')
def allow():
    resume.set()
    return True
@app.post('/fixture/answered')
def answer():
    answered.set()
    return True

def local(**kw):
    if kw.get('tools'):
        assert answered.wait(12)
        return NS(choices=[NS(message=NS(tool_calls=[], content='模拟回答已完成', reasoning_content='SECRET'))],
                  usage=NS(prompt_tokens=73,completion_tokens=16))
    begun.set()
    assert resume.wait(12)
    return NS(choices=[NS(message=NS(content='{"intent":"bugs"}', reasoning_content='SECRET'))],
              usage=NS(prompt_tokens=15,completion_tokens=11))
gateway.ollama.complete=local
model_settings.snapshot=lambda:model_settings.State(mode='local',choices={'local':{'workspace.intent':'local:qwen3:8b','kasiqa.chat':'local:qwen3:8b'}})
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`
;(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'activity-'))
  const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'activity_demo',KASIQA_TEST_PASSWORD:'qa_fixture_123'}
  delete env.DATABASE_URL
  const child=spawn(env.KASI_PYTHON||'python3',['-c',server],{env,cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit']})
  let browser
  try{
    const lines=require('node:readline').createInterface({input:child.stdout})
    const [port]=await once(lines,'line',{signal:AbortSignal.timeout(18000)})
    assert.ok(Number(port))
    const origin='http://127.0.0.1:'+port
    browser=await chromium.launch({headless:true,executablePath:env.CHROMIUM_EXECUTABLE})
    const page=await browser.newPage({viewport:{width:1440,height:920}})
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    page.on('console',m=>{if(m.type()==='error')errors.push(m.text().slice(0,160))})
    page.setDefaultTimeout(7500)
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD}})
    assert.ok(login.ok())
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},(await login.json()).token)
    await page.goto(origin)
    const trigger=page.getByRole('button',{name:'AI 处理过程',exact:true})
    await trigger.waitFor()
    const shot=async name=>{if(env.KASI_SHOTS)await page.screenshot({path:path.join(env.KASI_SHOTS,'feed-'+name+'.png'),animations:'disabled'})}
    const field=page.locator('.ai-native-home .hc-composer textarea')
    await field.fill('请帮我看看')
    await field.press('Enter')
    await page.getByRole('button',{name:'用模型识别'}).first().click()
    assert.equal(await (await page.request.get(origin+'/fixture/started')).json(),true)
    await trigger.click()
    const panel=page.locator('.aia-drawer:visible')
    const rows=panel.locator('.aia-item')
    await panel.getByText('进行中',{exact:true}).first().waitFor()
    await panel.getByText('首页意图识别',{exact:true}).first().waitFor()
    await shot('live')
    await page.request.post(origin+'/fixture/resume')
    await panel.locator('.aia-item').filter({hasText:'首页意图识别'}).getByText('成功',{exact:true}).waitFor()
    await panel.getByRole('button',{name:'加载更早记录'}).click()
    await page.waitForFunction(()=>document.querySelectorAll('.aia-drawer .aia-item').length===56)
    await panel.getByRole('button',{name:'失败',exact:true}).click()
    await page.waitForFunction(()=>document.querySelectorAll('.aia-drawer .aia-item').length===1)
    assert.match(await rows.first().innerText(),/测试点提取/)
    assert.doesNotMatch(await panel.innerText(),/SECRET/)
    await page.setViewportSize({width:390,height:820})
    await shot('phone')
    assert.ok(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    await page.keyboard.press('Escape')
    await panel.waitFor({state:'hidden'})
    await page.locator('.desk-result .aia-receipt summary').first().click()
    await page.locator('.aia-receipt').filter({hasText:'首页意图识别'}).first().waitFor()
    assert.match(await page.locator('.aia-receipt[open]').first().innerText(),/qwen3:8b/)
    await page.setViewportSize({width:1440,height:920})
    await page.getByRole('button',{name:'打开小卡助手'}).click()
    const question=page.locator('.ai-footer textarea').first()
    await question.fill('查看我的用例库')
    await question.press('Enter')
    const trace=page.locator('.jp-timeline').last()
    await trace.locator('.jp-running .jp-label').filter({hasText:'小卡对话'}).waitFor()
    assert.match(await trace.innerText(),/进行中/)
    await page.request.post(origin+'/fixture/answered')
    await page.getByText('模拟回答已完成',{exact:true}).waitFor()
    await trace.locator('.jp-toggle[aria-expanded=false]').click()
    assert.doesNotMatch(await trace.innerText(),/Token|向量|模型调用/)
    assert.doesNotMatch(await trace.innerText(),/SECRET/)
    await shot('chat')
    assert.deepEqual(errors,[])
    console.log('PASS active → complete, billing, personal history, filters, pagination, inline result, mobile')
  }finally{
    await browser?.close()
    if(child.exitCode===null){child.kill();await once(child,'exit')}
    fs.rmSync(tmp,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
