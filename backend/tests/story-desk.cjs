// Browser + real FastAPI with a private, disposable SQLite file and five signed-in actors.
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
            (2,"dev","小林","DEV",["后端"]),(3,"tester","小齐","QA",["测试"]),(4,"pm","小周","PM",["产品"]),
            (5,"dual","周工","QA",["产品"])]:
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
    seed("stories",123,"退款入账","开发中",request_id=104,iteration_id=103,assignee=1,ui=False,description="原路退款",criteria="退款后到账")
    for who, title, lane in [(2,"退款接口联调","后端"),(3,"验证退款入账","测试"),(4,"验收退款入账","产品验收")]:
        seed("tasks",123+who,title,"未开始",story_id=123,type=lane,assignee=who,end=due,
             start=today.isoformat(),spent=0,remaining=2,estimate=2)
    seed("stories",130,"售后证据演练","测试中",request_id=104,iteration_id=103,assignee=3,ui=False,
         description="隔离演练",criteria="订单编号一致；重复请求无新增")
    seed("tasks",131,"测试订单","进行中",story_id=130,type="测试",assignee=3,end=due,
         start=today.isoformat(),spent=1,remaining=1,estimate=2)
    seed("stories",124,"退票计划变更","待产品评审",description="按票退款",criteria="提交退款应显示剩余可用票",
         request_id=104,iteration_id=103,assignee=1,ui=True)
    db.flush()
    from app.services import feature_prd, delivery_review
    from app.services.delivery import Context
    from app.models import FeatureSpec, Library
    from app.models.knowledge import PrdFile
    from datetime import datetime, timezone
    ts = datetime(2026,10,11,tzinfo=timezone.utc)
    f=FeatureSpec(id=1,library_id=1,product="门票票务系统",module_name="退票",name="退款方案",
                  created_at=ts,updated_at=ts,current_prd="",version="v1")
    db.add(Library(id=1,name="样例库"))
    db.add(Library(id=2,name="第二库",sort=20))
    db.flush()
    from app.ai_platform.records import UserRequirement
    from app.models import TestCase
    db.add(UserRequirement(library_id=1,external="123",kind="SR",title="禅道退款入账",
           url="https://example.org/story-view-123.html",description="跨库同号验证",product="门票票务系统"))
    db.add(TestCase(library_id=1,requirement_ids="123",title="退款金额用例",
                    prd_doc="https://example.org/prd",design_doc="退款联调设计"))
    db.add(UserRequirement(library_id=2,external="123",kind="SR",title="另库同号需求",
           url="https://example.org/story-view-123.html",description="独立记录"))
    other=FeatureSpec(id=2,library_id=2,product="配送",module_name="路线",name="改派",
                      created_at=ts,updated_at=ts,current_prd="",version="v1")
    db.add(other)
    db.add(f)
    db.flush()
    db.add(PrdFile(feature_id=1,owner_id=4))
    db.add(PrdFile(feature_id=2,owner_id=5))
    feature_prd.set_body(db,f,"整单退款","pm",ts)
    db.flush()
    ctx=Context(db,db.get(User,4),dict(op="story_submit",revision=1,
                prd_revisions=[dict(feature_id=1,revision_id=1,expected_updated_at=ts.isoformat())]),db.get(Project,11))
    delivery_review.submit(ctx,ctx.get("stories",124),"")
    db.flush()
    from app.services.delivery_analysis import ReviewJob
    from app.services import jobs
    review=db.query(delivery_review.ReviewRound).one()
    review.status="已通过"
    job=jobs.create(db,"tester","委派任务演练","completed",[])
    job.state.update(library_id=1,delivery_review=dict(project_id=11,story_id=124,round_id=1),
                     delegation=dict(employee="kasiqa",delivery=True,worker_id=None,sources=[],include_tasks=False))
    jobs.append(job,"请核对本轮采纳记录")
    jobs.save(job)
    db.flush()
    db.add(ReviewJob(review_id=review.id,actor_id=3,job_id=job.id))
    f.updated_at=ts+timedelta(days=1)
    feature_prd.set_body(db,f,"按票退款，未退票保持有效","pm",f.updated_at)
    feature_prd.set_body(db,other,"改派路径","dual",ts)
    db.commit()
sock=socket.socket()
sock.bind(("127.0.0.1",0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level="warning")).run(sockets=[sock])
`

;(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kone-v24-'))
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
    const [port]=await Promise.race([
      once(stream,'line',{signal:AbortSignal.timeout(20000)}),
      once(proc,'exit').then(([code])=>{throw new Error('Disposable server exited before startup: '+code)})
    ])
    assert.ok(Number(port))
    const origin='http://127.0.0.1:'+port
    browser=await chromium.launch({headless:true,executablePath:env.CHROMIUM_EXECUTABLE})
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
    const panel=()=>p.locator('.sp-dialog:visible')
    const btn=name=>panel().getByRole('button',{name,exact:true})
    const enter=async text=>{
      const field=p.locator('.ai-native-home .hc-composer textarea')
      await field.fill(text)
      await field.press('Enter')
    }
    await login('pm')
    await enter('查看需求 #124 的 PRD 变更影响')
    await panel().getByText('整单退款',{exact:false}).first().waitFor()
    assert.match(await panel().innerText(),/未退票保持有效/)
    await shot('changes')
    let reviewCalls=0
    p.on('request',r=>{if(r.url().endsWith('/11/124/review'))reviewCalls++})
    await btn('AI 评审').click()
    await btn('确认调用').waitFor()
    for(const key of ['刷新','返回列表','交付进度','关闭需求全景'])assert.ok(await btn(key).isDisabled(),key)
    await btn('取消').click()
    assert.equal(reviewCalls,0)
    await btn('AI 评审').waitFor()
    await btn('验收依据').click()
    await panel().getByText('提交退款应显示剩余可用票',{exact:false}).first().waitFor()
    await btn('返回列表').click()
    await panel().getByLabel('需求类型').waitFor()
    assert.equal(await panel().getByLabel('需求来源').count(),0)
    assert.doesNotMatch(await panel().innerText(),/禅道退款入账/)
    await panel().getByLabel('需求类型').selectOption('UR')
    await panel().getByText('退票原路返回',{exact:true}).click()
    await btn('查看用户需求').waitFor()
    await panel().getByText('退款入账',{exact:true}).click()
    await btn('返回列表').click()
    assert.equal(await panel().getByLabel('需求类型').inputValue(),'UR')
    await panel().getByLabel('需求类型').selectOption('SR')
    await panel().getByPlaceholder('需求标题、禅道或本地编号').fill('#123')
    await btn('查询').click()
    await panel().getByText('退款入账',{exact:true}).click()
    await btn('交付进度').click()
    await panel().getByText('退款接口联调',{exact:true}).waitFor()
    await shot('overview')
    await btn('协同复核').click()
    await panel().getByRole('checkbox',{name:/后端/}).first().check()
    await panel().getByLabel('复核说明').fill('请核对重复回调')
    await btn('发起复核').click()
    await btn('确认发起').click()
    await panel().getByText('请核对重复回调',{exact:true}).waitFor()
    await shot('request')
    const pm=p
    await login('dev')
    const check=p.locator('.nw-list').getByRole('button',{name:/退款入账.*变更待复核/})
    await check.click()
    await panel().getByLabel('复核结论').first().waitFor()
    await panel().getByLabel('关闭需求全景').click()
    await enter('我的复核待办')
    await panel().getByText('退款入账',{exact:true}).click()
    await panel().getByLabel('复核结论').first().fill('已核实去重规则')
    await btn('提交复核').click()
    await btn('确认提交').click()
    await panel().getByText('已核实去重规则',{exact:true}).waitFor()
    await p.setViewportSize({width:390,height:844})
    assert.ok(await panel().evaluate(el=>el.scrollWidth<=el.clientWidth+2))
    await shot('reply-phone')
    await panel().getByLabel('关闭需求全景').click()
    await check.waitFor({state:'detached'})
    await p.setViewportSize({width:1360,height:920})
    await p.getByRole('button',{name:'个人设置',exact:true}).click()
    await p.getByRole('menuitem',{name:'传统风格',exact:true}).click()
    await p.getByRole('button',{name:'研发 Agent',exact:true}).click()
    await p.locator('.kw .sp-live .sp-row').filter({hasText:'退款入账'}).click()
    await panel().getByLabel('岗位视角').waitFor()
    assert.equal(await panel().getByLabel('岗位视角').inputValue(),'研发')
    await panel().getByLabel('岗位视角').selectOption('UI')
    await panel().getByText(/未要求 UI 设计/).waitFor()
    await panel().getByLabel('关闭需求全景').click()
    await shot('development-hub')
    p=pm
    await btn('刷新').click()
    await panel().getByText('已核实去重规则',{exact:true}).waitFor()
    await btn('查看研发需求').click()
    await p.locator('.rd-hub').waitFor()
    await p.locator('.desk-panel:visible').waitFor()
    const result=title=>panel().locator('.sp-result').getByText(title,{exact:true})
    await login('lead')
    await p.locator('.sp-entry').click()
    await result('退票原路返回').click()
    await btn('查看用户需求').click()
    await p.locator('.rd-hub').waitFor()
    await p.locator('.desk-panel:visible').waitFor()
    await login('tester')
    const tester=p
    await p.locator('.sp-entry').click()
    await result('禅道退款入账').waitFor()
    const reviewRow=()=>panel().locator('.sp-result').filter({hasText:'退票计划变更'})
    assert.match(await reviewRow().innerText(),/AI 分析 1/)
    await login('dual')
    const dual=p
    await enter('查看禅道需求 #123 的需求全景')
    await result('禅道退款入账').waitFor()
    assert.equal(await panel().getByLabel('需求来源').inputValue(),'zentao')
    assert.equal(await panel().getByLabel('搜索需求').inputValue(),'123')
    assert.equal(await result('退款入账').count(),0)
    await btn('清空筛选').click()
    await result('禅道退款入账').waitFor()
    await shot('catalog')
    assert.doesNotMatch(await reviewRow().innerText(),/AI 分析/)
    await result('退款入账').click()
    await btn('关联禅道').click()
    await panel().getByText('禅道退款入账',{exact:true}).click()
    await btn('确认关联').click()
    await btn('解除关联').waitFor()
    await shot('linked')
    // Another account still has the pre-link list. Its old external key now resolves to the SR.
    p=tester
    await result('禅道退款入账').click()
    await btn('查看研发需求').waitFor()
    assert.equal(await btn('解除关联').count(),0)
    await btn('关闭需求全景').click()
    p=dual
    assert.match(await panel().innerText(),/退款金额用例/)
    assert.match(await panel().innerText(),/退款联调设计/)
    await btn('返回列表').click()
    await result('退款入账').waitFor()
    assert.equal(await result('禅道退款入账').count(),0)
    await panel().getByLabel('需求来源').selectOption('linked')
    await result('退款入账').click()
    await btn('解除关联').click()
    await btn('确认解除').click()
    await btn('关联禅道').waitFor()
    await btn('返回列表').click()
    await btn('清空筛选').click()
    await result('禅道退款入账').waitFor()
    assert.equal(await result('另库同号需求').count(),0)
    await result('禅道退款入账').click()
    await panel().getByRole('button',{name:/退款金额用例/}).click()
    await p.locator('.case-editor:visible').getByText(/编辑用例 #/).waitFor()
    // Shared PRD navigation selects its library. Opening the same-numbered SR there
    // must not show the first library's case or previous link data.
    await p.goto(origin+'/?prd=2&lib=2')
    await p.locator('.fw-panel:visible').first().waitFor()
    await p.getByRole('button',{name:'KASI ONE 首页'}).click()
    await p.locator('.sp-entry').click()
    await result('另库同号需求').waitFor()
    assert.equal(await result('禅道退款入账').count(),0)
    await result('另库同号需求').click()
    await panel().getByText(/独立记录/).waitFor()
    assert.doesNotMatch(await panel().innerText(),/退款金额用例|退款联调设计/)
    await btn('关闭需求全景').click()
    p=tester
    await p.locator('.sp-entry').click()
    await result('退款入账').click()
    await btn('查看研发需求').waitFor()
    assert.equal(await btn('关联禅道').count(),0)
    await btn('关闭需求全景').click()
    await enter('查看需求 #130 的验收依据')
    await panel().getByRole('checkbox',{name:/订单编号一致/}).check()
    await panel().getByRole('checkbox',{name:/重复请求无新增/}).check()
    await panel().getByLabel('核验方式').selectOption({label:'人工核验'})
    await panel().getByLabel('人工记录编号').fill('UAT-123')
    assert.ok(await btn('登记验收依据').isDisabled())
    await panel().getByLabel('实际验证结果').fill('两次返回同一编号')
    await btn('登记验收依据').click()
    await btn('确认登记').click()
    await panel().getByText('有效依据 2 / 2',{exact:true}).waitFor()
    await btn('刷新').click()
    await panel().getByText('有效依据 2 / 2',{exact:true}).waitFor()
    assert.equal(await panel().getByText(/人工核验 · UAT-123/).count(),2)
    await p.setViewportSize({width:390,height:844})
    assert.ok(await panel().evaluate(el=>el.scrollWidth<=el.clientWidth+2))
    await panel().getByLabel('关闭需求全景').click()
    await enter('查看需求 #124 的验收依据')
    await btn('打开小卡任务').waitFor()
    assert.match(await panel().innerText(),/本轮小卡任务/)
    await btn('打开小卡任务').click()
    await p.getByText('请核对本轮采纳记录',{exact:false}).first().waitFor()
    assert.deepEqual(errors,[])
    console.log('PASS V2.4 PRD comparison, acceptance evidence, team scope, unified catalog, explicit link/unlink, request, assignee inbox, reply, refresh and real delivery link')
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
