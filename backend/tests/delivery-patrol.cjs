// Real app, isolated accounts, temporary database. No remote dependencies.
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
from app.services import delivery_patrol
# Keep the real scheduler, compress the interval in this isolated process.
delivery_patrol.INTERVAL = 2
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

    // Set up the fixture via a separate administrator session.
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
    const {record:project}=await req('delivery',{op:'project_create',product,title:'会员结算升级',
      pm:pm.id,lead:dev.id,release:pm.id,modules:[moduleName],project_status:'进行中',plan_end:'2020-01-01',
      roles:{[pm.id]:['产品','发版'],[dev.id]:['研发负责人','后端'],[qa.id]:['测试']}})
    const version=await req('delivery',{op:'version_create',project_id:project.id,revision:project.revision,
      title:'V2.3',date:day,goal:'结算及退款'})
    await req('delivery',{op:'iteration_create',project_id:project.id,revision:version.revision,
      title:'会员余额回归',version_id:version.record.id,start:day,end:day,goal:'完成验收'})
    await req('delivery',{op:'product_create',product,from_catalog:true,pm:pm.id,lead:dev.id,pair_lane:'后端'})
    const button=(area,name)=>area.getByRole('button',{name,exact:true})
    const head=page.locator('.rd-head'),nav=page.locator('.rd-nav')
    const visit=async label=>{await button(nav,label).click();await head.getByText(label,{exact:true}).waitFor()}
    const shot=async name=>{
      if(!process.env.KASI_SHOTS)return
      await page.locator('.el-message:visible').first().waitFor({state:'hidden'})
      await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'})
    }
    const scheduled=async()=> (await req('delivery?overview=true')).patrol.last_auto_at
    for(let n=0;n<40 && !(await scheduled());n++)await new Promise(r=>setTimeout(r,150))
    assert.ok(await scheduled(),'server must check new teams without a browser before login')
    await page.goto(origin)
    await page.getByPlaceholder('用户名').fill(pm.username)
    await page.getByPlaceholder('密码',{exact:true}).fill('fixture_pm_123')
    await page.locator('.login-card button[type=submit]').click()
    const inbox=page.locator('.wr-patrol:visible, .nw-list:visible')
    await inbox.getByText(/发布安排/).first().waitFor()
    await shot('工作台-巡检待办')
    await inbox.getByText(/发布安排/).first().click()
    const patrol=page.locator('.rd-inspect')
    await patrol.waitFor()
    assert.equal(await patrol.locator('.rdi-active').count(),1)
    assert.match(await patrol.locator('.rdi-active').innerText(),/V2.3/)
    await shot('数字员工巡检')
    await button(patrol.locator('.rdi-active'),'查看风险').click()
    const risk=page.locator('.rd-risk')
    await risk.getByText('迭代未完成',{exact:true}).waitFor()
    assert.match(await risk.innerText(),/无研发需求/)
    await shot('版本发布风险评估')
    await risk.getByText(/#\d+ 会员余额回归/).first().click()
    await page.locator('.rd-drawer:visible').getByText('事项详情').waitFor()
    await page.keyboard.press('Escape')
    await page.locator('.rd-drawer:visible').waitFor({state:'hidden'})
    await visit('迭代与版本')
    await button(page.locator('.rdw-version'),'风险评估').first().click()
    await risk.waitFor()
    await button(head,'返回研发管理').click()
    await button(page,'跨项目研发大盘').click()
    const dash=page.locator('.rdov')
    await dash.getByText('会员结算升级',{exact:true}).first().waitFor()
    const run=page.waitForResponse(r=>r.url().endsWith('/patrol/run'))
    await button(dash,'立即巡检').click()
    assert.equal((await run).status(),200)
    await dash.getByText(/上次自动巡检/).first().waitFor()
    await shot('研发大盘-实际联调')
    assert.equal(await button(dash,'去决策').count(),2)
    await dash.locator('article').filter({hasText:'发布安排'}).getByText('去决策').click()
    await patrol.waitFor()
    await page.setViewportSize({width:390,height:844})
    for(const label of ['发布风险评估','数字员工巡检']){
      await visit(label)
      assert.ok(await page.locator('.rd-main').evaluate(x=>x.scrollWidth<=x.clientWidth+1),label)
      await shot(label+'-手机')
    }
    await page.setViewportSize({width:1440,height:960})
    const drawer=page.locator('.rd-drawer:visible')
    await page.getByRole('button',{name:/我的待办 ·/}).click()
    await drawer.getByText(/发布安排/).first().click()
    await button(patrol.locator('.rdi-active'),'记录决策').click()
    const dialog=page.getByRole('dialog',{name:'记录决策'})
    await dialog.getByLabel('处理方案').selectOption('暂缓发布')
    assert.equal(await button(dialog,'确认记录').isDisabled(),true)
    await dialog.getByLabel('决策说明').fill('先完成余额回归，验收通过后再安排发布时间。')
    await shot('记录决策')
    await button(dialog,'确认记录').click()
    await dialog.waitFor({state:'hidden'})
    await patrol.getByText('已决策',{exact:true}).first().waitFor()
    const follow=patrol.locator('.rdi-followup').filter({hasText:'V2.3'})
    await button(follow,'预览协作').click()
    const preview=page.getByRole('dialog',{name:'核对巡检协作'})
    await preview.getByText(/安排研发需求/).first().waitFor()
    assert.equal((await req('home/collaboration')).flows.length,0)
    // A real background inspection can land between reading a preview and confirming it.
    await req('delivery/patrol/run',{project_id:project.id})
    const linking=page.waitForResponse(r=>r.url().endsWith('/patrol/link'))
    await button(preview,'确认启动').click()
    const linkedResponse=await linking
    assert.ok(linkedResponse.ok(),await linkedResponse.text())
    await preview.waitFor({state:'hidden'})
    await button(follow,'查看协作').click()
    const center=page.getByRole('dialog',{name:'任务协作'})
    await center.getByText(/安排研发需求/).first().waitFor()
    await center.getByRole('button',{name:'关闭任务协作'}).click()
    await page.setViewportSize({width:390,height:844})
    assert.ok(await page.locator('.rd-main').evaluate(x=>x.scrollWidth<=x.clientWidth+1))
    await page.setViewportSize({width:1440,height:960})
    const linked=(await req('delivery?project_id='+project.id)).patrol.projects[0].followups[0]
    assert.equal(linked.stage,'已决策')
    assert.equal(linked.flow_id,(await req('home/collaboration')).flows[0].id)
    await patrol.locator('article').filter({hasText:'交付延期'}).first().getByText('明天提醒').click()
    await patrol.getByText('已暂缓',{exact:true}).first().waitFor()
    await button(head,'刷新').click()
    await patrol.locator('summary').filter({hasText:'处理记录'}).click()
    await patrol.getByText(/先完成余额回归/).first().waitFor()
    await shot('巡检处理记录')
    const after=await req('delivery?project_id='+project.id)
    assert.equal(after.patrol.projects[0].history.length,2)
    assert.equal(after.versions[0].status,'计划中')
    assert.equal(after.project.project_status,'进行中')
    // Even when a project returns to exactly the original situation between
    // scans, the decision for the prior incident must no longer hide it.
    const update=async (status,revision)=>req('delivery',{op:'project_update',project_id:project.id,
      title:project.title,product,pm:pm.id,lead:dev.id,release:pm.id,roles:project.roles,
      modules:project.modules,project_status:status,revision})
    const closed=await update('已关闭',after.project.revision)
    assert.equal((await req('delivery?project_id='+project.id)).patrol.projects[0].findings.length,0)
    await update('进行中',closed.revision)
    const reopened=(await req('delivery?project_id='+project.id)).patrol.projects[0]
    assert.equal(reopened.findings.filter(f=>f.status==='待决策').length,2)
    assert.equal(reopened.history.length,2)
    await page.reload()
    await inbox.getByText(/交付延期/).first().waitFor()
    await inbox.getByText(/发布安排/).first().waitFor()
    await update('已关闭',(await req('delivery?project_id='+project.id)).project.revision)
    await page.reload()
    await button(page,'研发管理').click()
    await button(page,'跨项目研发大盘').click()
    await dash.getByText(/当前范围暂无需要你决策的问题/).waitFor()
    assert.equal(await button(dash,'去决策').count(),0)
    assert.deepEqual(errors,[])
    console.log('PASS auto inspection → work report → release risks → decision and snooze → project closure and reopening')
  } finally {
    if(browser)await browser.close()
    proc.kill('SIGTERM')
    if(proc.exitCode===null)await Promise.race([once(proc,'exit'),new Promise(r=>setTimeout(r,1800))])
    fs.rmSync(tmp,{force:true,recursive:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
