// Offline browser fixture. No external API, database or live model.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:980}});
    page.setDefaultTimeout(6000);
    const errors = [], transfers = [];
    page.on('pageerror', e => errors.push(e.message));
    const workers = Array.from({length:9}, (_,i)=>({id:'w'+i,name:'小卡 0'+(i+1),number:i+1,temporary:i>=5}));
    let summaries=true;
    const capacity = {user_limit:5,burst_limit:10,borrowing_enabled:true,running:7,borrowed:2,reclaiming:1,global_limit:10};
    const jobs = workers.map((w,i)=>({
      id:'j'+i, title:'#'+(6001+i)+' '+['联票核销','场次预订','退票申请','支付通知','库存校验','报表导出','场次调整','预售退款','智能推荐'][i],
      status:i===7?'decision':i===8?'completed':'analysis',worker_id:w.id,worker_name:w.name,
      delegated:true,temporary:w.temporary,borrowed:i===5||i===6,reclaiming:i===6,priority:1,run_seconds:60+i
    }));
    jobs.push({...jobs[7],id:'prev',status:'completed',title:'#5008 历史订单'});
    const stats=id=>{
      const rows=jobs.filter(j=>!id||j.worker_id===id), by=s=>rows.filter(j=>j.status===s);
      return {assigned:rows.length,analyses:rows.length,generated:by('completed').length,reused:0,
        conflicts:0,reviews:0,clarifications:by('decision').length,tasks:by('decision'),
        running:by('analysis'),completed:by('completed'),queued:by('queued')};
    };
    await page.route('**/*', route=>{
      const request=route.request(), p=new URL(request.url()).pathname;
      if(p==='/'||p.startsWith('/static/')) return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      const respond=json=>route.fulfill({json});
      if(p==='/api/platform/work-report') {
        if(!summaries)return route.fulfill({status:503,json:{detail:'稍后重试'}});
        return respond({date:'2026-12-20',delegated:{...stats(),capacity,
          workers:workers.map(w=>({...w,...stats(w.id)}))},kasiqa:stats('none')});
      }
      if(p==='/api/jobs/j7/worker'){
        const body=request.postDataJSON();
        transfers.push(body);
        const w=workers.find(w=>w.id===body.worker_id);
        jobs[7].worker_id=w.id;
        jobs[7].worker_name=w.name;
        return respond({worker_id:w.id,worker_name:w.name});
      }
      if(p.startsWith('/api/jobs/')) {
        const job=jobs.find(j=>p.endsWith('/'+j.id));
        return respond({...job,delegation:{employee:'kasiqa',sources:[]},messages:[{role:'bot',text:'保留的草稿',cards:[]}]});
      }
      const data={
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0},'/api/jobs':jobs,'/api/platform/workers':{workers}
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
    const shoot=async (el,label)=> {
      if(process.env.KASI_SHOTS) await el.screenshot({path:path.join(process.env.KASI_SHOTS,'elastic-home-'+label+'.png')});
    };
    await button('展开工作概览').click();
    await button('数字人管理').click();
    await worker('小卡 01').waitFor();
    const summary=report.locator('.wr-capacity');
    assert.equal(await report.getByRole('group',{name:'按数字员工查看'}).getByRole('button').count(),6);
    assert.match(await report.innerText(),/常驻 5 人/);
    assert.match(await summary.innerText(),/账号并发\s*7\s*\/\s*10.*借用 2.*待回收 1/s);
    assert.match(await worker('小卡 06').innerText(),/借用中/);
    assert.match(await worker('小卡 07').innerText(),/待回收/);
    assert.match(await worker('小卡 08').innerText(),/已回收/);
    assert.match(await report.locator('.wr-progress').innerText(),/借用中.*待回收/s);
    await shoot(report,'active');
    await worker('小卡 08').click();
    assert.equal(await button('重命名').count(),0);
    assert.match(await report.innerText(),/预售退款/);
    assert.doesNotMatch(await report.innerText(),/场次调整/);
    assert.match(await report.innerText(),/今日已完成（1）/);
    await page.setViewportSize({width:390,height:844});
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await home.evaluate(el=>el.scrollTop=el.scrollHeight);
    assert.ok(await report.locator('.wr-assign').evaluate(el=>{
      const r=el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
    }), 'The floating shortcut must leave the handoff action reachable.');
    await page.setViewportSize({width:390,height:915});
    await shoot(report,'mobile');
    await page.setViewportSize({width:1440,height:980});
    await report.getByText('转派',{exact:true}).click();
    const dialog=page.locator('.wr-handoff');
    await dialog.waitFor();
    assert.equal(await dialog.getByRole('radio').count(),5);
    assert.doesNotMatch(await dialog.locator('.wr-options').innerText(),/小卡 0[6789]/);
    await dialog.getByRole('radio',{name:'小卡 01',exact:true}).check();
    await button('确认转派').click();
    await report.getByText('小卡暂无需要你处理的事项').waitFor();
    assert.deepEqual(transfers,[{worker_id:'w0',expected_worker_id:'w7'}]);
    await worker('小卡 01').click();
    await report.getByText(/预售退款/).waitFor();
    assert.equal(await button('重命名').count(),1);
    async function checkPicker() {
      await home.locator('textarea').fill('禅道需求 #4178 创建用例');
      await button('开始处理 ↗').click();
      await button('交给数字员工').click();
      const picker=page.getByRole('combobox',{name:'委派给'});
      await picker.locator('option[value=w4]').waitFor({state:'attached'});
      assert.equal(await picker.locator('option').count(),6);
      assert.doesNotMatch(await picker.innerText(),/小卡 0[6789]/);
      await page.keyboard.press('Escape');
      await page.locator('.assign-story').waitFor({state:'hidden'});
    }
    await checkPicker();
    for(const j of jobs) if(j.status==='analysis') j.status='completed';
    Object.assign(jobs[5],{status:'analysis',borrowed:false});
    Object.assign(capacity,{running:1,borrowed:0,reclaiming:0,borrowing_enabled:false});
    const refresh=async()=>{await report.getByRole('button',{name:'刷新',exact:true}).click();};
    await refresh();
    await summary.getByText(/借用已关闭/).waitFor();
    assert.match(await worker('小卡 06').innerText(),/处理中/);
    assert.match(await worker('小卡 07').innerText(),/已回收/);
    Object.assign(capacity,{global_limit:3,borrowing_enabled:true});
    await refresh();
    await summary.getByText(/账号并发 1 \/ 3/).waitFor();
    assert.doesNotMatch(await summary.innerText(),/可自动借用/);
    await worker('小卡 06').click();
    jobs[5].status='completed';
    capacity.running=0;
    await refresh();
    await worker('小卡 06').getByText('已回收').waitFor();
    assert.equal(await worker('小卡 06').getAttribute('aria-pressed'),'true');
    await report.getByText(/今日已完成（1）/).click();
    await report.getByText(/报表导出/).click();
    const list=page.locator('.job-list:visible');
    const owner=list.getByRole('combobox',{name:'按数字员工筛选'});
    await owner.waitFor();
    assert.equal(await owner.inputValue(),'w5');
    assert.match(await owner.locator('option:checked').innerText(),/临时/);
    assert.equal(await list.locator('.job-row').count(),1);
    workers.splice(5);
    jobs.splice(5);
    jobs[0].status='decision';
    jobs[1].status='decision';
    Object.assign(capacity,{global_limit:10});
    await page.reload();
    await button('展开工作概览').click();
    await button('数字人管理').click();
    await report.getByText(/账号并发 0 \/ 10/).waitFor();
    assert.equal(await report.locator('.wr-elastic').count(),0);
    await page.setViewportSize({width:1280,height:720});
    await shoot(report,'idle');
    summaries=false;
    workers.push({name:'小卡 06',id:'w5',temporary:true});
    await page.reload();
    await report.locator('[role=alert]').waitFor();
    await checkPicker();
    assert.deepEqual(errors,[]);
    console.log('PASS: capacity, temporary workers, drain & release, transfer out, history filter and both assignment lookup paths');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
