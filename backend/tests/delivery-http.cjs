// Full workbench using temporary data, project creation, product assessment and concurrent updates.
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
from datetime import datetime, timedelta
from app.main import app
from app.config import require_test_database
from app.db import Base, engine, SessionLocal
from app.models import Library, TestCase, UserRequirement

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
    const reviewer=await req('users',{username:'rd_qa',display_name:'合成测试员',password:'test_only_123',role:'member',jobs:['QA']})
    const button=(s)=>page.getByRole('button',{name:s,exact:true})
    const nav=label=>page.locator('.rd-nav').getByText(label,{exact:true}).click()
    const shots=async title=>{if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,title+'.png'),animations:'disabled'})}
    await page.addInitScript(t=>localStorage.setItem('tc_token',t),token)
    await page.goto(origin)
    await button('研发管理').click()
    const productPicker=page.getByRole('combobox',{name:'所属产品',exact:true})
    const home=()=>button('返回研发管理').click()
    const confirm=async()=>{
      const modal=page.locator('.rdw-dialog:visible')
      await modal.locator('button[type=submit]').click()
      await modal.waitFor({state:'hidden'})
    }
    const plan=async (name,date)=>{
      const modal=page.locator('.rdw-dialog:visible')
      await modal.getByLabel('版本号').fill(name)
      await modal.getByLabel('目标发布日期').fill(date)
      await confirm()
      await page.locator('.rdw-version').getByText(name,{exact:true}).first().waitFor()
    }
    const overviewPages=['执行总览','需求跟踪矩阵','测试总览']
    const checkWidth=async label=>{
      for(const selector of ['.rd-hub','.rd-main']){
        const excess=await page.locator(selector).evaluate(x=>x.scrollWidth-x.clientWidth)
        assert.ok(excess<3,label+' '+selector+' overflow '+excess)
      }
    }
    const productCards=page.locator('.rdp-card')
    const parking=productCards.filter({hasText:'停车管理'})
    await button('新建产品').waitFor()
    await shots('empty')
    await button('新建产品').click()
    await productPicker.selectOption('停车管理')
    await button('创建产品').click()
    await nav('产品团队')
    await button('编辑团队').click()
    await button('保存团队').click()
    await page.locator('.rd-dialog:visible').waitFor({state:'hidden'})
    const created=(await req('delivery')).project
    assert.equal(created.kind,'product')
    assert.equal((await req('delivery')).versions.length,0)
    await home()
    await parking.getByRole('button',{name:'新建迭代'}).click()
    const form=page.locator('.rdw-dialog:visible')
    assert.equal(await form.getByLabel('关联版本').inputValue(),'0')
    await form.getByLabel('迭代名称').fill('出入场体验')
    await form.getByLabel('迭代目标').fill('减少用户等待时间')
    await form.getByLabel('开始日期').fill('2026-12-25')
    await form.getByLabel('结束日期').fill('2027-01-01')
    await confirm()
    await button('启动迭代').click()
    await confirm()
    await page.locator('.rdw-sprint').getByText('进行中').waitFor()
    assert.equal((await req('delivery')).iterations[0].version_id,0)
    await home()
    await parking.getByText('出入场体验',{exact:true}).first().waitFor()
    await parking.getByRole('button',{name:'规划版本'}).click()
    await plan('V1.0','2027-01-01')
    await button('关联版本').click()
    await form.getByLabel('关联版本').selectOption({index:1})
    await confirm()
    assert.equal((await req('delivery')).iterations[0].version_id,(await req('delivery')).versions[0].id)
    await nav('产品概览')
    await button('规划版本').click()
    await plan('V1.1','2027-02-01')
    await home()
    await button('迭代看板').click()
    await button('出入场体验').click()
    await page.locator('.rd-head h2').getByText('协同看板').waitFor()
    await home()
    await button('版本发布').click()
    await button('V1.0').click()
    await page.locator('.rdw-version.rdw-target').waitFor()
    await home()
    assert.equal(await button('版本发布').getAttribute('aria-current'),'page')
    await button('团队管理').click()
    await button('查看团队').click()
    await page.locator('.rd-head h2').getByText('产品团队').waitFor()
    await home()
    await button('项目交付').click()
    await button('新建交付项目').click()
    await productPicker.selectOption('停车管理')
    await page.getByPlaceholder('例如，检票体验升级').fill('独立团队')
    await page.getByLabel('客户名称').fill('示例场馆')
    const projectStatus=page.getByLabel('项目状态',{exact:true})
    const plannedStart=page.getByLabel('计划开始',{exact:true})
    const plannedEnd=page.getByLabel('计划结束',{exact:true})
    const relativeDay=days=>new Date(Date.now()+(days*24+8)*3600000).toISOString().slice(0,10)
    const from=relativeDay(-30),until=relativeDay(-3)
    assert.equal(await projectStatus.inputValue(),'未开始')
    await projectStatus.selectOption('进行中')
    await plannedStart.fill(from)
    await plannedEnd.fill(until)
    await page.getByLabel('合同与定制范围').fill('跨系统接入')
    await page.locator('.rdp-fields .el-select__wrapper').click()
    await page.locator('.el-select-dropdown__item:visible').getByText('会员卡',{exact:true}).click()
    await page.keyboard.press('Escape')
    await button('创建交付项目').click()
    await page.getByLabel('选择产品和项目').locator('option').filter({hasText:'独立团队'}).waitFor({state:'attached'})
    await page.locator('.rd-main').getByText('跨系统接入',{exact:true}).waitFor()
    await nav('项目设置')
    await button('编辑项目').click()
    assert.equal(await projectStatus.inputValue(),'进行中')
    assert.equal(await plannedStart.inputValue(),from)
    assert.equal(await plannedEnd.inputValue(),until)
    await projectStatus.selectOption('已挂起')
    await button('保存项目').click()
    await page.locator('.rd-dialog:visible').waitFor({state:'hidden'})
    await home()
    await button('我的产品').click()
    await parking.getByRole('button',{name:'进入产品'}).click()
    await nav('产品路线图')
    await page.getByText(/按迭代起止日期排列/).waitFor()
    for(const name of overviewPages){
      await nav(name)
      await page.locator('.rd-head h2').getByText(name,{exact:true}).waitFor()
      if(name==='执行总览')await page.locator('.rde-name').filter({hasText:'出入场体验'}).waitFor()
      else await page.locator('.rd-trace').waitFor()
    }
    await nav('关联交付项目')
    const linked=page.locator('.rdp-linked')
    await linked.getByText('独立团队',{exact:true}).waitFor()
    await linked.getByRole('button',{name:'已关闭',exact:true}).click()
    assert.equal(await linked.locator('tbody tr').count(),0)
    await linked.getByRole('button',{name:'逾期',exact:true}).click()
    await linked.getByLabel('我参与的').check()
    await linked.getByLabel('搜索关联项目').fill('会员卡')
    assert.equal(await linked.locator('tbody tr').count(),1)
    assert.match(await linked.locator('tbody tr').innerText(),/已挂起/)
    await linked.getByRole('button',{name:'重置筛选'}).click()
    await page.locator('.el-message:visible').first().waitFor({state:'hidden'})
    await shots('产品关联交付项目')
    await page.setViewportSize({width:390,height:840})
    await checkWidth('产品关联交付项目')
    await shots('产品关联交付项目-390')
    await page.setViewportSize({width:1440,height:960})
    await linked.getByRole('button',{name:'独立团队',exact:true}).click()
    await page.locator('.rdp-context').getByText('跨系统接入',{exact:true}).waitFor()
    // From the product card we switched to a linked delivery. Return to that card list.
    await home()
    assert.equal(await button('项目交付').getAttribute('aria-current'),'page')
    await productCards.filter({hasText:'独立团队'}).getByRole('button',{name:'进入项目'}).click()
    await button('停车管理').click()
    await page.locator('.rd-head h2').getByText('产品概览').waitFor()
    await home()
    assert.equal(await button('我的产品').getAttribute('aria-current'),'page')
    await parking.getByRole('button',{name:'进入产品'}).click()
    await button('规划版本').click()
    await plan('V1.2','2027-03-01')
    const teams=await req('delivery')
    assert.equal(teams.versions.length,3)
    const separate=teams.projects.find(p=>p.title==='独立团队')
    assert.deepEqual(separate.products,['停车管理','会员卡'])
    assert.equal(separate.project_status,'已挂起')
    assert.equal(separate.plan_start,from)
    assert.equal(separate.plan_end,until)
    assert.ok(separate.overdue_days>=3 && separate.participating)
    assert.equal((await req('delivery?project_id='+separate.id)).versions.length,0)
    await home()
    await button('我的产品').click()
    await button('新建产品').click()
    await button('新增产品名称').click()
    await page.getByLabel('产品名称',{exact:true}).fill('电子票夹')
    await button('创建产品').click()
    await nav('产品知识库')
    await page.locator('.fw-title-row h2').getByText('电子票夹').waitFor()
    await button('研发管理').click()
    await productCards.filter({hasText:'电子票夹'}).getByRole('button',{name:'进入产品'}).click()
    const wallet=(await req('delivery?overview=true')).projects.find(p=>p.product==='电子票夹')
    const walletData=await req('delivery?project_id='+wallet.id)
    const filtered=page.waitForRequest(r=>new URL(r.url()).pathname==='/api/cases'&&new URL(r.url()).searchParams.get('module_id')===String(walletData.project.case_module_id))
    await nav('测试用例库')
    await filtered
    await page.waitForFunction(()=>document.querySelector('.rd-hub')===null)
    await button('研发管理').click()
    await productCards.filter({hasText:'电子票夹'}).waitFor()
    if(process.env.KASI_SHOTS)await page.locator('.el-message:visible').first().waitFor({state:'hidden'})
    await shots('products')
    await button('项目交付').click()
    await button('新建交付项目').click()
    await page.getByRole('combobox',{name:'所属产品',exact:true}).selectOption('会员卡')
    await page.getByPlaceholder('例如，检票体验升级').fill('场馆票务升级')
    await projectStatus.selectOption('进行中')
    await plannedStart.fill(relativeDay(-3))
    await plannedEnd.fill(relativeDay(21))
    if(process.env.KASI_SHOTS){
      await page.getByPlaceholder('例如，检票体验升级').blur()
      await page.locator('.el-message:visible').first().waitFor({state:'hidden'})
    }
    await shots('新建独立项目')
    await page.getByLabel('选择成员').selectOption(String(reviewer.id))
    await button('添加成员').click()
    await page.locator('.rd-members section').filter({hasText:'合成测试员'}).getByRole('checkbox',{name:'测试',exact:true}).check()
    await page.locator('.rd-members section').filter({hasText:'qa_lead'}).getByRole('checkbox',{name:'后端',exact:true}).check()
    await button('创建交付项目').click()
    await nav('需求与工单')
    const workDialog=page.locator('.rdw-dialog')
    await page.getByRole('button',{name:/登记用户需求/}).click()
    await workDialog.getByLabel('标题').fill('场馆自助退票')
    await workDialog.getByLabel('客户 / 项目').fill('示例场馆')
    await workDialog.getByLabel('问题描述').fill('游客在开演前自助退票')
    await workDialog.getByLabel('期望结果').fill('按原付款方式退款')
    await workDialog.locator('button[type=submit]').click()
    await workDialog.waitFor({state:'hidden'})
    await page.locator('.rd-main').getByText('场馆自助退票',{exact:false}).first().waitFor()
    const state=await req('delivery')
    const current=state.projects.find(p=>p.title==='场馆票务升级')
    const workspace=()=>req('delivery?project_id='+current.id)
    let d=await workspace()
    assert.equal(d.requests.length,1)
    assert.ok(d.project.roles[reviewer.id].includes('测试'))
    await nav('项目设置')
    await button('编辑项目').click()
    await page.getByPlaceholder('例如，检票体验升级').fill('过期标题')
    let rev=d.project.revision
    const act=async(op,data={})=>{
      const res=await req('delivery',{op,project_id:d.project.id,revision:rev,...data})
      rev=res.revision
      return res.record
    }
    await act('comment',{id:d.requests[0].id,note:'追加业务场景'})
    await button('保存项目').click()
    await page.locator('.rd-dialog').first().waitFor({state:'hidden'})
    assert.equal((await workspace()).project.title,'场馆票务升级')
    const day=new Date().toISOString().slice(0,10)
    const v=await act('version_create',{title:'V1.0.0',date:day})
    const it=await act('iteration_create',{title:'票务 V1.0.0 自助退票',goal:'支持退票',start:day,end:day,version_id:v.id})
    await act('iteration_start',{id:it.id})
    const sr=await act('story_create',{title:'退票原路退款',module:'通用',description:'退款',criteria:'原路退回',request_id:d.requests[0].id,iteration_id:it.id,ui:false})
    await act('story_submit',{id:sr.id,prd:'原路退款仅限未使用票'})
    await act('story_review',{id:sr.id,passed:true,note:'边界清晰'})
    await act('story_design',{id:sr.id,design:'按订单号去重'})
    await act('story_tech',{id:sr.id,passed:true,note:'通过'})
    for(const type of ['后端','测试']){
      const t=await act('task_create',{story_id:sr.id,title:'原路退款',assignee:type==='测试'?reviewer.id:d.me,type,size:'中',priority:2,start:day,end:day,estimate:6})
      if(type==='后端')await act('task_log',{id:t.id,hours:3,remaining:3,note:'退款回调开发中'})
    }
    const facts={module:'通用',impact:'查询受影响',company:'示例场馆',terminal:'小程序',version:'V0.9.0',
      probability:'每次',occurred_at:day+'T10:30',end:day,priority:2,steps:'打开退票进度',expected:'显示退款进度'}
    const bug=await act('bug_create',{...facts,title:'退款完成后进度未更新',actual:'仍显示处理中',category:'线上生产',source:'产品',environment:'生产'})
    await act('bug_assign',{id:bug.id,fixer:d.me,type:'代码错误'})
    const fixed=await act('bug_fix',{id:bug.id,note:'刷新退款进度',release_required:true})
    assert.equal(fixed.assignee,d.project.lead)
    const routed=await act('bug_route',{id:bug.id,qa:reviewer.id})
    assert.equal(routed.assignee,reviewer.id)
    assert.equal(routed.status,'待测试')
    await act('bug_create',{...facts,title:'退票明细日期未显示',actual:'日期为空',category:'非生产',source:'联调',environment:'UAT'})
    await page.reload()
    await button('研发管理').click()
    await button('项目交付').click()
    await page.locator('.rdp-filters').waitFor()
    await shots('项目交付列表')
    await button('逾期').click()
    assert.equal(await productCards.count(),1)
    assert.match(await productCards.innerText(),/独立团队/)
    await button('进行中').click()
    await page.getByLabel('我参与的').check()
    assert.equal(await productCards.count(),1)
    await productCards.filter({hasText:'场馆票务升级'}).getByRole('button',{name:'进入项目'}).click()
    await page.getByText('退款完成后进度未更新',{exact:false}).first().waitFor()
    await shots('home')
    for(const name of overviewPages){
      await nav(name)
      await page.locator('.rd-head h2').getByText(name,{exact:true}).waitFor()
      if(name==='执行总览'){
        await page.locator('.rde-name').filter({hasText:'票务 V1.0.0 自助退票'}).click()
        // 测试任务会自动派生一项预计一小时的产品验收任务。
        assert.equal(await page.locator('.rde-details .rde-line').count(),3)
        assert.match(await page.locator('.rde-hours').innerText(),/13\s*\/\s*3\s*\/\s*10/)
      }else{
        const trace=page.locator('.rd-trace')
        await trace.getByText(name==='需求跟踪矩阵'?'退票原路退款':'原路退款',{exact:false}).first().waitFor()
        assert.ok(!(await trace.innerText()).includes('出入场体验'),'其他产品的迭代不得混入项目')
      }
      await checkWidth(name)
      await shots(name)
      await page.setViewportSize({width:390,height:840})
      await checkWidth(name+'-390')
      await shots(name+'-390')
      await page.setViewportSize({width:1440,height:960})
    }
    for(const p of ['任务与测试','成员负载','报表','需求与工单','产品计划总览','Bug 管理','维护人员','流程与规范','待指派','待发版']){
      await nav(p)
      await page.locator('.rd-head h2').getByText(p,{exact:true}).waitFor()
      if(p==='任务与测试')await page.getByText('【后端】原路退款',{exact:false}).first().waitFor()
      if(p==='Bug 管理'){
        await page.getByText('退款完成后进度未更新',{exact:false}).first().waitFor()
        await page.getByText('退票明细日期未显示',{exact:false}).first().waitFor()
      }
      if(p==='流程与规范')assert.equal(await page.locator('.rg-node').count(),11)
      if(p==='维护人员')assert.ok(await page.locator('.rm-table tbody tr').count())
      await shots(p)
      if(p==='流程与规范'){
        await button('Bug 生命周期').click()
        await page.locator('.rg-node').filter({hasText:'业务验证'}).click()
        await page.locator('.rd-guide dt').getByText('待项目验证',{exact:true}).waitFor()
        await shots('生产问题验证')
      }
    }
    await nav('研发健康度')
    for(const width of [1280,980,390]){
      await page.setViewportSize({width,height:840})
      const excess=await page.locator('.rd-hub').evaluate(x=>x.scrollWidth-x.clientWidth)
      assert.ok(excess<3,'viewport '+width+' overflow '+excess)
      await shots('home-'+width)
    }
    await home()
    await button('我的产品').click()
    await parking.waitFor()
    assert.ok(await page.locator('.rd-main').evaluate(x=>x.scrollWidth<=x.clientWidth+1))
    await shots('products-mobile')
    assert.deepEqual(errors,[])
    console.log('PASS delivery workbench against real isolated HTTP and SQLite')
  } finally {
    if(browser)await browser.close()
    proc.kill('SIGTERM')
    if(proc.exitCode===null)await Promise.race([once(proc,'exit'),new Promise(r=>setTimeout(r,1800))])
    fs.rmSync(tmp,{force:true,recursive:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
