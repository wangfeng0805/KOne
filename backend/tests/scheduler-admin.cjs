// Exercise the real admin page. Only the network is mocked, including all writes.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(3500);
    const errors = [], puts = [];
    page.on('pageerror', e => errors.push(e.message));
    const user = {id:8, username:'test', display_name:'测试员', role:'member',
      agents:{kasiqa:{name:'测试 Agent'},product:{name:'产品 Agent'}}};
    const a = {actor:'member01',display_name:'测试一组'}, b = {actor:'member02',display_name:'测试二组'};
    const data = {
      config:{global_limit:10,user_limit:5,queue_limit:50,aging_minutes:15,revision:0},
      summary:{running:2,queued:1,available:8,active_users:2,max_wait_seconds:965,
        avg_wait_seconds:12,avg_run_seconds:122,finished_today:38},
      users:[{...a,running:1,queued:1,max_wait_seconds:965},{...b,running:1,queued:0,max_wait_seconds:0}],
      tasks:[
        {...a,id:'qA',worker_name:'小卡 02',role:'kasiqa',stage:'analysis',priority:2,effective_priority:1,
          status:'queued',wait_seconds:965,run_seconds:0,reason:'等待空闲员工',title:'不得展示任务正文'},
        {...a,id:'rA',worker_name:'小卡 01',role:'kasiqa',stage:'generating',priority:0,effective_priority:0,
          status:'running',wait_seconds:1,run_seconds:53,reason:''},
        {...b,id:'rB',worker_name:'产品助手 01',role:'product',stage:'reading',priority:1,effective_priority:1,
          status:'running',wait_seconds:0,run_seconds:12,reason:''}
      ]
    };
    let reads = 0, conflict = false, fail = false, revoked = false;
    await page.route('**/*', route => {
      const req = route.request(), p = new URL(req.url()).pathname;
      if (p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if (p==='/api/platform/scheduler') {
        if (req.method()==='PUT') {
          puts.push(req.postDataJSON());
          if (conflict) {
            data.config = {...data.config,revision:data.config.revision+1,global_limit:12};
            return route.fulfill({status:409,json:{detail:'revision conflict'}});
          }
          data.config = {...puts.at(-1),revision:data.config.revision+1};
        } else reads++;
        if (revoked) return route.fulfill({status:403,json:{detail:"forbidden"}});
        if (fail) return route.fulfill({status:503,json:{detail:'unavailable'}});
        return route.fulfill({json:data});
      }
      const responses = {
        '/api/auth/me':user,'/api/libraries':[{id:1}],'/api/platform':{spaces:[]},
        '/api/platform/metrics':{agents:{},feedback:{},recent:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[], '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/cases':{items:[],total:0}, '/api/jobs':[]
      };
      return route.fulfill({json:responses[p]||{}});
    });
    const button = name => page.getByRole('button',{name,exact:true});
    const open = async () => {
      await page.goto('http://fixture.test/');
      await page.locator('.workspace-nav').getByText('平台管理',{exact:true}).click();
      await button('调用统计').waitFor();
    };
    const shot = async name => {
      if (process.env.KASI_SHOTS)
        await page.screenshot({path:path.join(process.env.KASI_SHOTS,'scheduler-'+name+'.png')});
    };
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await open();
    const entry = button('数字员工调度');
    assert.equal(await entry.count(),0);
    assert.equal(reads,0);
    user.role = 'admin';
    await open();
    await entry.click();
    const panel = page.locator('.ap-scheduler');
    await panel.getByText('等待空闲员工').waitFor();
    assert.equal(reads,1);
    const text = await panel.innerText();
    for (const phrase of ['16分5秒','2分2秒','测试一组','产品助手 01','P2','P1','P0','小卡 01'])
      assert.ok(text.includes(phrase),phrase);
    assert.ok(!text.includes('不得展示任务正文'));
    await shot('desktop');
    await button('排队中').click();
    assert.ok(!(await panel.innerText()).includes('产品助手 01'));
    await button('全部任务').click();
    const actor = panel.getByLabel('筛选账号');
    await actor.selectOption('member02');
    assert.ok(!(await panel.innerText()).includes('小卡 01'));
    await actor.selectOption('');
    await button('调度配置').click();
    const limit = page.getByLabel('全局并发上限',{exact:true});
    const save = button('保存配置');
    assert.equal(await limit.inputValue(),'10');
    for (const [label,max] of [['全局并发上限',32],['单账号并发上限',32],['单账号排队上限',500],['优先级提升间隔',120]]) {
      const input = page.getByLabel(label,{exact:true});
      const old = await input.inputValue();
      for (const bad of ['0',String(max+1),'1.5']) {
        await input.fill(bad);
        assert.ok(await save.isDisabled(),label+' '+bad);
      }
      await input.fill(old);
    }
    await limit.fill('1');
    assert.ok(await save.isEnabled());
    await shot('edit');
    await page.setViewportSize({width:390,height:844});
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    assert.ok(await panel.locator('.aps-scroll').evaluateAll(els=>els.every(el=>el.scrollWidth<=el.clientWidth+1)),
      'account and task details fit a phone');
    await shot('mobile');
    data.summary.finished_today = 987;
    await panel.getByText(/987/).waitFor({timeout:9000});
    assert.equal(await limit.inputValue(),'1','polling must preserve edits');
    assert.ok(await limit.evaluate(el=>document.activeElement===el));
    await save.click();
    await limit.waitFor({state:'hidden'});
    assert.deepEqual(puts,[{global_limit:1,user_limit:5,queue_limit:50,aging_minutes:15,revision:0}]);
    await panel.getByText(/等待.*释放/).waitFor();
    await panel.getByText('等待空闲员工').scrollIntoViewIfNeeded();
    await shot('mobile-tasks');
    await button('调度配置').click();
    await limit.fill('9');
    conflict = true;
    await save.click();
    await panel.getByRole('alert').filter({hasText:/刷新/}).waitFor();
    assert.equal(await limit.inputValue(),'9');
    assert.ok(await save.isDisabled());
    await button('刷新配置').click();
    await page.waitForFunction(()=>document.querySelector('[aria-label="全局并发上限"]').value==='12');
    assert.equal(puts[1].revision,1);
    fail = true;
    await button('刷新数据').click();
    await panel.getByRole('alert').filter({hasText:/失败/}).waitFor();
    assert.equal(await limit.inputValue(),'12');
    revoked = true;
    await button('刷新数据').click();
    await panel.getByRole('alert').filter({hasText:/权限/}).waitFor();
    assert.ok(!(await panel.innerText()).includes('测试一组'));
    await button('调用统计').click();
    await panel.waitFor({state:'detached'});
    assert.deepEqual(errors,[]);
    console.log('Scheduler admin browser regression passed');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
