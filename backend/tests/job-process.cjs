// The real QA workbench with isolated SSE and history fixtures. No model calls or writes.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const ui = path.resolve(__dirname,'../../frontend')
const step={id:'a',kind:'step',label:'核对需求资料',detail:'已读取 3 份资料',status:'ok',elapsed_ms:180}
const attempt={id:'b',kind:'model',label:'提取测试点',model:'sample-model',route:'本地',status:'running',references:3}
const finished={...attempt,status:'ok',elapsed_ms:1288,input_tokens:711,output_tokens:89}
const done={id:'c',kind:'result',label:'已整理 6 项测试点',status:'ok',elapsed_ms:1710}
const job={id:'one',title:'邮件对接',status:'decision',messages:[{role:'bot',text:'可继续追问',cards:[]}]}
;(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1440,height:920}})
    page.setDefaultTimeout(4500)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.route('**/*',route=>{
      const {pathname}=new URL(route.request().url())
      if(pathname==='/' || pathname.startsWith('/static/'))
        return route.fulfill({path:path.join(ui,pathname==='/'?'index.html':pathname.slice(8))})
      const replies={'/api/auth/me':{username:'test'},'/api/libraries':[{id:1}],'/api/meta':{},
        '/api/libraries/1/modules':[],'/api/jobs':[job],'/api/jobs/one':job,
        '/api/jobs/one/process':{status:job.status,running_process:[step,finished,{...done,label:'已核对执行依据'}]},
        '/api/integrations/status':{zentao:true},'/api/cases':{items:[],total:0}}
      return route.fulfill({json:replies[pathname]||{}})
    })
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'))
    async function open(){
      await page.goto('http://fixture.test/')
      await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click()
      await page.locator('.job-row').first().click()
      await page.getByText('可继续追问',{exact:true}).waitFor()
    }
    await open()
    await page.evaluate(()=>{
      const original=window.workspaceFetch || window.fetch
      window.workspaceFetch=(url,opts)=>{
        if(url!=='/api/chat/stream')return original(url,opts)
        return new Response(new ReadableStream({
          start(c){
            window.deliver=events=>{
              for(const event of events)c.enqueue(new TextEncoder().encode('data: '+JSON.stringify(event)+'\n\n'))
              if(events.at(-1)?.type==='done')c.close()
            }
          }
        }),{headers:{'Content-Type':'text/event-stream'}})
      }
    })
    const send=async(...events)=>page.evaluate(data=>window.deliver(data),events)
    const processEvent=event=>({type:'process',event})
    const panel=page.locator('.ai-msgs .jp-timeline').last()
    const toggle=panel.locator('.jp-toggle')
    const rating=page.locator('.job-rating')
    const shot=async name=>{if(process.env.KASI_SHOTS)await panel.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'})}
    await rating.waitFor()
    const ask=async()=>{
      const box=page.locator('.ai-footer textarea').first()
      await page.evaluate(()=>{delete window.deliver})
      await box.fill('这次需求如何处理？')
      await box.press('Enter')
      await page.waitForFunction(()=>!!window.deliver)
    }
    await ask()
    await send({type:'step',label:'旧版状态'},processEvent(step),processEvent(attempt))
    await toggle.waitFor()
    assert.equal(await toggle.getAttribute('aria-expanded'),'true')
    assert.ok(!await rating.isVisible())
    assert.match(await panel.innerText(),/已读取 3 份资料/)
    assert.doesNotMatch(await panel.innerText(),/旧版状态/)
    await shot('activity-running')
    assert.match(await panel.innerText(),/引用 3 项/)
    await page.getByRole('button',{name:/添加助手/}).click()
    await panel.waitFor({state:'hidden'})
    await send(processEvent({id:'d',kind:'tool',status:'ok',label:'检索用例库'}))
    assert.ok(!await panel.isVisible())
    await page.locator('.employee-select').first().click()
    await panel.getByText('检索用例库',{exact:true}).waitFor()
    await toggle.click()
    await send(processEvent(finished))
    assert.equal(await toggle.getAttribute('aria-expanded'),'false')
    await toggle.click()
    assert.equal(await panel.locator('li').count(),3)
    assert.doesNotMatch(await panel.innerText(),/Token|sample-model|向量/)
    await send(processEvent(done),{type:'token',text:'已处理。'},{type:'done'})
    await rating.waitFor()
    assert.equal(await toggle.getAttribute('aria-expanded'),'false')
    await toggle.click()
    assert.match(await panel.innerText(),/已整理 6 项测试点/)
    assert.equal(await panel.locator('li').count(),4)
    await shot('activity-complete')
    await ask()
    await send({type:'step',label:'正在检索资料'},{type:'step',label:'正在整理'})
    await panel.getByText('正在检索资料',{exact:true}).waitFor()
    await send({type:'error',message:'服务暂时不可用'},{type:'done'})
    await rating.waitFor()
    assert.match(await panel.innerText(),/失败/)
    await ask()
    await send({type:'error',message:'本次请求未完成'},{type:'done'})
    await rating.waitFor()
    await toggle.click()
    assert.doesNotMatch(await panel.innerText(),/正在等待/)
    const long=[{id:'omission',kind:'step',status:'warning',omitted:2,label:'已省略较早步骤'},...Array.from({length:30},(_,i)=>({...step,id:String(i)})),
      {...attempt,id:'prior',model:'<b>Example</b>'.repeat(6),status:'error',detail:'<img src=x onerror=alert(1)> 禅道地址：https://zentao.example.test/story-view-4482.html',reasoning_content:'PRIVATE',request:'SECRET'},
      finished,{...done,id:'end'}]
    job.messages.push({role:'bot',text:'回看测试点',process:long,cards:[],steps:['旧版状态']})
    await open()
    await toggle.waitFor()
    assert.equal(await toggle.getAttribute('aria-expanded'),'false')
    await toggle.click()
    assert.equal(await panel.locator('li').count(),long.length)
    assert.match(await panel.innerText(),/仅显示最近记录/)
    assert.doesNotMatch(await panel.innerText(),/PRIVATE|SECRET|旧版状态/)
    assert.match(await panel.innerText(),/失败/)
    assert.equal(await panel.locator('img').count(),0)
    assert.equal(await panel.locator('a.jp-link').getAttribute('href'),'https://zentao.example.test/story-view-4482.html')
    await page.setViewportSize({width:390,height:844})
    await shot('activity-phone')
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().width<=390))
    await page.setViewportSize({width:1440,height:920})
    job.status='analysis'
    job.running_process=[step,attempt]
    await open()
    await panel.getByText('已读取 3 份资料',{exact:true}).waitFor()
    assert.equal(await toggle.getAttribute('aria-expanded'),'true')
    assert.ok(!await rating.isVisible())
    await panel.getByText('已核对执行依据',{exact:true}).waitFor({timeout:6500})
    // A foreground follow-up has its own result even during a background job.
    const input=page.locator('.ai-footer textarea').first()
    const reply=page.locator('.msg.bot').filter({hasText:'追问已答复'})
    await page.route('**/api/chat/stream',route=>route.fulfill({
      contentType:'text/event-stream',
      body:[processEvent(step),{type:'token',text:'追问已答复'},{type:'done'}]
        .map(event=>'data: '+JSON.stringify(event)+'\n\n').join('')
    }))
    await input.fill('这次需求如何处理？')
    await input.press('Enter')
    await reply.waitFor()
    assert.equal(await reply.locator('.jp-phase').innerText(),'✓ 本次处理完成')
    job.status='decision'
    await rating.waitFor({timeout:8000})
    assert.equal(await reply.count(),1)
    await page.route('**/api/chat/stream',route=>route.fulfill({status:429,json:{detail:'提问队列已满'}}))
    await input.fill('再问一次')
    await input.press('Enter')
    const rejected=page.locator('.msg.bot').filter({hasText:'提问队列已满'})
    await rejected.waitFor()
    assert.equal(await rejected.locator('.jp-phase').innerText(),'处理失败')
    await open()
    assert.equal(await reply.count(),0)
    assert.deepEqual(errors,[])
    console.log('PASS QA timeline: live steps, updates, failures, old stream, history, mobile, pending assignment and rating')
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
