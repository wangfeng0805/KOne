// Standalone Vue + Element Plus. Run "node backend/tests/delivery-bugs.cjs".
// Optional CHROMIUM_EXECUTABLE points to a locally installed browser.
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {chromium} = require('playwright')

const fixture = {
  me:2, admin:false,
  users:['研发负责人','项目公共账号','产品','项目成员','开发','测试'].map((name,i) => ({id:i+1,name})),
  project:{id:1,title:'售后交付',lead:1,shared:2,pm:3,release:1,modules:['下单','发票'],qa_map:{下单:6},
    roles:{1:['研发负责人','发版'],2:['公共账号'],3:['产品'],4:['项目组'],5:['后端'],6:['测试']}},
  stories:[{id:10,title:'订单',module:'下单',iteration_id:12,status:'测试中'}],
  versions:[{id:16,title:'1.4'}],iterations:[{id:12,status:'进行中',version_id:16}],
  tasks:[
    {id:11,title:'【后端】防重',story_id:10,type:'后端',assignee:5,done_by:5},
    {id:13,title:'【测试】回归',story_id:10,type:'测试',assignee:6},
    {id:14,title:'【后端】其他需求',story_id:20,type:'后端',assignee:5}
  ],
  bugs:[],events:[]
}

async function main() {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try {
    const root = path.resolve(__dirname,'../../frontend')
    const page = await browser.newPage({viewport:{width:390,height:844}})
    const errors = []
    page.on('pageerror',e => errors.push(e.message))
    page.setDefaultTimeout(4000)
    await page.clock.setFixedTime(new Date('2026-05-14T04:00:00Z'))
    await page.route('**/*',route => route.abort())
    await page.setContent('<main lang="zh" class="rd-hub" id="app"></main>')
    for (const file of ['vendor/index.css','app.css','workbench.css','delivery.css','delivery-bugs.css']) {
      const abs = path.join(root,file)
      if (fs.existsSync(abs)) await page.addStyleTag({path:abs})
    }
    for (const file of ['vendor/vue.global.prod.js','vendor/index.full.min.js','delivery-bugs.js']) {
      await page.addScriptTag({path:path.join(root,file)})
    }
    await page.evaluate(d => {
      window.vm = Vue.createApp({
        components:{DeliveryBugs}, data:() => ({d,focus:0,actions:[],opened:0}),
        methods:{
          async act(b, project, onConflict) {
            if (window.interrupt) {
              window.interrupt = false
              onConflict(true)
              return null
            }
            this.actions.push(b)
            return {id:9}
          },
          open(id) { this.opened=id }
        },
        template:'<delivery-bugs :d="d" :focus-id="focus" :act="act" :open="open"/>'
      }).use(ElementPlus).mount('#app')
    },fixture)
    const button = name => page.getByRole('button',{name,exact:true})
    const dialog = page.locator('.rdb-dialog')
    const field = name => dialog.locator('label').filter({hasText:new RegExp('^'+name)}).locator('select,textarea,input')
    const send = dialog.locator('button[type=submit]')
    const closed = () => dialog.waitFor({state:'hidden'})
    const submit = async op => {
      await send.click()
      await closed()
      const data = await page.evaluate(() => vm.actions.at(-1))
      assert.equal(data.op,op)
      return data
    }
    const set = (me,bug) => page.evaluate(([me,bug]) => {
      vm.d.me = me
      Object.assign(vm.d.bugs[0],bug)
    },[me,bug])

    await button('提交 Bug').click()
    assert.equal(await send.isDisabled(),true)
    await field('实际提出人').selectOption('4')
    await field('Bug 分类').selectOption({label:'迭代'})
    await field('发生环境').selectOption({label:'UAT'})
    await page.evaluate(()=>{
      vm.d.iterations.push({id:88,status:'进行中',version_id:0})
      vm.d.stories.push({...vm.d.stories[0],id:89,iteration_id:88})
    })
    await field('关联研发需求').selectOption('89')
    assert.equal(await field('影响版本').isEditable(),true)
    await field('影响版本').fill('daily-012')
    await field('关联研发需求').selectOption('10')
    assert.equal(await field('对应开发任务').locator('option').count(),2)
    await field('对应开发任务').selectOption('11')
    assert.equal(await field('影响版本').inputValue(),'1.4')
    assert.equal(await field('影响版本').isEditable(),false)
    await button('另填测试包号').click()
    for (const [name,value] of Object.entries({标题:'重复订单',影响版本:'1.2',公司:'示例',终端:'浏览器',
      影响范围:'重复扣款',复现步骤:'连续提交',实际结果:'生成两笔',预期结果:'生成一笔'})) {
      await field(name).fill(value)
    }
    await page.evaluate(()=>window.interrupt=true)
    await send.click()
    await dialog.getByText(/已保留/).waitFor({timeout:1800})
    assert.equal(await field('标题').inputValue(),'重复订单')
    const saved = await submit('bug_create')
    assert.equal(saved.version_id,16)
    assert.equal(saved.version,'1.2')
    assert.deepEqual([saved.task_id,saved.story_id,saved.reporter,saved.environment,saved.source],
      [11,10,4,'UAT','迭代'])
    assert.equal(saved.occurred_at,'2026-05-14T12:00')
    assert.equal(saved.severity,'一般')
    await page.evaluate(b => {
      vm.d.bugs.push({...b,id:9,status:'待修复',fixer:5,assignee:5,creator:2,created:'2026-05-01T00:00:00'})
    },saved)
    // Iteration questions are sent from the original task owner, never a substitute.
    assert.equal(await button('请产品确认').count(),0)
    await set(5,{})
    await button('请产品确认').click()
    assert.equal(await field('处理方式').inputValue(),'请产品确认')
    assert.equal(await field('修复说明').count(),0)
    assert.equal(await field('需要产品澄清').evaluate(el => el.checkValidity()),false)
    await field('需要产品澄清').fill('是否按订单号去重？')
    await field('处理方式').selectOption({label:'提交修复'})
    assert.equal(await field('修复说明').inputValue(),'')
    await field('修复说明').fill('待确认修复方式')
    await field('处理方式').selectOption({label:'请产品确认'})
    assert.equal(await field('需要产品澄清').inputValue(),'是否按订单号去重？')
    assert.deepEqual(await submit('bug_clarify'),{op:'bug_clarify',id:9,note:'是否按订单号去重？'})
    await set(3,{status:'待产品澄清',assignee:3,question:'是否按订单号去重？'})
    await button('答复澄清').click()
    assert.match(await dialog.innerText(),/是否按订单号去重？/)
    assert.match(await dialog.innerText(),/原修复人/)
    await field('产品答复').fill('按订单号去重')
    assert.deepEqual(await submit('bug_answer'),{op:'bug_answer',id:9,note:'按订单号去重'})
    await set(5,{status:'待修复',assignee:5,answer:'按订单号去重'})
    await button('提交修复').click()
    assert.match(await dialog.innerText(),/按订单号去重/)
    assert.equal(await field('处理方式').inputValue(),'提交修复')
    await field('修复说明').fill('已修复')
    assert.equal((await submit('bug_fix')).note,'已修复')
    await set(6,{status:'待测试',assignee:6})
    await button('测试验证').click()
    assert.equal(await field('验证环境').inputValue(),'UAT')
    assert.equal(await field('验证环境').isDisabled(),true)
    await field('验证结论').selectOption({label:'不通过，退回原修复人'})
    await field('未通过原因').fill('仍重复')
    assert.equal(await field('脱敏证据').evaluate(el => el.checkValidity()),false)
    await field('脱敏证据').fill('回归记录 02')
    // Another tab has already bounced the bug and received the next repair.
    await set(6,{reopens:1,fix_note:'新版修复'})
    assert.ok(await send.isDisabled())
    assert.equal(await field('脱敏证据').inputValue(),'回归记录 02')
    await dialog.getByRole('button',{name:'取消',exact:true}).click()
    await closed()
    await button('测试验证').click()
    await field('验证结论').selectOption({label:'不通过，退回原修复人'})
    await field('未通过原因').fill('仍重复')
    await field('脱敏证据').fill('回归记录 02')
    const result = await submit('bug_verify')
    assert.equal(result.passed,false)
    assert.equal(result.stage,'待测试')
    await page.evaluate(() => {vm.focus = -10})
    assert.equal(await field('关联研发需求').inputValue(),'10')
    await button('取消').click()
    await closed()

    // Triage actions must disappear once a fixer is assigned.
    await page.setViewportSize({width:1120,height:920})
    await set(1,{category:'线上生产',source:'项目组',environment:'生产',status:'待分流',fixer:0,assignee:1})
    await button('分流处理').click()
    await field('处理方式').selectOption({label:'请产品澄清'})
    await field('需要产品澄清').fill('核对预期结果')
    await submit('bug_clarify')
    await button('分流处理').click()
    await field('处理方式').selectOption({label:'转工单'})
    await field('转单原因').fill('实际是配置请求')
    assert.equal((await submit('bug_transfer')).destination,'转工单')
    await set(1,{fixer:5})
    await page.evaluate(() => vm.d.bugs.push({...vm.d.bugs[0],id:15,fixer:0,title:'初次分流'}))
    const statusFilter=page.getByLabel('筛选状态')
    await statusFilter.selectOption({label:'待分流'})
    assert.equal(await page.locator('.rdb-table tbody tr').count(),1)
    assert.match(await page.locator('.rdb-table tbody').innerText(),/初次分流/)
    await statusFilter.selectOption({label:'待指派测试'})
    assert.equal(await page.locator('.rdb-table tbody tr').count(),1)
    assert.match(await page.locator('.rdb-table tbody').innerText(),/待指派测试/)
    await button('指派测试').click()
    assert.match(await dialog.innerText(),/待指派测试/)
    assert.equal(await field('处理方式').count(),0)
    await field('测试人员').selectOption('6')
    await submit('bug_route')
    await set(1,{status:'待测试',assignee:6})
    assert.equal(await statusFilter.inputValue(),'待指派测试')
    assert.equal(await page.locator('.rdb-table tbody tr').count(),0)
    await statusFilter.selectOption({label:'全部状态'})
    assert.equal(await page.locator('.rdb-table tbody tr').count(),2)

    // Inclusive boundaries, transferred closures, distinct issues vs multiple reopens.
    await page.evaluate(() => {
      const base = {...vm.d.bugs[0],severity:'严重',status:'已关闭',assignee:0,done_at:'2026-05-14T23:59:59'}
      vm.d.bugs = [base,
        {...base,id:21,created:'2026-04-30T23:59:59',resolution:'转需求'},
        {...base,id:22,category:'非生产',created:'2026-05-15T00:00:00',status:'待修复',done_at:''},
        {...base,id:23,module:'发票',created:'2026-04-29T11:30:00',status:'待修复',done_at:'',assignee:5}]
      vm.d.events = [2,3].map(n=>({target_id:9,title:'测试未通过，重新激活（UAT）→ 待修复',created:'2026-05-0'+n+'T10:20:30'}))
    })
    await button('双周报').click()
    const numbers = () => page.locator('.rdb-metrics b').allTextContents()
    assert.deepEqual(await numbers(),['1','2','-1','2','1'])
    await page.locator('.rdb-metrics button').filter({hasText:'重开次数'}).click()
    assert.equal(await page.locator('.rdb-table tbody tr').count(),1)
    await button('历史').click()
    assert.equal(await page.evaluate(() => vm.opened),9)
    await button('前两周').click()
    assert.deepEqual(await numbers(),['2','0','2','0','2'])
    await button('最近 14 天').click()
    await button('质量分析').click()
    await button('严重 · 新增 1').click()
    assert.equal(await page.locator('.rdb-table tbody tr').count(),1)
    await button('发票 · 期末未关闭 1').click()
    assert.match(await page.locator('.rdb-table tbody').innerText(),/#23/)
    await button('数据核对').click()
    await page.locator('.rdb-checks button').filter({hasText:'缺少脱敏截图'}).click()
    assert.equal(await page.locator('.rdb-table tbody tr').count(),4)
    await page.getByLabel('汇总分类').selectOption({label:'非生产'})
    await page.locator('.rdb-checks button').filter({hasText:'缺少脱敏截图'}).click()
    assert.equal(await page.locator('.rdb-table tbody tr').count(),1)
    // One query controls the list, audit, report and analysis without losing older closures.
    await button('Bug 清单').click()
    await button('重置').click()
    await page.evaluate(() => {
      const base = {...vm.d.bugs[0],type:'代码错误',priority:1,environment:'生产',category:'线上生产',
        source:'项目组',fixer:5,assignee:6,reporter:4,status:'待测试',done_at:'',end:'2026-05-14'}
      vm.d.bugs = [
        {...base,id:30,title:'=公式,"双引号"',created:'2026-05-01T00:00:00'},
        {...base,id:31,title:'旧单本期修复',created:'2026-04-30T08:00:00',status:'已关闭',done_at:'2026-05-12T09:00:00',assignee:0},
        {...base,id:32,title:'待分流问题',priority:2,created:'2026-05-14T23:59:59',type:'其他',
          status:'待分流',end:'2026-05-13',fixer:0,assignee:1,reporter:3,severity:'致命'},
        {...base,id:33,title:'跨期未关',created:'2026-02-19T23:59:59',severity:'一般',status:'待分流',assignee:1},
        {...base,id:34,title:'非生产原单',created:'2026-05-05T08:00:00',category:'非生产',environment:'测试',source:'演示'}]
      vm.d.events = [
        {target_id:30,title:'已修复，提交测试',created:'2026-05-02T00:00:00'},
        {target_id:30,title:'已修复，提交测试',created:'2026-05-11T01:00:00'},
        {target_id:31,title:'已修复，等待负责人指派测试（需发版）',created:'2026-05-04T08:00:00'},
        {target_id:33,title:'已修复，等待负责人指派测试',created:'2026-03-10T08:00:00'},
        {target_id:34,title:'已修复，提交测试',created:'2026-05-05T08:00:00'}]
    })
    const csv = async (prefix='售后交付') => {
      const [file] = await Promise.all([page.waitForEvent('download'),button('导出 CSV').click()])
      assert.ok(file.suggestedFilename().startsWith(prefix+'-'),file.suggestedFilename())
      assert.match(file.suggestedFilename(),/\.csv$/)
      return fs.readFileSync(await file.path(),'utf8')
    }
    const listRows = page.locator('.rdb-table tbody tr')
    await page.getByLabel('筛选分类').selectOption({label:'线上生产'})
    await button('近两周').click()
    assert.equal(await listRows.count(),2)
    await button('扩大至 30 天').click()
    assert.equal(await listRows.count(),3)
    await page.getByLabel('筛选严重程度').selectOption({label:'严重'})
    await page.getByLabel('筛选优先级').selectOption({label:'P1'})
    await page.getByLabel('筛选当前指派').selectOption('6')
    await page.getByLabel('筛选实际提出人').selectOption('4')
    assert.equal(await listRows.count(),1)
    const raw = await csv()
    await page.evaluate(()=>Object.assign(vm.d.project,{kind:'product',title:'日常研发',product:'订单管理/终端:?'}))
    assert.equal(await csv('订单管理_终端_'),raw)
    await page.evaluate(()=>Object.assign(vm.d.project,{kind:'delivery',title:'售后交付'}))
    assert.ok(raw.includes("'=公式,\"\"双引号\"\""))
    assert.doesNotMatch(raw,/非生产原单|待分流问题|旧单本期修复/)
    await page.getByLabel('创建起日').fill('2026-05-07')
    await page.getByLabel('创建止日').fill('2026-05-06')
    await page.getByText('创建起日不能晚于止日').waitFor()
    assert.equal(await button('导出 CSV').isDisabled(),true)
    await button('重置').click()
    await page.getByLabel('筛选分类').selectOption({label:'线上生产'})
    await button('待指派测试 1').click()
    assert.equal(await listRows.count(),1)
    assert.match(await listRows.innerText(),/跨期未关/)
    await statusFilter.selectOption({label:'全部状态'})
    await button('质量分析').click()
    assert.equal(await page.getByLabel('汇总分类').inputValue(),'线上生产')
    assert.deepEqual(await numbers(),['2','1','1','0','3'])
    assert.equal(await page.locator('.rdb-trend tbody tr').count(),6)
    assert.match(await page.locator('.rdb-trend tbody tr').first().innerText(),/2026-02-20/)
    await button('代码错误 · 新增 1').click()
    assert.equal(await listRows.count(),1)
    await button('期末致命或严重未关闭 2').click()
    assert.equal(await listRows.count(),2)
    await button('平均首次修复耗时 60 小时').click()
    assert.equal(await listRows.count(),2)
    await button('超过 72 小时 1').click()
    assert.match(await listRows.innerText(),/旧单本期修复/)
    assert.doesNotMatch(await csv(),/非生产原单|跨期未关|待分流问题/)
    await button('收起明细').click()
    assert.match(await csv(),/平均首次修复耗时/)
    await button('双周报').click()
    assert.doesNotMatch(await csv(),/非生产/)
    await button('数据核对').click()
    await button('未确认 1').click()
    assert.match(await listRows.innerText(),/待分流问题/)
    await button('超期未关闭 1').click()
    assert.match(await listRows.innerText(),/待分流问题/)
    assert.match(await csv(),/超期未关闭/)
    await page.getByLabel('筛选优先级').selectOption({label:'P1'})
    assert.equal(await listRows.count(),0)
    await button('质量分析').click()
    await page.setViewportSize({width:390,height:844})
    assert.ok(await page.locator('.rdb').evaluate(el => el.scrollWidth <= el.clientWidth + 1))
    assert.deepEqual(errors,[])
    console.log('Delivery Bug UI passed (mobile, iteration questions, triage, QA routing, UAT, roles, quality, data checks)')
  } finally {
    await browser.close()
  }
}
main().catch(e => {console.error(e); process.exitCode=1})
