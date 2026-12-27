const {chromium}=require('playwright')
const path=require('node:path')
const assert=require('node:assert/strict')
;(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
 try{
  const page=await browser.newPage()
  page.setDefaultTimeout(2500)
  const root=path.resolve(__dirname,'../../frontend')
  await page.setContent('<div id="app"><delivery-dispatch :d="d" :go="go" :act="act" page="待指派"/></div>')
  for(const f of ['vendor/vue.global.prod','delivery-dispatch'])await page.addScriptTag({path:path.join(root,f+'.js')})
  await page.evaluate(()=>{
    const data={admin:true,me:1,users:[{id:1,name:'甲'},{id:2,name:'乙'}],project:{lead:1,roles:{1:['研发负责人'],2:['测试']}},
     stories:[{id:7,iteration_id:6,title:'退款',request_id:1,linked_request_ids:[2],status:'开发中',assignee:1,created:'2026-01-05',skip_lanes:['前端B']}],
     requests:[{id:1,expected_date:'2027-01-08'},{id:2,expected_date:'2027-01-02'}],iterations:[],tickets:[],
     tasks:[{id:8,story_id:7,iteration_id:6,title:'接口',type:'后端',assignee:1,status:'开发中'},{id:9,story_id:7,iteration_id:6,title:'验证',type:'测试',assignee:2,status:'未开始'}],
     bugs:[{id:10,title:'待测问题',assignee:1,fixer:2,status:'待分流',dispatch_mark:'暂不做'}]}
    window.actions=[]
    Vue.createApp({components:{DeliveryDispatch},setup(){
      const d=Vue.reactive(data)
      return {d,go:(...x)=>actions.push(x),act:x=>{actions.push(x);if(x.op==='dispatch_mark')d.bugs[0].dispatch_mark=x.mark;else d.stories[0].skip_lanes.push(x.lane)}}
    }}).mount('#app')
  })
  const click=n=>page.getByRole('button',{name:n}).first().click()
  const body=()=>page.locator('tbody').innerText()
  assert.match(await body(),/2027-01-02/)
  await page.getByLabel('还没拆的岗位').selectOption('后端')
  assert.equal(await page.locator('tbody tr').count(),0)
  await page.getByLabel('还没拆的岗位').selectOption('前端C')
  await click('前端C 标为不需要')
  await click('已指派')
  await page.getByLabel('还没拆的岗位').selectOption('')
  assert.match(await body(),/退款/)
  await click(/^任务 /)
  assert.match(await body(),/验证/)
  await click('待指派')
  assert.match(await body(),/接口/)
  assert.doesNotMatch(await body(),/验证/)
  await click(/^Bug /)
  assert.equal(await page.locator('tbody tr').count(),0)
  assert.match(await page.locator('p.rd-muted').first().innerText(),/暂停该项的协作交接和催办/)
  await page.getByLabel('显示暂不做').check()
  assert.match(await body(),/待指派测试/)
  await click('恢复跟进')
  assert.deepEqual(await page.evaluate(()=>actions),[{op:'dispatch_lane',id:7,lane:'前端C',skip:true},{op:'dispatch_mark',id:10,mark:''}])
  console.log('PASS dispatch filters, date, assignment, restore')
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
