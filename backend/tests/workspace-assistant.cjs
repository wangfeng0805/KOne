// Real KOne app + Chromium with a disposable local database. No external services.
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
from app.models import User, Library, CaseReview
from app.services.auth import ensure_admin, hash_password
from app.ai_platform.records import Profile
from app.services.delivery import Project, Entry
from app.services.delivery_patrol import now

require_test_database(str(engine.url))
Base.metadata.create_all(engine)
with SessionLocal() as db:
    ensure_admin(db)
    owner = db.query(User).filter_by(username="qa_lead").one().id
    dev = User(username="desk_dev", display_name="研发同事", role="member",
               password_hash=hash_password("qa_fixture_123"))
    pm = User(username="desk_pm", display_name="产品同事", role="member", password_hash=dev.password_hash)
    db.add_all([dev, pm, Library(id=1,name="测试组标准产品测试用例库")])
    db.flush()
    db.add(Profile(user_id=pm.id, jobs=["PM"]))
    for rid, title in [(201, "支付评审"), (202, "售后评审")]:
        db.add(CaseReview(id=rid, library_id=1, title=title, reviewers=["qa_lead"], created_by="qa_lead"))
    db.flush()
    db.add(Profile(user_id=dev.id, jobs=["DEV"]))
    team = dict(roles={str(owner):["产品","测试","发版"],str(dev.id):["研发负责人","后端"]},
                pm=owner, lead=dev.id, release=owner, modules=["退票"], shared=0,
                project_status="进行中", qa_map={"退票":owner})
    db.add(Project(id=11, product="门票票务系统", title="票务升级", settings=team))
    db.flush()
    today = now().date()
    due = (today+timedelta(days=2)).isoformat()
    def seed(kind, eid, title, status, **fields):
        row = dict(title=title,status=status,priority=2,module="退票",creator=owner,**fields)
        db.add(Entry(id=eid,project_id=11,kind=kind,fields=row))
    seed("versions",101,"V3.2","计划中",date=due)
    seed("versions",102,"V3.3","计划中",date=(today+timedelta(days=15)).isoformat())
    seed("iterations",103,"售后一期","进行中",version_id=101,start=today.isoformat(),end=due)
    seed("requests",104,"退票原路返回","已拆分",reporter=owner,description="核对退票渠道",expected="退款到账")
    seed("stories",123,"退款入账","开发中",request_id=104,iteration_id=103,assignee=dev.id)
    seed("tasks",124,"核对金额","已完成",story_id=123,type="后端",assignee=dev.id)
    seed("tasks",125,"退票凭证展示","进行中",story_id=123,type="前端B",assignee=dev.id,end=due)
    seed("bugs",126,"重复扣款","待修复",story_id=123,assignee=dev.id,reporter=owner,
         category="迭代",severity="严重",reopens=1)
    seed("bugs",127,"金额展示","待测试",story_id=123,assignee=owner,reporter=owner,
         category="迭代",severity="一般")
    db.commit()

sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])
`

;(async()=>{
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(),'kone-home-'))
  const env = {...process.env, TMPDIR:tmp, KASIQA_TEST_MODE:'1', KASIQA_TEST_USER:'qa_lead', KASIQA_TEST_PASSWORD:'qa_fixture_123'}
  delete env.DATABASE_URL
  const proc = spawn(process.env.KASI_PYTHON||'python3',['-c',server],{cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],env})
  let browser,page
  const errors=[],writes=[]
  async function shot(name) {
    if(!process.env.KASI_SHOTS || !page) return
    fs.mkdirSync(process.env.KASI_SHOTS,{recursive:true})
    await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'})
  }
  try {
    const stream = require('node:readline').createInterface({input:proc.stdout})
    const [port] = await once(stream,'line',{signal:AbortSignal.timeout(20000)})
    assert.ok(Number(port))
    const origin='http://127.0.0.1:'+port
    browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
    async function login(username) {
      const p=await browser.newPage({viewport:{width:1440,height:940}})
      p.setDefaultTimeout(6000)
      p.on('pageerror',e=>errors.push(e.message))
      p.on('response',res=>{if(res.status()>=400)errors.push(res.status()+' '+res.url())})
      p.on('request',req=>{
        const pathname=new URL(req.url()).pathname
        if(!['GET','HEAD'].includes(req.method()) && !['/api/home/assistant','/api/enterprise/archive/search'].includes(pathname)) writes.push(pathname)
      })
      const r=await p.request.post(origin+'/api/auth/login',{data:{username,password:env.KASIQA_TEST_PASSWORD}})
      assert.ok(r.ok())
      await p.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},(await r.json()).token)
      await p.goto(origin)
      return p
    }
    const home=()=>page.locator('.ai-native-home .hc-composer textarea')
    const side=()=>page.locator('.desk-panel:visible')
    const submit=async (text,intent,panel=false)=>{
      const field=panel?side().getByLabel('继续追问'):home()
      const reply=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant')
      await field.fill(text)
      await field.press('Enter')
      const response=await reply
      assert.equal(response.status(),200,text)
      const data=await response.json()
      assert.equal(data.intent,intent,text)
      assert.equal(data.mode,intent==='choose'?'rule':'data')
      return data
    }
    const card=intent=>page.locator('.hc-turn .desk-result[data-intent="'+intent+'"]').last()
    const open=async(intent,title,heading)=>{
      await card(intent).locator('.desk-item').filter({hasText:title}).first().click()
      await page.locator('.rd-head h2').getByText(heading,{exact:true}).waitFor()
      await side().getByLabel('继续追问').waitFor()
    }
    const back=async()=>{
      await side().getByRole('button',{name:'回到首页'}).click()
      await home().waitFor()
    }
    page=await login('qa_lead')
    await home().waitFor()
    await shot('home')
    const quick=name=>page.getByRole('navigation',{name:'快捷操作'}).getByRole('button',{name,exact:true})
    const picker=page.locator('.home-picker:visible')
    await quick('查版本状态').click()
    await picker.getByText('V3.3',{exact:true}).waitFor()
    await shot('quick-versions')
    await picker.getByText('V3.3',{exact:true}).click()
    await page.locator('.rd-head h2').getByText('发布风险评估',{exact:true}).waitFor()
    assert.equal(await page.getByLabel('评估版本').inputValue(),'102')
    await back()
    await quick('写 PRD').click()
    await picker.getByText('退票原路返回',{exact:true}).waitFor()
    await shot('quick-prd')
    await picker.getByRole('searchbox').fill('#104')
    await picker.getByText('退票原路返回',{exact:true}).click()
    const fromRequest=page.getByRole('dialog',{name:'新建 PRD',exact:true})
    await fromRequest.waitFor()
    assert.equal(await fromRequest.locator('input[placeholder*="渠道分销"]').inputValue(),'退票原路返回')
    assert.match(await fromRequest.locator('input[placeholder*="文档范围"]').inputValue(),/退款到账/)
    await fromRequest.getByRole('button',{name:'取消'}).click()
    await side().locator('.desk-focus').getByText(/用户需求 #104/).waitFor()
    await back()
    await quick('写用例').click()
    await picker.getByLabel('禅道需求号或链接').fill('不符合要求')
    await picker.getByRole('button',{name:'下一步'}).click()
    await picker.getByRole('alert').filter({hasText:'请输入有效的禅道'}).waitFor()
    await picker.getByLabel('禅道需求号或链接').fill('#4482')
    await shot('quick-cases')
    await picker.getByRole('button',{name:'下一步'}).click()
    await page.locator('.assign-story:visible').getByText(/已识别禅道研发需求 #4482/).waitFor()
    await page.locator('.assign-story:visible').getByRole('button',{name:'返回修改'}).click()
    await page.reload()
    await home().waitFor()
    const handoff=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant')
    await home().fill('用例编写 禅道号4482')
    await home().press('Enter')
    const storyReply=await handoff
    assert.equal(storyReply.request().postDataJSON().source_kind,'story')
    assert.equal((await storyReply.json()).mode,'handoff')
    const assign=page.locator('.assign-story:visible')
    await assign.getByRole('button',{name:'自己测试',exact:true}).waitFor()
    await assign.getByText('已识别禅道研发需求 #4482',{exact:true}).waitFor()
    await assign.getByRole('button',{name:'返回修改'}).click()
    await assign.waitFor({state:'hidden'})
    // An already open tab can still run the parser that did not recognize “禅道号”.
    await page.route('**/api/home/assistant', route=>{
      const payload=route.request().postDataJSON()
      return route.continue({postData:JSON.stringify({...payload,source_kind:''})})
    },{times:1})
    await submit('用例编写 禅道号4482','test')
    await card('test').getByRole('button',{name:'分析禅道需求 #4482，编写测试用例'}).click()
    await assign.getByText('已识别禅道研发需求 #4482',{exact:true}).waitFor()
    await assign.getByRole('button',{name:'返回修改'}).click()
    await assign.waitFor({state:'hidden'})
    await submit('我的需求现在的研发进展如何了，什么时候能上线？','progress')
    await card('progress').getByText(/1\s*\/\s*2/).first().waitFor()
    await shot('progress')
    await open('progress','退款入账','研发需求')
    await submit('还有哪些未完成任务？','progress',true)
    await side().locator('.desk-result').getByText(/退票凭证展示/).first().waitFor()
    await shot('followup')
    await back()
    await submit('我要查看近一周发版的迭代风险点和任务完成情况','release')
    await card('release').locator('.desk-item').first().waitFor()
    assert.equal(await card('release').locator('.desk-item').count(),1)
    await open('release','V3.2','发布风险评估')
    assert.equal(await page.getByLabel('评估版本').inputValue(),'101')
    await page.locator('.rd-risk').getByText('任务未完成',{exact:true}).waitFor()
    await shot('release')
    await page.getByLabel('评估版本').selectOption('102')
    await side().locator('.desk-focus').getByText(/版本 #102/).waitFor()
    const nextVersion=await submit('有哪些阻塞项？','readiness',true)
    assert.equal(nextVersion.context.id,102)
    assert.equal(nextVersion.items[0].title,'V3.3')
    await back()
    await submit('综合评估 V3.2 版本是否具备上线条件','readiness')
    await card('readiness').getByText(/受阻/).first().waitFor()
    await open('readiness','V3.2','发布风险评估')
    await shot('readiness')
    await back()
    await submit('我要查看我相关的 Bug 情况','bugs')
    await open('bugs','重复扣款','Bug 管理')
    assert.equal(await page.locator('.rdb-table tbody tr').count(),1)
    assert.equal(await page.locator('.rdb-dialog:visible').count(),0)
    await shot('bugs')
    await back()
    await submit('查询我今天需要处理的工作','today')
    await open('today','金额展示','Bug 管理')
    await back()
    for (const [q,intent,name] of [['我要写 PRD','prd','新建 PRD'],['我要组织用例评审','review','发起用例在线评审']]) {
      const data=await submit(q,intent)
      assert.equal(data.total,intent==='review'?2:0)
      const dialog=page.getByRole('dialog',{name,exact:true})
      await dialog.waitFor()
      await shot(intent)
      await dialog.getByRole('button',{name:'取消',exact:true}).click()
      await dialog.waitFor({state:'hidden'})
      await back()
    }
    await card('review').locator('.desk-item').filter({hasText:'售后评审'}).click()
    await side().locator('.desk-focus').getByText(/评审单 #202/).waitFor()
    await page.getByRole('button',{name:/返回评审列表/}).click()
    const allReviews=await submit('现在进度如何','review',true)
    assert.equal(allReviews.total,2)
    await page.locator('.el-table__body').getByText('支付评审',{exact:true}).first().click()
    await side().locator('.desk-focus').getByText(/评审单 #201/).waitFor()
    const selectedReview=await submit('这个评审还有多少待评用例','review',true)
    assert.deepEqual(selectedReview.items.map(x=>x.id),[201])
    await back()
    await submit('#123','choose')
    const choice=card('choose').locator('.desk-choice')
    await choice.first().waitFor()
    assert.equal(await choice.count(),3)
    await shot('choose')
    const next=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant')
    await choice.filter({hasText:'查研发进度'}).click()
    assert.equal((await (await next).json()).items[0].id,123)
    await page.close()
    page=await login('desk_pm')
    await submit('我要写 PRD','prd')
    const prdDialog=page.getByRole('dialog',{name:'新建 PRD',exact:true})
    await prdDialog.getByRole('button',{name:'取消',exact:true}).click()
    await prdDialog.waitFor({state:'hidden'})
    await submit('如何写验收标准？','prd',true)
    await back()
    assert.equal(await page.locator('.desk-start').getByText('组织用例评审').count(),0)
    await page.close()
    page=await login('desk_dev')
    await quick('产品知识问答').waitFor()
    assert.equal(await quick('写用例').count(),0)
    assert.equal(await quick('写 PRD').count(),0)
    await submit('#123','choose')
    await card('choose').locator('.desk-choice').first().waitFor()
    assert.equal(await card('choose').locator('.desk-choice').count(),1)
    await submit('今天我有哪些开发任务？','today')
    await open('today','退票凭证展示','任务与测试')
    await shot('developer')
    await page.setViewportSize({width:390,height:844})
    assert.ok(await side().evaluate(el=>el.scrollWidth<=el.clientWidth+2))
    await side().getByRole('button',{name:'收起助手'}).click()
    await page.locator('.desk-reopen').click()
    await side().getByLabel('继续追问').waitFor()
    await side().locator('.desk-focus').getByText(/任务 #125/).waitFor()
    await side().getByRole('button',{name:'新对话',exact:true}).click({trial:true})
    await shot('mobile')
    assert.deepEqual(errors,[])
    assert.deepEqual(writes,[])
    console.log('PASS seven workbench intents, follow-up, role-based choices and read-only handoffs on real isolated server')
  } catch(e) {
    console.error(errors,writes)
    await shot('failure')
    throw e
  } finally {
    await browser?.close()
    if(proc.exitCode===null){proc.kill();await once(proc,'exit')}
    fs.rmSync(tmp,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
