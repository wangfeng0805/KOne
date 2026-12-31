// Exercise the platform UI with local fixture data, without making any network calls.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:994}});
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const user = {id:10,username:'tester',role:'admin',display_name:'管理员',agents:{kasiqa:{name:'测试 Agent'}}};
    const summary = {calls:290,errors:1,local_calls:10,cloud_calls:280,input:2415000,output:501000,
      cached_input:32000,cost:5.91,priced:288,unpriced:2,estimated_history:278};
    const models = [
      {provider:'deepseek',model:'deepseek-chat',calls:278,errors:0,local_calls:0,cloud_calls:278,
        input:2240000,output:477500,cached_input:null,cost:5.91,priced:278,unpriced:0,estimated_history:278},
      {provider:'local',model:'qwen3.8:27b-q4_K_M',calls:10,errors:0,local_calls:10,cloud_calls:0,
        input:140000,output:21000,cached_input:null,cost:0,priced:10,unpriced:0,estimated_history:0},
      {provider:'cloud',model:'custom-chat',calls:2,errors:1,local_calls:0,cloud_calls:2,
        input:35000,output:2500,cached_input:32000,cost:null,priced:0,unpriced:2,estimated_history:0}
    ];
    const sample = {
      summary,models,agents:{kasiqa:summary},feedback:{accepted:5,edited:3,rejected:2},
      scenes:models.map((m,i)=>({...m,agent:'kasiqa',task:['generate','coverage','repair'][i]})),
      recent:models.map((m,i)=>({...m,...(i===0?{provider:'openai',model:'gpt-6.2-sol'}:{}),
        task:['generate','coverage','repair'][i],agent:'kasiqa',input_tokens:1024,
        output_tokens:23,id:String(i),prompt:i===0?'model-evaluation.v1':'v1',cost:[.001116,0,null][i],trace:'trace-'+i,actor:'tester',
        status:i===2?'error':'ok',mode:i===0?'chatgpt':'hybrid',created_at:'2026-12-20T06:12:00Z',citations:['doc'],
        pricing:['openai_standard','free','unpriced'][i],elapsed_ms:429}))
    };
    let body=sample, status=200;
    await page.route('**/*', route => {
      const p = new URL(route.request().url()).pathname;
      if (p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if (p==='/api/platform/metrics')
        return route.fulfill({status,json:status===200?body:{detail:'denied'}});
      const responses = {
        '/api/auth/me':user, '/api/libraries':[{id:1}], '/api/platform':{spaces:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[], '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/cases':{items:[],total:0}, '/api/jobs':[]
      };
      return route.fulfill({json:responses[p]||{}});
    });
    const button = name => page.getByRole('button',{name,exact:true});
    const menu=page.getByRole('navigation',{name:'平台管理菜单'});
    const tabs=page.getByRole('group',{name:'AI 调用与反馈',exact:true});
    const checkTab=async name=>{
      assert.equal(await menu.getByRole('button',{name:'AI 调用与反馈'}).getAttribute('aria-current'),'page');
      assert.deepEqual(await tabs.locator('button[aria-pressed=true]').allTextContents(),[name]);
    };
    const open = async () => {
      await page.goto('http://metrics.test/');
      await page.locator('.workspace-nav').getByText('平台管理',{exact:true}).click();
    };
    const shot = async name => {
      if (process.env.KASI_SHOTS)
        await page.screenshot({path:path.join(process.env.KASI_SHOTS,'metrics-'+name+'.png')});
    };
    const panel = page.locator('.ap-usage');
    const text = async (...labels)=>{
      const t=await panel.innerText();
      for(const label of labels) assert.ok(t.includes(label),label+' in '+t);
    };
    const table = panel.getByRole('table',{name:'用量明细'});
    const line = async (model,...labels)=>{
      const row=await table.locator('tbody tr').filter({hasText:model}).innerText();
      for (const label of labels) assert.ok(row.includes(label),label+' in '+row);
    };
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await open();
    await table.waitFor();
    assert.deepEqual(await tabs.locator('button').allTextContents(),['调用统计','Token 消耗','成本统计','反馈与采纳率']);
    await checkTab('调用统计');
    await text('全团队','本地调用','云端调用','失败','290','280','10','DeepSeek','最近调用','模型对比评测','云端 · OpenAI · ChatGPT 模式','OpenAI 标准估算');
    await line('qwen3.8','本地','免费');
    await line('custom-chat','未计价');
    await shot('calls');
    await button('按场景').click();
    await line('qwen3.8','测试点提取');
    await line('deepseek-chat','用例生成');
    await button('按助手').click();
    await line('小卡','290');
    const first=panel.locator('details').filter({hasText:'trace-0'});
    await first.locator('summary').click();
    assert.ok((await first.innerText()).includes('trace-0'));
    await button('Token 消耗').click();
    await table.waitFor();
    await checkTab('Token 消耗');
    await text('2,916,000','2,415,000','501,000','缓存命中','32,000');
    await line('qwen3.8','140,000','21,000');
    await text('1,047 Token');
    await shot('tokens');
    await button('成本统计').click();
    await table.waitFor();
    await checkTab('成本统计');
    await line('qwen3.8','免费','¥0');
    await line('deepseek-chat','¥5.91','历史');
    await line('custom-chat','未计价');
    await text('历史','Flash','未计价','278','缓存','高峰');
    await shot('cost');
    await page.setViewportSize({width:390,height:860});
    await page.waitForFunction(()=>document.querySelector('.ap-usage').clientWidth<400);
    await shot('mobile');
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    assert.ok(await tabs.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await open();
    await table.waitFor();
    assert.ok(await menu.evaluate(el=>{
      const home=el.querySelector('.ks-back').getBoundingClientRect();
      const active=el.querySelector('[aria-current="page"]').getBoundingClientRect();
      return home.left>=0 && active.left>=home.right && active.right<=el.getBoundingClientRect().right+1;
    }), 'home and current platform item should be visible on mobile');
    await button('成本统计').click();
    await table.waitFor();
    await page.setViewportSize({width:1440,height:994});
    body={...sample,summary:{...summary,calls:291,unknown_calls:1,unpriced:3},
      models:models.concat({provider:'unknown',model:'legacy',calls:1,cost:null,unpriced:1,priced:0})};
    await button('调用统计').click();
    await table.waitFor();
    await text('来源未知 1 次');
    await line('legacy','来源未知','未计价');
    status=503;
    await button('刷新').click();
    await panel.getByRole('alert').waitFor();
    await text('上次','¥5.91');
    status=403;
    await button('刷新').click();
    await panel.getByText(/权限/).waitFor();
    assert.equal(await table.count(),0);
    status=200;
    body={agents:{kasiqa:{calls:4,input:800,output:200,priced:0,cost:null}},feedback:sample.feedback,recent:[]};
    user.role='member';
    await open();
    await table.waitFor();
    assert.deepEqual(await menu.locator('small').allTextContents(),['AI 观测与安全','系统管理']);
    assert.deepEqual(await menu.locator('button:not(.ap-group-toggle)').allTextContents(),['返回首页','AI 调用与反馈','AI 效能评估','操作日志']);
    const aiGroup=menu.locator('button.ap-group-toggle',{hasText:'AI 观测与安全'});
    assert.equal(await aiGroup.getAttribute('aria-expanded'),'true');
    await aiGroup.click();
    assert.equal(await aiGroup.getAttribute('aria-expanded'),'false');
    assert.deepEqual(await menu.locator('button:not(.ap-group-toggle)').allTextContents(),['返回首页','操作日志']);
    await aiGroup.click();
    assert.equal(await aiGroup.getAttribute('aria-expanded'),'true');
    assert.deepEqual(await menu.locator('button:not(.ap-group-toggle)').allTextContents(),['返回首页','AI 调用与反馈','AI 效能评估','操作日志']);
    await text('仅本人','小卡','未计价');
    await button('反馈与采纳率').click();
    await page.getByText('80.0%',{exact:true}).waitFor();
    await checkTab('反馈与采纳率');
    await text('仅本人','直接采纳 5','修改采纳 3','丢弃 2','已处理 10 条');
    body={agents:{},models:[],scenes:[],feedback:{},recent:[],summary:{calls:0}};
    await button('刷新').click();
    await panel.getByText('暂无已处理记录',{exact:true}).waitFor();
    await button('成本统计').click();
    await panel.getByText('暂无模型调用记录').waitFor();
    // Use an isolated panel to cover both initial navigation and legacy direct calls.
    const routes=await page.evaluate(async()=>{
      const requested=[],actions=[],active=[];
      let finishFirst;
      const api=async path=>{
        requested.push(path);
        if(path!=='/api/platform/jobs') return {agents:{},feedback:{}};
        if(!finishFirst) return new Promise(resolve=>finishFirst=resolve);
        return {users:[{id:1,name:'成员',username:'demo',role:'admin'}],options:[],labels:{}};
      };
      for(const role of ['member','admin']){
        const el=document.createElement('div');
        const app=Vue.createApp(PlatformPanel,{api,user:{role,agents:{}},initialTab:'users',onAction:id=>actions.push(id)});
        app.component('split-pane',SplitPane).provide('paneAccount',Vue.ref(role)).use(ElementPlus);
        const panel=app.mount(el);
        await Vue.nextTick();
        active.push(el.querySelector('h1')?.textContent||'');
        if(role==='member'){
          for(const id of ['staff','users','newUser','permissions','security','model','scheduler','traces','agents','systemParameters',
            'runtime','templates','support','logs','backup']) await panel.show(id);
          active.push(el.querySelector('h1')?.textContent||'');
        }else{
          // Returning to the same page must not let a stale request replace the fresh list.
          await panel.show('newUser');
          await panel.show('staff');
          finishFirst({users:[],options:[],labels:{}});
          await new Promise(resolve=>requestAnimationFrame(resolve));
          active.push(el.querySelector('.kw-staff strong')?.textContent||'');
          await panel.show('rate');
          active.push(el.querySelector('.ap-usage-tabs [aria-pressed=true]').textContent);
          await panel.show('metrics');
          active.push(el.querySelector('.ap-usage-tabs [aria-pressed=true]').textContent);
          await panel.show('templates');
        }
        app.unmount();
      }
      return {requested,actions,active};
    });
    assert.deepEqual(routes,{
      requested:['/api/platform/jobs','/api/platform/jobs','/api/platform/jobs','/api/platform/metrics','/api/platform/metrics'],
      actions:['templates'],active:['','','用户与角色','成员','反馈与采纳率','调用统计']
    });
    assert.deepEqual(errors,[]);
    console.log('Model usage, cost, token and feedback panels passed');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
