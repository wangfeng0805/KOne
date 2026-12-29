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
    const run = (who, number, role='kasiqa') => ({
      ...who, id:'f'+number+'a07de'+who.actor.slice(-1), worker_name:(role==='kasiqa'?'小卡 ':'产品助手 ')+String(number).padStart(2,'0'),
      role,stage:'generating',priority:0,effective_priority:0,status:'running',wait_seconds:1,run_seconds:53,reason:'',
      temporary:number>5,borrowed:number>5,reclaiming:number===8
    });
    const data = {
      config:{global_limit:10,resident_count:5,user_limit:5,burst_limit:10,borrowing_enabled:true,queue_limit:50,aging_minutes:15,revision:0},
      summary:{running:10,queued:1,available:0,active_users:2,max_wait_seconds:965,base_running:7,
        borrowed:3,reclaiming:1,temporary_running:3,utilization:100,avg_wait_seconds:12,avg_run_seconds:122,finished_today:38},
      users:[{...a,running:8,base_running:5,borrowed:3,reclaiming:1,temporary_running:3,queued:0,max_wait_seconds:0},
             {...b,running:2,base_running:2,borrowed:0,reclaiming:0,temporary_running:0,queued:1,max_wait_seconds:965}],
      tasks:[
        {...b,id:'qA',worker_name:'小卡 02',role:'kasiqa',stage:'analysis',priority:2,effective_priority:1,
          status:'queued',wait_seconds:965,run_seconds:0,reason:'等待全局并发额度',title:'不得展示任务正文'},
        run(a,8),run(a,6),run(b,1,'product'),...[1,2,3,4,5,7].map(i=>run(a,i)),run(b,2)
      ],
      events:['borrow','return','recover','borrow','return'].map((action,i)=>({
        ...a,action,at:'2026-12-20T06:2'+(9-i)+':00Z',role:'kasiqa',worker_name:'小卡 08',
        job_id:'fee0873'+i,temporary:true,borrowed:i<3
      }))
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
      await page.getByRole('navigation',{name:'平台管理菜单'}).getByRole('button',{name:'AI 调用与反馈'}).waitFor();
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
    assert.equal(await entry.getAttribute('aria-current'),'page');
    const panel = page.locator('.ap-scheduler');
    await panel.getByText('等待全局并发额度').waitFor();
    assert.equal(reads,1);
    const text = await panel.innerText();
    for (const phrase of ['16分5秒','2分2秒','测试一组','产品助手 01','P2','P1','P0','小卡 01'])
      assert.ok(text.includes(phrase),phrase);
    assert.ok(!text.includes('不得展示任务正文'));
    const usage = panel.getByLabel('并发使用情况');
    assert.match(await usage.innerText(), /利用率\s*100%/);
    for (const [label,num] of [['基础占用',7],['借用中',3],['待回收',1],['临时员工',3]]) {
      assert.match(await usage.innerText(), new RegExp(label+'\\s*'+num));
    }
    const users = panel.getByRole('table',{name:'账号占用'});
    assert.match(await users.locator('tbody tr').first().innerText(), /8\s*\/\s*10\s+5\s+3\s+1\s+3/);
    const rows = panel.getByRole('table',{name:'任务明细'});
    assert.match(await rows.locator('tr').filter({hasText:'小卡 08'}).innerText(),/临时.*待回收/s);
    assert.match(await rows.locator('tr').filter({hasText:'小卡 06'}).innerText(),/临时.*借用中/s);
    const history = panel.getByRole('table',{name:'资源借用与归还记录'});
    assert.equal(await history.locator('tbody tr').count(),5);
    for (const label of ['借用','归还','重启回收','启用临时员工','回收临时员工','fee08730','14:29:00'])
      assert.ok((await history.innerText()).includes(label),label);
    await shot('desktop');
    await history.scrollIntoViewIfNeeded();
    await shot('events');
    await panel.locator('h1').scrollIntoViewIfNeeded();
    await button('排队中').click();
    assert.ok(!(await rows.innerText()).includes('产品助手 01'));
    await button('全部任务').click();
    const actor = panel.getByLabel('筛选账号');
    await actor.selectOption('member02');
    assert.ok(!(await rows.innerText()).includes('小卡 01'));
    await actor.selectOption('');
    await button('调度配置').click();
    const limit = page.getByLabel('全局并发上限',{exact:true});
    const save = button('保存配置');
    assert.equal(await limit.inputValue(),'10');
    const roster = panel.getByLabel('每账号常驻小卡',{exact:true});
    const inputs = panel.locator('.aps-fields input');
    assert.equal(await inputs.count(),6);
    const lines = () => inputs.evaluateAll(items=>new Set(items.map(i=>Math.round(i.getBoundingClientRect().top))).size);
    assert.equal(await lines(),1,'desktop keeps all six fields aligned');
    assert.equal(await roster.inputValue(),'5');
    const tips = await panel.locator('.aps-config').innerText();
    for (const phrase of ['系统创建','手工','本轮','历史']) assert.ok(tips.includes(phrase),phrase);
    await roster.fill('12');
    assert.ok(await save.isEnabled(),'headcount is independent of per-account and global limits');
    await roster.fill('5');
    assert.ok(await save.isDisabled());
    for (const [label,max] of [['全局并发上限',32],['每账号常驻小卡',32],['单账号基础并发',32],['单账号弹性上限',32],['单账号排队上限',500],['优先级提升间隔',120]]) {
      const input = page.getByLabel(label,{exact:true});
      const old = await input.inputValue();
      for (const bad of ['0',String(max+1),'1.5']) {
        await input.fill(bad);
        assert.ok(await save.isDisabled(),label+' '+bad);
      }
      await input.fill(old);
    }
    const burst = panel.getByLabel('单账号弹性上限',{exact:true});
    const auto = panel.getByRole('switch',{name:'自动借用空闲资源'});
    assert.equal(await burst.inputValue(),'10');
    assert.ok(await auto.isChecked());
    await auto.click();
    assert.ok(await save.isEnabled(),'changing just the toggle is a valid edit');
    await auto.click();
    assert.ok(await save.isDisabled());
    await burst.fill('4');
    assert.ok(await save.isDisabled());
    await panel.getByText(/弹性上限不能低于/).waitFor();
    await burst.fill('10');
    await panel.locator('h1').scrollIntoViewIfNeeded();
    await shot('edit');
    await roster.fill('6');
    await burst.fill('8');
    assert.ok(await save.isEnabled());
    await auto.click();
    await limit.fill('1');
    assert.ok(await save.isEnabled());
    await page.setViewportSize({width:1190,height:900});
    assert.equal(await lines(),2,'medium screens have two rows');
    await page.setViewportSize({width:390,height:844});
    assert.equal(await lines(),3,'phones have three rows');
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    assert.ok(await panel.locator('.aps-scroll').evaluateAll(els=>els.every(el=>el.scrollWidth<=el.clientWidth+1)),
      'account and task details fit a phone');
    await shot('mobile');
    await burst.scrollIntoViewIfNeeded();
    await shot('mobile-config');
    data.summary.finished_today = 987;
    await panel.getByText(/987/).waitFor({timeout:9000});
    assert.equal(await limit.inputValue(),'1','polling must preserve edits');
    assert.ok(await limit.evaluate(el=>document.activeElement===el));
    assert.equal(await burst.inputValue(),'8');
    assert.equal(await roster.inputValue(),'6');
    assert.ok(!(await auto.isChecked()));
    await save.click();
    await limit.waitFor({state:'hidden'});
    assert.deepEqual(puts,[{global_limit:1,resident_count:6,user_limit:5,burst_limit:8,borrowing_enabled:false,queue_limit:50,aging_minutes:15,revision:0}]);
    await panel.getByText(/等待.*释放/).waitFor();
    await panel.getByText('等待全局并发额度').scrollIntoViewIfNeeded();
    await shot('mobile-tasks');
    await panel.getByText(/自动借用已关闭/).waitFor();
    await panel.getByText(/常驻小卡 6 名/).waitFor();
    await history.scrollIntoViewIfNeeded();
    await shot('mobile-history');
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
    fail=conflict=false;
    await button('取消').click();
    delete data.config.resident_count;
    await button('刷新数据').click();
    await panel.getByText(/常驻小卡 6 名/).waitFor({state:'hidden'});
    await button('调度配置').click();
    assert.equal(await roster.count(),0);
    assert.equal(await inputs.count(),5);
    await button('取消').click();
    delete data.config.burst_limit;
    delete data.config.borrowing_enabled;
    delete data.events;
    await button('刷新数据').click();
    await usage.waitFor({state:'hidden'});
    await button('调度配置').click();
    assert.equal(await auto.count(),0);
    assert.equal(await burst.count(),0);
    assert.equal(await panel.getByLabel('单账号并发上限',{exact:true}).inputValue(),'5');
    await limit.fill('11');
    await save.click();
    await limit.waitFor({state:'hidden'});
    assert.ok(!('burst_limit' in puts.at(-1)) && !('borrowing_enabled' in puts.at(-1)) && !('resident_count' in puts.at(-1)));
    revoked = true;
    await button('刷新数据').click();
    await panel.getByRole('alert').filter({hasText:/权限/}).waitFor();
    assert.ok(!(await panel.innerText()).includes('测试一组'));
    assert.ok(!(await panel.innerText()).includes('fee0873'));
    await button('AI 调用与反馈').click();
    await panel.waitFor({state:'detached'});
    assert.equal(await button('调用统计').getAttribute('aria-pressed'),'true');
    assert.deepEqual(errors,[]);
    console.log('Scheduler admin browser regression passed');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
