// Real browser and API, temporary database only.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kasi-plan-defaults-'));
  const env = {
    ...process.env,
    TMPDIR: tmp,
    KASIQA_TEST_MODE: '1',
    KASIQA_TEST_USER: 'qa_lead',
    KASIQA_TEST_PASSWORD: 'qa_fixture_123',
  };
  delete env.DATABASE_URL;

  const proc = require('node:child_process').spawn(process.env.KASI_PYTHON || 'python3', ['-c', `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import Base, engine

require_test_database(str(engine.url))
Base.metadata.create_all(engine)

sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`], { cwd: path.join(__dirname, '..'), stdio: ['ignore', 'pipe', 'inherit'], env });

  let browser;
  try {
    const stream = require('node:readline').createInterface({ input: proc.stdout });
    const [port] = await once(stream, 'line', { signal: AbortSignal.timeout(20000) });
    assert.ok(Number(port));
    const origin = 'http://127.0.0.1:' + port;

    browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_EXECUTABLE });
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const errors = [];
    page.setDefaultTimeout(8000);
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('response', r => { if (r.status() >= 400) errors.push(r.status() + ' ' + r.url()); });

    // Authenticate only against the isolated service.
    const login = await page.request.post(origin + '/api/auth/login', {
      data: { username: 'qa_lead', password: 'qa_fixture_123' },
    });
    const { token } = await login.json();
    const post = async (url,data) => {
      const r=await page.request.post(origin+'/api/'+url,{headers:{Authorization:'Bearer '+token},data});
      assert.ok(r.ok(),await r.text());
      return r.json();
    };
    const main=await post('modules',{name:'订单管理',library_id:1});
    const sub=await post('modules',{name:'退款',library_id:1,parent_id:main.id});
    await post('cases',{module_id:sub.id,title:'退票',projects:['客户/门店'],version:'V2',
      environments:['UAT'],steps:[{step:'申请退款',expected:'到账'}]});
    const original={library_id:1,module_id:sub.id,path:'/订单管理/退款',product:'订单管理',module_name:'退款',
      version:'V2',project:'客户/门店',environment:'UAT'};

    // Mount only the plan view to be able to test stale context and invalid prop combinations.
    await page.route(origin+'/fixture',route=>route.fulfill({contentType:'text/html',body:`
      <meta charset="utf-8"><link rel="stylesheet" href="/static/vendor/index.css">
      <link rel="stylesheet" href="/static/testing-governance.css">
      <div id="app"></div>
      <script src="/static/vendor/vue.global.prod.js"></script><script src="/static/vendor/index.full.min.js"></script>
      <script src="/static/step-files.js"></script><script src="/static/test-plans.js"></script>`}));
    const writes=[];
    page.on('request',r=>{if(r.method()!=='GET'&&r.url().startsWith(origin+'/api/test-plans'))writes.push(r.postDataJSON())});
    await page.goto(origin+'/fixture');
    await page.evaluate(async ({token,original})=>{
      async function api(path,options={}){
        const r=await fetch(path,{headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
          method:options.method||'GET',body:JSON.stringify(options.json)});
        if(!r.ok)throw Error(await r.text());
        return r.json();
      }
      const tree=await api('/api/libraries/1/modules');
      const state=window.plansFixture=Vue.reactive({suggestedScope:original,user:{username:'qa_lead'},
        tree,libraryId:1,api,token});
      Vue.createApp({render:()=>Vue.h(window.TestPlansView,state)}).use(ElementPlus).mount('#app');
    },{token,original});
    const button=name=>page.getByRole('button',{name,exact:true});
    const dialog=page.locator('.el-dialog:visible');
    const input=label=>dialog.locator('.el-form-item').filter({hasText:label}).locator('input').first();
    const setScope=data=>page.evaluate(s=>window.plansFixture.suggestedScope=s,data);
    const create=async(name='＋ 新建测试计划')=>{
      await button(name).click();
      await dialog.getByText('计划名称',{exact:true}).waitFor();
    };
    const cancel=async()=>{
      await dialog.getByRole('button',{name:'取消'}).click();
      await dialog.waitFor({state:'hidden'});
    };
    const back=async()=>{await button('← 返回计划列表').click();await button('＋ 新建测试计划').waitFor()};

    await create('创建首个计划');
    assert.equal(await input('计划名称').inputValue(),'订单管理 退款 V2 测试计划');
    assert.equal(await input('目标版本').inputValue(),'V2');
    await input('目标版本').fill('V3');
    assert.equal(await input('计划名称').inputValue(),'订单管理 退款 V3 测试计划');
    await input('目标版本').fill('V2');
    assert.equal(await input('测试环境').isVisible(),false);
    await dialog.getByText(/高级设置/).first().click();
    assert.equal(await input('关联项目').inputValue(),'客户/门店');
    assert.equal(await input('测试环境').inputValue(),'UAT');
    await input('计划名称').fill('手动计划');
    await input('目标版本').fill('V4');
    assert.equal(await input('计划名称').inputValue(),'手动计划');
    await input('目标版本').fill('V2');
    await button('清除预填').click();
    assert.equal(await input('计划名称').inputValue(),'手动计划');
    assert.equal(await input('目标版本').inputValue(),'');
    assert.equal(await input('测试环境').inputValue(),'');
    await cancel();

    for(const s of [{...original,library_id:2},{...original,module_id:main.id},
                    {...original,product:'不存在'},{...original,path:'/订单管理/其他'}]){
      await setScope(s);await create();
      assert.equal(await input('计划名称').inputValue(),'');
      assert.equal(await input('目标版本').inputValue(),'');
      await cancel();
    }
    await setScope({...original,environment:'不存在',project:'无效',version:'不存在'});
    await create();
    assert.equal(await input('目标版本').inputValue(),'');
    await dialog.getByText(/高级设置/).first().click();
    assert.equal(await input('关联项目').inputValue(),'');
    assert.equal(await input('测试环境').inputValue(),'');
    await cancel();

    await setScope(original);
    await create();
    assert.deepEqual(writes,[]);
    await input('计划名称').fill('空计划');
    await button('创建计划').click();
    await button('下一步：添加引用用例').click();
    await dialog.getByText('向测试计划添加引用用例').waitFor();
    assert.equal(writes[0].module_id,null);
    assert.equal(writes[0].version,'V2');
    await cancel();await back();
    const search=page.getByPlaceholder('搜索计划、客户、项目或环境');
    await search.fill('无匹配');
    await search.press('Enter');
    await button('清空筛选').click();
    await page.locator('.tg-plan-title').filter({hasText:'空计划'}).waitFor();
    await create();
    await dialog.getByRole('button',{name:/选用此目录/}).click();
    await button('创建计划').click();
    await button('下一步：开始执行').click();
    await page.getByText(/记录执行结果 · #/).waitFor();
    assert.equal(writes[1].module_id,sub.id);
    assert.equal(writes.length,2,'打开执行入口不能写入通过结果');
    await page.keyboard.press('Escape');
    await page.getByText(/记录执行结果 · #/).waitFor({state:'hidden'});
    await page.locator('.tg-exec-btn').filter({hasText:'通过'}).first().click();
    await page.locator('.tg-exec-btn.is-passed').first().waitFor();
    await setScope({...original,version:'V3',environment:'PROD'});
    await button('编辑计划信息').click();
    await input('关联项目').waitFor();
    assert.equal(await input('关联项目').isDisabled(),true);
    assert.equal(await input('测试环境').inputValue(),'UAT');
    assert.equal(await input('目标版本').inputValue(),'V2');
    assert.equal(await button('清除预填').count(),0);
    await cancel();
    // Late responses from a previous library cannot reopen the old plan.
    await back();
    await page.locator('.tg-plan-title').first().waitFor();
    await page.evaluate(()=>{
      const state=window.plansFixture, api=state.api;
      state.api=async(path,options)=>{
        const result=await api(path,options);
        if(path.startsWith('/api/test-plans?library_id=1')){
          await new Promise(resolve=>window.releaseOldPlans=resolve);
        }
        return result;
      };
    });
    await create();
    await input('计划名称').fill('旧资料库计划');
    await button('创建计划').click();
    await page.waitForFunction(()=>!!window.releaseOldPlans);
    await page.evaluate(()=>window.plansFixture.libraryId=2);
    await button('创建首个计划').waitFor();
    await page.evaluate(async()=>{
      window.releaseOldPlans();
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
    });
    assert.equal(await page.locator('.tg-plan-title').count(),0);
    assert.equal(await button('创建首个计划').isVisible(),true);
    // The main application must also hand its current directory to a new plan.
    await page.addInitScript(t=>localStorage.setItem('tc_token', t),token);
    await page.goto(origin);
    await page.getByRole('button',{name:'测试 Agent'}).first().click();
    await button('用例管理').first().click();
    await page.locator('.tree-label[title="/订单管理"]:visible').click();
    await button('测试计划与统计').click();
    await create();
    assert.equal(await input('计划名称').inputValue(),'订单管理 测试计划');
    assert.equal(await input('目标版本').inputValue(),'');
    await cancel();
    assert.deepEqual(errors,[]);
    console.log('PASS plan scope, empty states, advanced settings, reset, explicit references, next action and locked edit');
  } finally {
    await browser?.close();
    if(proc.exitCode===null){proc.kill();await once(proc,'exit')}
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1});
