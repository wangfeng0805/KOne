// Local workbench, synthetic coverage points, and a fully stubbed API.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../../frontend');
const job={id:'sample',title:'模拟停车场出场审核',status:'coverage'};
const items=Array.from({length:44},(_,i)=>({
  id:'T'+(i+1), point:'检查出场字段 '+(i+1), action:i===42?'待确认':'新增',
  selected:i<42,case_ids:[],evidence_ids:[],exclusion:i===43?'技术说明':'',
  refinement:{system:i===42?'飞进':'深富士',kind:'业务场景',priority:i===42?'P2':i===41?'P1':'P0',
    decision:i===42?'待确认':i===43?'仅参考':'保留',necessity:'必测',reason:'核对出场结果'}
}));
const base={job_id:job.id,type:'coverage',revision:3,items,total_parts:1,cursor:1,
  refinement:{original:44,retained:43,ready:42,pending:1,technical:1,merged:0,out_of_scope:0,excluded:0,method:'模拟评估'}};
const groups=items.slice(0,41).map(({id,refinement},i)=>({
  id:'S'+String(i+1).padStart(3,'0'),title:'缴费出场流程 '+(i+1),
  system:refinement.system,priority:refinement.priority,decision:refinement.decision,
  point_ids:i===0?[id,'T42']:[id]
}));
groups.push({id:'S042',title:'异常出场',system:'飞进',priority:'P2',decision:'待确认',point_ids:['T43']});
const scenarios={original:43,total:42,ready:41,pending:1,grouped:1,singles:41,groups};
const endpoint='/api/jobs/sample/matrix/scenarios';
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    const errors=[],posts=[];
    let card=base,release,conflict=false;
    const gate=new Promise(resolve=>{release=resolve;});
    page.setDefaultTimeout(5000);
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/*',async route=>{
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
        await gate;
        if(conflict) return route.fulfill({status:409,json:{detail:'版本已更新，请重试'}});
        card={...base,revision:card.revision+1};
        if(!req.postDataJSON().undo) card.scenarios=scenarios;
        return route.fulfill({json:card});
      }
      if(p==='/api/jobs/sample/matrix/refine' || p==='/api/jobs/sample/matrix'){
        card={...base,revision:card.revision+1};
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
    const view=page.locator('.cr-review:visible'),groupsView=view.locator('.cr-scenario');
    const button=name=>view.getByRole('button',{name,exact:true});
    const aggregate=button('聚合业务场景'),undo=button('撤销聚合');
    const open=async()=>{
      await page.goto('http://fixture.test/');
      await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
      await page.locator('.job-row').filter({hasText:job.title}).click();
      await view.waitFor();
    };
    await open();
    assert.equal(await aggregate.count(),1);
    await aggregate.click();
    await view.getByText(/正在聚合/).first().waitFor();
    assert.deepEqual(posts,[[endpoint,{revision:3,undo:false}]]);
    release();
    await groupsView.first().waitFor();
    assert.match(await view.innerText(),/43 个检查项.*42 个业务场景/);
    assert.equal(await view.locator('.cr-submit,.cr-row').count(),0);
    assert.equal(await groupsView.count(),40);
    await view.locator('.cr-pages .btn-next').first().click();
    assert.equal(await groupsView.count(),2);
    const search=view.getByLabel('搜索业务场景');
    assert.equal(await search.count(),1);
    for(const [query,id] of [['T1','S001'],[' t42 ','S001'],['s041','S041'],['异常出场','S042'],['检查出场字段 42','S001']]){
      await search.fill(query);
      assert.equal(await groupsView.count(),1);
      assert.ok((await groupsView.innerText()).includes(id));
    }
    await search.fill('T44');
    assert.equal(await groupsView.count(),0,'excluded rows are not scenario checks');
    await button('重置筛选').click();
    assert.equal(await search.inputValue(),'');
    assert.equal(await groupsView.count(),40);
    await button('飞进 1').click();
    assert.match(await groupsView.innerText(),/异常出场/);
    await view.getByLabel('场景优先级').selectOption('P0');
    assert.equal(await groupsView.count(),0);
    await button('重置筛选').click();
    await view.getByLabel('场景结论').selectOption('待确认');
    assert.match(await groupsView.innerText(),/异常出场/);
    await button('重置筛选').click();
    const first=groupsView.first();
    await first.locator('summary').click();
    assert.match(await first.innerText(),/T1.*检查出场字段 1.*T42.*检查出场字段 42/s);
    assert.match(await first.innerText(),/T1.*P0.*T42.*P1/s);
    await button('定位 T42').click();
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.point),'T42');
    assert.match(await view.locator('.cr-submit button').innerText(),/（42）/);
    await button('业务场景').click();
    await groupsView.first().waitFor();
    await button('原测试点').click();
    await view.locator('.cr-row').first().waitFor();
    await open();
    await groupsView.first().waitFor();
    assert.ok(await view.locator('.cr-scene-summary').evaluate(el=>el.getBoundingClientRect().top>=0),
      'open a saved review at its summary instead of the last scenario');
    await page.setViewportSize({width:390,height:840});
    assert.ok(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1440,height:960});
    await undo.click();
    await aggregate.waitFor();
    assert.deepEqual(posts[1],[endpoint,{revision:4,undo:true}]);
    assert.equal(await groupsView.count(),0);
    conflict=true;
    await aggregate.click();
    await view.getByText(/版本已更新/).waitFor();
    conflict=false;
    await aggregate.click();
    await groupsView.first().waitFor();
    await button('重新评估').click();
    await aggregate.waitFor();
    assert.equal(await groupsView.count(),0);
    await aggregate.click();
    await groupsView.first().waitFor();
    await button('原测试点').click();
    await view.locator('.cr-row').first().getByRole('checkbox').first().uncheck();
    assert.ok(await aggregate.isDisabled());
    assert.equal(await undo.count(),0);
    await button('保存并重新匹配').click();
    await page.getByText(/矩阵已保存/).first().waitFor();
    assert.equal(await groupsView.count(),0);
    await view.locator('.cr-row textarea').first().fill('已改字段');
    assert.ok(await aggregate.isDisabled());
    card={...base,refinement:{...base.refinement,stale:true}};
    await open();
    assert.ok(await aggregate.isDisabled());
    card={...base,scenarios,_submitted:true};
    await open();
    await groupsView.first().waitFor();
    assert.equal(await undo.count(),0);
    assert.equal(await view.locator('.cr-submit').count(),0);
    await search.fill('T42');
    assert.match(await groupsView.innerText(),/S001/);
    assert.equal(posts.length,7);
    assert.ok(posts.every(([p])=>[endpoint,'/api/jobs/sample/matrix/refine','/api/jobs/sample/matrix'].includes(p)));
    assert.deepEqual(errors,[]);
    console.log('PASS scenarios: inspect, filter, paginate, locate, re-open, undo, stale edits, read-only, no generation');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
