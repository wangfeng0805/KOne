// Drive the actual Vue component against a synthetic, already authorized workspace.
const { chromium } = require('playwright')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname,'../../frontend')
const date = n => new Date(Date.parse('2026-09-18')+86400000*n).toISOString().slice(0,10)
const d = {
  me:1,project:{id:100,kind:'delivery'},users:[{id:1,name:'测试甲'},{id:2,name:'研发乙'}],
  versions:[{id:10,title:'V2.5'},{id:11,title:'V2.4'}],
  iterations:[
    {id:40,title:'支付升级',version_id:11,start:date(-20),end:date(-10),status:'已完成'},
    {id:41,title:'账单查询',version_id:10,start:date(-5),end:date(0),status:'进行中'},
    {id:42,title:'订单导出',version_id:10,start:date(-8),end:date(-2),status:'进行中'},
    {id:43,title:'订单合并',start:date(1),end:date(8),status:'未开始'}],
  stories:[
    {id:51,title:'查询明细',iteration_id:41,status:'测试中'},
    {id:52,title:'导出明细',iteration_id:42,status:'测试中'},
    {id:53,title:'历史需求',iteration_id:40,status:'已发布'},
    {id:54,title:'待排期项',iteration_id:0,status:'草稿'}],
  tasks:[
    {id:60,story_id:51,title:'账单后端',status:'已完成',type:'后端',estimate:8,spent:9,remaining:0,assignee:2},
    {id:61,story_id:52,title:'下载接口',status:'已完成',type:'后端',estimate:4,spent:4,remaining:0,assignee:2},
    {id:62,story_id:52,title:'导出验证',status:'进行中',type:'测试',end:date(-1),estimate:6.25,spent:3.5,remaining:4,assignee:1},
    {id:63,story_id:54,title:'不应混入',status:'进行中',type:'前端C',estimate:70,spent:75,remaining:5}],
  bugs:[
    {id:71,story_id:52,title:'格式不对',category:'迭代',status:'待修复',assignee:2},
    {id:72,story_id:52,title:'导出为空',category:'迭代',status:'已关闭',assignee:1},
    {id:73,story_id:52,title:'不应混入',category:'线上生产',status:'待修复'}],
  logs:[
    {id:81,task_id:60,created:date(-1),hours:9},
    {id:82,task_id:61,created:date(-7),hours:3},
    {id:83,task_id:61,created:date(-6),hours:1},
    {id:84,task_id:62,created:date(0),hours:3.5},
    {id:85,task_id:63,created:date(0),hours:75}],
  events:[
    {id:91,target_id:62,title:'登记进度',creator:1,created:date(0)+'T13:25:00'},
    {id:92,target_id:73,title:'不应混入',creator:1,created:date(0)+'T13:26:00'},
    {id:93,target_id:71,title:'提交 Bug',creator:1,created:date(0)+'T13:26:00'},
    {id:94,target_id:41,title:'启动迭代',creator:2,created:date(-3)+'T10:00:00'}]
}

;(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try {
    const p = await browser.newPage({viewport:{width:1190,height:890},timezoneId:'America/Los_Angeles'})
    p.setDefaultTimeout(2600)
    const errors = []
    p.on('pageerror',e=>errors.push(e.message))
    await p.clock.setFixedTime(new Date('2026-09-17T18:00:00Z')) // Sep 18 in Shanghai
    await p.setContent('<div id="app" class="rd-hub"></div>')
    for(const f of ['app','delivery','delivery-execution'])await p.addStyleTag({path:path.join(root,f+'.css')})
    for(const f of ['vendor/vue.global.prod','delivery-execution'])await p.addScriptTag({path:path.join(root,f+'.js')})
    await p.evaluate(d=>{
      window.vm=Vue.createApp({
        components:{DeliveryExecution},
        data:()=>({d,focus:0,opened:0,nav:[]}),
        methods:{open(id){this.opened=id},go(...args){this.nav=args}},
        template:'<div class="rd-main"><delivery-execution page="执行总览" :focus-id="focus" :d="d" :open="open" :go="go"/></div>'
      }).mount('#app')
    },d)
    const click = name=>p.getByRole('button',{name,exact:true}).click()
    const nav = ()=>p.evaluate(()=>vm.nav)
    const visible = selector=>p.locator(selector).innerText()
    const titles = ()=>p.locator('.rde-name').allTextContents()
    const totals = ()=>p.locator('.rde-metrics strong').allTextContents()
    const search = query=>p.getByRole('searchbox').fill(query)
    const shot = async title=>{
      if(process.env.KASI_SHOTS)await p.screenshot({path:path.join(process.env.KASI_SHOTS,title+'.png'),fullPage:true})
    }
    assert.deepEqual(await titles(),['订单导出','账单查询','订单合并','支付升级'])
    assert.deepEqual(await totals(),['3','2 / 3','1','18.25','16.5','4'])
    assert.match(await visible('.rde-week'),/13.5 h/)
    assert.equal(await p.locator('.rde-days li').count(),7)
    assert.equal(await p.getByText('延期 2 天',{exact:true}).count(),1)
    assert.equal(await p.getByText('今天到期',{exact:true}).count(),1)
    assert.equal(await p.getByText('未拆任务',{exact:true}).count(),2)
    assert.doesNotMatch(await visible('.rd-main'),/不应混入/)
    assert.match(await visible('.rde-feed'),/提交 Bug[\s\S]*登记进度[\s\S]*启动迭代/)
    await shot('执行总览-多迭代')
    await click('未排期需求 1')
    assert.deepEqual(await nav(),['研发需求',-1])
    await click('已延期 1')
    assert.deepEqual(await titles(),['订单导出'])
    assert.deepEqual(await totals(),['1','1 / 2','1','10.25','7.5','4'])
    assert.match(await visible('.rde-week'),/4.5 h/)
    assert.doesNotMatch(await visible('.rde-feed'),/启动迭代/)
    await click('订单导出')
    const details = p.locator('.rde-details')
    const inDetails = name=>details.getByRole('button',{name,exact:true}).click()
    assert.match(await details.innerText(),/下载接口/)
    await inDetails('导出验证')
    assert.equal(await p.evaluate(()=>vm.opened),62)
    await inDetails('研发需求 1')
    await inDetails('导出明细')
    assert.equal(await p.evaluate(()=>vm.opened),52)
    await inDetails('迭代 Bug 2')
    await inDetails('格式不对')
    assert.equal(await p.evaluate(()=>vm.opened),71)
    assert.doesNotMatch(await details.innerText(),/不应混入/)
    await shot('执行总览-迭代明细')
    await inDetails('最近动态 2')
    assert.match(await details.innerText(),/提交 Bug[\s\S]*登记进度/)
    await inDetails('迭代详情')
    assert.equal(await p.evaluate(()=>vm.opened),42)
    await click('协同看板')
    assert.deepEqual(await nav(),['协同看板',42])
    await search('v2.4')
    assert.equal(await details.count(),0)
    assert.match(await visible('.rd-main'),/没有符合条件的迭代/)
    await click('清除筛选')
    await search(' v2.5 ')
    assert.deepEqual(await titles(),['订单导出','账单查询'])
    await search('合并')
    assert.deepEqual(await titles(),['订单合并'])
    assert.deepEqual(await totals(),['0','0 / 0','0','0','0','0'])
    await click('清除筛选')
    await p.evaluate(()=>{vm.d.project.kind='product';vm.focus=41})
    assert.match(await details.innerText(),/账单后端/)
    await p.evaluate(()=>{vm.d.tasks[0].spent=13.25})
    assert.deepEqual(await totals(),['3','2 / 3','1','18.25','20.75','4'])
    for (const width of [970,800,370]) {
      await p.setViewportSize({width,height:810})
      assert.equal(await p.locator('.rd-main').evaluate(el=>el.scrollWidth<=el.clientWidth),true)
    }
    await shot('执行总览-手机')
    // A deep link into a large list must leave "show more" usable on its first click.
    await p.evaluate(()=>{
      vm.d.iterations=Array.from({length:550},(_,i)=>({
        id:i+1000,title:'批次 '+i,start:'2026-10-01',end:'2026-10-02',status:'未开始'
      }))
      vm.d.stories=[{id:51,title:'最后一个迭代中的需求',iteration_id:1000}]
      vm.d.tasks=Array.from({length:21},(_,i)=>({
        id:i+2000,title:'批次任务 '+i,story_id:51,status:'未开始',estimate:1,spent:0,remaining:1
      }))
      vm.focus=1450
    })
    assert.equal((await titles()).length,100)
    assert.deepEqual(await totals(),['1','0 / 21','0','21','0','21'])
    await click('显示更多迭代')
    assert.equal((await titles()).length,130)
    await search('批次 0')
    await click('批次 0')
    assert.equal(await details.locator('.rde-line').count(),20)
    await inDetails('更多明细')
    assert.equal(await details.locator('.rde-line').count(),21)
    await click('清除筛选')
    assert.equal((await titles()).length,30)
    await p.evaluate(()=>{vm.d.iterations=[]})
    assert.match(await visible('.rd-main'),/暂无迭代/)
    assert.equal(await details.count(),0)
    await click('迭代与版本')
    assert.deepEqual(await nav(),['迭代与版本'])
    assert.deepEqual(errors,[])
    console.log('执行总览通过 · 关联范围、逾期边界、进度工时、近七天、联动筛选、原单与看板、刷新及窄屏')
  } finally { await browser.close() }
})().catch(e=>{console.error(e);process.exitCode=1})
