// The real workbench with synthetic responses only. No server, user data or DB.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64');
const root = path.resolve(__dirname, '../../frontend');
const base = '/api/platform/traces';
const at = '2026-12-20T18:35:08+00:00';
const job = {job_id:'a1'.repeat(16),story_id:'128',actor:'test01',mode:'delegated',title:'#128 退款完成后更新订单状态',
  status:'completed',rating:2,rating_images:[7],rating_comment:'未覆盖失败重试\n应验证订单状态',updated_at:at,calls:3,errors:1,tickets:1};
const other = {...job,job_id:'b2'.repeat(16),mode:'manual',actor:'test02',rating:0,rating_images:[],rating_comment:'',calls:0,errors:0,tickets:0,status:'tasks'};
const timeline = {
  job, retention_days:30,
  events:[
    {id:'1',kind:'stage',label:'读取禅道需求',status:'ok',created_at:at,summary:'已读取 2 个研发任务',code_version:'v2026.12',has_detail:true},
    {id:'2',kind:'model',label:'生成用例',status:'error',created_at:at,model:'test-model',elapsed_ms:1540,
      prompt:'draft.v1-0ce',input_tokens:128,output_tokens:0,summary:'请求超时，等待重试',has_detail:true},
    {id:'4',kind:'model',label:'容量检查',status:'blocked',created_at:at,has_detail:false},
    {id:'3',kind:'action',label:'重试生成',created_at:at,status:'ok',has_detail:false}],
  feedback:[{id:28,created_at:at,content:'未覆盖分次退款',reply:'已补充',status:'resolved'}]
};
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:920}});
    page.setDefaultTimeout(3500);
    const calls=[],puts=[],errors=[];
    let role='member',days=30,revoked=false;
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>{
      const req=route.request(),url=new URL(req.url()),p=url.pathname;
      if(p==='/'||p.startsWith('/static/'))return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/jobs/'+job.job_id+'/rating/images/7'){
        assert.ok(req.headers().authorization);
        return route.fulfill({contentType:'image/png',body:png});
      }
      if(p==='/api/platform/runtime-logs')return route.fulfill({json:{items:[{time:'2026-12-21T12:00:00',kind:'http',path:'/api/guide',ms:3201,slow:true,status:200,actor:'qa',ip:'127.0.0.1'}],total:1,slow:1,errors:0,page:1}});
      if(p.startsWith(base)){
        calls.push(url);
        if(revoked)return route.fulfill({status:403,json:{detail:'权限已变更'}});
        if(p===base){
          const page=Number(url.searchParams.get('page'));
          const items=url.searchParams.get('story_id')==='999'?[]:page===1?[job]:[other];
          return route.fulfill({json:{items,total:items.length?2:0,page,page_size:1,retention_days:days}});
        }
        if(p===base+'/retention'&&req.method()==='PUT'){
          puts.push(req.postDataJSON());days=puts.at(-1).days;
          return route.fulfill({json:{days}});
        }
        if(p===base+'/'+job.job_id)return route.fulfill({json:timeline});
        if(p===base+'/'+other.job_id)return route.fulfill({json:{job:other,events:[],feedback:[],retention_days:days}});
        if(p.endsWith('/events/1'))return route.fulfill({json:{detail:{story:{id:128},sources:['测试资料'],reason:'依据审核规则'}}});
        if(p.endsWith('/events/2'))return route.fulfill({json:{detail:{request:{messages:['<img src=x onerror=alert(1)>']},response:'ok',error:'连接超时',budget:{remaining:1200}}}});
      }
      const mocks={
        '/api/auth/me':{id:2,username:'demo',role,agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}],'/api/platform':{spaces:[]},'/api/platform/metrics':{agents:{},feedback:{},recent:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},'/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},'/api/cases':{items:[],total:0},'/api/jobs':[]
      };
      return route.fulfill({json:mocks[p]||{}});
    });
    const button=name=>page.getByRole('button',{name,exact:true});
    const view=page.locator('.kt-trace'),drawer=page.locator('.kt-detail:visible');
    const shot=async name=>{ if(process.env.KASI_SHOTS) await page.screenshot({path:path.join(process.env.KASI_SHOTS,'trace-'+name+'.png')}); };
    const open=async()=>{
      await page.goto('http://fixture.test/');
      await page.locator('.workspace-nav').getByText('平台管理',{exact:true}).click();
      await page.getByRole('navigation',{name:'平台管理菜单'}).getByRole('button',{name:'AI 调用与反馈'}).waitFor();
    };
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await open();
    assert.equal(await button('AI 执行追踪').count(),0);
    assert.equal(await button('文件与导出授权').count(),0);
    assert.equal(await button('AI 安全事件').count(),0);
    assert.ok(await button('AI 效能评估').isVisible());
    assert.equal(calls.length,0);
    assert.equal(await button('系统运行日志').count(),0);
    role='admin';await open();await button('系统运行日志').click();
    assert.equal(await button('系统运行日志').getAttribute('aria-current'),'page');
    await page.locator('.runtime-log td.rt-slow').filter({hasText:'3201'}).waitFor();
    const event=page.waitForRequest(r=>r.url().endsWith('/runtime-logs/browser'));
    await page.evaluate(()=>window.dispatchEvent(new ErrorEvent('error',{filename:location.origin+'/static/app.js?secret=abc',lineno:42,error:new TypeError('secret')})));
    assert.deepEqual((await event).postDataJSON(),{kind:'script',source:'app.js',line:42,error:'TypeError'});
    await button('AI 执行追踪').click();
    assert.equal(await button('AI 执行追踪').getAttribute('aria-current'),'page');
    await view.getByText('test01',{exact:true}).waitFor();
    assert.match(await view.innerText(),/02:35/);
    const score=view.getByLabel('结果评分',{exact:true});
    assert.equal(await score.inputValue(),'');
    assert.equal(await score.locator('option').count(),17);
    for(const value of ['0','2','1-3']){
      await score.selectOption(value);
      await button('查询').click();
      await view.getByText('test01',{exact:true}).waitFor();
      assert.equal(calls.at(-1).searchParams.get('rating'),value);
    }
    await view.getByLabel('需求编号').fill('SR-128');
    await button('查询').click();
    await view.getByText('test01',{exact:true}).waitFor();
    assert.equal(calls.at(-1).searchParams.get('story_id'),'SR-128');
    await view.getByLabel('需求编号').fill('#128');
    await view.getByLabel('测试账号').fill('test');
    await view.getByLabel('开始日期').fill('2026-12-19');
    await view.getByLabel('结束日期').fill('2026-12-21');
    await button('查询').click();
    await view.getByText('test01',{exact:true}).waitFor();
    assert.deepEqual(Object.fromEntries(calls.at(-1).searchParams),{story_id:'128',actor:'test',start:'2026-12-19',end:'2026-12-21',rating:'1-3',page:'1'});
    assert.match(await view.locator('.kt-entry .kt-rating').innerText(),/2 分/);
    assert.match(await view.locator('.kt-entry .kt-comment').innerText(),/未覆盖失败重试/);
    assert.match(await view.locator('.kt-entry .kt-comment').innerText(),/1 张图片/);
    await shot('list');
    await button('下一页').click();
    await view.getByText('test02',{exact:true}).waitFor();
    assert.equal(calls.at(-1).searchParams.get('page'),'2');
    assert.equal(calls.at(-1).searchParams.get('rating'),'1-3');
    assert.match(await view.locator('.kt-entry .kt-rating').innerText(),/未评分/);
    await button('查看追踪').click();
    await drawer.getByText(/暂无执行记录/).waitFor();
    assert.equal(await drawer.locator('.kt-comment').count(),0);
    await page.keyboard.press('Escape');await drawer.waitFor({state:'hidden'});
    await button('上一页').click();await view.getByText('test01',{exact:true}).waitFor();
    await button('查看追踪').click();
    await drawer.getByText('重试生成',{exact:true}).waitFor();
    await drawer.getByAltText('评价图片 1').click();
    await page.locator('.el-image-viewer__close').click();
    assert.ok((await drawer.locator('.kt-comment').textContent()).includes(job.rating_comment));
    assert.ok(!calls.some(x=>x.pathname.includes('/events/')),'requests and responses load only on demand');
    for(const text of ['未覆盖分次退款','已补充','v2026.12','draft.v1-0ce','test-model'])assert.ok((await drawer.innerText()).includes(text));
    const alertToggle=drawer.getByLabel('仅看异常和提醒');
    await alertToggle.check();
    assert.equal(await drawer.getByText('重试生成',{exact:true}).count(),0);
    assert.equal(await drawer.getByText('生成用例',{exact:true}).count(),1);
    await drawer.getByText(/超限未发送/).waitFor();
    await alertToggle.uncheck();
    await drawer.getByRole('button',{name:'查看详情',exact:true}).first().click();
    await drawer.getByText(/依据审核规则/).waitFor();
    await drawer.getByRole('button',{name:'查看详情',exact:true}).last().click();
    await drawer.getByText(/连接超时/).waitFor();
    await drawer.getByText('请求容量',{exact:true}).waitFor();
    // Only the authenticated screenshot may render. Model output must remain plain text.
    assert.equal(await drawer.locator('img').count(),1);
    assert.match(await drawer.locator('.rating-gallery img').getAttribute('src'),/^blob:/);
    assert.match(await drawer.innerText(),/<img src=x/);
    await shot('detail');
    await page.setViewportSize({width:390,height:844});
    await page.waitForTimeout(350);
    const fits=async node=>assert.equal(await node.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
    await fits(drawer.locator('.el-drawer__body'));await shot('mobile');
    await page.keyboard.press('Escape');await drawer.waitFor({state:'hidden'});
    await fits(view);
    await view.getByLabel('需求编号').fill('999'); await button('查询').click();
    await view.getByText(/未找到/).waitFor();await button('重置').click();
    await view.getByText('test01',{exact:true}).waitFor();
    assert.equal(await view.getByLabel('需求编号').inputValue(),'');
    assert.equal(await score.inputValue(),'');
    assert.equal(calls.at(-1).searchParams.has('rating'),false);
    await button('保留设置').click();
    await view.getByLabel('保留天数').fill('91');
    assert.ok(await button('保存设置').isDisabled());
    await view.getByLabel('保留天数').fill('45');await button('保存设置').click();
    await view.getByText(/保留 45 天/).first().waitFor();
    await button('保留设置').click();
    await view.getByLabel('保留天数').fill('9');
    await button('保存设置').click();
    const confirm=page.locator('.el-message-box:visible');
    await confirm.getByRole('button',{name:'取消',exact:true}).click();
    assert.deepEqual(puts,[{days:45}]);
    await view.getByRole('button',{name:'取消',exact:true}).click();
    revoked=true;await button('查看追踪').click();
    await view.getByRole('alert').waitFor();
    assert.doesNotMatch(await view.innerText(),/test01|test02/);
    assert.deepEqual(errors,[]);
    console.log('PASS execution traces: admin-only menu, filters, paging, UTC+8, lazy details, text rendering, mobile, retention, revoked access');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
