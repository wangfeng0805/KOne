// Render the workbench in isolation. No application server, ZenTao or model access.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:980}});
    page.setDefaultTimeout(8000);
    const errors=[], submissions=[];
    const limitMessage='你的排队任务已达上限（20 项），请稍后再提交。';
    let rejected;
    page.on('pageerror', error=>errors.push(error.message));
    const roster = Array.from({length:5}, (_,i)=>({id:'w'+i, name:'小卡 0'+(i+1), number:i+1}));
    const running = [{id:'a',title:'#5739 联票优化',worker_id:'w0',worker_name:'小卡 01',
      status:'analysis',priority:0,effective_priority:0,run_seconds:125}];
    const queued = [{id:'b',title:'#5930 保存表单',status:'queued',priority:3,effective_priority:2,
      wait_seconds:930,reason:'等待全局并发额度'}, {id:'c',title:'旧版任务',status:'queued'}];
    const stats = id => ({tasks:[],completed:[],assigned:!id || id==='w0'?1:0,analyses:1,generated:0,reused:0,reviews:0,clarifications:0,conflicts:0,
      running:running.filter(r=>!id || id===r.worker_id),queued:queued.filter(r=>!id || id===r.worker_id)});
    await page.route('**/*',route=>{
      const request=route.request(), p=new URL(request.url()).pathname;
      if (p==='/' || p.startsWith('/static/')) {
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      }
      const respond=json=>route.fulfill({json});
      if(p==='/api/platform/work-report') return respond({date:'2026-12-20',
        delegated:{...stats(),workers:roster.map(w=>({...w,...stats(w.id)}))}});
      if(p==='/api/zentao/delegate'){
        const body=request.postDataJSON();
        if (!rejected) {
          rejected=body;
          return route.fulfill({status:429,json:{detail:limitMessage}});
        }
        submissions.push(body);
        const worker=roster.find(w=>w.id===body.worker_id);
        queued.push({id:body.url,title:'#'+body.url+' 票务需求',status:'queued',worker_id:body.worker_id,
          worker_name:worker?.name,priority:body.priority??1,wait_seconds:9,
          reason:worker?'等待指定员工空闲':'等待全局并发额度'});
        return respond({job_id:body.url,status:'queued',worker_id:body.worker_id});
      }
      return respond({
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0},'/api/jobs':[], '/api/platform/workers':{workers:roster}
      }[p]||{});
    });
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture');
      localStorage.setItem('kasi.uiStyle','ai');
    });
    await page.goto('http://fixture.test/');
    const shot=async (el,name)=>{
      if(process.env.KASI_SHOTS) await el.screenshot({path:path.join(process.env.KASI_SHOTS,'scheduler-workbench-'+name+'.png')});
    };
    const home=page.locator('.ai-native-home'), report=home.locator('.work-report');
    const queue=report.locator('.wr-queue');
    const button=name=>page.getByRole('button',{name,exact:true});
    await button('展开工作概览').click();
    const assign=async (id,priority,workerId)=>{
      await home.locator('textarea').fill('禅道需求 #'+id+' 创建用例');
      await button('开始处理 ↗').click();
      await button('交给数字员工').click();
      const picker=page.getByRole('combobox',{name:'委派给'});
      await picker.waitFor();
      const level=page.getByRole('combobox',{name:'任务优先级'});
      assert.deepEqual(await level.locator('option').evaluateAll(list=>list.map(o=>o.value)),['1','2','3']);
      assert.equal(await level.inputValue(),'1');
      assert.equal(await picker.inputValue(),'');
      if(workerId) await picker.selectOption(workerId);
      if(priority) await level.selectOption(String(priority));
      if(!rejected) {
        const library=page.getByRole('checkbox',{name:/历史用例库/});
        await library.check();
        await shot(page.locator('.assign-story'),'assign');
        await button('确认委派').click();
        await page.locator('.assign-story .el-alert').getByText(limitMessage).waitFor();
        assert.equal(await home.locator('textarea').inputValue(),'禅道需求 #'+id+' 创建用例');
        assert.equal(await level.inputValue(),String(priority));
        assert.equal(await picker.inputValue(),workerId);
        assert.ok(await library.isChecked());
      }
      await button('确认委派').click();
      await queue.getByText(new RegExp(id)).waitFor();
      await page.locator('.assign-story').waitFor({state:'hidden'});
    };
    await assign('9001',2,'w0');
    assert.deepEqual(submissions[0],rejected);
    assert.equal(submissions[0].priority,2);
    assert.equal(submissions[0].worker_id,'w0');
    await assign('9002',3);
    assert.equal(submissions[1].priority,3);
    await assign('9003');
    assert.ok(!('priority' in submissions[2]));
    assert.ok(!('worker_id' in submissions[2]));
    assert.match(await report.locator('.wr-progress:not(.wr-queue)').innerText(),/P0.*2 分 5 秒/);
    const queuedRow=title=>queue.getByRole('button').filter({hasText:title});
    assert.match(await queuedRow('旧版任务').innerText(),/等待自动分配/);
    assert.match(await queuedRow('#5930').innerText(),/P3.*P2.*15 分 30 秒.*等待全局并发额度/);
    assert.match(await queuedRow('#9001').innerText(),/P2.*9 秒.*等待指定员工空闲/);
    assert.match(await queuedRow('#9002').innerText(),/P3.*等待全局并发额度/);
    await shot(report,'report');
    await page.setViewportSize({width:390,height:1080});
    assert.ok(await queue.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await shot(report,'mobile');
    await button('查看小卡 01').click();
    assert.doesNotMatch(await queue.innerText(),/9002|9003/);
    queued.find(j=>j.id==='9001').reason='达到个人并发上限';
    await queue.getByText(/达到个人并发上限/).waitFor();
    assert.doesNotMatch(await queue.innerText(),/9002|9003/);
    assert.deepEqual(errors,[]);
    console.log('PASS: 429 preserves draft, P1 default, P2/P3 delegation, P0 running, priority aging, wait reasons, legacy report, worker poll and mobile');
  } finally { await browser.close(); }
})().catch(err=>{console.error(err);process.exitCode=1;});
