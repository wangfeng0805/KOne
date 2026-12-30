// Verify the workbench UI with isolated HTTP fixtures. No model or production data is used.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname,'../../frontend');
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1366,height:768}});
    page.setDefaultTimeout(4500);
    const errors=[], calls=[];
    page.on('pageerror',e=>errors.push(e.message));
    let id=1, online=true, statusDown=false, policy='hybrid', chatgptReady=false;
    const statusUrl='/api/platform/model-modes';
    await page.route('**/*',route=>{
      const req=route.request(), p=new URL(req.url()).pathname;
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      calls.push({p, method:req.method(), mode:req.headers()['x-ai-mode']});
      // The separate global configuration panel has its own test and may fail independently.
      if(p==='/api/platform/models')return route.fulfill({status:503,json:{detail:'unavailable'}});
      if(p===statusUrl && statusDown) return route.fulfill({status:503,json:{detail:'offline'}});
      if(p==='/api/chat/stream')
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"done"}\n\n'});
      const data={
        '/api/platform/metrics':{agents:{},feedback:{},recent:[]},
        '/api/auth/me':{id,default_ai_mode:policy,role:id===2?'member':'admin',username:'user'+id,display_name:'测试组数字员工管理员',agents:{kasiqa:{name:'QA'},product:{name:'产品 Agent'}}},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0},'/api/jobs':[],
        '/api/platform':{spaces:[{id:'demo',name:'测试',options:{}}]},
        '/api/platform/product':{answer:'退票规则',sources:[],conversation:'turn-'+req.headers()['x-ai-mode']},
        '/api/guide':{articles:[{id:'demo',title:'操作步骤',group:'示例',steps:[]}]},
        '/api/platform/work-report':{date:'2026-12-20',product:{},kasiqa:{},delegated:{workers:[],tasks:[]}},
        [statusUrl]:{default_mode:policy,local_model:'qwen3.8:27b-q4_K_M',local_available:online,cloud_configured:true,cloud_model:'deepseek-chat',chatgpt_configured:chatgptReady},
      };
      return route.fulfill({headers:{'X-AI-Default-Mode':policy},json:data[p]||{}});
    });
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture');
      localStorage.setItem('kasi.uiStyle','ai');
    });
    const bar=page.locator('.topbar');
    const menu=page.locator('.model-mode-options');
    const input=page.locator('.ai-native-composer textarea');
    const nav=name=>bar.getByRole('button',{name,exact:true}).click();
    const switchStyle=async name=>{
      await nav('个人设置');
      await page.getByRole('menuitem',{name,exact:true}).click();
    };
    const config=page.getByRole('button',{name:'模型配置',exact:true});
    const open=async()=>{
      await nav('平台管理');
      await config.click();
      await menu.waitFor();
      assert.doesNotMatch(await config.innerText(),/规划中/);
    };
    const choice=name=>menu.locator('.model-mode-choices').getByRole('button',{name,exact:true});
    const selected=async(name,value=true)=>assert.equal(await choice(name).getAttribute('aria-pressed'),String(value),name);
    const dialog=page.locator('.el-message-box:visible');
    const follow='跟随平台设置';
    const preference=()=>page.evaluate(()=>localStorage.getItem('kasi.modelMode.1'));
    const choose=async(name,action='确认切换',keyboard=false)=>{
      const saved=await preference();
      const pressed=menu.locator('.model-mode-choices [aria-pressed=true]');
      const before=await pressed.allTextContents();
      if(keyboard)await choice(name).press('Enter');
      else await choice(name).click();
      await dialog.waitFor();
      assert.deepEqual(await pressed.allTextContents(),before,'Do not switch before confirmation');
      assert.equal(await preference(),saved);
      await dialog.getByRole('button',{name:action,exact:true}).click();
      await dialog.waitFor({state:'hidden'});
      if(action==='取消'){
        assert.deepEqual(await pressed.allTextContents(),before);
        assert.equal(await preference(),saved);
      }else{
        await selected(name);
        await selected(follow,name===follow);
      }
    };
    const start=async(q,p,mode,field=input)=>{
      await field.fill(q);
      const received=page.waitForRequest(req=>new URL(req.url()).pathname===p);
      await field.press('Enter');
      const request=await received;
      assert.equal(request.headers()['x-ai-mode'],mode);
      return request.postDataJSON();
    };
    await page.goto('http://fixture.test/');
    await input.waitFor();
    assert.equal(await bar.getByText(/混合模式|本地模式|云端模式/).count(),0);
    const guide=bar.getByRole('button',{name:'系统操作指引',exact:true});
    const feedback=bar.getByRole('button',{name:'提意见',exact:true});
    assert.ok(await guide.isVisible());
    assert.ok(await feedback.isVisible());
    assert.ok(await page.getByRole('button',{name:'打开小卡助手'}).isVisible());
    assert.equal(await bar.locator('.global-ai-entry').count(),0);
    assert.ok(!calls.some(c=>c.p===statusUrl));
    await start('次卡能否退票？','/api/platform/product',undefined);
    assert.equal(calls.find(c=>c.p==='/api/meta').mode,undefined);
    await input.fill('查看余票');
    await open();
    await selected('混合模式');
    await selected(follow);
    await menu.getByText(/本地可用/).waitFor();
    assert.match(await menu.innerText(),/qwen3.8:27b/);
    assert.match(await menu.innerText(),/不.*云端/);
    assert.match(await menu.innerText(),/已有任务.*资料/);
    assert.match(await menu.innerText(),/deepseek-chat/);
    assert.ok(await choice('ChatGPT 模式').isDisabled());
    assert.match(await menu.innerText(),/OpenAI.*未配置/);
    await choose('本地模式','取消');
    await selected('混合模式');
    await selected(follow);
    assert.equal(await preference(),null);
    await choose('本地模式');
    assert.equal(await preference(),'local');
    await nav('首页');
    await guide.click();
    await page.getByRole('button',{name:'关闭操作指引'}).click();
    assert.equal(calls.find(c=>c.p==='/api/guide').mode,'local');
    assert.equal(await input.inputValue(),'查看余票');
    await page.reload();
    await input.waitFor();

    assert.equal(calls.filter(c=>c.p==='/api/meta').at(-1).mode,'local');
    online=false;
    await open();
    await selected('本地模式');
    await menu.getByText(/本地不可用/).waitFor();
    await choice('本地模式').click();
    assert.equal(await dialog.count(),0);
    await selected('本地模式');
    await nav('首页');
    const first=await start('查询已有测试用例','/api/chat/stream','local');
    await page.locator('.ai-panel').waitFor();
    await page.getByRole('button',{name:/全域对话/}).click();
    assert.equal(await page.locator('.chat-expanded .model-mode-trigger,.chat-expanded .model-mode-options').count(),0);
    await page.getByRole('button',{name:/退出全域/}).click();
    await open();
    await choose('云端模式');
    await nav('首页');
    await page.locator('.ai-native-home').getByRole('button',{name:'继续对话',exact:true}).click();
    const second=await start('查询退票','/api/chat/stream','cloud',page.locator('.ai-footer textarea'));
    assert.notEqual(first.session_id,second.session_id);
    assert.ok(!JSON.stringify(second).includes(first.message));
    await switchStyle('传统风格');
    assert.equal(await menu.count(),0);
    await page.locator('.ks-menu').getByText('产品 Agent',{exact:true}).click();
    const product=page.locator('.ap-product [aria-label="产品问题"]');
    const ask=async mode=>{
      await page.locator('.ap-product').getByText('全部已授权产品知识',{exact:true}).waitFor();
      return start('退票条件','/api/platform/product',mode,product);
    };
    assert.equal((await ask('cloud')).conversation,'');
    assert.equal((await ask('cloud')).conversation,'turn-cloud');
    await open();
    await choose('本地模式');
    await nav('首页');
    await page.locator('.ks-menu').getByText('产品 Agent',{exact:true}).click();
    assert.equal((await ask('local')).conversation,'');
    await open();
    await choose('云端模式');
    await switchStyle('AI Native 风格');
    await start('儿童票规则','/api/platform/product','cloud');
    await bar.getByText('企业知识中心').click();
    if(await page.getByRole('dialog',{name:'产品知识问答'}).isVisible()) await page.keyboard.press('Escape');
    await page.locator('.knowledge-form input[type=file]').setInputFiles({
      name:'fixture.txt',mimeType:'text/plain',buffer:Buffer.from('儿童票'),
    });
    const attachment=page.waitForRequest('**/api/knowledge/search');
    await page.locator('.knowledge-form').getByRole('button',{name:'检索'}).click();
    const headers=(await attachment).headers();
    assert.match(headers['content-type'],/^multipart\/form-data/);
    assert.equal(headers['x-ai-mode'],'cloud');
    for(const width of [1512,1501,1451,1411,1366,1280,1201,1131,1061,1031,1024,901,768,600,390,360]){
      await page.setViewportSize({width,height:800});
      assert.ok(await bar.evaluate(el=>el.scrollWidth<=el.clientWidth+1),'Header overflow at '+width);
      assert.equal(await bar.locator(".model-mode-trigger").count(),0);
      const book=await guide.boundingBox(), note=await feedback.boundingBox();
      assert.ok(book && note && book.x+book.width<=note.x && Math.abs(book.y-note.y)<2,
        'Guide and feedback should stay together at '+width);
    }
    statusDown=true;
    await open();
    await menu.getByText(/暂时无法检查/).waitFor();
    const rect=await menu.boundingBox();
    assert.ok(rect.x>=0 && rect.x+rect.width<=361);
    await choose('混合模式');
    await choose('本地模式','确认切换',true);
    await selected('本地模式');
    const before=calls.length;
    id=2;
    policy='chatgpt';
    await page.evaluate(()=>localStorage.setItem('kasi.modelMode.2','cloud'));
    await page.setViewportSize({width:1366,height:768});
    await page.reload();
    await input.waitFor();
    await start('次卡能否退票？','/api/platform/product',undefined);
    await nav('平台管理');
    await page.getByRole('navigation',{name:'平台管理菜单'}).waitFor();
    assert.equal(await config.count(),0);
    assert.equal(await menu.count(),0);
    await guide.click();
    await page.locator('.og-assistant').waitFor();
    assert.doesNotMatch(await page.locator('.og-assistant').innerText(),/混合模式|本地模式|云端模式|ChatGPT 模式/);
    assert.match(await page.locator('.og-cloud').innerText(),/截图将发送到配置的云端视觉模型/);
    assert.ok(calls.slice(before).every(c=>c.p!==statusUrl && c.p!=='/api/platform/models' && !c.mode));
    id=1;
    policy='hybrid';
    await page.reload();
    await input.waitFor();
    await open();
    await selected('本地模式');
    await selected(follow,false);
    await choose(follow,'取消');
    await selected('本地模式');
    await choose(follow);
    assert.equal(await preference(),null);
    await selected('混合模式');
    await nav('首页');
    policy='cloud';
    await start('儿童门票价格','/api/platform/product',undefined);
    statusDown=false;
    await open();
    await menu.getByText(/本地不可用/).waitFor();
    await selected(follow);
    await selected('云端模式');
    await page.reload();
    await input.waitFor();
    assert.equal(calls.filter(c=>c.p==='/api/meta').at(-1).mode,undefined);
    await open();
    await selected(follow);
    await selected('云端模式');
    chatgptReady=true;
    await choose('混合模式');
    await nav('首页');
    await start('儿童门票规则','/api/platform/product','hybrid');
    await open();
    await choose('ChatGPT 模式');
    assert.equal(await preference(),'chatgpt');
    await nav('首页');
    await guide.click();
    await page.locator('.og-assistant').getByText('ChatGPT 模式').waitFor();
    await page.locator('.og-cloud').filter({hasText:/云端视觉模型/}).waitFor();
    await page.getByRole('button',{name:'关闭操作指引'}).click();
    await start('退票条件是什么？','/api/platform/product','chatgpt');
    await page.reload();
    await input.waitFor();
    assert.equal(calls.filter(c=>c.p==='/api/meta').at(-1).mode,'chatgpt');
    policy='local';
    await open();
    await menu.getByText(/本地不可用/).waitFor();
    await selected('本地模式');
    for(const name of ['混合模式','云端模式','ChatGPT 模式'])assert.ok(await choice(name).isDisabled());
    await nav('首页');
    await start('儿童票能否退票？','/api/platform/product',undefined);
    policy='chatgpt';
    await page.reload();
    await input.waitFor();
    assert.equal(calls.filter(c=>c.p==='/api/meta').at(-1).mode,'chatgpt');
    await open();
    await choose(follow);
    await selected('ChatGPT 模式');
    await nav('首页');
    await start('查询优惠券','/api/platform/product',undefined);
    assert.ok(!calls.some(c=>c.p==='/api/platform/models' && c.method!=='GET'));
    assert.deepEqual(errors,[]);
    console.log('PASS admin-only model modes, confirmation, cancellation, platform defaults, persistence, account and chat isolation, guide, API, SSE, multipart, compact screens, offline state, keyboard');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
