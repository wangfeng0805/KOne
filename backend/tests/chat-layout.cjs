// Render the workbench with a local story. Only static files may come from a running release.
const {chromium}=require('playwright')
const assert=require('node:assert/strict')
const path=require('node:path')
const root=path.resolve(__dirname,'../../frontend')
const job={id:'demo',title:'#2048 退款通知',status:'tasks',
  messages:[{role:'user',text:'禅道需求 #2048',cards:[]},
    {role:'bot',text:'需求已读取，请确认资料。关联研发任务 1 项。',
      process:[{id:'read',kind:'step',label:'读取禅道需求和关联资料',status:'ok',elapsed_ms:188}],
      cards:[{type:'zentao_story',job_id:'demo',story:{id:2048,title:'退款通知',product:'票务系统',url:'https://example.invalid/story'},
        tasks:[{id:3187,name:'退票后通知购票人',status:'已完成'}],taskSources:[],_taskChecked:[3187],
        sources:[{title:'退票通知说明',source_type:'zentao_story',type_label:'禅道需求',status:'ok',chars:255}],
        attachment_ids:[13],meta:{},_phase:'confirm'}]}]}
;(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
 try {
  const page=await browser.newPage({viewport:{width:1512,height:770}})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.setDefaultTimeout(6000)
  await page.addInitScript(()=>{
    localStorage.setItem('tc_token','fixture')
    localStorage.setItem('kasi.uiStyle','ai')
    for(const name of ['qa','overview'])localStorage.setItem('kasi.pane.v1.1.'+name,'{"folded":true}')
  })
  const data={
    '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{},product:{}}},
    '/api/home/contexts':{items:[],total:0,folders:[],projects:[],policy:null},
    '/api/platform':{agents:{kasiqa:{},product:{}},spaces:[]},'/api/meta':{},'/api/libraries':[{id:1}],
    '/api/libraries/1/modules':[],'/api/enterprise/features/tree':{products:[]},'/api/jobs':[job],'/api/jobs/demo':job,
    '/api/integrations/status':{zentao:true},'/api/cases':{items:[],total:0},
    '/api/jobs/demo/usage':{calls:3,cost:0,models:[],stages:{}}
  }
  await page.route('**/*',route=>{
    const req=route.request(),p=new URL(req.url()).pathname
    if(req.method()==='GET'&&(p==='/'||p.startsWith('/static/')))
      return process.env.KASI_STATIC_ORIGIN?route.continue():route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))})
    if(p==='/api/platform/runtime-logs/browser')errors.push(req.postDataJSON())
    return route.fulfill({json:data[p]||{}})
  })
  await page.goto(process.env.KASI_STATIC_ORIGIN||'http://fixture.test/')
  const panel=page.locator('.ai-panel.embedded')
  const button=name=>panel.getByRole('button',{name})
  await page.getByRole('button',{name:'打开小卡助手',exact:true}).click()
  await page.locator('.job-row').first().click()
  await panel.locator('[data-case-step="1"]').waitFor()
  const measure=async (label)=>{
    await panel.locator('.ai-msgs').evaluate(e=>{e.scrollTop=0})
    if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,label+'.png'),animations:'disabled'})
    const m=await panel.evaluate(p=>{
      const box=q=>p.querySelector(q).getBoundingClientRect()
      const msgs=box('.ai-msgs'), tools=box('.conversation-view-actions'), step=box('[data-case-step="1"]')
      return {toolbar:Math.round(box('.case-progress').top-p.getBoundingClientRect().top+p.scrollTop),
        chat:Math.round(msgs.height), width:msgs.width, unused:Math.round(msgs.width-step.width),
        overlap:tools.bottom>msgs.top,
        overflow:p.scrollWidth>p.clientWidth+1 || p.querySelector('.ai-msgs').scrollWidth>msgs.width+1}
    })
    console.log(label,m)
    return m
  }
  const normal=await measure('normal')
  await panel.locator('.zt-row input').fill('2049')
  await button(/全域对话/).click()
  const full=await measure('expanded')
  assert.ok(await panel.locator('.employee-bar').isHidden())
  assert.ok(await panel.locator('.zt-bar').isHidden())
  await button('任务用量').click()
  await page.locator('.task-usage').getByText(/已调用 3 次/).waitFor()
  await page.keyboard.press('Escape')
  await page.locator('.task-usage').waitFor({state:'hidden'})
  await button(/退出全域/).click()
  assert.equal(await panel.locator('.zt-row input').inputValue(),'2049')
  await page.setViewportSize({width:1280,height:740})
  const medium=await measure('medium')
  await page.setViewportSize({width:390,height:820})
  const phone=await measure('mobile')
  await button(/全域对话/).click()
  const mobileFull=await measure('mobile-expanded')
  await button(/退出全域/).press('Escape')
  await panel.locator('.zt-row input').waitFor()
  await button(/添加助手/).click()
  assert.equal(await panel.locator('.zt-row input').inputValue(),'')
  assert.match(await panel.locator('.employee-select[aria-pressed=true]').innerText(),/测试助手2/)
  await panel.locator('.employee-select').filter({hasText:'测试助手1'}).click()
  assert.match(await panel.locator('.employee-select[aria-pressed=true]').innerText(),/测试助手1/)
  assert.equal(await panel.locator('.zt-row input').inputValue(),'2049')
  const multi=await measure('mobile-tabs')
  await button(/全域对话/).click()
  await button('任务历史').click()
  await page.locator('.job-row').first().click()
  await panel.locator('.zt-row input').waitFor()
  await page.setViewportSize({width:844,height:390})
  const landscape=await measure('landscape')
  assert.ok(landscape.chat>=140)
  await panel.locator('.case-track button').nth(1).click()
  assert.ok(await panel.locator('[data-case-step="2"] > summary').evaluate(el=>{
    const rect=el.getBoundingClientRect()
    return rect.top>=0 && rect.bottom<=innerHeight
  }))
  assert.deepEqual(errors,[])
  assert.ok(normal.toolbar<=144 && normal.chat>=476)
  assert.ok(medium.toolbar<=190 && phone.toolbar<=256)
  assert.ok(full.toolbar<=56 && mobileFull.toolbar<=100)
  for(const m of [normal,full,medium,phone,mobileFull,multi,landscape]){
    assert.ok(m.unused<=36,'content should fill the available width with compact margins')
    assert.ok(!m.overlap,'actions must stay outside the transcript')
    assert.ok(!m.overflow)
  }
  console.log('PASS compact chat controls, width, focus mode, usage dialog and draft retention')
 } finally { await browser.close() }
})().catch(e=>{console.error(e);process.exitCode=1})
