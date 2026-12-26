// Standalone Vue + Chromium fixtures. The real HTTP route is also covered by delivery-http.cjs.
const assert = require('node:assert/strict')
const path = require('node:path'), fs = require('node:fs')
const {chromium} = require('playwright')
const root = path.resolve(__dirname,'../../frontend')
;(async()=>{
  const browser = await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
  try {
    const page = await browser.newPage({viewport:{width:1390,height:840}})
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    page.setDefaultTimeout(3500)
    await page.setContent('<main id="app" class="rd-hub"><div class="rd-main"><delivery-trace :key="page" :page="page" :d="d" :go="go" :act="act" :open="open"></delivery-trace></div></main>')
    for(const f of ['vendor/index','delivery','delivery-trace'])await page.addStyleTag({path:path.join(root,f+'.css')})
    await page.addStyleTag({content:'body{margin:0;font:14px system-ui}.rd-hub{height:100vh}'})
    for(const f of ['vendor/vue.global.prod','vendor/index.full.min','delivery-trace'])await page.addScriptTag({path:path.join(root,f+'.js')})
    await page.evaluate(()=>{
      const d={can_qa:true,me:1,users:[{id:1,name:'测试甲'},{id:2,name:'测试乙'}],
        project:{id:1,roles:{1:['测试']},product:'订单管理',title:'订单管理',kind:'product'},
        requests:[{id:1,title:'退票规则',status:'已拆分'},{id:2,title:'原路返回',status:'已拆分'},{id:3,title:'报表时区',status:'待评估'},{id:4,title:'=SUM(1,1)',status:'待评估'}],
        versions:[{id:8,title:'V2.0',status:'计划中'}],
        iterations:[{id:9,title:'春季迭代',version_id:8,status:'进行中'}],
        stories:[{id:11,title:'退款进度',module:'售后',status:'测试中',iteration_id:9,request_id:1,linked_request_ids:[2]},
          {id:12,title:'退款到账通知',status:'测试完毕',module:'通知',iteration_id:9,request_id:1,plan_id:70},
          {id:13,title:'售后记录',module:'售后',status:'待拆分',request_id:2},
          {id:14,title:'原路退款核对',module:'售后',status:'测试可启动',request_id:2,iteration_id:9}],
        tasks:[{id:21,title:'退款回调',type:'后端',status:'已完成',story_id:11,assignee:2},
          {id:22,title:'订单回归',type:'测试',status:'进行中',story_id:11,assignee:1,tracking_plan_id:70},
          {id:23,title:'到账校验',type:'测试',status:'已完成',story_id:12,assignee:2},
          {id:24,title:'确认到账',type:'产品验收',status:'未开始',story_id:12,assignee:2},
          {id:25,title:'退款核对',type:'测试',status:'未开始',story_id:14,assignee:1}],
        bugs:[{id:31,title:'回调异常',category:'迭代',story_id:11,status:'待修复'},{id:32,title:'文案调整',category:'线上生产',story_id:11,status:'待修复'}],
        plans:[{id:70,title:'支付回归',version:'V2.0',total:10,passed:6,unexecuted:1,failed:1,blocked:1,skipped:1},
          {id:71,title:'通知送达',total:0,passed:0},{id:72,title:'无关计划',total:90,passed:80,blocked:10}]}
      window.vm=Vue.createApp({components:{DeliveryTrace},data:()=>({page:'需求跟踪矩阵',d,action:null}),
        methods:{go(...a){this.action=a},open(id){this.action=id},async act(a){this.action=a;this.d.tasks.find(t=>t.id===a.id).tracking_plan_id=a.plan_id;return a}}}).use(ElementPlus).mount('#app')
    })
    const button=name=>page.getByRole('button',{name,exact:true})
    const rows=page.locator('.rd-trace tbody tr')
    const shot=async name=>{if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'})}
    const check=async n=>assert.equal(await rows.count(),n)
    const pick=async (s,n)=>{await button(s).click();await check(n)}
    const search=page.getByLabel('搜索跟踪记录')
    await rows.first().waitFor()
    await check(6)
    await shot('需求跟踪矩阵')
    await pick('未拆分',2)
    await pick('未排期',1)
    await button('未拆任务').click()
    assert.deepEqual(await page.evaluate(()=>vm.action),['研发需求',13])
    await pick('未关闭 Bug',1)
    assert.match(await rows.innerText(),/原路返回/)
    await rows.getByText(/退款进度/).first().click()
    assert.equal(await page.evaluate(()=>vm.action),11)
    await rows.locator('summary').filter({hasText:'1 个'}).click()
    assert.doesNotMatch(await rows.innerText(),/文案调整/)
    await rows.getByText(/回调异常/).click()
    assert.equal(await page.evaluate(()=>vm.action),31)
    await pick('待验收',1)
    await pick('全部',6)
    await page.evaluate(()=>vm.d.project.product='=SUM(1,1)')
    await search.fill('SUM')
    await check(1)
    const download=page.waitForEvent('download')
    await button('导出 CSV').click()
    const data=fs.readFileSync(await (await download).path(),'utf8')
    assert.ok(data.includes("'=SUM(1,1)")&&!data.includes('退款进度'))
    await page.evaluate(()=>vm.d.project.product='订单管理')
    await search.fill('')
    await page.getByLabel('按迭代筛选').selectOption('9')
    await check(3)
    await page.evaluate(()=>vm.page='测试总览')
    await check(3)
    await shot('测试总览')
    assert.ok(await button('提交迭代 Bug').count()>0)
    await page.evaluate(()=>{vm.d.project.roles={};vm.d.users.pop()})
    assert.equal(await button('提交迭代 Bug').count(),0)
    assert.match((await rows.allInnerTexts()).join(''),/成员 #2/)
    await page.evaluate(()=>{vm.d.project.roles={1:['测试']};vm.d.users.push({id:2,name:'测试乙'})})
    assert.match(await page.locator('.rdt-stats').innerText(),/6\s*\/\s*10/)
    assert.doesNotMatch(await page.locator('.rd-trace').innerText(),/无关计划/)
    await pick('有阻塞',2)
    await pick('有失败',2)
    await page.getByLabel('指派给我').check()
    await check(1)
    await rows.getByText(/支付回归/).first().click()
    assert.deepEqual(await page.evaluate(()=>vm.action),['测试计划',70])
    await pick('未关联计划',1)
    await button('跟踪计划').click()
    await page.getByLabel('选择跟踪计划').selectOption('71')
    await button('保存跟踪').click()
    assert.deepEqual(await page.evaluate(()=>vm.action),{op:'task_track_plan',id:25,plan_id:71})
    await pick('计划未通过',2)
    await page.evaluate(()=>vm.d.plans=vm.d.plans.filter(p=>p.id!==71))
    assert.match(await rows.allInnerTexts().then(a=>a.join('')),/计划不可用/)
    await button('全部').click()
    await page.getByLabel('指派给我').uncheck()
    await page.evaluate(()=>vm.d.can_qa=false)
    assert.doesNotMatch(await page.locator('.rd-trace').innerText(),/支付回归|跟踪计划|有阻塞|计划未通过|#70/)
    for(const view of ['测试总览','需求跟踪矩阵']){
      await page.setViewportSize({width:390,height:840})
      await page.evaluate(v=>{vm.d.can_qa=true;vm.page=v},view)
      assert.ok(await page.locator('.rd-main').evaluate(x=>x.scrollWidth<=x.clientWidth+1))
      await shot(view+'-移动端')
    }
    await page.evaluate(()=>{vm.d.requests=[];vm.d.stories=[];vm.d.tasks=[]})
    assert.equal(await button('导出 CSV').isDisabled(),true)
    assert.deepEqual(errors,[])
    console.log('PASS trace, plan tracking, no QA, scoped CSV and mobile layouts')
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
