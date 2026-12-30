// Browser + real FastAPI with a private, disposable SQLite file and four signed-in actors.
// No route stub. All writes below target the random loopback port of this child only.
const assert = require('node:assert/strict')
const fs = require('node:fs'), path = require('node:path'), os = require('node:os')
const { chromium } = require('playwright')
const { once } = require('node:events')
const { spawn } = require('node:child_process')
const server = `
import socket, uvicorn
from datetime import timedelta
from app.main import app
from app.config import require_test_database
from app.db import Base, engine, SessionLocal
from app.models import User
from app.services.auth import hash_password
from app.ai_platform.records import Profile
from app.services.delivery import Project, Entry
from app.services.delivery_patrol import now

require_test_database(str(engine.url))
Base.metadata.create_all(engine)
with SessionLocal() as db:
    roles = {}
    pw = hash_password("fixture_for_test")
    for uid, name, label, job, jobs in [(1,"lead","陈工","DEV",["研发负责人","发版"]),
            (2,"dev","小林","DEV",["后端"]),(3,"tester","小齐","QA",["测试"]),(4,"pm","小周","PM",["产品"])]:
        db.add(User(id=uid,username=name,display_name=label,role="member",password_hash=pw))
        db.flush()
        db.add(Profile(user_id=uid, jobs=[job]))
        roles[str(uid)]=jobs
    db.add(Project(id=11, product="门票票务系统", title="票务升级", settings=dict(roles=roles,
           pm=4,lead=1,release=1,modules=["退票"],shared=0,project_status="进行中",qa_map={"退票":3})))
    db.flush()
    today=now().date()
    due=(today+timedelta(days=2)).isoformat()
    def seed(kind, eid, title, status, **fields):
        row=dict(title=title,status=status,priority=2,module="退票",creator=1,**fields)
        db.add(Entry(id=eid,project_id=11,kind=kind,fields=row))
    seed("versions",101,"V3.2","计划中",date=due)
    seed("iterations",103,"售后一期","进行中",version_id=101,start=today.isoformat(),end=due)
    seed("requests",104,"退票原路返回","已拆分",reporter=4)
    seed("stories",123,"退款入账","开发中",request_id=104,iteration_id=103,assignee=1,ui=False)
    for who, title, lane in [(2,"退款接口联调","后端"),(3,"验证退款入账","测试"),(4,"验收退款入账","产品验收")]:
        seed("tasks",123+who,title,"未开始",story_id=123,type=lane,assignee=who,end=due,
             start=today.isoformat(),spent=0,remaining=2,estimate=2)
    db.commit()
sock=socket.socket()
sock.bind(("127.0.0.1",0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level="warning")).run(sockets=[sock])
`

;(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kone-v23-'))
  const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'test_lead',KASIQA_TEST_PASSWORD:'fixture_for_test'}
  delete env.DATABASE_URL
  const proc=spawn(env.KASI_PYTHON||'python3',['-c',server],{cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],env})
  const errors=[]
  let browser,p
  const shot=async name=>{
    if(!env.KASI_SHOTS||!p)return
    fs.mkdirSync(env.KASI_SHOTS,{recursive:true})
    await p.screenshot({path:path.join(env.KASI_SHOTS,name+'.png'),animations:'disabled'})
  }
  try {
    const stream=require('node:readline').createInterface({input:proc.stdout})
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)})
    assert.ok(Number(port))
    const origin='http://127.0.0.1:'+port
    browser=await chromium.launch({headless:true,executablePath:env.CHROMIUM_EXECUTABLE})
    const base=origin+'/api/home/collaboration'
    async function login(username){
      p=await browser.newPage({viewport:{width:1440,height:940}})
      p.setDefaultTimeout(6000)
      p.on('pageerror',e=>errors.push(e.message))
      p.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())})
      const login=await p.request.post(origin+'/api/auth/login',{data:{username,password:env.KASIQA_TEST_PASSWORD}})
      assert.ok(login.ok())
      const {token}=await login.json()
      await p.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token)
      await p.goto(origin)
      await p.locator('.wc-entry').waitFor()
      return {Authorization:'Bearer '+token}
    }
    const dlg=()=>p.locator('.wc-dialog:visible')
    const btn=name=>dlg().getByRole('button',{name,exact:true})
    const enter=async text=>{
      const field=p.locator('.ai-native-home .hc-composer textarea')
      await field.fill(text)
      await field.press('Enter')
    }
    async function submit(name,action){
      const req=p.waitForResponse(r=>r.url()===base+action&&r.request().method()==='POST')
      await btn(name).click()
      const response=await req
      assert.equal(response.status(),200,await response.text())
      await dlg().locator('[aria-busy=false]').waitFor()
      return response.json()
    }
    const lead=await login('lead')
    await enter('启动版本 V3.2 协作')
    await p.locator('.wc-trigger').first().click()
    await btn('确认启动').waitFor()
    assert.equal((await (await p.request.get(base,{headers:lead})).json()).flows.length,0)
    await shot('preview')
    const flow=await submit('确认启动','/start')
    const action='/'+flow.id+'/act'
    assert.equal(flow.steps[0].owner_id,2)
    await btn('催办').click()
    await submit('确认催办',action)
    await shot('reminded')
    await p.close()
    for(const [username,uid,next] of [['dev',2,3],['tester',3,4],['pm',4,1]]){
      const auth=await login(username)
      const unread=username==='dev'?2:1
      await p.locator('.wc-entry strong').filter({hasText:String(unread)}).waitFor()
      if(username==='dev'){
        const task=p.locator('.nw-list li').filter({hasText:'退款接口联调'})
        await task.getByRole('button',{name:/查看协作/}).click()
        await btn('登记工时').waitFor()
        await btn('关闭任务协作').click()
        assert.equal(await task.count(),1)
      }
      if(username==='tester')await enter('我的协作')
      else await p.locator('.wc-entry').click()
      await dlg().locator('[data-tab=notices]').click()
      assert.equal(await dlg().locator('.wc-read').count(),unread)
      if(username==='dev')await shot('inbox')
      await dlg().locator('.wc-read').first().click()
      await dlg().locator('.wc-ok').waitFor()
      await dlg().locator('[data-tab=mine]').click()
      await dlg().locator('.wc-flow').first().click()
      await btn('登记工时').click()
      await dlg().getByLabel('工时（小时）',{exact:true}).fill('1.5')
      await dlg().getByLabel('剩余工时（小时）',{exact:true}).fill('0')
      await dlg().getByLabel('进展说明').fill('已按验收标准核对')
      if(username==='tester')await shot('qa')
      const log=await submit('确认登记',action)
      assert.equal(log.steps[0].owner_id,uid)
      await btn('提交结果').click()
      await dlg().getByLabel('任务结果').fill('退款入账符合要求')
      if(username==='pm'){
        await dlg().getByText(/即代表产品验收通过/).waitFor()
        await shot('acceptance')
      }
      const result=await submit('确认提交',action)
      assert.equal(result.steps[0].owner_id,next)
      const rd=await (await p.request.get(origin+'/api/delivery?project_id=11',{headers:auth})).json()
      assert.equal(rd.tasks.find(t=>t.id===123+uid).spent,1.5)
      assert.equal(rd.tasks.find(t=>t.id===123+uid).status,'已完成')
      assert.equal(rd.versions[0].status,'计划中')
      console.log(username,'→',result.steps[0].role,'/ actual ledger',rd.stories[0].status)
      await p.close()
    }
    const auth=await login('lead')
    const flows=async()=> (await (await p.request.get(base,{headers:auth})).json()).flows[0]
    for(const [op,id] of [['iteration_finish',103],['version_release',101]]){
      const before=await flows()
      assert.equal(before.steps[0].id,id)
      assert.deepEqual(before.steps[0].ops,[])
      const data={project_id:11,revision:before.revision,op,id,note:'隔离库复核通过'}
      const post=()=>p.request.post(origin+'/api/delivery',{headers:auth,data})
      if(op==='version_release'){
        const denied=await post()
        assert.equal(denied.status(),422)
        assert.match((await denied.json()).detail,/核对风险/)
        const rd=await (await p.request.get(origin+'/api/delivery?project_id=11',{headers:auth})).json()
        const risk=rd.patrol.projects[0].versions.find(v=>v.id===id)
        assert.ok(risk.evidence_token)
        Object.assign(data,{confirm_release:true,evidence_token:risk.evidence_token,
          exception_reason:'历史演练未留存明细，上线前人工复查'})
      }
      const r=await post()
      assert.equal(r.status(),200,await r.text())
    }
    const done=await flows()
    assert.equal(done.status,'completed')
    assert.deepEqual(done.steps,[])
    await p.locator('.wc-entry').click()
    await dlg().locator('[data-tab=owned]').click()
    await dlg().locator('.wc-flow').first().click()
    await dlg().locator('.wc-history').waitFor()
    await shot('complete')
    assert.deepEqual(errors,[])
    console.log('PASS V2.3 isolated browser, 4 users, 3 task logs, 3 results, reminder and formal release, timeline:',done.history.length)
  }catch(e){
    console.error(errors)
    await shot('failure')
    throw e
  }finally{
    await browser?.close()
    if(proc.exitCode===null){proc.kill();await once(proc,'exit')}
    fs.rmSync(tmp,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
