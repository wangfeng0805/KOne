// Isolated release and product plan workbench, including mixed UR/SR links and history.
const {chromium}=require('playwright')
const path=require('node:path')
const fs=require('node:fs/promises')
const assert=require('node:assert/strict')
const root=path.resolve(__dirname,'../../frontend')
const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
const day=n=>new Date(Date.parse(today)-86400000*n).toISOString().slice(0,10)
const d={
  me:1,project:{id:100,product:'标准版',title:'票务',release:3},users:[{id:1,name:'产品甲'},{id:2,name:'产品乙'},{id:3,name:'发布丙'}],
  requests:[{id:3,title:'退票',status:'已拆分',assignee:1,expected_date:day(-15)},{id:4,title:'开票',assignee:2,status:'已拆分'},
    {id:5,title:'过往',status:'已发布',assignee:1},{id:6,title:'排队申请',status:'待评估',assignee:1}],
  stories:[{id:11,title:'=1+2',request_id:3,linked_request_ids:[4],iteration_id:22,status:'已验收',assignee:3,updated:today,criteria:'无重复'},
    {id:12,title:'独立进度',request_id:3,iteration_id:23,status:'开发中'},
    {id:13,title:'已发版的条目',request_id:5,iteration_id:24,status:'已发布',done_at:day(6)}],
  iterations:[{id:22,title:'月底退款',start:day(5),end:day(-3),promised:day(-4),status:'进行中',version_id:31},
    {id:23,title:'审批',start:today,end:day(-8),status:'未开始',version_id:31},
    {id:24,title:'历史',status:'已完成',version_id:32,start:day(20),end:day(7)}],
  versions:[{id:31,title:'V2',date:day(-9),status:'计划中'},{id:32,title:'V1',date:day(7),status:'已发布',done_at:day(6),done_by:3}],
  bugs:[{id:51,title:'缺陷待发',assignee:3,status:'待发版',updated:day(3),steps:'查询订单'},
    {id:52,title:'已发缺陷',status:'待线上验证',released_at:day(7),release_version:'V1',released_by:3},
    {id:53,title:'独立热修',status:'已关闭',released_at:day(30),release_version:'hotfix',released_by:3},
    {id:54,title:'历史验证',status:'待修复',release_version:'',released_at:day(92),released_by:3}],
  events:[{target_id:11,status:'已验收',title:'已验收',created:day(4)},{target_id:11,status:'已验收',title:'评论',created:today},
    {target_id:54,title:'登记发版，等待线上验证',created:day(92),creator:3,note:'V0 · 已交付'}]
}
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1270,height:800}})
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    page.setDefaultTimeout(3200)
    await page.setContent('<div id="app" class="rd-hub"></div>')
    for(const f of ['app','delivery','delivery-release'])await page.addStyleTag({path:path.join(root,f+'.css')})
    for(const f of ['vendor/vue.global.prod','delivery-release'])await page.addScriptTag({path:path.join(root,f+'.js')})
    await page.evaluate(d=>{
      Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>{window.copied=t}}})
      window.vm=Vue.createApp({
        components:{DeliveryRelease},
        data:()=>({d,focus:0,page:'产品计划总览',opened:0,nav:[],writes:[]}),
        methods:{open(id){this.opened=id},go(...args){this.nav=args},act(...a){this.writes.push(a)}},
        template:'<div class="rd-main"><delivery-release :page="page" :focus-id="focus" :d="d" :open="open" :go="go" :act="act" /></div>'
      }).mount('#app')
    },d)
    const btn=name=>page.getByRole('button',{name,exact:true})
    const click=name=>btn(name).first().click()
    const choose=(name,value)=>page.getByLabel(name,{exact:true}).selectOption(value)
    const text=()=>page.locator('.rd-main').innerText()
    const search=v=>page.getByRole('searchbox').fill(v)
    await click('#3 退票')
    assert.equal(await page.evaluate(()=>vm.opened),3)
    assert.match(await text(),/1 待发版/)
    assert.ok((await text()).includes(day(-15)))
    await search('UR #4')
    assert.doesNotMatch(await text(),/#3 退票/)
    await search('')
    await click('展开关联 #4')
    await click('#11 =1+2')
    assert.equal(await page.evaluate(()=>vm.opened),11)
    await click('产品迭代')
    assert.match(await text(),/月底退款/)
    await page.evaluate(()=>{vm.d.iterations[0].version_id=0})
    assert.match(await text(),/1 待关联版本/)
    await page.evaluate(()=>{vm.page='待发版'})
    assert.match(await text(),/待关联版本/)
    await click('复制发版内容')
    assert.doesNotMatch(await page.evaluate(()=>window.copied),/#11 /)
    await page.evaluate(()=>{vm.page='产品计划总览';vm.focus=-1;vm.d.iterations[0].version_id=31})
    assert.equal(await btn('路线图').getAttribute('aria-pressed'),'true')
    assert.ok((await text()).includes(day(-4)))
    await click('版本记录')
    for(const [q,title,absent] of [['Bug #52','V1','V2'],['SR #11','V2','V1'],['UR #4','V2','V1'],['#53','hotfix','V1'],['Bug #54','V0','V1']]){
      await search(q)
      assert.ok((await text()).includes(title),q)
      assert.ok(!(await text()).includes(absent),q)
    }
    // Iteration defects ship with the story, without an independent Bug release.
    await page.evaluate(()=>{
      vm.d.bugs.push(
        {id:55,title:'重复退款',category:'迭代',status:'已关闭',story_id:13,version_id:32,version:'V2',qa:2,done_at:vm.d.versions[1].done_at},
        {id:56,title:'历史回归',category:'迭代',status:'已关闭',story_id:13},
        {id:57,title:'尚未回归',category:'迭代',status:'待测试',story_id:13,version_id:32},
        {id:58,title:'未发版本',category:'迭代',status:'已关闭',story_id:12,version_id:31},
        {id:59,title:'改绑前提单',category:'迭代',status:'已关闭',story_id:13,version_id:31},
        {id:60,title:'日常问题',category:'非生产',status:'已关闭',story_id:13})
    })
    for(const q of ['Bug #55','#56','Bug #59','重复退款']){
      await search(q)
      assert.ok((await text()).includes('#32 V1'),q)
      assert.doesNotMatch(await text(),/#31 V2/)
      assert.match(await text(),/迭代 Bug 3 条/)
      assert.match(await text(),/Bug 发版 1 次/)
    }
    await click('展开关联 #32')
    assert.equal(await btn('#55 重复退款').count(),1)
    assert.equal(await btn('#56 历史回归').count(),1)
    const regressionRow=await btn('#55 重复退款').locator('..').innerText()
    assert.match(regressionRow,/回归人 产品乙/)
    assert.ok(regressionRow.includes('关闭 '+day(6)))
    assert.doesNotMatch(regressionRow,/预计|V2/)
    await click('#55 重复退款')
    assert.equal(await page.evaluate(()=>vm.opened),55)
    await click('收起关联 #32')
    for(const id of [57,58,60]){
      await search('Bug #'+id)
      assert.match(await text(),/暂无符合条件的记录/)
    }
    await page.evaluate(()=>{vm.page='待发版'})
    assert.match(await text(),/部分可发 1 \/ 2/)
    assert.match(await text(),/全部可发/)
    const firstGroup=await page.locator('article').first().innerText()
    assert.match(firstGroup,/月底退款、审批/)
    assert.match(firstGroup,/独立进度/)
    assert.match(await text(),/4 天/)
    await click('复制发版内容')
    const all=await page.evaluate(()=>window.copied)
    assert.equal(all.match(/#11 /g).length,1)
    assert.match(all,/#51 /)
    await choose('跟进人','2')
    assert.doesNotMatch(await text(),/缺陷待发|#3 退票/)
    await search('UR #3')
    assert.equal(await btn('复制发版内容').isDisabled(),true)
    await search('')
    await choose('跟进人','0')
    await choose('迭代筛选','22')
    await click('复制发版内容')
    assert.doesNotMatch(await page.evaluate(()=>window.copied),/#51 /)
    await page.evaluate(()=>{
      vm.d.bugs.push({id:79,category:'迭代',story_id:11,status:'已关闭',title:'关联回归'},
        {id:80,category:'迭代',story_id:12,status:'已关闭',title:'未验收缺陷'})
      vm.d.tasks=[{id:81,title:'历史单项',status:'已完成',assignee:2},
        {id:82,story_id:11,status:'已完成',title:'正常任务'}, {id:83,status:'进行中',title:'未结任务'}]
    })
    const exportList=async expectedName=>{
      const [file]=await Promise.all([page.waitForEvent('download'),click('导出回归清单')])
      assert.equal(file.suggestedFilename(),expectedName+'-发版回归清单.csv')
      return fs.readFile(await file.path(),'utf8')
    }
    const csv=await exportList('票务')
    assert.ok(csv.split('\r\n').slice(1).every(row=>row.startsWith('"标准版","票务",')))
    await page.evaluate(()=>Object.assign(vm.d.project,{kind:'product',title:'日常研发',product:'订单管理/终端:?'}))
    const productCsv=await exportList('订单管理_终端_')
    assert.equal(productCsv.split('\r\n').length,3)
    assert.ok(productCsv.split('\r\n').slice(1).every(row=>row.startsWith('"订单管理/终端:?","",')))
    await page.evaluate(project=>{vm.d.project=project},d.project)
    assert.equal(csv.split('\r\n').length,3)
    assert.ok(csv.includes('关联回归')&&!csv.includes('未验收缺陷'))
    await click('重置')
    await click('未挂需求的任务 1')
    assert.match(await text(),/历史单项/)
    assert.doesNotMatch(await text(),/正常任务|未结任务/)
    await click('已发版')
    assert.doesNotMatch(await text(),/历史单项/)
    await click('待发版')
    assert.ok(csv.includes("'=1+2")&&csv.includes('无重复')&&!csv.includes('缺陷待发'))
    await click('重置')
    await click('逐项清单')
    await click('仅超 3 天')
    assert.doesNotMatch(await text(),/缺陷待发/)
    await click('重置')
    await search('#51')
    await click('前往 Bug 管理')
    assert.deepEqual(await page.evaluate(()=>vm.nav),['Bug 管理',51])
    await click('已发版')
    assert.match(await text(),/已发版的条目/)
    assert.match(await text(),/近 7 天共 1 条发版记录/)
    assert.doesNotMatch(await text(),/重复退款|历史回归/)
    assert.doesNotMatch(await text(),/已发缺陷/)
    await click('近 30 天')
    assert.match(await text(),/已发缺陷/)
    assert.doesNotMatch(await text(),/独立热修/)
    await click('近 90 天')
    assert.match(await text(),/独立热修/)
    assert.doesNotMatch(await text(),/历史验证/)
    await page.getByLabel('发版日期').fill(day(7))
    assert.match(await text(),/已发缺陷/)
    assert.doesNotMatch(await text(),/已发版的条目|独立热修/)
    await click('待发版')
    await page.evaluate(()=>{navigator.clipboard.writeText=async()=>{throw Error('unavailable')}})
    await click('复制发版内容')
    assert.match(await page.getByLabel('发版内容',{exact:true}).inputValue(),/#51 /)
    await search('UR #4')
    assert.equal(await page.locator('.rd-copy').count(),0)
    await page.setViewportSize({width:390,height:810})
    for(const tab of ['待发版','逐项清单','已发版','用户需求进度','产品迭代','路线图','版本记录']){
      if(tab==='用户需求进度')await page.evaluate(()=>{vm.page='产品计划总览'})
      await click(tab)
      assert.ok(await page.locator('.rd-main').evaluate(e=>e.scrollWidth<=e.clientWidth+1),tab)
    }
    assert.deepEqual(await page.evaluate(()=>vm.writes),[])
    assert.deepEqual(errors,[])
    console.log('PASS linked plans, versions, roadmap, pending groups, release dates, filters, export, mobile, read-only')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
