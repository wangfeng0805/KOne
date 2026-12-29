// Full two-person handoff in an isolated database. Admin only provisions the team.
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
    page.on('response', r => { if (r.status() >= 400 && r.status()!==409) errors.push(r.status() + ' ' + r.url()); });

    // Seed an isolated user to exercise project membership.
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
    const product='订单管理', project='双人流程演练'
    const day=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
    const create=(username,display_name,job)=>req('users',{username,display_name,role:'member',jobs:[job],password:'fixture_'+username+'_123'})
    const pm=await create('pm','产品经理','PM'),dev=await create('dev','研发工程师','DEV')
    const {record:team}=await req('delivery',{op:'project_create',product,title:project,pm:pm.id,lead:dev.id,release:pm.id,
      roles:{[pm.id]:['产品','测试','发版'],[dev.id]:['研发负责人','后端']},modules:['退款'],qa_map:{退款:pm.id}})
    const button=(p,name)=>p.getByRole('button',{name,exact:true})
    // Check the opt-in template on another product without affecting the PM's own first version.
    await page.addInitScript(t=>localStorage.setItem('tc_token',t),token)
    await page.goto(origin)
    await button(page,'研发管理').click()
    await button(page,'新建产品').click()
    const entry=page.locator('.rdp-create')
    const picker=entry.getByRole('combobox',{name:'所属产品',exact:true})
    await picker.selectOption('停车管理')
    const pair=entry.getByRole('checkbox',{name:'两人协作'})
    await pair.check()
    const submit=button(entry,'创建产品')
    assert.ok(await submit.isDisabled())
    await entry.getByLabel('产品负责人').selectOption(String(pm.id))
    await entry.getByLabel('研发负责人').selectOption(String(dev.id))
    await entry.getByLabel('开发岗位').selectOption('前端C')
    if(process.env.KASI_SHOTS){
      await entry.getByLabel('开发岗位').blur()
      await page.screenshot({path:path.join(process.env.KASI_SHOTS,'两人协作.png'),animations:'disabled'})
    }
    await submit.click()
    await entry.waitFor({state:'hidden'})
    await button(page,'规划版本').click()
    const version=page.locator('.rdw-dialog:visible')
    await version.getByLabel('版本号').fill('V1')
    await version.getByLabel('目标发布日期').fill(day)
    await version.locator('button[type=submit]').click()
    await version.waitFor({state:'hidden'})
    const first=(await req('delivery')).projects.find(t=>t.product==='停车管理')
    const firstData=await req('delivery?project_id='+first.id)
    assert.deepEqual(firstData.project.roles[pm.id],['产品','测试','发版'])
    assert.deepEqual(firstData.project.roles[dev.id],['研发负责人','前端C'])
    assert.equal(firstData.versions[0].assignee,pm.id)
    await page.close()
    let conflicts=0
    const actor=async user=>{
      const p=await browser.newPage({viewport:{width:1440,height:960}})
      p.setDefaultTimeout(4800)
      p.on('pageerror',e=>errors.push(e.message))
      p.on('response',r=>{if(r.status()===409)conflicts++;else if(r.status()>=400)errors.push(r.status()+' '+r.url().split('?')[0])})
      await p.goto(origin)
      await p.getByPlaceholder('用户名').fill(user.username)
      await p.getByPlaceholder('密码',{exact:true}).fill('fixture_'+user.username+'_123')
      const response=p.waitForResponse(r=>r.url().endsWith('/api/auth/login'))
      await p.locator('.login-card button[type=submit]').click()
      const auth=await (await response).json()
      assert.equal(auth.user.role,'member')
      const headers={Authorization:'Bearer '+auth.token}
      const snapshot=async()=>await (await p.request.get(origin+'/api/delivery',{headers})).json()
      const state=await snapshot()
      assert.equal(state.me,user.id)
      assert.equal(state.project.id,team.id)
      assert.ok(!state.can_qa && !state.admin)
      await button(p,'研发管理').click()
      await button(p,'我的产品').waitFor()
      assert.equal(await button(p,'新建产品').count(),0)
      await button(p,'进入产品').click()
      await p.locator('.rd-nav').waitFor()
      assert.equal(await button(p,'测试用例库').count(),0)
      if (user.id===pm.id) {
        await button(p,'产品知识库').click()
        await button(p,'查看我的全部 PRD').waitFor()
        await p.locator('.knowledge-inner').getByText('停车管理',{exact:true}).waitFor()
        await button(p,'研发管理').click()
      } else {
        assert.equal(await button(p,'产品知识库').count(),0)
        await button(p,'返回研发管理').click()
      }
      await button(p,'项目交付').click()
      await button(p,'进入项目').click()
      await p.locator('.rd-nav').waitFor()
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
      const form=async (label,fields={},root=p)=>{
        console.log(user.username,label)
        if(typeof label==='string')await button(root,label).click()
        else await label.click()
        const dlg=p.locator('.rdw-dialog:visible')
        await dlg.waitFor()
        for(const [field,value] of Object.entries(fields)){
          const input=dlg.getByLabel(field).first()
          if(typeof value==='object')await input.selectOption(value)
          else await input.fill(value)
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
        await dlg.waitFor({state:'hidden'})
        return out.record
      }
      const taskRow=type=>p.locator('.rdw tbody tr').filter({hasText:'【'+type+'】'})
      const log=(type,note)=>form('登记工时',{'本次投入':'1','预计剩余':'0','工作进展':note},taskRow(type))
      const write=async change=>{
        const data={...change,project_id:team.id,revision:(await snapshot()).project.revision}
        const res=await p.request.post(origin+'/api/delivery',{headers,data})
        assert.equal(res.status(),200)
      }
      return {p,nav,snapshot,deny,form,taskRow,log,write}
    }
    const P=await actor(pm), D=await actor(dev)
    await D.deny('version_create',{title:'wrong',date:day})
    const v=await P.form('规划版本',{'版本号':'V0.1-drill','目标发布日期':day,'版本目标':'退款进度查询'})
    const i=await P.form('添加迭代',{'迭代名称':'退款查询','迭代目标':'覆盖部分退款','开始日期':day})
    await P.form('启动迭代')
    await P.nav('需求与工单')
    const u=await P.form(P.p.getByRole('button',{name:/登记用户需求/}),{
      '标题':'查看订单退款进度','客户 / 项目':project,'问题描述':'售后需查询退款状态和已退金额','期望结果':'支持部分退款'})
    // A concurrent comment must not erase work in the PM's dialog or auto-submit it.
    await button(P.p,'产品评估').click()
    const dialog=P.p.locator('.rdw-dialog:visible')
    await dialog.getByLabel('评估结论').selectOption({label:'通过'})
    await dialog.getByLabel('评估原因').fill('减少重复咨询')
    await D.write({op:'comment',id:v.id,note:'核对目标日期'})
    const post=()=>P.p.waitForResponse(r=>r.url().endsWith('/api/delivery')&&r.request().method()==='POST')
    const conflict=post(), reload=P.p.waitForResponse(r=>r.url().includes('/api/delivery?'))
    await dialog.locator('button[type=submit]').click()
    assert.equal((await conflict).status(),409)
    await reload
    await dialog.getByText(/已保留/).waitFor()
    assert.equal(await dialog.getByLabel('评估原因').inputValue(),'减少重复咨询')
    assert.equal((await D.snapshot()).requests[0].status,'待评估')
    const revised='金额精确到分'
    await P.write({...u,op:'request_edit',expected:revised})
    const sameRecord=post()
    await dialog.locator('button[type=submit]').click()
    assert.equal((await sameRecord).status(),409)
    await dialog.getByText(/记录已更新/).waitFor()
    assert.ok(await dialog.locator('button[type=submit]').isDisabled())
    assert.equal(await dialog.getByLabel('评估原因').inputValue(),'减少重复咨询')
    await button(dialog,'取消').click()
    await dialog.waitFor({state:'hidden'})
    assert.equal(conflicts,2)
    assert.equal((await P.snapshot()).requests[0].expected,revised)
    await P.form('产品评估',{'评估结论':{label:'通过'},'评估原因':'确认金额精度后通过'})
    const story=await P.form('拆分研发需求',{'研发需求标题':'查询退款状态','验收标准':'部分退款显示精确金额','排入迭代':{value:String(i.id)}})
    await P.form('提交产品评审',{'产品需求文档':'按订单号展示退款状态和金额'})
    await P.deny('story_review',{id:story.id,passed:true,note:'不可代审'})
    // Returning to the developer tab picks up the PM's hand-off before the periodic refresh.
    const refresh=D.p.waitForResponse(r=>r.url().includes('/api/delivery?'))
    await D.p.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
    assert.equal((await (await refresh).json()).stories[0].id,story.id)
    await button(D.p.locator('.rd-nav'),'研发需求').click()
    await D.form('产品评审',{'评审意见':'范围清楚'})
    await D.form('技术设计',{'技术设计方案':'按订单汇总成功退款金额，金额使用分'})
    await D.form('技术评审',{'评审意见':'按成功流水去重汇总'})
    const devTask=await D.form('拆分任务',{'任务类型':{label:'后端'}})
    await D.nav('研发需求')
    const qa=await D.form('拆分任务',{'任务类型':{label:'测试'}})
    const state=await D.snapshot(), accept=state.tasks.find(t=>t.type==='产品验收')
    assert.deepEqual([devTask.assignee,qa.assignee,accept.assignee],[dev.id,pm.id,pm.id])
    const logFields={hours:1,remaining:0,note:'提前登记'}
    await P.deny('task_log',{...logFields,id:qa.id},422)
    await P.deny('task_log',{...logFields,id:devTask.id})
    await P.deny('version_release',{id:v.id,note:'提前发布'},422)
    await D.nav('任务与测试')
    await D.log('后端','完成退款汇总')
    await D.form('完成任务',{'完成结果':'按订单去重'},D.taskRow('后端'))
    await P.nav('任务与测试')
    await P.deny('task_log',{...logFields,id:accept.id},422)
    await P.log('测试','核对 0、部分、全部退款')
    await P.form('提交测试结果',{'实际测试结果':'金额和状态均符合预期'},P.taskRow('测试'))
    await P.form('退回开发',{'退回的开发任务':{value:String(devTask.id)},'退回原因':'重复退款通知需要去重'},P.taskRow('产品验收'))
    const reopened=await P.snapshot()
    assert.ok(reopened.tasks.every(t=>t.status==='未开始'&&!t.done_by))
    await P.deny('task_log',{...logFields,id:qa.id},422)
    await D.nav('任务与测试')
    await D.log('后端','修复重复通知')
    await D.form('完成任务',{'完成结果':'按退款流水号去重'},D.taskRow('后端'))
    await P.nav('任务与测试')
    await P.log('测试','回归重复退款通知')
    await P.form('提交测试结果',{'实际测试结果':'同一流水只计一次'},P.taskRow('测试'))
    await P.log('产品验收','复核业务规则')
    await P.form('产品验收',{'验收意见':'按订单号查看退款金额，验收通过'},P.taskRow('产品验收'))
    await D.nav('迭代与版本')
    await D.form('完成迭代',{'迭代复盘':'开发测试验收均完成'})
    await D.deny('version_release',{id:v.id,note:'越权发布'})
    await P.nav('迭代与版本')
    await P.form('发布版本',{'发布说明':'本地演练，无实际部署'})
    for (const who of [P,D]){
      const end=await who.snapshot()
      assert.deepEqual([end.requests[0],end.stories[0],end.versions[0]].map(x=>x.status),Array(3).fill('已发布'))
      assert.equal(end.iterations[0].status,'已完成')
      assert.deepEqual(end.tasks.map(t=>t.done_by),[dev.id,pm.id,pm.id])
      assert.equal(end.versions[0].done_by,pm.id)
      assert.equal(end.requests[0].id,u.id)
      assert.equal(end.logs.length,5)
      assert.deepEqual(new Set(end.events.filter(e=>e.op==='task_return').map(e=>e.target_id)),
        new Set([story.id,devTask.id,qa.id,accept.id]))
      assert.ok(end.events.every(e=>[pm.id,dev.id].includes(e.creator)))
    }
    assert.deepEqual(errors,[])
    console.log('PASS two member logins, isolated delivery from version to release, role and state gates')
  } finally {
    if(browser)await browser.close()
    proc.kill('SIGTERM')
    if(proc.exitCode===null)await Promise.race([once(proc,'exit'),new Promise(r=>setTimeout(r,1800))])
    fs.rmSync(tmp,{force:true,recursive:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
