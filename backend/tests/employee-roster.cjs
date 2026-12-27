// Real workspace UI with deterministic API responses. No account, model, or ZenTao access.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:980}});
    page.setDefaultTimeout(8000);
    const errors = [], submissions = [], changes = [];
    page.on('pageerror', err => errors.push(err.message));
    const roster = Array.from({length:5}, (_,i)=>({id:'w'+i, name:'小卡 0'+(i+1), number:i+1}));
    const jobs = [
      {id:'a', title:'#5739 联票优化', status:'decision', worker_id:'w0', clarifications:4},
      {id:'b', title:'#5930 保存表单', status:'drafts', worker_id:'w1', reviews:3},
      {id:'c', title:'#4022 开票', status:'completed', worker_id:'w1'},
      {id:'d', title:'#4023 校验', status:'analysis', worker_id:'w2'},
      {id:'old', title:'#4024 退款通知', status:'decision', worker_id:null, clarifications:4}
    ];
    const fields = id => {
      const rows = jobs.filter(j=>!id || j.worker_id===id);
      const by = status => rows.filter(j=>j.status===status);
      return {assigned:rows.length-by('queued').length,analyses:rows.length-by('queued').length,generated:by('drafts').length*3,reused:0,
        reviews:by('drafts').length*3,clarifications:by('decision').length*4,conflicts:0,
        tasks:[...by('decision'),...by('drafts')],running:by('analysis'),queued:by('queued'),completed:by('completed')};
    };
    await page.route('**/*', async route=>{
      const request=route.request(), p=new URL(request.url()).pathname;
      if (p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      const respond=json=>route.fulfill({json});
      for (const job of jobs) {
        job.worker_name=roster.find(w=>w.id===job.worker_id)?.name || '';
        job.delegated=true;
      }
      if (p==='/api/platform/work-report') return respond({date:'2026-12-20',
        delegated:{...fields(),workers:roster.map(w=>({...w,...fields(w.id)}))},kasiqa:fields('none')});
      if (p.startsWith('/api/platform/workers')) {
        if(request.method()==='GET')return respond({workers:roster});
        const {name,role}=request.postDataJSON();
        assert.equal(role,'kasiqa');
        if(request.method()==='PATCH') {
          const row=roster.find(w=>p.endsWith('/'+w.id));
          row.name=name;
          return respond(row);
        }
        assert.equal(request.method(),'POST');
        roster.push({id:'w'+roster.length,number:roster.length+1,name});
        return respond(roster.at(-1));
      }
      if (p==='/api/zentao/delegate') {
        const payload=request.postDataJSON();
        submissions.push(payload);
        const row={id:payload.url,title:'#'+payload.url+' 排队任务',status:'queued',worker_id:payload.worker_id||null};
        jobs.push(row);
        return respond({job_id:row.id,status:row.status,worker_id:row.worker_id});
      }
      if (p==='/api/chat/stream') {
        const {job_id}=request.postDataJSON();
        jobs.find(j=>j.id===job_id).status='drafts'; // Dispatched and finished before /jobs was fetched.
        const events=[{type:'job',job_id},{type:'step',label:'已排队',queued:true},{type:'done'}];
        return route.fulfill({contentType:'text/event-stream',body:events.map(e=>'data: '+JSON.stringify(e)+'\n\n').join('')});
      }
      if (p==='/api/jobs/old/worker') {
        assert.equal(request.method(),'PUT');
        const body=request.postDataJSON(), row=jobs.find(j=>j.id==='old');
        changes.push(body);
        if(row.worker_id!==body.expected_worker_id)
          return route.fulfill({status:409,json:{detail:'负责人已变更'}});
        row.worker_id=body.worker_id;
        return respond({worker_id:row.worker_id,worker_name:roster.find(w=>w.id===row.worker_id).name});
      }
      if (p.startsWith('/api/jobs/')) {
        const job=jobs.find(j=>p.endsWith('/'+j.id));
        const cards=job.status==='decision' ? [{type:'decision_card',job_id:job.id}] : [];
        return respond({...job,delegation:{employee:'kasiqa',sources:[]},
          messages:[{role:'bot',text:job.status==='drafts'?'已生成草稿':'已保存',cards}]});
      }
      const data={
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}], '/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0}, '/api/jobs':jobs
      };
      return respond(data[p]||{});
    });
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture');
      localStorage.setItem('kasi.uiStyle','ai');
    });
    await page.goto('http://fixture.test/');
    const home=page.locator('.ai-native-home'), report=home.locator('.work-report');
    const button=name=>page.getByRole('button',{name,exact:true});
    const worker=name=>report.getByRole('button',{name:'查看'+name,exact:true});
    const names=report.getByRole('group',{name:'按数字员工查看'});
    await button('展开工作概览').click();
    await report.getByText('生成用例草稿').waitFor();
    await button('数字人管理').click();
    assert.equal(await names.getByRole('button').count(),6);
    const shot=async (element,name)=>{
      if(process.env.KASI_SHOTS) await element.screenshot({path:path.join(process.env.KASI_SHOTS,'roster-'+name+'.png')});
    };
    await shot(report,'default');
    const legacy=report.locator('.wr-task-row').filter({hasText:'#4024'});
    const dialog=page.locator('.wr-handoff');
    const pick=name=>dialog.getByRole('radio',{name,exact:true});
    assert.equal(await report.locator('.wr-assign').count(),3); // Exclude completed and running jobs.
    await legacy.getByText('分配',{exact:true}).click();
    assert.ok(await button('确认分配').isDisabled());
    await pick('小卡 04').check();
    await shot(dialog,'first-owner');
    await dialog.getByText('取消',{exact:true}).click();
    await dialog.waitFor({state:'hidden'});
    assert.equal(changes.length,0);
    await legacy.getByText('分配',{exact:true}).click();
    await pick('小卡 04').check();
    await button('确认分配').click();
    await legacy.getByText('小卡 04').waitFor();
    assert.match(await legacy.innerText(),/4 项待澄清/);
    await worker('小卡 04').click();
    await legacy.getByText('转派',{exact:true}).click();
    assert.equal(await pick('小卡 04').count(),0);
    await pick('小卡 05').check();
    await shot(dialog,'transfer');
    await button('确认转派').click();
    await report.getByText('小卡暂无需要你处理的事项').waitFor();
    await worker('小卡 05').click();
    await legacy.getByText('小卡 05').waitFor();
    assert.deepEqual(changes,[{worker_id:'w3',expected_worker_id:null},{worker_id:'w4',expected_worker_id:'w3'}]);
    await worker('全部').click();
    await legacy.getByText('转派',{exact:true}).click();
    await pick('小卡 01').check();
    jobs.find(j=>j.id==='old').worker_id='w3'; // Another tab reassigned the task.
    await button('确认转派').click();
    await page.getByText(/负责人已变更/).waitFor();
    await legacy.getByText('小卡 04').waitFor();
    assert.equal(submissions.length,0);
    await worker('小卡 01').click();
    assert.match(await report.locator('.wr-tasks').innerText(),/5739/);
    assert.doesNotMatch(await report.innerText(),/5930|开票|4023/);
    assert.match(await report.locator('.wr-grid').innerText(),/待澄清\s*4/);
    await worker('小卡 02').click();
    assert.match(await report.innerText(),/5930/);
    assert.match(await report.innerText(),/今日已完成（1）/);
    assert.doesNotMatch(await report.innerText(),/5739/);
    assert.match(await report.locator('.wr-grid').innerText(),/待审核用例\s*3/);
    await button('重命名').click();
    await page.getByRole('textbox',{name:'员工名称'}).fill('小卡 · 票务');
    await button('保存').click();
    await worker('小卡 · 票务').waitFor();
    assert.equal(roster[1].name,'小卡 · 票务');
    await button('添加员工').click();
    await page.getByRole('textbox',{name:'员工名称'}).fill('小卡 · 支付');
    await button('保存').click();
    await worker('小卡 · 支付').waitFor();
    await page.reload();
    await button('展开工作概览').click();
    await button('数字人管理').click();
    await worker('小卡 · 支付').waitFor();
    await page.setViewportSize({width:390,height:844});
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await shot(report.locator('.wr-roster'),'mobile');
    await legacy.getByText('转派',{exact:true}).click();
    await pick('小卡 · 支付').check();
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await shot(dialog,'transfer-mobile');
    await page.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    await page.setViewportSize({width:1440,height:980});
    const assign=async (id, workerId)=>{
      await home.locator('textarea').fill('禅道需求 #'+id+' 创建用例');
      await button('开始处理 ↗').click();
      await button('交给数字员工').click();
      const picker=page.getByRole('combobox',{name:'委派给'});
      await picker.waitFor();
      assert.equal(await picker.inputValue(),'');
      if (workerId) {
        await picker.selectOption(workerId);
        await shot(page.locator('.assign-story'),'assign');
      }
      await button('确认委派').click();
      await report.locator('.wr-queue').getByText(new RegExp(id)).waitFor();
    };
    await assign('9001','w2');
    assert.equal(submissions[0].worker_id,'w2');
    await assign('9002');
    assert.ok(!('worker_id' in submissions[1]));
    await page.locator('.assign-story').waitFor({state:'hidden'});
    await shot(report,'queue');
    await worker('小卡 03').click();
    assert.match(await report.innerText(),/9001/);
    assert.doesNotMatch(await report.innerText(),/9002/);
    jobs.find(j=>j.id==='d').status='completed';
    jobs.find(j=>j.id==='9001').status='decision';
    await report.locator('.wr-tasks').getByText(/9001/).waitFor();
    await report.locator('.wr-tasks').getByText(/9001/).click();
    const list=page.locator('.job-list:visible');
    await list.getByText(/9001/).waitFor();
    assert.equal(await list.getByRole('combobox',{name:'按数字员工筛选'}).inputValue(),'w2');
    assert.equal(await list.locator('.job-row').count(),2);
    assert.doesNotMatch(await list.innerText(),/9002/);
    await list.getByRole('combobox',{name:'按数字员工筛选'}).selectOption('');
    const queued=list.locator('.job-entry').filter({hasText:'9002'});
    assert.match(await queued.innerText(),/排队中/);
    assert.ok(await queued.locator('.job-remove').isDisabled());
    await queued.locator('.job-row').click();
    await page.locator('.ai-msgs').getByText(/排队中/).waitFor();
    Object.assign(jobs.find(j=>j.id==='9002'),{status:'decision',worker_id:'w1'});
    await page.locator('.design-options').getByText(/票务/).waitFor();
    await button('确认范围并分析测试点').click();
    await button('确认执行').click();
    await page.locator('.ai-msgs').getByText('已生成草稿').waitFor();
    assert.deepEqual(errors,[]);
    console.log('PASS: 5 workers, filtering, add/rename, assignment, queue updates, task history and mobile width');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
