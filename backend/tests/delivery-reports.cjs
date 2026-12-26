// node backend/tests/delivery-reports.cjs [--browser] • no server, accounts or live records
const assert = require('node:assert/strict')
const path = require('node:path')
const reports = require('../../frontend/delivery-reports.js')
const today = '2026-03-03'
const d = {
  me: 1,
  users: [{id: 1, name: '项目成员'}, {id: 2, name: '远山'}, {id: 3, name: '=a,"b"'}, {id: 4, name: '非本项目成员'}],
  project: {id: 1, title:'示例', roles: {1: ['产品'], 2: ['后端', '前端B'], 3: ['测试'], 5: ['公共账号'], 6:['测试']}, shared: 5},
  iterations: [{id: 100, title: '三月首期', start: '2026-03-01', end: '2026-03-04', status: '进行中'}],
  stories: [{id: 11, title: '优惠券', iteration_id: 100, status: '开发中', assignee: 1},
    {id: 12, title: '退货', status: '草稿', assignee: 1}],
  tasks: [
    {id: 21, story_id: 11, title: '【后端】导出', type: '后端', size: '大', estimate: 8, remaining: 0,
      assignee: 1, done_by: 2, status: '已完成', done_at: '2026-03-02T08:00:00', created: '2026-02-24'},
    {id: 22, story_id: 11, title: '【前端B】列表', type: '前端B', size: '小', estimate: 5, spent: 3, remaining: 4,
      assignee: 2, status: '进行中', created: '2026-03-02', end: '2026-03-02'},
    {id: 23, story_id: 12, title: '【测试】复测', type: '测试', size: '微', estimate: 2, remaining: 2,
      assignee: 5, status: '未开始', end: today},
    {id: 24, story_id: 12, title: '【后端】详情', type: '后端', size: '中', estimate: 2,
      done_by: 2, assignee: 2, status: '已完成', done_at: '2026-02-28T23:59:59'},
    {id: 25, story_id: 12, title: '【产品验收】详情', type: '产品验收', size: '微', estimate: 2,
      done_by: 1, assignee: 1, status: '已完成', done_at: '2026-03-01T00:00:00'}
  ],
  logs: [
    {id: 31, task_id: 21, creator: 2, hours: 2.25, remaining: 3, created: '2026-03-01T08:00:00'},
    {id: 32, task_id: 21, creator: 2, hours: 3, remaining: 6, created: '2026-03-01T07:00:00'},
    {id: 33, task_id: 22, creator: 2, hours: 3, remaining: 4, created: '2026-03-03T08:00:00'}
  ],
  bugs: [
    {id: 41, title: '导出失败', status: '待修复', severity: '致命', category:'迭代', story_id:11, created: today, end:today, fixer: 2, reporter: 3, assignee: 2, task_id: 21},
    {id: 42, title: '列表为空', status: '已关闭', severity: '严重', done_at:today, reporter: 3, task_id: 22, qa: 6, type:'外观'}
  ],
  requests: [
    {id: 51, title: '已到期', status: '待评估', review_due:'2026-02-06', updated: '2026-02-01'},
    {id: 52, title: '刚更新', status: '待评估', created: '2026-01-01', updated: '2026-02-02'},
    {id: 54, title: '需求认领', status: '待认领', assignee: 5, updated: today},
    {id: 53, title: '已发布', status: '已发布', updated: '2026-02-01'}
  ],
  versions: [], tickets: [{id: 61, title:'访客咨询',status:'待处理',assignee:2},
    {id: 62, title:'发票',status:'待处理',assignee:2,end:'2026-03-02'},
    {id: 63, title:'已解决工单',status:'已解决',assignee:2,end:'2026-03-01'}], plans: [], events: []
}
const ids = items => items.map(r => r.id).sort((a, b) => a - b)
const model = reports.summarize(d, today, '2026-03')
const dev = model.members.find(m => m.id === 2)
assert.deepEqual(ids(model.members), [1, 2, 3, 6])
assert.deepEqual(ids(dev.done), [21])
assert.deepEqual(ids(dev.current), [22])
assert.equal(dev.sizes['大'], 1)
assert.equal(dev.sizes['中'], 0)
assert.equal(dev.types['后端'], 1)
assert.equal(dev.hours, 8.25)
assert.equal(dev.remaining, 4)
assert.deepEqual(ids(dev.bugs), [41,42])
assert.deepEqual(ids(model.members.find(m => m.id === 3).bugs), [41,42])
assert.deepEqual(ids(model.members.find(m => m.id === 1).done), [25])
assert.deepEqual(ids(model.members.find(m => m.id === 6).bugs), [42])
assert.deepEqual(ids(model.overdue), [22])
assert.deepEqual(ids(model.unassigned), [23])
assert.deepEqual(ids(model.stalled), [51])
assert.deepEqual(ids(reports.summarize(d, today, '2026-02').members.find(m => m.id === 2).done), [24])
// The member dashboard follows actual Bug actions, not the latest assignment.
const activity = {
  ...d, project:{...d.project,member_info:{
    1:{team:'产品部',tracked:false}, 2:{team:'技术部'}, 3:{team:'质量部',tracked:true}, 5:{tracked:true}, 6:{}
  }},
  bugs: [...d.bugs, {id:43, title:'支付失败', created:'2026-02-28T23:59:59', creator:5,
    reporter:2, fixer:6, qa:3, status:'已关闭', done_at:today, category:'线上生产'}],
  events: [
    {id:70,target_id:43,creator:5,created:'2026-02-28T23:59:59',op:'bug_create',title:'提交 Bug'},
    {id:71,target_id:43,creator:6,created:'2026-02-28T23:59:59',op:'bug_fix'},
    {id:72,target_id:43,creator:3,created:'2026-03-01T00:00:00',op:'bug_verify',title:'测试未通过，重新激活（UAT）→ 待修复'},
    {id:73,target_id:43,creator:6,created:'2026-03-01',title:'已修复，等待负责人指派测试（无需发版）'},
    {id:74,target_id:43,creator:3,created:'2026-03-02',title:'测试通过（UAT）→ 待产品验证'},
    {id:75,target_id:43,creator:2,created:'2026-03-02',op:'bug_verify',title:'产品验证通过（测试）→ 待线上验证'},
    {id:76,target_id:43,creator:2,created:today,title:'线上验证通过（生产）→ 已关闭'},
    {id:77,target_id:41,creator:2,created:today,op:'bug_fix',title:'已提交修复'},
    {id:78,target_id:41,creator:2,created:today,op:'bug_fix',title:'已修复，提交测试'},
    {id:79,target_id:42,creator:2,created:today,op:'comment',title:'已修复，提交测试'},
    {id:80,target_id:42,creator:6,created:today,op:'bug_route',title:'指派测试'},
    {id:81,target_id:41,creator:1,created:today,op:'bug_verify'},
    {id:82,target_id:21,creator:2,created:today,op:'bug_fix'},
    {id:83,target_id:42,creator:2,created:'2026-04-01T00:00:00',op:'bug_fix'}
  ]
}
const march = reports.summarize(activity, today, '2026-03')
const feb = reports.summarize(activity, today, '2026-02')
const monthBy = (snapshot,id) => snapshot.members.find(m=>m.id===id).monthly
assert.deepEqual(ids(march.members), [2,3,6])
assert.deepEqual(ids(march.done), [21,25])  // excluding a member does not lower project totals
assert.deepEqual(ids(march.unassigned), [23])
assert.deepEqual(ids(monthBy(march,2).all),[41,43])
assert.deepEqual(ids(monthBy(march,2).reported),[])
assert.deepEqual(ids(monthBy(march,2).fixed),[41])
assert.deepEqual(ids(monthBy(march,2).verified),[43])
assert.deepEqual(ids(monthBy(march,3).reported),[41])
assert.deepEqual(ids(monthBy(march,3).verified),[43])
assert.deepEqual(ids(monthBy(march,6).verified),[])
assert.deepEqual(ids(monthBy(march,6).fixed),[43])
assert.deepEqual(ids(monthBy(feb,2).reported),[43])
assert.deepEqual(ids(monthBy(feb,6).fixed),[43])
assert.deepEqual(ids(monthBy(feb,3).verified),[])
assert.deepEqual(ids(march.members.find(m=>m.id===2).bugs),[41,42,43])
assert.deepEqual(ids(feb.members.find(m=>m.id===2).bugs),[41,42,43])
const output = reports.csv(march.members,'2026-03')
assert.doesNotMatch(output,/项目成员/)
assert.match(output,/"团队","月参与Bug","月提出Bug","月修复Bug","月验证Bug"/)
assert.match(output,/"技术部","2","0","1","1"/)
const points = reports.burndown(d, d.iterations[0], today)
assert.deepEqual(points.map(p => p.actual), [3, 5, 4, null])
assert.equal(points.at(-1).ideal, 0)
assert.deepEqual(reports.burndown(d, null, today), [])
assert.match(reports.csv(model.members, '2026-03'), /"'=a,""b"""/)
assert.equal(reports.chinaDate(Date.parse('2026-02-28T16:00:00Z')), '2026-03-01')
const metrics = reports.bugToday(d.bugs, today)
assert.equal(metrics.opened.length, 1)
assert.equal(metrics.closed.length, 1)
assert.equal(metrics.pending.length, 1)
assert.equal(metrics.fatal.length, 1)
assert.equal(metrics.severe.length, 0)
assert.equal(metrics.net, 0)
assert.deepEqual(ids(dev.tickets), [61,62])
assert.deepEqual(ids(dev.assignedBugs), [41])
const queue = reports.dayQueue(d, today, 2)
assert.deepEqual(ids(queue.yesterday), [21])
assert.deepEqual(ids(queue.integration), [11])
assert.deepEqual(ids(queue.blocked), [41])
const gated = {
  ...d,
  stories: [...d.stories,{id:13,status:'测试可启动',iteration_id:100},{id:14,status:'测试完毕',iteration_id:100}],
  tasks: [...d.tasks,{id:26,story_id:13,type:'测试',status:'未开始'},
    {id:27,story_id:14,type:'产品验收',status:'未开始'}, {id:28,story_id:11,type:'UI',status:'待设计确认'}],
  requests: [{id:51,status:'待讨论',review_due:today}, {id:52,status:'已拒绝',review_due:'2026-02-02'}]
}
const all = reports.dayQueue(gated, today, 0)
assert.deepEqual(ids(all.blocked), [28,41])
assert.deepEqual(ids(all.testing), [26])
assert.deepEqual(ids(all.acceptance), [27])
assert.deepEqual(ids(all.due), [23,41,51])
assert.deepEqual(ids(all.overdue), [22,62])
assert.deepEqual(ids(reports.summarize(gated,today,'2026-03').stalled), [])
assert.deepEqual(ids(queue.due), [41])
assert.deepEqual(ids(queue.overdue), [22,62])
const dates = reports.workdays('2026-03-06')
assert.equal(dates.length, 14)
assert.deepEqual(dates.slice(0,2), ['2026-03-06','2026-03-09'])
const timeline = reports.timeline({...dev, current:[...dev.current,
  {id:77,start:'2026-03-05',end:'2026-03-10',remaining:10},
  {id:78,start:'2026-03-09',end:'2026-03-27',remaining:15}]}, dates, '2026-03-06')
assert.deepEqual(timeline.slots.slice(0,3).map(s=>s.hours), [3.33,4.33,4.34])
assert.deepEqual(ids(timeline.unscheduled), [61])
assert.deepEqual(ids(timeline.overdue), [22,41,62])
const extended = reports.timeline({...dev, current:[{id:79,start:'2026-03-06',end:'2026-09-10',remaining:1}]}, dates, '2026-03-06')
assert.ok(extended.slots.some(s=>s.hours>0), 'Spread fractions fairly even on long tasks')
const loadFor = remaining => reports.timeline({
  current:[{id:1,start:dates[0],end:dates.at(-1),estimate:remaining,remaining}],
  tickets:[], assignedBugs:[]
},dates,dates[0])
assert.equal(loadFor(56).capacity,112)
assert.equal(loadFor(56).band,'正常')
assert.equal(loadFor(123.2).band,'正常')
assert.equal(loadFor(123.21).band,'超载')
assert.equal(loadFor(55.99).band,'偏空')
assert.equal(extended.hours,0.10) // hours beyond the visible window are not front-loaded
const missing = reports.timeline({...dev,current:[
  {id:101,start:dates[0],end:dates[0],estimate:0},
  {id:102,start:dates[0],end:dates[0],estimate:8,remaining:0},
  {id:103,start:dates[0],estimate:0,remaining:0},
  {id:104,start:dates[0],end:dates[0],estimate:72,remaining:72}
]},dates,dates[0],6)
assert.equal(missing.capacity,84)
assert.equal(missing.hours,72)
assert.deepEqual(ids(missing.unestimated),[101,103])
assert.deepEqual(ids(missing.unscheduled),[61,103])
assert.equal(missing.band,'正常')
const standup = {
  ...d,
  stories: [...d.stories,...[0,1,2,3].map(i=>({id:110+i,status:'测试完毕',iteration_id:100}))],
  tasks: [...d.tasks,...[0,1,2,3].map(i=>({id:120+i,title:'验收'+i,type:'产品验收',story_id:110+i,assignee:i===1 ? 3 : 1,
    status:i===3?'进行中':'未开始', start:'2026-02-26', end:i===1 ? '2026-03-02' : today})),
    {id:130,assignee:3,type:'测试',story_id:113,title:'测试3',status:'已完成',done_at:'2026-02-25'}],
  events: [{target_id:110,title:'测试完毕',created:'2026-02-12'},
    {target_id:110,title:'测试完毕',created:'2026-03-01'},
    {target_id:111,title:'测试完毕',created:'2026-02-28'},
    {target_id:112,title:'测试完毕',created:'2026-02-26'},
    {target_id:112,title:'评论',created:today,status:'测试完毕'}]
}
const waiting = reports.dayQueue(standup,today,0).acceptance
assert.deepEqual(waiting.map(t=>[t.id,t.waitDays,t.waitLevel]).sort((a,b)=>a[0]-b[0]),
  [[120,2,''],[121,3,'warn'],[122,5,'warn'],[123,6,'bad']])
assert.deepEqual(ids(reports.dayQueue(standup,today,1).acceptance),[120,122,123])
// A due, overdue or in-progress acceptance reminder stays out of engineering standup.
assert.deepEqual(ids(reports.dayQueue(standup,today,0).due),[23,41])
assert.deepEqual(ids(reports.dayQueue(standup,today,0).overdue),[22,51,62])
assert.deepEqual(reports.standupPeople(standup,today,1),[])
assert.deepEqual(reports.standupPeople(standup,today,3),[])
const brief = reports.standupPeople(standup,today,0).find(r=>r.id===2)
assert.deepEqual(ids(brief.yesterday), [21])
assert.ok(brief.plan.some(t=>t.id===22))
assert.deepEqual(ids(brief.risks), [22,41,62])
assert.equal(reports.standupText(brief).split('\n').length,3)
assert.match(reports.standupText(brief), /导出失败/)
console.log('Delivery report calculations passed')

async function browserChecks() {
  const {chromium} = require('playwright')
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE})
  const root = path.resolve(__dirname, '../../frontend')
  try {
    const page = await browser.newPage({viewport: {width: 1152, height: 1000}})
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    page.setDefaultTimeout(3500)
    await page.clock.setFixedTime(new Date('2026-03-03T02:00:00Z'))
    await page.setContent('<main class="rd-hub" id="app"></main>')
    for (const file of ['app.css', 'workbench.css', 'delivery.css', 'delivery-reports.css']) {
      const abs = path.join(root, file)
      if (require('node:fs').existsSync(abs)) await page.addStyleTag({path: abs})
    }
    for (const file of ['vendor/vue.global.prod.js', 'delivery-reports.js']) await page.addScriptTag({path: path.join(root, file)})
    await page.evaluate(d => {
      if (!window.DeliveryReports) throw new Error('Missing component')
      window.vm = Vue.createApp({
        components: {DeliveryReports},
        data: () => ({d, page: '研发健康度', opened: 0, goto: []}),
        template: '<delivery-reports :d="d" :page="page" :open="id => opened=id" :go="(...a) => goto=a" />'
      }).mount('#app')
    }, d)
    const show = name => page.evaluate(name => { window.vm.page = name }, name)
    const btn = name => page.getByRole('button', {name, exact: true})
    await page.getByText('已到期', {exact: false}).first().waitFor()
    await page.getByText('Bug 净增', {exact: true}).waitFor()
    await page.evaluate(()=>{vm.d.project.kind='product'})
    await page.getByText('产品任务进度',{exact:false}).waitFor()
    await page.evaluate(()=>{vm.d.project.kind='delivery'})
    await page.getByText('项目任务进度',{exact:false}).waitFor()
    await btn('需求认领').waitFor()
    await page.getByRole('button',{name:/致命.*1/}).click()
    await page.getByText('导出失败', {exact:true}).first().click()
    assert.equal(await page.evaluate(() => vm.opened), 41)
    await page.getByRole('button',{name:/30 天未更新/}).first().waitFor()
    await show('成员负载')
    await btn('有逾期 1 人').click()
    assert.equal(await page.locator('.rr-people tbody tr').count(),1)
    await btn('偏空 4 人').waitFor()
    await btn('有逾期 1 人').click()
    await page.getByLabel('每日容量（小时）').fill('6')
    await page.getByLabel('每日容量（小时）').press('Tab')
    await page.locator('.rr-capacity').getByText('0 / 84 h',{exact:true}).first().waitFor()
    await page.getByLabel('筛选角色').selectOption({label: '后端'})
    assert.equal(await page.locator('tbody').getByText('项目成员').count(), 0)
    await btn('远山').first().click()
    await page.getByText('未来 14 个工作日', {exact: true}).waitFor()
    await btn('远山 未排期 1 项').click()
    await page.locator('.rr-inset').getByText('访客咨询', {exact:true}).click()
    assert.equal(await page.evaluate(() => vm.opened), 61)
    await page.getByText('导出失败', {exact: false}).first().click()
    assert.equal(await page.evaluate(() => vm.opened), 41)
    await page.locator('input[type=month]').fill('2026-02')
    await page.getByText('【后端】详情', {exact: false}).first().waitFor()
    await page.getByText('【前端B】列表', {exact: false}).first().waitFor()
    await show('研发健康度')
    assert.equal(await page.locator('.rr-metrics button').filter({hasText:'本月完成任务'}).locator('strong').textContent(), '2')
    await show('报表')
    await page.getByLabel('迭代燃尽图').first().waitFor()
    assert.equal(await page.getByLabel('完成月份').inputValue(), '2026-03')
    await btn('按类型').click()
    const devRow = page.locator('tbody tr').filter({hasText:'远山'}).first()
    assert.equal(await devRow.locator('td').nth(1).textContent(), '1')
    assert.equal(await devRow.locator('td').nth(5).textContent(), '1')
    // A new snapshot from the hub must not reset the selected view.
    await page.evaluate(() => {
      const tasks = vm.d.tasks.map(t => t.id === 22 ? {...t, status:'已完成', done_by:2, done_at:'2026-03-03',remaining:0} : t)
      vm.d = {...vm.d, tasks}
    })
    assert.equal(await devRow.locator('td').nth(1).textContent(), '2')
    assert.equal(await devRow.locator('td').nth(3).textContent(), '1')
    await page.getByLabel('筛选成员').selectOption({label:'远山'})
    const download = page.waitForEvent('download')
    await btn('导出 CSV').click()
    const file = await download
    assert.equal(file.suggestedFilename(),'示例-成员月报-2026-03.csv')
    await page.evaluate(()=>Object.assign(vm.d.project,{kind:'product',title:'日常研发',product:'订单管理/终端:?'}))
    const [productFile]=await Promise.all([page.waitForEvent('download'),btn('导出 CSV').click()])
    assert.equal(productFile.suggestedFilename(),'订单管理_终端_-成员月报-2026-03.csv')
    const exported = require('node:fs').readFileSync(await file.path(), 'utf8')
    assert.equal(exported.split('\r\n').length, 2)
    assert.match(exported, /"2026-03","2","远山","后端、前端B","2"/)
    await page.evaluate(snapshot => { vm.d = snapshot }, activity)
    await btn('远山 后端 1 项').click()
    await page.locator('.rr-drill').getByText('【后端】导出',{exact:true}).click()
    assert.equal(await page.evaluate(() => vm.opened),21)
    await page.getByLabel('筛选团队').selectOption({label:'未分组'})
    assert.deepEqual(await page.getByLabel('筛选成员').locator('option').allTextContents(),['全部成员','用户 #6'])
    await page.getByLabel('筛选团队').selectOption({label:'技术部'})
    assert.equal(await page.getByLabel('筛选成员').locator('option').count(),2)
    await btn('月度 Bug').click()
    await btn('远山 月修复 1 项').click()
    await page.locator('.rr-drill').getByText('导出失败',{exact:true}).click()
    assert.equal(await page.evaluate(() => vm.opened),41)
    await btn('远山 月验证 1 项').click()
    await page.locator('.rr-drill').getByText('支付失败',{exact:true}).click()
    assert.equal(await page.evaluate(() => vm.opened),43)
    await page.getByLabel('完成月份').fill('2026-02')
    await btn('远山 月提出 1 项').click()
    assert.equal(await page.locator('.rr-drill').getByText('支付失败',{exact:true}).count(),1)
    const monthlyDownload = page.waitForEvent('download')
    await btn('导出 CSV').click()
    const monthFile = require('node:fs').readFileSync(await (await monthlyDownload).path(), 'utf8')
    assert.equal(monthFile.split('\r\n').length,2)
    assert.match(monthFile,/"技术部","1","1","0","0"/)
    await page.getByLabel('筛选团队').selectOption({label:'全部团队'})
    assert.equal(await page.getByLabel('筛选成员').locator('option').count(),4)
    await page.setViewportSize({width:360,height:760})
    await btn('远山 月提出 1 项').click()
    await page.locator('.rr-drill').getByText('支付失败',{exact:true}).waitFor()
    assert.equal(await page.evaluate(() => document.body.scrollWidth <= window.innerWidth), true)
    await page.setViewportSize({width:1152,height:1000})
    await show('成员负载')
    assert.equal(await page.getByLabel('筛选成员').locator('option').count(),4)
    assert.equal(await page.getByLabel('筛选成员').getByText('项目成员').count(),0)
    assert.equal(await page.locator('tbody').getByText('项目成员').count(),0)
    await page.getByLabel('筛选成员').selectOption({label:'远山'})
    await page.evaluate(() => { vm.d.project.member_info[2].tracked=false })
    assert.equal(await page.getByLabel('筛选成员').inputValue(),'0')
    assert.equal(await page.locator('tbody').getByText('远山').count(),0)
    await show('研发健康度')
    assert.equal(await page.locator('.rr-metrics button').filter({hasText:'本月完成任务'}).locator('strong').textContent(), '2')
    await show('协同看板')
    assert.equal(await page.getByLabel('筛选成员').getByText('远山').count(),1)
    await page.evaluate(snapshot => { vm.d = snapshot }, standup)
    await show('每日进度')
    await page.getByRole('button',{name:/待验收.*4/}).click()
    await page.locator('.rr-acceptance').getByText('等待 6 天',{exact:true}).waitFor()
    assert.equal(await page.locator('.rr-acceptance .rd-tag.bad').count(),1)
    assert.equal(await page.locator('.rr-acceptance .rd-tag.warn').count(),2)
    assert.equal(await page.locator('.rr-acceptance h4').count(),2)
    await btn('按人').click()
    assert.equal(await page.locator('.rr-person').getByText(/验收[0-3]/).count(),0)
    await page.getByLabel('仅看有卡点').check()
    assert.equal(await page.locator('.rr-person').count(),1)
    await page.evaluate(() => Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>window.copied=t},configurable:true}))
    await btn('远山 复制三句话').click()
    const copied = await page.evaluate(() => window.copied)
    assert.equal(copied.split('\n').length,3)
    assert.match(copied,/导出失败/)
    assert.equal(await page.locator('.rr-person').getByText('用户 #6').count(),0)
    await page.getByLabel('仅看有卡点').uncheck()
    await btn('按类型').click()
    await page.evaluate(snapshot=>{ vm.d=snapshot },d)
    await page.getByRole('button',{name:/今日可联调.*1/}).click()
    await btn('优惠券').click()
    assert.equal(await page.evaluate(() => vm.opened), 11)
    await page.getByRole('button',{name:/昨日完成.*1/}).click()
    await page.getByText('【后端】导出', {exact:true}).first().click()
    assert.equal(await page.evaluate(() => vm.opened), 21)
    await page.getByText('【前端B】列表', {exact:false}).first().waitFor()
    await show('协同看板')
    await btn('待指派 2').click()
    await page.getByText('需求认领', {exact:true}).click()
    assert.equal(await page.evaluate(() => vm.opened), 54)
    await btn('任务状态 5').click()
    await page.getByLabel('筛选迭代').selectOption({label: '三月首期'})
    await page.getByText('【前端B】列表', {exact:false}).first().click()
    assert.equal(await page.evaluate(() => vm.opened), 22)
    assert.equal(await page.getByText('【测试】复测', {exact:false}).count(), 0)
    await page.evaluate(() => {
      vm.d.stories[0].skip_lanes=['前端C']
      vm.d.stories.push({id:91,title:'已发布需求',iteration_id:100,status:'已发布',assignee:1})
      vm.d.tasks.push({...vm.d.tasks[0],id:92,title:'【后端】数据字典',status:'进行中',assignee:3,done_by:0})
    })
    await btn('需求阶段 2').click()
    await page.getByLabel('含已完成').uncheck()
    await btn('需求阶段 1').waitFor()
    await btn('任务状态 2').waitFor()
    await page.getByLabel('筛选成员').selectOption({label:'远山'})
    await page.getByLabel('筛选阶段').selectOption({label:'开发中'})
    await btn('任务状态 1').waitFor()
    const lanes=page.locator('.rr-lanes .rr-lane')
    assert.deepEqual(await lanes.locator('b').allTextContents(),['UI','后端','前端B','前端C','测试','产品验收'])
    assert.equal(await lanes.getByText('不需要',{exact:true}).count(),2)
    assert.equal(await lanes.getByText('未拆',{exact:true}).count(),2)
    assert.match(await lanes.nth(1).textContent(),/1\/2/)
    await lanes.nth(1).getByText(/已完成/).click()
    assert.equal(await page.evaluate(() => vm.opened),21)
    await lanes.nth(1).getByText(/进行中/).click()
    assert.equal(await page.evaluate(() => vm.opened),92)
    await page.getByLabel('筛选阶段').selectOption({label:'测试中'})
    await btn('清除筛选').click()
    await btn('需求阶段 3').waitFor()
    await page.getByLabel('筛选阶段').selectOption({label:'已发布'})
    await btn('已发布需求').waitFor()
    await page.setViewportSize({width: 360, height: 760})
    assert.equal(await page.evaluate(() => document.body.scrollWidth <= window.innerWidth), true)
    for (const name of ['研发健康度','成员负载','报表','协同看板','每日进度']) {
      await show(name)
      assert.equal(await page.evaluate(() => document.body.scrollWidth <= window.innerWidth), true, name)
    }
    await page.evaluate(() => {
      for (const key of ['requests','stories','tasks','bugs','iterations','logs','tickets']) vm.d[key] = []
    })
    await show('研发健康度')
    await btn('录入用户需求').click()
    assert.deepEqual(await page.evaluate(() => vm.goto), ['需求与工单'])
    assert.deepEqual(errors, [])
    console.log('Delivery report browser checks passed')
  } finally {
    await browser.close()
  }
}

if (process.argv.includes('--browser')) browserChecks().catch(e => {console.error(e); process.exitCode = 1})
