// Synthetic job served by Playwright. No real API or generation requests.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../../frontend');
const job={id:'sample',title:'停车场流程审核',status:'coverage'};
const items=['显示查费金额','扣款并接收支付回执','核验车牌放行','支付失败提醒','刚好达到免费上限'].map((point,i)=>({
  id:'T'+(i+1),point,action:i===4?'待确认':'新增',selected:i!==4,case_ids:[],evidence_ids:[],
  refinement:{system:'深富士',kind:'业务场景',priority:i?'P1':'P0',decision:i===4?'待确认':'保留'}
}));
const groups=items.map((r,i)=>({
  id:'S00'+(i+1),title:['车辆查费','在线缴费','出场通知','支付失败','免费临界值'][i],point_ids:[r.id],
  system:r.refinement.system,priority:r.refinement.priority,decision:r.refinement.decision
}));
const scenarios={original:5,total:5,ready:4,pending:1,grouped:0,singles:5,groups};
const flows={original:5,total:3,ready:2,pending:1,grouped:1,singles:2,protected:2,groups:[
  {id:'F001',title:'查费到放行',kind:'业务流程',scene_ids:['S001','S002','S003'],priority:'P0',decision:'保留',system:'深富士'},
  {id:'F002',title:'支付失败',kind:'异常',scene_ids:['S004'],priority:'P1',decision:'保留',system:'深富士'},
  {id:'F003',title:'免费临界值',kind:'边界',scene_ids:['S005'],priority:'P1',decision:'待确认',system:'深富士'}
]};

// Include a deliberately unselected point to prove preview never expands scope.
items.push({...items[0],id:'T6',point:'管理员查询历史记录',selected:false});
groups.push({...groups[0],id:'S006',point_ids:['T6'],title:'历史查询'});
flows.groups.push({...flows.groups[1],id:'F004',kind:'独立场景',title:'历史查询',scene_ids:['S006']});
Object.assign(flows,{original:6,total:4,ready:3,singles:3});
Object.assign(scenarios,{original:6,total:6,ready:5,singles:6,flows});
const risk={
  original:4,
  strategies:{
    smoke:{title:'冒烟测试',summary:'核心路径',total:2,ready:1,pending:1,point_count:4,ready_points:3},
    standard:{title:'标准测试',summary:'含异常与边界',total:3,ready:2,pending:1,point_count:5,ready_points:4},
    full:{title:'完整测试',summary:'全部适用项',total:4,ready:3,pending:1,point_count:6,ready_points:5}
  },
  ratings:{
    F001:{minimum:'smoke',reason:'核心缴费路径'},
    F002:{minimum:'standard',reason:'支付失败后提示'},
    F003:{minimum:'smoke',reason:'计费关键边界'},
    F004:{minimum:'full',reason:'后台查询'}
  }
};
const endpoint='/api/jobs/sample/matrix/risk';
let card={job_id:job.id,type:'coverage',revision:4,items,total_parts:1,cursor:1,scenarios,
  refinement:{original:6,retained:6,ready:5,pending:1,technical:0,merged:0,out_of_scope:0,excluded:0,method:'模拟评估'}};
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    const errors=[],posts=[];
    let conflict=false;
    page.setDefaultTimeout(5000);
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/*',route=>{
      const req=route.request(),p=new URL(req.url()).pathname;
      // The intentionally rejected request emits a diagnostic, not a second business operation.
      if (p === '/api/platform/runtime-logs/browser' && req.method() === 'POST') {
        const diagnostic = req.postDataJSON();
        assert.equal(diagnostic.kind, 'http');
        assert.equal(diagnostic.status, 409);
        return route.fulfill({json:{ok:true}});
      }
      if(p==='/' || p.startsWith('/static/')) return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(req.method()==='POST') posts.push([p,req.postDataJSON()]);
      if(p===endpoint){
        if(conflict) return route.fulfill({status:409,json:{detail:'版本已更新，请重试'}});
        card={...card,revision:card.revision+1,scenarios:req.postDataJSON().undo?scenarios:{...scenarios,flows:{...flows,risk}}};
        return route.fulfill({json:card});
      }
      const data={
        '/api/enterprise/features/tree':{products:[],feature_total:0,verified_total:0,archive_total:0},
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}], '/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0}, '/api/jobs':[job],
        '/api/jobs/sample':{...job,messages:[{role:'bot',text:'测试点',cards:[card]}]}
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    const view=page.locator('.cr-review:visible'),entries=view.locator('.cr-scenario');
    const button=name=>view.getByRole('button',{name,exact:true});
    const aggregate=button('评估测试策略'),undo=button('撤销策略评估');
    const open=async()=>{
      await page.goto('http://fixture.test/');
      await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
      await page.locator('.job-row').filter({hasText:job.title}).click();
      await view.waitFor();
    };

    const smoke=button('冒烟测试'), standard=button('标准测试'), full=button('完整测试');
    const apply=button('按策略预选'), restore=button('撤销预选');
    const checked=async()=>view.locator('.cr-row:has(input[type=checkbox]:checked)').evaluateAll(rows=>rows.map(r=>r.dataset.point));
    await open();
    assert.equal(await aggregate.count(),1);
    await aggregate.click();
    await undo.waitFor();
    assert.deepEqual(posts,[[endpoint,{revision:4,undo:false}]]);
    assert.equal(await full.getAttribute('aria-pressed'),'true');
    assert.equal(await entries.count(),4);
    assert.ok((await view.innerText()).includes('无需调整'));
    assert.ok(await apply.isDisabled());
    assert.match(await smoke.innerText(),/2.*保留.*1.*待确认.*1/s);
    await standard.click();
    assert.equal(await entries.count(),3);
    await smoke.click();
    assert.equal(await entries.count(),2);
    await entries.first().locator('summary').click();
    assert.match(await entries.first().innerText(),/核心缴费路径/);
    await button('暂不纳入').click();
    assert.equal(await entries.count(),2);
    assert.ok((await entries.first().innerText()).includes('F002'));
    await entries.first().locator('summary').click();
    assert.match(await entries.first().innerText(),/支付失败后提示/);
    const search=view.getByLabel('搜索业务流程');
    await search.fill('T6');
    assert.equal(await entries.count(),1);
    assert.match(await entries.innerText(),/F004/);
    await button('原测试点').click();
    assert.deepEqual(await checked(),['T1','T2','T3','T4']);
    await button('业务流程').click();
    await smoke.click();
    await search.fill('T5'); // narrowing affects the entire strategy, regardless of filters
    await apply.click();
    await restore.waitFor();
    assert.match(await view.innerText(),/冒烟测试.*未保存/s);
    assert.deepEqual(await checked(),['T1','T2','T3']);
    assert.equal(posts.length,1);
    await restore.click();
    await search.waitFor();
    await button('原测试点').click();
    assert.deepEqual(await checked(),['T1','T2','T3','T4']);
    await button('业务流程').click();
    await smoke.click();
    await apply.click();
    await view.getByLabel('支付失败提醒',{exact:true}).check();
    await view.getByLabel('支付失败提醒',{exact:true}).uncheck();
    assert.equal(await restore.count(),0); // no automatic restoration of a later manual choice
    await open();
    await full.waitFor();
    assert.equal(await full.getAttribute('aria-pressed'),'true');
    await page.setViewportSize({width:390,height:840});
    assert.ok(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1440,height:960});
    await undo.click();
    await aggregate.waitFor();
    assert.equal(await smoke.count(),0);
    assert.equal(await entries.count(),4);
    assert.deepEqual(posts[1],[endpoint,{revision:5,undo:true}]);
    conflict=true;
    await aggregate.click();
    await view.getByText(/版本已更新/).waitFor();
    assert.equal(await smoke.count(),0);
    card={...card,scenarios:{...scenarios,flows:{...flows,risk}},_submitted:true};
    await open();
    await smoke.click();
    assert.equal(await entries.count(),2);
    assert.equal(await apply.count(),0);
    assert.equal(await undo.count(),0);
    assert.equal(posts.length,3);
    assert.ok(posts.every(([p])=>p===endpoint));
    assert.deepEqual(errors,[]);
    console.log('PASS risk preview, nested scopes, skipped reasons, filters, safe narrowing, undo, reload, read-only, conflict, no generation');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
