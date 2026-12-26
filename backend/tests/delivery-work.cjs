// Standalone Vue + Element Plus DOM checks. No API, live accounts or server required.
// Run with node backend/tests/delivery-work.cjs (Playwright, optional CHROMIUM_EXECUTABLE).
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {chromium} = require('playwright')

const d = {
  me: 1, admin: false, can_qa: true,
  users: ['产品同事','研发同事','测试同事','设计同事','项目公共账号'].map((name,index) => ({id:index+1,name})),
  project: {
    id: 100, title: '示例交付', pm: 1, lead: 2, release: 1, shared: 5, modules: ['订单'], qa_map: {订单:3},
    roles: {1:['产品','发版'], 2:['研发负责人','后端'], 3:['测试'], 4:['UI'], 5:['公共账号']}
  },
  requests: [{id:10,title:'订单退款',creator:5,reporter:1,assignee:1,status:'已拆分',customer:'场馆',expected:'款项原路退回',description:'简化流程',priority:1},
    {id:11,title:'退款审批',creator:5,reporter:1,assignee:1,status:'待评估',review_due:'2020-01-05',category:'规则调整',priority:2}],
  tickets: [{id:12,title:'核对配置',creator:2,reporter:1,assignee:1,status:'待处理',priority:3}],
  versions: [{id:20,title:'2.0',date:'2027-02-15',branch:'release/2.0',status:'计划中'}],
  iterations: [{id:21,title:'迭代 A',version_id:20,start:'2027-02-01',end:'2027-02-10',goal:'验收',status:'进行中'}],
  stories: [{id:30,title:'退款接口',request_id:10,status:'开发中',module:'订单',priority:2,iteration_id:21,ui:true,assignee:2,changes:1,criteria:'已退回'}],
  tasks: [
    {id:40,title:'【后端】退款接口',story_id:30,status:'进行中',type:'后端',assignee:2,assigned_by:2,priority:1,estimate:8,spent:3,remaining:5},
    {id:41,title:'【测试】退款回归',story_id:30,status:'未开始',type:'测试',assignee:3,assigned_by:2,priority:2,estimate:2,spent:0,remaining:2},
    {id:42,title:'【产品验收】退款',story_id:30,status:'未开始',type:'产品验收',assignee:1,assigned_by:2,priority:2,estimate:1,spent:0,remaining:1}
  ],
  logs: [], events: [], bugs: [],
  plans: [{id:61,title:'首轮',passed:0,total:1},{id:62,title:'回归',passed:2,total:2}]
}

async function main() {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  const root = path.resolve(__dirname, '../../frontend')
  try {
    const page = await browser.newPage({viewport:{width:1180,height:850}})
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    // 00:01 on 14 May in Shanghai, still 13 May in UTC.
    await page.clock.setFixedTime(new Date('2026-05-13T16:01:00Z'))
    page.setDefaultTimeout(4000)
    await page.setContent('<main lang="zh" id="app" class="rd-hub"></main>')
    for (const file of ['vendor/index.css','app.css','workbench.css','delivery.css','delivery-work.css']) {
      const absolute = path.join(root, file)
      if (fs.existsSync(absolute)) await page.addStyleTag({path:absolute})
    }
    for (const file of ['vendor/vue.global.prod.js','vendor/index.full.min.js','delivery-work.js']) {
      await page.addScriptTag({path:path.join(root, file)})
    }
    await page.evaluate(d => {
      window.vm = Vue.createApp({
        components: {DeliveryWork},
        data: () => ({page:'需求与工单',focus:0,d,sent:[],opened:0,conflict:false}),
        methods: {
          async act(v,project,onConflict) {
            if (this.conflict) { this.conflict=false; onConflict(true); return null }
            this.sent.push(v)
            return {id:90}
          },
          open(id) { this.opened=id },
          go(page,id=0) { this.page=page; this.focus=id }
        },
        template:'<div class="rd-main"><delivery-work :page="page" :focus-id="focus" :d="d" :act="act" :open="open" :go="go"/></div>'
      }).use(ElementPlus).mount('#app')
    }, d)
    const button = (name,exact=true) => page.getByRole('button',{name,exact})
    const show = (name,id=0) => page.evaluate(([name,id]) => vm.go(name,id),[name,id])
    const actor = id => page.evaluate(id => { vm.d.me=id },id)
    const dialog = page.locator('.rdw-dialog')
    const field = label => dialog.getByLabel(label)
    const send = dialog.locator('button[type=submit]')
    const hidden = () => dialog.waitFor({state:'hidden'})
    async function submit(op) {
      await send.click()
      await hidden()
      const data = await page.evaluate(() => vm.sent.at(-1))
      assert.equal(data.op, op)
      return data
    }
    const cancel = async () => { await button('取消').click(); await hidden() }

    // Shared accounts must identify the reporter. UR and support submissions stay separate.
    await actor(5)
    await button('登记用户需求',false).click()
    await field('标题').fill('退款优化')
    await field('客户 / 项目').fill('场馆')
    await field('问题描述').fill('简化退款流程')
    await field('期望结果').fill('一步确认')
    await field('期望上线日期').fill('2027-01-15')
    assert.equal(await send.isDisabled(), true)
    await field('实际提出人').selectOption({label:'产品同事'})
    await field('需求类型').selectOption({label:'体验优化'})
    const ur = await submit('request_create')
    assert.equal(ur.reporter,1)
    assert.equal(ur.category,'体验优化')
    assert.equal(ur.expected_date,'2027-01-15')
    await button('提交技术支持工单',false).click()
    await field('标题').fill('开通渠道')
    await field('客户 / 项目').fill('场馆')
    await field('问题描述').fill('无法绑定渠道')
    await field('期望结果').fill('协助配置')
    await field('支持类型').selectOption({label:'OTA支持'})
    await field('截止日期').fill('2027-01-15')
    await field('实际提出人').selectOption({label:'产品同事'})
    const support = await submit('ticket_create')
    assert.equal(support.type,'OTA支持')
    assert.equal(support.end,'2027-01-15')
    assert.equal(support.module,'订单')
    assert.equal(await button('产品评估').count(),0)
    await actor(1)
    await button('登记用户需求',false).click()
    assert.ok(await field('实际提出人').isDisabled())
    await cancel()
    await page.evaluate(()=>Object.assign(vm.d.project,{kind:'product',product:'票务'}))
    await button('登记用户需求',false).click()
    assert.equal(await field('需求来源').inputValue(),'票务')
    await field('需求来源').fill('场馆')
    await cancel()
    await button('提交技术支持工单',false).click()
    assert.equal(await field('需求来源').inputValue(),'票务')
    await cancel()
    await page.evaluate(()=>{vm.d.project.kind='delivery'})
    await button('评审超期').click()
    assert.equal(await page.locator('tbody tr').count(),1)
    await button('产品评估').click()
    await field('评估结论').selectOption({label:'待讨论'})
    await field('评估原因').fill('待确认审批人')
    assert.equal((await submit('request_review')).decision,'待讨论')
    await button('全部').click()
    await button('解决工单').click()
    await field('处理结果').fill('已修复配置')
    assert.equal((await submit('ticket_resolve')).id,12)
    await button('继续拆分').click()
    await field('研发需求标题').fill('退款记录')
    await field('验收标准').fill('可查询退款历史')
    assert.equal((await submit('story_create')).request_id,10)
    assert.deepEqual(await page.evaluate(() => [vm.page,vm.focus]),['研发需求',90])

    // Additional links must not replace the original UR or create a new SR.
    await show('需求与工单',11)
    await actor(2)
    assert.equal(await button('关联已有研发需求').count(),0)
    await actor(1)
    await button('关联已有研发需求').click()
    assert.ok(await send.isDisabled())
    await field('选择研发需求').selectOption('30')
    const link = await submit('story_link_request')
    assert.deepEqual(link,{op:'story_link_request',id:30,request_id:11})
    await show('研发需求',30)
    await button('关联用户需求').click()
    assert.equal(await field('选择用户需求').locator('option[value="10"]').count(),0)
    await field('选择用户需求').selectOption('11')
    assert.deepEqual(await submit('story_link_request'),link)
    await page.evaluate(() => {
      vm.d.stories[0].linked_request_ids=[11]
      vm.d.requests[1].status='已拆分'
    })
    await show('需求与工单',11)
    await button('1 项研发需求').click()
    await button('UR #11').click()
    assert.equal(await page.evaluate(()=>vm.opened),11)
    assert.equal(await button('UR #10').count(),1)
    await button('关联用户需求').click()
    assert.ok(await send.isDisabled())
    assert.equal(await field('选择用户需求').locator('option[value="11"]').count(),0)
    await cancel()

    // Release and sprint completion wait for acceptance. Form changes carry integer IDs.
    await show('迭代与版本')
    await button('规划版本').click()
    assert.equal(await field('版本号').inputValue(),'')
    assert.match(await dialog.innerText(),/交付项目 · 示例交付（票务）/)
    await cancel()
    await page.evaluate(()=>{vm.d.project.kind='product'})
    await button('规划版本').click()
    assert.match(await dialog.innerText(),/所属产品 · 票务/)
    assert.doesNotMatch(await dialog.innerText(),/示例交付/)
    await cancel()
    assert.ok(await button('发布版本').isDisabled())
    assert.ok(await button('完成迭代').isDisabled())
    // Reassigning the release owner revokes the previous owner's action even for admins.
    await page.evaluate(() => { vm.d.project.roles[2].push('发版'); vm.d.project.release=2 })
    assert.equal(await button('发布版本').count(),0)
    await page.evaluate(() => { vm.d.admin=true })
    assert.equal(await button('发布版本').count(),0)
    await page.evaluate(() => { vm.d.admin=false; vm.d.iterations[0].status='已完成' })
    await actor(2)
    assert.ok(await button('发布版本').isEnabled())
    await button('发布版本').click()
    assert.match(await dialog.innerText(),/所属产品 · 票务/)
    await cancel()
    await page.evaluate(()=>{vm.d.project.kind='delivery'})
    await page.evaluate(() => { vm.d.project.roles[2].pop(); vm.d.project.release=1; vm.d.iterations[0].status='进行中' })
    await actor(1)
    await button('承诺交付').click()
    await field('承诺交付日期').fill('2027-02-12')
    const promise = await submit('iteration_promise')
    assert.equal(promise.id,21)
    assert.equal(promise.promised,'2027-02-12')
    await button('新建迭代').click()
    assert.equal(await field('关联版本').inputValue(),'0')
    await field('迭代名称').fill('独立迭代')
    await field('迭代目标').fill('完善退款流程')
    await field('开始日期').fill('2027-02-11')
    await field('结束日期').fill('2027-02-23')
    await page.evaluate(() => {vm.conflict=true})
    await send.click()
    await dialog.getByText(/已保留本次填写的内容/).waitFor()
    assert.equal(await field('迭代名称').inputValue(),'独立迭代')
    assert.equal((await submit('iteration_create')).version_id,0)
    await button('调整版本').click()
    await field('关联版本').selectOption('0')
    // Same-second change to the selected row must block stale writes without discarding the user's selection.
    await page.evaluate(() => {vm.d.iterations[0].goal='需求变更'})
    assert.ok(await send.isDisabled())
    assert.equal(await field('关联版本').inputValue(),'0')
    await dialog.getByText(/记录已更新，已保留/).waitFor()
    await cancel()
    await button('调整版本').click()
    await field('关联版本').selectOption('0')
    assert.deepEqual(await submit('iteration_version'),{op:'iteration_version',id:21,version_id:0})
    await page.evaluate(() => { vm.d.iterations[0].version_id=0 })
    await actor(3)
    assert.equal(await button('关联版本').count(),0)
    assert.equal(await button('新建迭代').count(),0)
    await actor(2)
    await button('关联版本').click()
    await field('关联版本').selectOption('20')
    assert.deepEqual(await submit('iteration_version'),{op:'iteration_version',id:21,version_id:20})
    await actor(1)
    await page.evaluate(() => { vm.d.iterations[0].version_id=20 })
    await button('添加迭代').click()
    await field('迭代名称').fill('二期')
    await field('迭代目标').fill('回归')
    await field('开始日期').fill('2027-02-11')
    assert.equal((await submit('iteration_create')).version_id,20)
    await show('研发需求')
    await actor(4)
    assert.equal(await button('拆分任务').count(),0)
    await button('创建 UI 任务').click()
    const ui = await submit('task_create')
    assert.equal(ui.assignee,4)
    assert.equal(ui.type,'UI')
    assert.equal(ui.story_id,30)
    await actor(2)
    await show('研发需求')
    await button('拆分任务').click()
    assert.equal(await field('任务类型').locator('option').filter({hasText:'测试'}).count(),0)
    await cancel()
    await page.evaluate(() => { vm.d.stories[0].status='待技术评审' })
    await button('技术评审').click()
    await field('评审结论').selectOption({label:'退回修改'})
    await field('评审意见').fill('补充幂等校验')
    assert.equal((await submit('story_tech')).passed,false)

    // The task page respects scoped navigation, assignees, and current effort totals.
    await page.evaluate(() => { vm.d.stories[0].status='开发中' })
    await show('任务与测试')
    await button('指派给我').click()
    assert.equal(await page.locator('tbody tr').count(),1)
    await button('由我指派').click()
    assert.equal(await page.locator('tbody tr').count(),3)
    assert.match(await page.locator('.rdw-totals').textContent(), /预计\s*11/)
    await button('登记工时').click()
    await field('本次投入').fill('2')
    await field('预计剩余').fill('3')
    await field('工作进展').fill('开发完成，准备联调')
    const log = await submit('task_log')
    assert.equal(log.hours,2)
    assert.equal(log.remaining,3)
    assert.equal(log.id,40)
    await show('任务与测试',41)
    await page.evaluate(() => {vm.d.admin=true})
    assert.equal(await button('登记工时').count(),0)
    await page.evaluate(() => {vm.d.admin=false})
    await actor(3)
    assert.equal(await button('登记工时').count(),0)
    await page.evaluate(() => {
      vm.d.stories[0].status='测试中'
      vm.d.tasks[1].status='进行中'
      vm.d.bugs=[{id:81,story_id:30,category:'迭代',status:'待修复'}]
    })
    assert.ok(await button('提交测试结果').isDisabled())
    await page.evaluate(() => { vm.d.bugs[0].status='已关闭' })
    await button('提交测试结果').click()
    await field('关联测试计划').selectOption('61')
    assert.ok(await send.isDisabled())
    await field('关联测试计划').selectOption('62')
    await field('实际测试结果').fill('已通过')
    assert.equal((await submit('task_finish')).plan_id,62)
    await page.evaluate(()=>vm.d.tasks[1].tracking_plan_id=61)
    await button('提交测试结果').click()
    assert.ok(await field('关联测试计划').isDisabled())
    assert.equal(await field('关联测试计划').inputValue(),'61')
    assert.ok(await send.isDisabled())
    await page.evaluate(()=>vm.d.plans[0].passed=1)
    await field('实际测试结果').fill('复测通过')
    assert.equal((await submit('task_finish')).plan_id,61)
    await actor(1)
    await show('任务与测试',42)
    await page.evaluate(() => {
      vm.d.stories[0].status='测试完毕'
      vm.d.tasks[0].status=vm.d.tasks[1].status='已完成'
      vm.d.tasks[0].done_by=2
    })
    await button('退回开发').click()
    await field('退回的开发任务').selectOption('40')
    await field('退回原因').fill('复核返回金额')
    assert.equal((await submit('task_return')).task_id,40)

    // Intake distribution, actual reporters, deadline handling and sort order.
    await page.evaluate(() => {
      vm.d.requests[0].expected_date='2026-05-19'
      Object.assign(vm.d.requests[1],{status:'待讨论',reporter:2,review_due:'2026-05-14'})
      vm.d.requests.push({id:13,title:'认领新需求',creator:5,reporter:2,status:'待认领',assignee:5,
        priority:1,expected_date:'2026-05-16',review_due:'2026-05-13'})
      const ticket = {...vm.d.tickets[0],assignee:2,creator:5,reporter:3}
      vm.d.tickets.push(
        {...ticket,id:14,title:'昨天截止',end:'2026-05-13',priority:2,description:'客服说明 ABC'},
        {...ticket,id:15,title:'今天截止',end:'2026-05-14'},
        {...ticket,id:16,title:'昨天已解决',end:'2026-05-13',status:'已解决'})
    })
    await show('需求与工单')
    const ids = () => page.locator('.rdw tbody tr td:first-child').evaluateAll(nodes =>
      nodes.map(n=>Number(n.textContent.split('#')[1])))
    const order = page.getByLabel('需求与工单排序')
    await button('用户需求').click()
    await button('待认领 1').click()
    assert.deepEqual(await ids(),[13])
    await button('待认领 1').click()
    await button('产品同事 2').click()
    assert.deepEqual(await ids(),[11,10])
    await page.getByLabel('按实际提出人筛选').selectOption('2')
    assert.deepEqual(await ids(),[11])
    await button('产品同事 1').click()
    assert.deepEqual(await ids(),[13,11])
    await button('重置').click()
    await button('用户需求').click()
    await order.selectOption('dateAsc')
    assert.deepEqual(await ids(),[13,10,11])
    await order.selectOption('dateDesc')
    assert.deepEqual(await ids(),[10,13,11])
    await order.selectOption('priorityAsc')
    assert.deepEqual(await ids(),[13,10,11])
    await order.selectOption('priorityDesc')
    assert.deepEqual(await ids(),[11,13,10])
    await button('评审超期').click()
    assert.deepEqual(await ids(),[13])
    await button('工单超期').click()
    assert.deepEqual(await ids(),[14])
    assert.match(await page.locator('.rdw tbody').innerText(),/工单超期 2026-05-13/)
    await button('技术支持工单').click()
    await order.selectOption('dateAsc')
    assert.deepEqual(await ids(),[16,14,15,12])
    await button('待处理 3').click()
    await button('研发同事 2').click()
    assert.deepEqual(await ids(),[14,15])
    await page.getByRole('searchbox').fill('abc')
    assert.deepEqual(await ids(),[14])
    await button('重置').click()
    assert.deepEqual(await ids(),[16,15,14,13,12,11,10])

    for (const width of [1120,390]) {
      await page.setViewportSize({width,height:760})
      for (const name of ['研发需求','迭代与版本','需求与工单','任务与测试']) {
        await show(name)
        assert.ok(await page.evaluate(() => document.body.scrollWidth<=innerWidth),name+' overflow at '+width)
      }
    }
    assert.deepEqual(errors,[])
    console.log('Delivery work DOM checks passed')
  } finally {
    await browser.close()
  }
}
main().catch(e => { console.error(e); process.exitCode=1 })
