// Isolated browser fixture: keep a real SSE reader open across assistant switches.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const ui = path.resolve(__dirname,'../../frontend');

(async () => {
  const browser = await chromium.launch({channel:'chromium',headless:true,chromiumSandbox:true,
    executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:830}});
    page.setDefaultTimeout(6000);
    const errors=[], requests=[];
    page.on('pageerror',e=>errors.push(e.message));
    const job={title:'测试邮件',status:'failed',id:'one',retryable:true,messages:[{role:'bot',text:'请重试',cards:[]}]};
    const queued={title:'排队的任务',status:'queued',id:'two',interrupt_id:'queued-1',delegated:true,
      delegation:{sources:[],employee:'kasiqa'},messages:[]};
    let failedOnce=false, readRetries=0;
    await page.route('**/*', async route=>{
      const req=route.request(), {pathname} = new URL(req.url());
      if(pathname==='/' || pathname.startsWith('/static/'))
        return route.fulfill({path:path.join(ui,pathname==='/'?'index.html':pathname.slice(8))});
      if(pathname.endsWith('/interrupt')){
        requests.push([pathname, req.method(), req.postDataJSON()]);
        if(pathname==='/api/jobs/one/interrupt'){
          if(!failedOnce){
            failedOnce=true;
            return route.fulfill({status:503,json:{detail:'稍后重试中断'}});
          }
          job.interrupting=true;
          return route.fulfill({json:{status:'analysis',interrupting:true}});
        }
        Object.assign(queued,{status:'interrupted',interrupt_id:null,retryable:true});
        return route.fulfill({json:{status:'interrupted',interrupting:false}});
      }
      if(pathname==='/api/zentao/delegate/two/retry'){
        readRetries++;
        Object.assign(queued,{status:'reading',interrupt_id:'reading-2',retryable:false});
        return route.fulfill({json:{job_id:'two',status:'reading'}});
      }
      const responses={'/api/auth/me':{username:'test'},'/api/libraries':[{id:1}],'/api/meta':{},
        '/api/libraries/1/modules':[],'/api/jobs':[job,queued],'/api/jobs/one':job,'/api/jobs/two':queued,
        '/api/integrations/status':{zentao:true},'/api/cases':{items:[],total:0}};
      return route.fulfill({json:responses[pathname]||{}});
    });
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture');
      const realFetch=window.fetch;
      window.fetch=async (url,opts)=>{
        if(url!=='/api/chat/stream') return realFetch(url,opts);
        const action=JSON.parse(opts.body).card_action.type;
        window.lastAction=action;
        return new Response(new ReadableStream({start(ctrl){
          const send=event=>ctrl.enqueue(new TextEncoder().encode('data: '+JSON.stringify(event)+'\n\n'));
          window.finish=()=>{
            if(action==='retry') send({type:'interrupted',message:'已中断，进度已保留。'});
            send({type:'done'});
            ctrl.close();
          };
          if(action==='retry') send({type:'job',job_id:'one',interrupt_id:'stream-1'});
          send({type:'step',label:action==='retry'?'继续分析资料（已处理 1/3 段）':'提问中'});
        }}),{headers:{'Content-Type':'text/event-stream'}});
      };
    });
    const button=name=>page.getByRole('button',{name,exact:true});
    const open=async()=>{
      await page.goto('http://fixture.test/');
      await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    };
    const row=title=>page.locator('.job-row').filter({hasText:title});
    await open();
    await row(job.title).click();
    await page.setViewportSize({width:390,height:750});
    await button('重试').click();
    await button('确认执行').click();
    const progress=page.locator('.ai-msgs .steps').filter({hasText:'已处理 1/3 段'});
    await progress.waitFor();
    // The rating panel is taller than the mobile viewport remaining below the
    // header. The stop control must already be on-screen before any click.
    assert.ok(await progress.locator('button').evaluate(button=>{
      const {top,bottom}=button.closest('.ai-msgs').getBoundingClientRect();
      const btn=button.getBoundingClientRect();
      return btn.top>=top && btn.bottom<=bottom;
    }));
    await page.setViewportSize({width:1366,height:830});
    assert.equal(await page.evaluate(()=>window.lastAction),'retry');
    Object.assign(job,{status:'analysis',retryable:false,interrupt_id:'stream-1'});
    await progress.getByRole('button',{name:'中断',exact:true}).click();
    await page.getByText('稍后重试中断',{exact:true}).waitFor();
    await button('中断').click();
    await button('中断中').waitFor();
    assert.ok(await button('中断中').isDisabled());
    await button('＋ 添加助手').click();
    assert.equal(await button('中断中').count(),0);
    await page.locator('.employee-select').first().click();
    await button('中断中').waitFor();
    Object.assign(job,{status:'interrupted',retryable:true,interrupt_id:null,interrupting:false,
      messages:[{role:'bot',text:'已中断，进度已保留。',cards:[]}]});
    await page.evaluate(()=>window.finish());
    await button('继续处理').waitFor();
    await row(job.title).getByText('已中断',{exact:true}).waitFor();
    assert.equal(await button('中断').count(),0);

    await open();
    await row(queued.title).click();
    await button('中断').click();
    await button('继续处理').click();
    await button('中断').waitFor();
    assert.equal(readRetries,1);
    assert.deepEqual(requests,[
      ['/api/jobs/one/interrupt','POST',{interrupt_id:'stream-1'}],
      ['/api/jobs/one/interrupt','POST',{interrupt_id:'stream-1'}],
      ['/api/jobs/two/interrupt','POST',{interrupt_id:'queued-1'}]
    ]);
    queued.interrupting=true;
    await open();
    await row(queued.title).click();
    assert.ok(await button('中断中').isDisabled());
    await button('新对话').click();
    await page.locator('.ai-input textarea').fill('如何查看最近的结果？');
    await button('提问').click();
    await page.locator('.ai-msgs .jp-timeline').filter({hasText:'提问中'}).waitFor();
    assert.equal(await page.locator('.ai-msgs').getByRole('button',{name:/中断/}).count(),0);
    await page.evaluate(()=>window.finish());
    assert.deepEqual(errors,[]);
    console.log('PASS: stream interrupt, failure/retry, assistant switch, queue, resume, reload and ordinary question');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
