// The six stages and the actual result cards must use the same names and state.
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
const path=require('node:path')
const root=path.resolve(__dirname,'../../frontend')
const job={id:'example',title:'#3021 会员退款规则',status:'coverage'}
const story={job_id:job.id,type:'zentao_story',_phase:'done',story:{id:3021,title:'会员退款规则',product:'会员中心'},
  sources:[{title:'退款需求',source_type:'zentao_story',status:'ok',chars:781}],tasks:[{id:41,name:'计算退款金额'}],
  taskSources:[{title:'计算退款金额',source_type:'zentao_task',status:'ok',chars:128}]}
const decision={job_id:job.id,type:'decision_card',hierarchy:{product:'会员中心'},_submitted:true,questions:[],scope_options:['退款']}
const coverage={job_id:job.id,type:'coverage',revision:1,cursor:2,total_parts:2,analysis:{status:'completed',batches:1},
  items:['按实付金额退款','重复退款拦截','退还已使用的优惠券'].map((point,i)=>({id:'T0'+(i+1),point,dimension:'退款',action:'新增',selected:true}))}
const messages=[{role:'user',text:'为禅道需求 #3021 编写测试用例'},
  {role:'bot',text:'已读取需求和关联任务。',cards:[story],process:[{id:'a',kind:'step',label:'读取需求',status:'ok'}]},
  {role:'user',text:'请基于禅道研发需求「会员退款规则」和已读取的资料，先确认归属菜单、版本与待定问题，再批量生成测试用例。'},
  {role:'bot',cards:[decision],process:[{id:'b',kind:'step',label:'核对测试范围',status:'ok'}]},
  {role:'user',text:'确认需求，分析测试点'},
  {role:'bot',text:'请确认本次要覆盖的测试点。',cards:[coverage],process:[
    {id:'c',kind:'model',label:'向量化',model:'BAAI/bge',status:'ok'},
    {id:'d',kind:'step',label:'检索知识库',status:'ok',detail:'找到 1 份参考资料'},
    {id:'e',kind:'result',label:'已提取 3 个测试点',status:'ok'}]}]
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1512,height:850}})
    const errors=[]
    page.on('pageerror',e=>{errors.push(e.message);console.error(e.message)})
    page.setDefaultTimeout(5000)
    await page.route('**/*',route=>{
      const req=route.request(),p=new URL(req.url()).pathname
      if(req.method()==='GET' && (p==='/'||p.startsWith('/static/')))
        return process.env.KASI_STATIC_ORIGIN?route.continue():route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))})
      const data={'/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试助手'}}},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[],'/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/integrations/status':{zentao:true},'/api/enterprise/features/tree':{products:[]},'/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},'/api/cases':{items:[],total:0},
        '/api/jobs':[job],'/api/jobs/example':{...job,messages}}
      return route.fulfill({json:data[p]||{}})
    })
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture')
      localStorage.setItem('kasi.uiStyle','ai')
      for(const name of ['qa','overview'])localStorage.setItem('kasi.pane.v1.1.'+name,'{"folded":true}')
    })
    await page.goto(process.env.KASI_STATIC_ORIGIN||'http://fixture.test/')
    await page.getByRole('button',{name:'打开小卡助手',exact:true}).click()
    await page.locator('.job-row').filter({hasText:job.title}).click()
    const nav=page.locator('.case-progress')
    const section=n=>page.locator('.ai-msgs [data-case-step="'+n+'"]')
    const jump=n=>nav.locator('.case-track button').nth(n-1)
    const shot=async name=>{if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'})}
    await nav.waitFor()
    assert.equal(await nav.locator('.case-track button').count(),6)
    assert.match(await nav.innerText(),/已完成 4 \/ 6 步/)
    assert.match(await nav.locator('.case-track [aria-current]').innerText(),/审核范围/)
    // Completed steps (1-4) auto-collapse along with their user prompts; current step (5) auto-expands.
    for(const n of [1,2,3,4])assert.equal(await section(n).evaluate(el=>el.open),false)
    assert.equal(await section(5).evaluate(el=>el.open),true)
    assert.equal(await page.locator('.msg.user').count(),0)
    assert.equal(await section(1).locator('.step-prompt').isVisible(),false)
    assert.equal(await section(3).locator('.step-prompt').isVisible(),false)
    assert.equal(await section(4).locator('.step-prompt').isVisible(),false)
    for(const [i,name] of ['读取需求','确认资料','分析与确认','提取测试点','审核范围'].entries()){
      const summary=section(i+1).locator(':scope > summary')
      assert.ok((await summary.innerText()).includes('第 '+(i+1)+' 步 · '+name))
      await jump(i+1).click()
      assert.ok(await section(i+1).evaluate(el=>el.open && el.contains(document.activeElement)))
      if(i===2)assert.match(await section(3).locator('.step-prompt').innerText(),/会员退款规则/)
      if(i===3)assert.match(await section(4).locator('.step-prompt').innerText(),/确认需求，分析测试点/)
      await summary.click()
      assert.equal(await section(i+1).evaluate(el=>el.open),false)
    }
    await jump(1).click()
    await jump(2).click()
    await section(1).locator(':scope > summary').click()
    assert.equal(await page.locator('.zt-card').isVisible(),false)
    assert.equal(await section(2).locator('.task-row').isVisible(),true)
    await jump(4).click()
    await section(4).locator('.jp-toggle').click()
    assert.doesNotMatch(await section(4).innerText(),/向量|Token|BAAI|AI 处理过程|模型调用/)
    assert.match(await section(4).innerText(),/找到 1 份参考资料/)
    await shot('progress')
    assert.equal(await jump(1).evaluate(el=>getComputedStyle(el).cursor),'pointer')
    assert.equal(await jump(5).evaluate(el=>getComputedStyle(el).cursor),'pointer')
    assert.equal(await jump(6).evaluate(el=>getComputedStyle(el).cursor),'default')
    await jump(6).click()
    assert.equal(await nav.locator('li:visible').count(),6)
    assert.match(await nav.locator('li').first().innerText(),/关联任务 1 项/)
    assert.match(await nav.locator('li').last().innerText(),/待处理/)
    assert.equal(await nav.locator('li button').first().evaluate(el=>getComputedStyle(el).cursor),'pointer')
    assert.equal(await nav.locator('li button').nth(4).evaluate(el=>getComputedStyle(el).cursor),'pointer')
    assert.equal(await nav.locator('li button').last().evaluate(el=>getComputedStyle(el).cursor),'default')
    await shot('overview')
    await nav.locator('li button').first().click()
    assert.ok(await section(1).evaluate(el=>el.open))
    await page.getByRole('button',{name:/全域对话/}).click()
    await jump(1).click()
    await shot('wide')
    // Reopen a saved job with a mixture of accepted and pending drafts. Collapsing
    // the step keeps the tester's current selection, without triggering a write.
    await page.getByRole('button',{name:/退出全域/}).click()
    job.status='partial'
    coverage._submitted=true
    messages.push({role:'bot',cards:[{type:'case_drafts',items:coverage.items.map((item,i)=>({
      title:item.point,priority:1,case_type:'功能测试',draft_id:'draft'+i,point_ids:[item.id],
      steps:[{step:'提交申请',expected:'按规则处理退款'}],accepted_case_id:i===0?23:null
    }))}]})
    await page.locator('.job-row').filter({hasText:job.title}).click()
    await section(6).waitFor()
    assert.match(await nav.innerText(),/已完成 6 \/ 6 步/)
    assert.match(await section(6).locator(':scope > summary').innerText(),/待审核 2 条.*已采纳 1 条/)
    const check=section(6).locator('.draft input[type=checkbox]').first()
    await section(6).getByRole('button',{name:'反选'}).click()
    assert.equal(await check.isChecked(),false)
    await section(6).locator(':scope > summary').click()
    assert.ok(await section(6).locator('.draft').first().isHidden())
    await jump(6).click()
    assert.equal(await check.isChecked(),false)
    await shot('drafts')
    for(const width of [1280,768,390]){
      await page.setViewportSize({width,height:800})
      await jump(5).click()
      assert.ok(await nav.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    }
    const results=await page.evaluate(([story,decision,coverage])=>{
      const inspect=(status,cards,extra={})=>{
        const plan=window.JobProcess.plan(status,[{role:'bot',cards,...extra}])
        return plan&&[plan.current,plan.done,plan.steps[5].state]
      }
      return [inspect('tasks',[story]),inspect('decision',[decision]),inspect('analysis',[decision]),
        inspect('coverage',[{...coverage,cursor:1}]),inspect('coverage',[{...coverage,recovery:{reason:'需要核对'}}]),
        inspect('failed',[{...coverage,_submitted:true}]),inspect('drafts',[coverage,{type:'case_drafts',items:[{}]}]),
        inspect('partial',[coverage,{type:'case_drafts',items:[{}],recovery:{missing:['T02']}}]),
        inspect('completed',[{...decision,_ignoredScopes:['退款']}]),inspect(undefined,[])]
    },[story,decision,coverage])
    assert.deepEqual(results,[[2,1,'pending'],[3,2,'pending'],[4,3,'pending'],[4,3,'pending'],[4,3,'pending'],
      [6,5,'current'],[6,6,'done'],[6,5,'current'],[3,3,'skipped'],null])
    assert.deepEqual(errors,[])
    console.log('PASS six-step navigation, whole-card collapse, evidence, responsive layout and progress states')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
