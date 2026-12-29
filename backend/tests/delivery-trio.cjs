// Upgrade a released product with a dedicated QA user. Admin only prepares fixtures and team roles.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kasi-delivery-'));
  const env = {
    ...process.env,
    TMPDIR: tmp,
    KASIQA_TEST_MODE: '1',
    KASIQA_TEST_USER: 'qa_lead',
    KASIQA_TEST_PASSWORD: 'qa_fixture_123',
  };
  delete env.DATABASE_URL;

  const proc = require('node:child_process').spawn(process.env.KASI_PYTHON || 'python3', ['-c', `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import Base, engine

require_test_database(str(engine.url))
Base.metadata.create_all(engine)

sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`], { cwd: path.join(__dirname, '..'), stdio: ['ignore', 'pipe', 'inherit'], env });

  let browser;
  try {
    const stream = require('node:readline').createInterface({ input: proc.stdout });
    const [port] = await once(stream, 'line', { signal: AbortSignal.timeout(20000) });
    assert.ok(Number(port));
    const origin = 'http://127.0.0.1:' + port;

    browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_EXECUTABLE });
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const errors = [];
    page.setDefaultTimeout(8000);
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('response', r => { if (r.status() >= 400) errors.push(r.status() + ' ' + r.url()); });

    // Fixture administration is isolated from the three independent browser contexts.
    const login = await page.request.post(origin + '/api/auth/login', {
      data: { username: 'qa_lead', password: 'qa_fixture_123' },
    });
    const { token } = await login.json();
    const authHeaders = { Authorization: 'Bearer ' + token };

    const req=async (url,data)=>{
      const response=await page.request[data?'post':'get'](origin+'/api/'+url,{headers:authHeaders,data})
      const value=await response.json()
      assert.ok(response.ok(),JSON.stringify(value))
      return value
    }
    const product='订单管理', moduleName='门票退单管理'
    const day=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
    const create=(username,display_name,job)=>req('users',{username,display_name,role:'member',jobs:[job],password:'fixture_'+username+'_123'})
    const pm=await create('pm','产品经理','PM'),dev=await create('dev','研发工程师','DEV')
    const qa=await create('qa','测试工程师','QA')
    // Older delivery records can precede a daily product workspace for the very same product.
    const {record:legacy}=await req('delivery',{op:'project_create',product,title:'双人流程演练',
      pm:pm.id,lead:dev.id,release:pm.id,modules:[moduleName],qa_map:{[moduleName]:qa.id},
      roles:{[pm.id]:['产品','发版'],[dev.id]:['研发负责人','后端'],[qa.id]:['测试']}})
    assert.equal(legacy.kind,'delivery')
    await req('delivery',{op:'version_create',project_id:legacy.id,revision:legacy.revision,
      title:'V0.2-drill',date:day,goal:'旧项目同号版本，保持计划中'})
    const original=await req('delivery?project_id='+legacy.id)
    const {record:team}=await req('delivery',{op:'product_create',product,from_catalog:true,pm:pm.id,lead:dev.id,pair_lane:'后端'})
    assert.equal(team.kind,'product')
    assert.ok(team.modules.includes(moduleName))
    assert.equal(team.qa_map[moduleName],pm.id)
    const button=(p,name)=>p.getByRole('button',{name,exact:true})
    const productCard=p=>p.locator('.rdp-card').filter({has:p.getByRole('heading',{name:product,exact:true})})
    const capture=async (p,title)=>{
      if(!process.env.KASI_SHOTS)return
      await p.locator('.el-message:visible').first().waitFor({state:'hidden'})
      await p.screenshot({path:path.join(process.env.KASI_SHOTS,title+'.png'),animations:'disabled'})
    }
    const actor=async user=>{
      const p=await browser.newPage({viewport:{width:1440,height:960}})
      p.setDefaultTimeout(9000)
      p.on('pageerror',e=>errors.push(e.message))
      p.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url().split('?')[0])})
      await p.goto(origin)
      await p.getByPlaceholder('用户名').fill(user.username)
      await p.getByPlaceholder('密码',{exact:true}).fill('fixture_'+user.username+'_123')
      const response=p.waitForResponse(r=>r.url().endsWith('/api/auth/login'))
      await p.locator('.login-card button[type=submit]').click()
      const auth=await (await response).json()
      assert.equal(auth.user.role,'member')
      const headers={Authorization:'Bearer '+auth.token}
      const snapshot=async()=>await (await p.request.get(origin+'/api/delivery?project_id='+team.id,{headers})).json()
      const state=await snapshot()
      assert.equal(state.me,user.id)
      assert.equal(state.project.id,team.id)
      assert.equal(state.can_qa,user.id===qa.id)
      assert.ok(!state.admin)
      await button(p,'研发管理').click()
      await button(p,'我的产品').waitFor()
      const card=productCard(p)
      await card.waitFor()
      assert.equal(await button(card,'规划版本').count(),user.id===pm.id?1:0)
      assert.equal(await button(p,'进入项目').count(),0)
      await button(card,'进入产品').click()
      await p.locator('.rd-nav').waitFor()
      await p.locator('.rd-head h2').getByText('产品概览',{exact:true}).waitFor()
      assert.equal(await button(p.locator('.rd-nav'),'测试用例库').count(),user.id===qa.id?1:0)
      const nav=async label=>{
        const fresh=p.waitForResponse(r=>r.url().includes('/api/delivery?'))
        await button(p.locator('.rd-head'),'刷新').click()
        await fresh
        await button(p.locator('.rd-nav'),label).click()
        await p.locator('.rd-head h2').getByText(label,{exact:true}).waitFor()
      }
      const deny=async (op,values,status=403)=>{
        const before=await snapshot()
        const res=await p.request.post(origin+'/api/delivery',{headers,data:{
          op,project_id:team.id,revision:before.project.revision,...values}})
        assert.equal(res.status(),status,op)
        const after=await snapshot()
        assert.equal(before.project.revision,after.project.revision)
        assert.equal(before.events.length,after.events.length)
        console.log(user.username,op,'rejected',status)
      }
      const form=async (label,fields={},root=p,check=null)=>{
        console.log(user.username,label)
        if(typeof label==='string')await button(root,label).click()
        else await label.click()
        const dlg=p.locator('.rdw-dialog:visible,.rdb-dialog:visible')
        await dlg.waitFor()
        if(check)await check(dlg)
        for(const [field,value] of Object.entries(fields)){
          const input=dlg.getByLabel(field).first()
          if(typeof value==='object')await input.selectOption(value)
          else await input.fill(value)
        }
        if(label==='提交迭代 Bug' && process.env.KASI_SHOTS){
          await dlg.getByLabel('预期结果').blur()
          // Show the linked requirement, developer and affected version together.
          await dlg.getByLabel('提出人').evaluate(el=>el.closest('label').scrollIntoView({block:'start'}))
          await capture(p,'三人迭代提单')
        }
        if(label==='发布版本'){
          const submit=dlg.locator('button[type=submit]')
          assert.ok(await submit.isDisabled())
          await dlg.getByLabel('我已核对本次范围').check()
          assert.ok(await submit.isDisabled())
          await dlg.getByLabel('例外理由').fill('历史回归缺少登记，上线前补验证')
        }
        if(label==='提交产品评审')await button(dlg,'跳过预检').click()
        const response=p.waitForResponse(r=>r.url().endsWith('/api/delivery')&&r.request().method()==='POST')
        await dlg.locator('button[type=submit]').click()
        const res=await response, out=await res.json()
        assert.equal(res.status(),200,JSON.stringify(out))
        assert.equal(out.project_id,team.id,'All workflow changes belong to the product')
        await dlg.waitFor({state:'hidden'})
        return out.record
      }
      const taskRow=type=>p.locator('.rdw tbody tr').filter({hasText:'【'+type+'】'})
      const log=(type,note)=>form('登记工时',{'本次投入':'1','预计剩余':'0','工作进展':note},taskRow(type))
      return {p,nav,snapshot,deny,form,taskRow,log,id:user.id,headers}
    }
    const P=await actor(pm), D=await actor(dev)
    // Connect a live plan before completion. Manage case results as the actual QA user.
    async function trackRegression(T,v,story,testTask) {
      const example=await req('cases',{library_id:1,product,module_name:moduleName,menu_l1:'退票',
        title:'退票后余额',priority:1,version:v.title,precondition:'已支付',
        steps:[{step:'部分退款',expected:'正确扣减可退余额'}]})
      const plan=await req('test-plans',{library_id:1,product,version:v.title,name:'余额回归',
        case_ids:[example.id],default_assignee:qa.username})
      const result=async exec_status=>{
        const res=await T.p.request.put(origin+'/api/test-plans/'+plan.id+'/cases/'+example.id+'/execute',
          {headers:T.headers,data:{exec_status,actual_result:exec_status==='failed'?'余额未更新':'余额正确'}})
        assert.ok(res.ok(),await res.text())
      }
      await result('failed')
      await T.nav('测试总览')
      await button(T.p,'跟踪计划').click()
      await T.p.getByLabel('选择跟踪计划').selectOption(String(plan.id))
      await button(T.p,'保存跟踪').click()
      await T.p.locator('.rdt-dialog').waitFor({state:'hidden'})
      await button(T.p,'有失败').click()
      await T.p.locator('.rd-trace tbody').getByText('跟踪中').waitFor()
      const tracked=await T.snapshot()
      assert.equal(tracked.tasks.find(x=>x.id===testTask.id).tracking_plan_id,plan.id)
      assert.equal(tracked.stories.find(x=>x.id===story.id).plan_id,0)
      await capture(T.p,'测试总览-失败定位')
      await T.deny('task_finish',{id:testTask.id,result:'应拦截'},422)
      await result('passed')
      await T.nav('需求跟踪矩阵')
      await T.p.locator('.rd-trace').getByText('1 / 1 通过').waitFor()
      await capture(T.p,'需求跟踪矩阵-复测')
      await T.nav('任务与测试')
      return plan.id
    }
    const advance=async (title,T)=>{
      const upgrade=T.id===qa.id
      const goal=upgrade?'显示剩余可退金额':'显示已退金额'
      if(upgrade){
        await button(P.p,'返回研发管理').click()
        await button(P.p,'我的产品').click()
        await productCard(P.p).getByText('V0.1-drill',{exact:true}).waitFor()
      }else await P.nav('产品概览')
      const v=await P.form('规划版本',{'版本号':title,'目标发布日期':day,'版本目标':goal},
        upgrade?productCard(P.p):P.p)
      const it=await P.form('添加迭代',{'迭代名称':title+' 退款查询','迭代目标':goal,'开始日期':day})
      await P.form('启动迭代')
      await P.nav('需求与工单')
      const req=await P.form(P.p.getByRole('button',{name:/登记用户需求/}),{
        '标题':'订单售后 '+goal,'需求来源':'订单售后反馈','问题描述':'客服需核对订单退款','期望结果':goal})
      await P.form('产品评估',{'评估结论':{label:'通过'},'评估原因':'核对金额'})
      const story=await P.form('拆分研发需求',{'研发需求标题':goal,'所属模块':{label:moduleName},'验收标准':'部分退款精确到分','排入迭代':{value:String(it.id)}})
      await P.form('提交产品评审',{'产品需求文档':goal+'，同一流水只计一次'})
      await D.nav('研发需求')
      await D.form('产品评审',{'评审意见':'范围清楚'})
      await D.form('技术设计',{'技术设计方案':'按订单过滤并去重'})
      await D.form('技术评审',{'评审意见':'金额精确到分'})
      const devTask=await D.form('拆分任务',{'任务类型':{label:'后端'}})
      await D.nav('研发需求')
      const testTask=await D.form('拆分任务',{'任务类型':{label:'测试'}})
      const {tasks}=await D.snapshot()
      const acceptance=tasks.find(t=>t.story_id===story.id && t.type==='产品验收')
      assert.deepEqual([devTask.assignee,testTask.assignee,acceptance.assignee],[dev.id,T.id,pm.id])
      await D.nav('任务与测试')
      await D.log('后端','完成退款查询')
      await D.form('完成任务',{'完成结果':goal},D.taskRow('后端'))
      await T.nav('任务与测试')
      await T.log('测试','核对退款金额')
      if(upgrade)await iterationBug({v,it,story,devTask,testTask,acceptance},T)
      const expectedPlan=upgrade?await trackRegression(T,v,story,testTask):0
      await T.form('提交测试结果',{'实际测试结果':'退款金额与明细一致'},T.taskRow('测试'))
      assert.equal((await T.snapshot()).stories.find(x=>x.id===story.id).plan_id,expectedPlan)
      if(upgrade)await T.deny('task_log',{id:acceptance.id,hours:1,remaining:0,note:'测试不可代验收'})
      await P.nav('任务与测试')
      await P.log('产品验收','复核验收标准')
      await P.form('产品验收',{'验收意见':'金额与明细一致，通过'},P.taskRow('产品验收'))
      await D.nav('迭代与版本')
      await D.form('完成迭代',{'迭代复盘':'开发测试验收完成'})
      if(upgrade)await T.deny('version_release',{id:v.id,note:'不可代发'})
      await P.nav('迭代与版本')
      await P.form('发布版本',{'发布说明':'隔离库登记，不执行部署'})
      if(upgrade)await capture(P.p,'三人版本发布')
      const end=await P.snapshot()
      for (const [items,source] of [[end.requests,req],[end.stories,story],[end.versions,v]]) {
        assert.equal(items.find(x=>x.id===source.id).status,'已发布')
      }
      assert.equal(end.iterations.find(x=>x.id===it.id).status,'已完成')
      assert.deepEqual(end.tasks.filter(x=>x.story_id===story.id).map(t=>t.done_by),[dev.id,T.id,pm.id])
      assert.equal(end.versions.find(x=>x.id===v.id).done_by,pm.id)
      return end
    }

    async function iterationBug({v,it,story,devTask,testTask,acceptance},Q){
      await P.deny('task_finish',{id:testTask.id,result:'不能代测试提交结果'})
      const fields={
        '标题':'重复通知导致剩余金额错误','发生环境':{label:'UAT'},'对应开发任务':{value:String(devTask.id)},
        '公司':'示例客户','终端':'Web','影响范围':'订单查询','复现步骤':'实付 100 元，两次收到相同的 25 元退款通知',
        '实际结果':'剩余 50 元','预期结果':'剩余 75 元'
      }
      const bug=await Q.form('提交迭代 Bug',fields,Q.taskRow('测试'),async dlg=>{
        assert.equal(await dlg.getByLabel('Bug 分类').inputValue(),'迭代')
        assert.equal(await dlg.getByLabel('关联研发需求').inputValue(),String(story.id))
        assert.equal(await dlg.getByLabel('所属模块').inputValue(),moduleName)
        const version=dlg.getByLabel('影响版本')
        assert.equal(await version.inputValue(),v.title)
        assert.equal(await version.isEditable(),false)
      })
      assert.equal(bug.version_id,v.id)
      assert.deepEqual([bug.story_id,bug.task_id,bug.version,bug.reporter,bug.assignee,bug.status],
        [story.id,devTask.id,v.title,qa.id,dev.id,'待修复'])
      await Q.nav('任务与测试')
      assert.ok(await button(Q.taskRow('测试'),'提交测试结果').isDisabled())
      await Q.deny('task_finish',{id:testTask.id,result:'未关闭提前测试完成'},422)
      await P.deny('task_log',{id:acceptance.id,hours:1,remaining:0,note:'提前验收'},422)
      await D.deny('iteration_finish',{id:it.id,note:'提前复盘'},422)
      await P.deny('version_release',{id:v.id,note:'提前发布'},422)
      await P.deny('bug_fix',{id:bug.id,note:'代替开发修复'})
      const fix=async note=>{
        await D.nav('Bug 管理')
        const row=await D.form('提交修复',{'修复说明':note})
        assert.deepEqual([row.id,row.status,row.qa,row.assignee],[bug.id,'待测试',qa.id,qa.id])
      }
      await fix('去重退款通知')
      const verify={id:bug.id,stage:'待测试',environment:'UAT',passed:true,note:'通过'}
      await D.deny('bug_verify',verify)
      await P.deny('bug_verify',verify)
      await Q.deny('bug_verify',{...verify,environment:'测试'},422)
      await Q.deny('bug_verify',{...verify,passed:false},422)
      await Q.nav('Bug 管理')
      const reopened=await Q.form('测试验证',{'验证结论':{label:'不通过，退回原修复人'},'未通过原因':'重复流水仍扣减','脱敏证据':'订单 A 剩余 50 元'})
      assert.deepEqual([reopened.id,reopened.status,reopened.assignee,reopened.reopens],[bug.id,'待修复',dev.id,1])
      await Q.deny('task_finish',{id:testTask.id,result:'退回后提前完成'},422)
      await fix('先按订单过滤，再用退款流水号去重')
      await Q.nav('Bug 管理')
      const closed=await Q.form('测试验证',{'验证结论':{label:'通过'},'验证说明':'同一流水两次通知后剩余 75 元'})
      assert.deepEqual([closed.id,closed.status,closed.assignee,closed.reopens],[bug.id,'已关闭',0,1])
      assert.ok(closed.done_at)
      assert.equal(closed.failure_evidence,'订单 A 剩余 50 元')
      assert.equal(closed.fix_note,'先按订单过滤，再用退款流水号去重')
      await P.deny('task_log',{id:acceptance.id,hours:1,remaining:0,note:'仍须提交测试结果'},422)
      await Q.nav('任务与测试')
    }

    const first=await advance('V0.1-drill',P)
    await req('delivery',{...first.project,op:'project_update',project_id:team.id,
      roles:{...first.project.roles,[pm.id]:['产品','发版'],[qa.id]:['测试']},qa_map:{[moduleName]:qa.id}})
    const Q=await actor(qa)
    await Q.deny('version_create',{title:'V0.2-drill',date:day})
    const end=await advance('V0.2-drill',Q)
    assert.deepEqual(end.project.roles[pm.id],['产品','发版'])
    assert.deepEqual(end.project.roles[qa.id],['测试'])
    // Compare as admin to include any newly created project invisible to the three members.
    const after=await req('delivery?project_id='+legacy.id)
    assert.deepEqual(after.projects.filter(p=>p.kind==='delivery'),original.projects)
    assert.deepEqual(after.projects.filter(p=>p.kind==='product').map(p=>p.id),[team.id])
    for(const key of ['project','versions','iterations','requests','tickets','stories','tasks','bugs','logs','events']){
      assert.deepEqual(after[key],original[key],'Legacy delivery must remain unchanged: '+key)
    }
    const target=end.projects.find(p=>p.id===team.id)
    assert.equal(target.kind,'product')
    assert.equal(target.stats.current_version,'V0.2-drill')
    assert.equal(target.stats.bugs,0)
    await button(P.p,'返回研发管理').click()
    await productCard(P.p).getByText('V0.2-drill',{exact:true}).waitFor()
    assert.equal(end.versions.length,2)
    assert.equal(end.bugs.length,1)
    for(const kind of ['versions','iterations','requests','stories','tasks','logs','events']){
      assert.deepEqual(end[kind].slice(0,first[kind].length),first[kind],kind)
    }
    const history=end.events.filter(e=>e.target_id===end.bugs[0].id)
    assert.deepEqual(history.map(e=>e.creator),[qa.id,dev.id,qa.id,dev.id,qa.id])
    assert.deepEqual(history.map(e=>e.status),['待修复','待测试','待修复','待测试','已关闭'])
    const publicEvents=events=>events.map(e=>e.op==='task_track_plan'?{...e,note:''}:e)
    assert.equal(end.can_qa,false)
    assert.deepEqual(end.events,publicEvents(end.events))
    for(const actor of [D,Q]){
      const view=await actor.snapshot()
      for(const kind of ['versions','stories','tasks','bugs'])assert.deepEqual(view[kind],end[kind],kind)
      assert.deepEqual(publicEvents(view.events),end.events)
      const trackedEvents=view.events.filter(e=>e.op==='task_track_plan')
      assert.ok(trackedEvents.length>0)
      for(const event of trackedEvents)assert.equal(Boolean(event.note),view.can_qa)
    }
    assert.deepEqual(errors,[])
    console.log('PASS two releases, three independent member logins, QA reopen, regression, closure, PM acceptance and release')
  } finally {
    if(browser)await browser.close()
    proc.kill('SIGTERM')
    if(proc.exitCode===null)await Promise.race([once(proc,'exit'),new Promise(r=>setTimeout(r,1800))])
    fs.rmSync(tmp,{force:true,recursive:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
