// 真页面、隔离接口。用可控的回复顺序验证首页不会串用会话或覆盖草稿。
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:940}});
    page.setDefaultTimeout(6500);
    const errors=[], reads=[], assigned=[], retry=[];
    let allowDetail;
    const detailReady=new Promise(resolve=>{allowDetail=resolve});
    page.on('pageerror', e=>errors.push(e.message));
    const mine={tasks:[],running:[],queued:[]}, team={tasks:[],running:[],queued:[],workers:[]};
    const story={id:'mine',title:'#4482 个人读取',status:'queued',wait_seconds:12,reason:'账号并发已满',priority:1};
    const delegated={id:'auto',title:'#6732 自动委派',status:'queued',wait_seconds:3,reason:'等待空闲员工',priority:1};
    const instruction='用例编写 禅道号4482';
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture');
      localStorage.setItem('kasi.uiStyle','ai');
      const original=window.fetch;
      window.questions=[];
      window.fetch=(url, options)=>{
        if(url!=='/api/chat/stream') return original(url, options);
        const body=JSON.parse(options.body);
        const stream=new ReadableStream({start(controller){
          function send(event){controller.enqueue(new TextEncoder().encode('data: '+JSON.stringify(event)+'\n\n'))}
          const waiting=window.questions.length===1;
          window.questions.push({body,send,finish(text){
            send({type:'token',text});send({type:'done'});controller.close();
          }});
          send({type:'step',waiting,label:waiting?'提问已排队，资源可用后将优先处理。':'检索用例'});
        }});
        return Promise.resolve(new Response(stream,{headers:{'Content-Type':'text/event-stream'}}));
      };
    });
    await page.route('**/*', async route=>{
      const req=route.request(), p=new URL(req.url()).pathname;
      if(p==='/' || p.startsWith('/static/')) return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/zentao/story'){
        reads.push(req.postDataJSON());mine.queued=[story];
        return route.fulfill({status:202,json:{job_id:story.id,status:story.status}});
      }
      if(p==='/api/zentao/story/mine/retry'){
        retry.push(p);mine.tasks=[];story.status='tasks';mine.tasks=[story];
        return route.fulfill({status:202,json:{job_id:'mine',status:'tasks'}});
      }
      if(p==='/api/zentao/delegate'){
        assigned.push(req.postDataJSON());team.queued=[delegated];
        return route.fulfill({status:202,json:{job_id:'auto',status:'queued'}});
      }
      if(p==='/api/jobs/mine')await detailReady;
      const card={type:'zentao_story',story:{id:4482,title:'个人读取'},sources:[],tasks:[],_phase:'done',home_note:instruction};
      const data={
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{}}},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[],
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0},'/api/integrations/status':{zentao:true},
        '/api/platform/work-report':{kasiqa:mine,delegated:team},
        '/api/jobs':[...mine.tasks,...mine.queued,...team.queued,...team.running],
        '/api/jobs/mine':{...story,personal_read:story.status==='failed',retryable:story.status==='failed',
          messages:[{role:'bot',text:'读取任务',cards:story.status==='tasks'?[card]:[]}]}
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.goto('http://fixture.test/');
    const button=name=>page.getByRole('button',{name,exact:true});
    const home=()=>button('首页').click();
    const start=async text=>{
      const field=page.locator('.ai-native-home textarea').first();
      await field.fill(text);await field.press('Enter');
    };
    const chat=page.locator('.ai-input textarea');
    const selected=page.locator('.employee-card.selected');
    const progress=page.locator('.nw-progress');
    await button('继续对话').click();
    await chat.fill('未发送的原始草稿');
    await button('＋ 添加助手').click();
    await page.locator('.employee-select').first().click();
    await home();
    await start('退款场景怎么测？');
    await page.waitForFunction(()=>questions.length===1);
    assert.equal(await selected.locator('strong').innerText(),'测试助手2');
    assert.equal(await page.locator('.employee-card').count(),2);
    await home();
    await start('联票场景怎么测？');
    await page.waitForFunction(()=>questions.length===2);
    assert.equal(await selected.locator('strong').innerText(),'测试助手3');
    const questions=await page.evaluate(()=>window.questions.map(q=>q.body));
    assert.notEqual(questions[0].session_id,questions[1].session_id);
    assert.equal(questions[1].job_id,null);
    await home();
    await progress.getByText(/提问已排队/).waitFor();
    await start(instruction);
    await button('自己测试').click();
    await progress.getByText(story.title,{exact:true}).waitFor();
    assert.equal(reads.length,1);
    assert.match(reads[0].request_id,/^[0-9a-f]{32}$/);
    assert.equal(reads[0].note,instruction);
    assert.match(await progress.innerText(),/已等待 12 秒.*账号并发已满/);
    await start('#6732');
    await button('交给数字员工').click();await button('确认委派').click();
    await progress.getByText(delegated.title,{exact:true}).waitFor();
    assert.equal(assigned.length,1);
    assert.equal(assigned[0].worker_id,undefined);
    await page.locator('.assign-story:visible').waitFor({state:'hidden'});
    if (process.env.KASI_SHOTS) await progress.screenshot({path:path.join(process.env.KASI_SHOTS,'home-queue.png')});
    await page.setViewportSize({width:390,height:844});
    assert.ok(await progress.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await page.setViewportSize({width:1440,height:940});
    await page.evaluate(()=>window.questions[1].send({type:'step',waiting:false,label:'已接单，正在处理提问'}));
    await progress.getByText(/已接单，正在处理提问/).waitFor();
    team.queued=[];team.running=[{...delegated,status:'analysis',worker_name:'小卡 02',run_seconds:5}];
    mine.queued=[];story.status='failed';mine.tasks=[story];
    // 等待首页自动刷新，不点手动刷新。
    await progress.getByText(/小卡 02/).waitFor();
    assert.match(await progress.innerText(),/已运行 5 秒.*正在分析需求/);
    const loading=page.waitForRequest('**/api/jobs/mine');
    await page.locator('.nw-list button').filter({hasText:story.title}).click();
    await loading;
    // 打开个人任务的短暂锁定期间仍可从首页发送新提问，不能把回复写入正在加载的任务。
    await home();
    await start('核销场景怎么测？');
    await page.waitForFunction(()=>questions.length===3);
    await progress.getByText('测试助手5',{exact:true}).waitFor();
    await page.evaluate(()=>window.questions[2].finish('核销回答'));
    allowDetail();
    await button('继续对话').click();
    await button('重试').click();
    const note=page.locator('.material-review textarea');
    await note.waitFor();
    assert.equal(await note.inputValue(),instruction);
    assert.equal(retry.length,1);
    await page.locator('.employee-select').filter({hasText:'测试助手5'}).click();
    await page.getByText('核销回答',{exact:true}).waitFor();
    await home();
    await progress.locator('button').filter({hasText:'测试助手3'}).click();
    // 两个助手交错收到同名步骤，独立记录完成状态和内容。
    await page.evaluate(()=>{
      const progress=(label,status)=>({type:'process',event:{id:'same-id',kind:'step',label,status}});
      window.questions[1].send(progress('核对联票规则','running'));
      window.questions[0].send(progress('核对退款规则','ok'));
      window.questions[1].send(progress('核对联票规则','ok'));
      window.questions[1].finish('联票回答');
      window.questions[0].finish('退款回答');
    });
    const timeline=page.locator('.ai-msgs .jp-timeline');
    const verify=async label=>{
      await timeline.getByText('✓ 本次处理完成',{exact:true}).waitFor();
      await timeline.getByRole('button').click();
      assert.deepEqual(await timeline.locator('.jp-label').allTextContents(),[label]);
    };
    await page.getByText('联票回答',{exact:true}).waitFor();
    await verify('核对联票规则');
    await page.locator('.employee-select').nth(1).click();
    await page.getByText('退款回答',{exact:true}).waitFor();
    await verify('核对退款规则');
    await page.locator('.employee-select').first().click();
    assert.equal(await chat.inputValue(),'未发送的原始草稿');
    assert.deepEqual(errors,[]);
    console.log('首页并行提问、复用空闲助手、本人排队与重试、委派进度及草稿隔离通过');
  } finally { await browser.close() }
})().catch(e=>{console.error(e);process.exitCode=1});
