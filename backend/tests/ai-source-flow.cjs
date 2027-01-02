// Exercise real API, job storage, SSE and the workbench using only disposable synthetic data.
const fs = require('node:fs'), os = require('node:os')
const assert = require('node:assert/strict')
const {spawn} = require('node:child_process')
const {once} = require('node:events')
const path = require('node:path')
const {chromium} = require('playwright')
const server=`
import socket, uvicorn, json
from types import SimpleNamespace as NS
from app.main import app
from app.config import require_test_database,settings
from app.db import engine,SessionLocal
from app.models import TestCase
from app.services import enterprise, llm
require_test_database(str(engine.url))
@app.post('/fixture/demo')
def demo():
    with SessionLocal() as db:
        s = enterprise.Source(library_id=1, url='https://example.invalid/rule', source='feishu',
                   folder='规则库',product='',module='',project='',version='',allow_ai=True,knowledge_type='业务规则')
        enterprise.promote_text(db,s,'退票退款与原路退回规则','已支付订单允许原路退款，重复提交不能重复退款。','admin')
        db.add(TestCase(library_id=1,title="已支付订单允许原路退款",revision=2,
               steps=[dict(step="提交退款并再次点击退款",expected="只生成一笔退款单")]))
        db.commit()
    return True
@app.post('/fixture/guide')
def model_fixture():
    settings.LOCAL_CHAT_MODEL="fixture"
    llm.ollama.complete=lambda **kw:NS(choices=[NS(message=NS(content=json.dumps(dict(answer='按测试点查看关联用例',sources=['matrix']))),finish_reason='stop')])
    return True
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`
;(async()=>{
 const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kone-source-flow-'))
 const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'admin',KASIQA_TEST_PASSWORD:'process_fixture_123'}
 delete env.DATABASE_URL
 const child=spawn(env.KASI_PYTHON||'python3',['-B','-c',server],{
   env,cwd:path.resolve(__dirname,'..'),stdio:['ignore','pipe','inherit']
 })
 const shot=async (target,name)=>{
   if(env.KASI_SHOTS)await target.screenshot({path:path.join(env.KASI_SHOTS,name+'.png'),animations:'disabled'})
 }
 let browser
 try{
   let [port]=await once(require('node:readline').createInterface({input:child.stdout}),'line',{signal:AbortSignal.timeout(30000)})
   assert.ok(Number(port))
   const host='http://127.0.0.1:'+port
   browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
   const page=await browser.newPage({viewport:{width:1440,height:1000}}), errors=[]
   page.on('pageerror',e=>errors.push(e.message))
   page.setDefaultTimeout(6000)
   const api=page.request
   const login=await api.post(host+'/api/auth/login',{data:{username:'admin',password:env.KASIQA_TEST_PASSWORD}})
   assert.ok(login.ok())
   const token=(await login.json()).token, headers={'Authorization':'Bearer '+token}
   const post=async (url,opts={})=>{
     const r=await api.post(host+url,{headers,...opts})
     assert.ok(r.ok(),url+' '+(await r.text()).slice(0,180))
     return r
   }
   await post('/fixture/demo')
   const job=await (await post('/api/home/documents/test-job',{multipart:{library_id:'1',file:{name:'售后退款需求.md',mimeType:'text/markdown',buffer:Buffer.from('已支付订单允许原路退款。')}}})).json()
   const getJob=async()=> (await api.get(host+'/api/jobs/'+job.job_id,{headers})).json()
   const turn=async body=>{
     const r=await post('/api/chat/stream',{data:{job_id:job.job_id,...body}})
     const stream=(await r.text()).split('\n').filter(l=>l.startsWith('data:')).map(l=>JSON.parse(l.slice(5)))
     assert.ok(!stream.find(s=>s.type==='error'))
   }
   const first=(await getJob()).messages[0].cards[0]
   await turn({attachment_ids:first.attachment_ids,design_sources:['knowledge']})
   await turn({card_action:{type:'confirm_generation'}})
   const full=await getJob()
   assert.equal(full.status,'coverage')
   const sources=full.messages.flatMap(m=>m.process?.flatMap(e=>e.sources||[])||[])
   assert.ok(sources.some(s=>s.kind==='prd' && s.usage==='cite' && s.location.includes('T01')))
   assert.ok(sources.some(s=>s.kind==='case' && s.usage==='match' && s.revision===2))
   assert.ok(!sources.some(s=>s.usage==='reuse'))
   await page.addInitScript(t=>localStorage.setItem('tc_token',t),token)
   await page.goto(host)
   await page.getByRole('button',{name:'打开小卡助手',exact:true}).click()
   await page.locator('.job-row').first().click()
   await page.locator('[data-case-step]').first().waitFor()
   for (const step of await page.locator('details.case-step').all()){
     if(!(await step.evaluate(el=>el.open)))await step.locator(':scope > summary').click()
   }
   const timelines=page.locator('.ai-msgs .jp-timeline')
   await timelines.last().waitFor()
   for (const t of await timelines.all()){
     if(await t.locator('.jp-toggle[aria-expanded=false]').count())await t.locator('.jp-toggle').click()
     await t.getByRole('button',{name:'只看来源'}).click()
     await t.getByRole('list',{name:'包含来源的步骤'}).waitFor()
   }
   const analysis=page.locator('[data-case-step="3"] .jp-timeline')
   await page.locator('[data-case-step="1"] .jp-timeline .aia-doc-link').filter({hasText:'售后退款需求.md'}).first().waitFor()
   await analysis.getByText(/售后退款需求.md/).first().waitFor()
   await analysis.getByText(/退票退款与原路退回规则/).first().waitFor()
   await shot(analysis,'prd')
   const reader=page.getByRole('dialog',{name:'查看资料'})
   for(const [title,content] of [['退票退款与原路退回规则',/重复提交不能重复退款/],['售后退款需求.md',/已支付订单允许原路退款/]]){
     await analysis.locator('.aia-doc-link').filter({hasText:title}).first().click()
     await reader.getByText(content).first().waitFor()
     await shot(reader,title.endsWith('.md')?'prd-reader':'document-reader')
     await reader.getByRole('button',{name:'关闭',exact:true}).click()
   }
   const references=page.locator('.decision-card .design-references').filter({hasText:'辅助设计'})
   await references.locator('summary').click()
   await references.getByRole('button',{name:/退票退款与原路退回规则/}).first().click()
   await reader.getByText(/重复提交不能重复退款/).first().waitFor()
   await page.keyboard.press('Escape')
   await reader.waitFor({state:'hidden'})
   await page.locator('.local-prd-card').getByRole('button',{name:/售后退款需求.md/}).click()
   await reader.getByText(/已支付订单允许原路退款/).first().waitFor()
   await reader.getByRole('button',{name:'关闭',exact:true}).click()
   const t=timelines.last()
   await t.getByRole('button',{name:/已支付订单允许原路退款/}).first().click()
   await t.getByText(/只生成一笔退款单/).waitFor()
   await shot(t,'history')
   await post('/fixture/guide')
   const r=await post('/api/guide/ask',{headers:{...headers,'X-AI-Mode':'local'},form:{question:'为什么我的测试点覆盖矩阵导出时报错 E509？'}})
   assert.equal((await r.json()).route,'model')
   await page.getByRole('button',{name:'AI 处理过程',exact:true}).click()
   const panel=page.locator('.aia-drawer:visible')
   await panel.getByRole('button',{name:/关联资料/}).first().click()
   await panel.getByText(/覆盖矩阵/).first().waitFor()
   await shot(panel,'drawer')
   assert.deepEqual(errors,[])
   console.log('PASS real server, PRD job, matching, timeline, case preview, guide receipt')
 } finally {
   await browser?.close()
   if(child.exitCode===null){child.kill();await once(child,'exit')}
   fs.rmSync(tmp,{recursive:true,force:true})
 }
})().catch(e=>{console.error(e);process.exitCode=1})
