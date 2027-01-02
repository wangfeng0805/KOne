// Exercise the real workbench with synthetic, same-origin responses. No model calls or database writes.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const ui = path.resolve(__dirname, '../../frontend')
const knowledge = {kind:'knowledge', title:'退款规则', revision:3, location:'第 18 行', usage:'context'}
const candidate = {kind:'case', title:'异常重试', id:67, revision:2, usage:'match'}
const sources = [
  knowledge, candidate, {kind:'prd', title:'退款流程', revision:8, usage:'read'},
  {kind:'rule', title:'到账时限', usage:'cite'}, {kind:'case', title:'部分退款', id:10, usage:'reuse'},
  ...Array.from({length:5}, (_,i)=>({...knowledge,title:'退票须知 '+i})),
  {kind:'document', title:'<img src=x onerror=alert(1)>'+('长'.repeat(55)), usage:'read',
   url:'javascript:alert(1)', reasoning_content:'PRIVATE', text:'SECRET'}
]
const first={id:'s0',kind:'step',label:'分析需求与确认归属',status:'ok',detail:'已核对需求与参考资料',elapsed_ms:288,
  sources:[{kind:'story',title:'禅道需求 #201',usage:'read'},{kind:'prd',title:'售后退款流程',usage:'read',revision:8},knowledge,candidate]}
const job={id:'one',title:'售后退款',status:'decision',messages:[{role:'bot',text:'已整理',cards:[],process:[
  {id:'start',kind:'step',label:'核对任务设置',status:'ok'},first,
  {id:'c'.repeat(32),kind:'model',label:'生成测试点',status:'ok',references:1},
  {id:'s1',kind:'step',label:'核对生成依据',status:'ok',sources,source_count:sources.length+2}
]}]}
const model={id:'a'.repeat(32),route:'本地',label:'产品知识问答',status:'ok',references:2,model:'sample-model',elapsed_ms:1200,created_at:'2026-01-01T00:00:00Z'}
const receipt=Buffer.from(JSON.stringify({total:1,events:[model]})).toString('base64')
;(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1366,height:900}})
    page.setDefaultTimeout(4000)
    const errors=[],reads=[]
    const shot=async (name,target)=>{if(process.env.KASI_SHOTS)await target.screenshot({path:path.join(process.env.KASI_SHOTS,'sources-'+name+'.png'),animations:'disabled'})}
    page.on('pageerror',e=>errors.push(e.message))
    const data={
      '/api/auth/me':{username:'qa'},'/api/libraries':[{id:1}],'/api/meta':{},'/api/libraries/1/modules':[],
      '/api/jobs':[job],'/api/jobs/one':job,'/api/integrations/status':{zentao:true},'/api/cases':{items:[],total:0},
      '/api/cases/67':{id:67,status:'active',library_id:1,revision:2,title:'异常重试',steps:[{step:'再次提交',expected:'只退一次'}]},
      '/api/cases/67/history':[{revision:2,snapshot:{title:'不应读取旧修订',steps:[]}}],
      '/api/platform/my-activity':{items:[model,{...model,id:'b'.repeat(32),references:0}],running:[],finishing:[]}
    }
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'))
    await page.route('**/*',route=>{
      const req=route.request(),p=new URL(req.url()).pathname
      if(p==='/' || p.startsWith('/static/'))return route.fulfill({path:path.join(ui,p==='/'?'index.html':p.slice(8))})
      if(p==='/api/platform/my-activity/'+'c'.repeat(32)+'/sources')
        return route.fulfill({json:{sources:[{...knowledge,title:'复核退款规则'}],unavailable:0}})
      if(p==='/api/platform/my-activity/'+model.id+'/sources'){
        reads.push(req.headers().authorization)
        if(reads.length===1)return route.fulfill({json:{sources:[knowledge],unavailable:1}})
        if(reads.length===2)return route.fulfill({json:{sources:[],unavailable:2}})
        if(reads.length===3)return route.fulfill({status:404,json:{detail:'SECRET'}})
        return route.fulfill({json:{sources:[knowledge],unavailable:1}})
      }
      function stream(...events){
        return route.fulfill({contentType:'text/event-stream',body:events.map(e=>'data: '+JSON.stringify(e)+'\n\n').join('')})
      }
      if(p==='/api/home/assistant'){
        const body=req.postDataJSON()
        if(body.use_model && body.question==='中断测试')return stream(
          {type:'step',stage:'start',label:'已接收提问',elapsed_ms:8},
          {type:'error',status:504,message:'本次中断'})
        if(body.use_model)return stream({type:'step',stage:'intent',label:'本次意图识别',elapsed_ms:50},
          {type:'done',result:{answer:'建议查询缺陷',mode:'model'},receipt})
        return route.fulfill({json:body.question==='产品规则'?{mode:'handoff',intent:'product'}:{mode:'rule',can_classify:true,answer:'请选择'}})
      }
      if(p==='/api/platform/product')return stream({type:'step',stage:'retrieve',label:'查询文档',elapsed_ms:10},
        {type:'done',receipt,result:{mode:'model',answer:'请参看 [2]',sources:[
          {id:'one',title:'售后说明',revision:1,text:'检索节选'},
          {id:'two',title:'退款规则',revision:2,text:'核准摘要',summary_only:true,local_url:'javascript:alert(1)'}
        ]}})
      return route.fulfill({json:data[p]||{}})
    })
    await page.goto('http://fixture.test/')
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click()
    await page.locator('.job-row').first().click()
    const timeline=page.locator('.ai-msgs .jp-timeline').last()
    await timeline.locator('.jp-toggle').click()
    const group=timeline.locator('.aia-sources').last()
    assert.equal(await timeline.locator('.jp-body ol').evaluate(el=>el.scrollTop),0)
    assert.match(await timeline.locator('.jp-toggle').innerText(),/15 条来源记录/)
    await group.getByText(/生成参考/).first().waitFor()
    const filter=timeline.getByRole('button',{name:'只看来源'})
    const all=timeline.getByRole('button',{name:'全部步骤'})
    const setup=timeline.locator('.jp-body').getByText('核对任务设置',{exact:true})
    await setup.waitFor()
    await filter.click()
    assert.equal(await filter.getAttribute('aria-pressed'),'true')
    assert.ok(!await setup.isVisible())
    await shot('overview',timeline)
    const modelRows=timeline.getByRole('button',{name:/关联资料 1 项/})
    await modelRows.click()
    await timeline.getByText(/复核退款规则/).waitFor()
    await modelRows.click()
    await group.getByRole('button',{name:/再显示/}).click()
    assert.match(await group.innerText(),/PRD.*退款流程/s)
    assert.match(await group.innerText(),/已引用/)
    assert.match(await group.innerText(),/已复用/)
    assert.match(await group.innerText(),/另有 2 项/)
    assert.doesNotMatch(await group.innerText(),/PRIVATE|SECRET/)
    assert.equal(await group.locator('img,a').count(),0)
    await group.getByRole('button',{name:/异常重试/}).click()
    await group.getByText('只退一次').waitFor()
    assert.doesNotMatch(await group.innerText(),/不应展示当前版/)
    await shot('task',timeline)
    await group.getByRole('button',{name:'关闭预览'}).click()
    Object.assign(data['/api/cases/67'],{revision:3,steps:[{step:'不应展示当前版'}]})
    await group.getByRole('button',{name:/异常重试/}).click()
    await group.getByText(/暂时无法查看此用例/).waitFor()
    assert.doesNotMatch(await group.innerText(),/不应读取旧修订|不应展示当前版|只退一次/)
    await group.getByRole('button',{name:'关闭预览'}).click()
    Object.assign(data['/api/cases/67'],{revision:2,status:'deleted'})
    await group.getByRole('button',{name:/异常重试/}).click()
    await group.getByText(/暂时无法查看此用例/).waitFor()
    assert.doesNotMatch(await group.innerText(),/不应展示当前版/)
    await page.setViewportSize({width:390,height:844})
    assert.ok(await timeline.evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.clientWidth<=390))
    assert.ok(await group.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await all.click()
    await setup.waitFor()
    await filter.click()
    assert.ok(!await setup.isVisible())
    assert.equal(await timeline.locator('.jp-body ol').evaluate(el=>el.scrollTop),0)
    assert.ok(await timeline.locator('.jp-filter').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await shot('task-phone',timeline)
    await page.getByRole('button',{name:'AI 处理过程',exact:true}).click()
    const drawer=page.locator('.aia-drawer:visible')
    const toggle=drawer.getByRole('button',{name:/关联资料 2 项/})
    await toggle.waitFor()
    assert.equal(reads.length,0)
    await toggle.click()
    await drawer.getByText(/1 项资料暂不可查看/).waitFor()
    assert.match(await drawer.innerText(),/退款规则/)
    assert.match(await drawer.innerText(),/未登记/)
    await shot('phone',drawer)
    await toggle.click()
    await toggle.click()
    await drawer.getByText(/2 项资料暂不可查看/).waitFor()
    assert.doesNotMatch(await drawer.innerText(),/退款规则/)
    await page.keyboard.press('Escape')
    data['/api/auth/me']={id:1,username:'qa',agents:{kasiqa:{},product:{}},workspace_actions:[]}
    data['/api/platform/work-report']={kasiqa:{tasks:[],running:[],queued:[]},delegated:{tasks:[],running:[],queued:[],workers:[]}}
    await page.evaluate(()=>localStorage.setItem('kasi.uiStyle','ai'))
    await page.setViewportSize({width:1366,height:900})
    await page.reload()
    const home=page.locator('.ai-native-home')
    const ask=async text=>{const q=home.locator('.hc-composer textarea');await q.fill(text);await q.press('Enter')}
    await ask('请帮我看看')
    await home.getByRole('button',{name:'用模型识别'}).first().click()
    const panel=home.locator('.desk-result .aia-receipt').last()
    await panel.locator('summary').click()
    await panel.getByText('本次意图识别').waitFor()
    await panel.getByRole('button',{name:/关联资料 2 项/}).click()
    await panel.getByRole('button',{name:'重试'}).click()
    await panel.getByText(/退款规则/).waitFor()
    assert.doesNotMatch(await panel.innerText(),/SECRET/)
    assert.deepEqual(reads,Array(4).fill('Bearer fixture'))
    await ask('产品规则')
    const progress=home.locator('.pq-progress').last()
    await progress.locator('summary').first().click()
    await progress.getByText(/已引用/).waitFor()
    await shot('product',home.locator('.hc-turn.assistant').last())
    await progress.getByRole('button',{name:/退款规则/}).click()
    await home.locator('.pq-source[open]').getByText('核准摘要').waitFor()
    assert.equal(await home.locator('.pq-source[open] a,.pq-source[open] button').count(),0)
    await page.setViewportSize({width:390,height:844})
    const call=progress.locator('.aia-receipt')
    await call.locator('summary').click()
    await call.getByRole('button',{name:/关联资料 2 项/}).click()
    await call.getByText(/1 项资料暂不可查看/).waitFor()
    assert.ok(await call.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    assert.ok(await call.locator('.aia-related').evaluate(el=>el.clientWidth>el.closest('.aia-receipt').clientWidth*0.65))
    await shot('product-phone',progress)
    await page.setViewportSize({width:1366,height:900})
    await ask('中断测试')
    await home.getByText('中断测试',{exact:true}).waitFor()
    await home.getByRole('button',{name:'用模型识别'}).last().click()
    await home.getByRole('button',{name:'重新生成'}).waitFor()
    await home.locator('.hc-composer .aia-receipt summary').click()
    await home.getByText('已接收提问').waitFor()
    // The bundled editor receives knowledge hits without a model receipt in fallback mode.
    await page.evaluate(async()=>{
      const {default:Prd}=await import('/static/prd-editor.js')
      const mount=document.body.appendChild(document.createElement('div'))
      const api=async url=>url.includes('/ask')?{answer:'仅匹配资料',sources:[{title:'售后政策',id:'ek:1:2:3'}]}:{items:[],comments:[]}
      Vue.createApp(Prd,{api,modelValue:'退款流程',library:1,feature:22,title:'示例 PRD'})
        .use(ElementPlus).component('ai-receipt',AiActivity.Receipt).mount(mount)
    })
    await page.locator('.pd-ai-btn').click()
    const editor=page.locator('.pd-ai-panel')
    await editor.locator('.pd-ai-quick button').first().click()
    await editor.locator('.aia-receipt summary').click()
    await editor.getByText(/售后政策/).waitFor()
    assert.match(await editor.innerText(),/检索命中/)
    assert.doesNotMatch(await editor.innerText(),/已引用/)
    // Polling returns a fresh array even when no permissions or versions changed.
    await editor.getByRole('button',{name:'关闭小卡'}).click()
    await page.evaluate(rows=>{
      const mount=document.body.appendChild(document.createElement('div'))
      mount.setAttribute('id','polled-sources')
      window.polled=Vue.ref(rows)
      const api=async()=>({id:67,revision:2,status:'active',library_id:1,title:'异常重试',steps:[{step:'核对回读'}]})
      Vue.createApp({render:()=>Vue.h(AiActivity.Sources,{sources:polled.value})})
        .provide('activityAccess',{api,libraryId:Vue.ref(1),canQA:Vue.ref(true)}).mount(mount)
    },sources)
    const polled=page.locator('#polled-sources')
    await polled.getByRole('button',{name:/再显示/}).click()
    await polled.getByRole('button',{name:/异常重试/}).click()
    await polled.getByText(/核对回读/).waitFor()
    await page.evaluate(rows=>{window.polled.value=rows},sources)
    assert.match(await polled.innerText(),/核对回读/)
    assert.match(await polled.innerText(),/退票须知 4/)
    await page.evaluate(rows=>{window.polled.value=rows},[knowledge])
    assert.doesNotMatch(await polled.innerText(),/核对回读|异常重试/)
    assert.deepEqual(errors,[])
    console.log('PASS process sources: timeline, revision, safe display, mobile, permission refresh, retry, home SSE and citation navigation')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
