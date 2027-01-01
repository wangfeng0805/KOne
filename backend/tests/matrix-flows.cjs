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
const endpoint='/api/jobs/sample/matrix/flows';
let card={job_id:job.id,type:'coverage',revision:4,items,total_parts:1,cursor:1,scenarios,
  refinement:{original:5,retained:5,ready:4,pending:1,technical:0,merged:0,out_of_scope:0,excluded:0,method:'模拟评估'}};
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
        card={...card,revision:card.revision+1,scenarios:req.postDataJSON().undo?scenarios:{...scenarios,flows}};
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
    const aggregate=button('聚合端到端流程'),undo=button('撤销流程聚合');
    const open=async()=>{
      await page.goto('http://fixture.test/');
      await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
      await page.locator('.job-row').filter({hasText:job.title}).click();
      await view.waitFor();
    };
    await open();
    assert.equal(await aggregate.count(),1);
    await aggregate.click();
    await undo.waitFor();
    assert.deepEqual(posts,[[endpoint,{revision:4,undo:false}]]);
    assert.equal(await button('撤销聚合').count(),0);
    assert.equal(await entries.count(),3);
    assert.match(await view.innerText(),/5 个业务场景.*3 个审核项/);
    assert.match(await view.innerText(),/异常与边界.*2/);
    assert.equal(await view.locator('.cr-submit,.cr-row').count(),0);
    const search=view.getByLabel('搜索业务流程');
    for(const [query,id] of [['T2','F001'],[' s005 ','F003'],['f002','F002'],['出场通知','F001'],['支付回执','F001']]){
      await search.fill(query);
      assert.equal(await entries.count(),1);
      assert.ok((await entries.innerText()).includes(id));
    }
    await search.fill('T23');
    assert.equal(await entries.count(),0);
    await button('重置筛选').click();
    const kind=view.getByLabel('流程类型');
    for(const type of ['异常','边界','业务流程']){
      await kind.selectOption(type);
      assert.equal(await entries.count(),1);
      assert.ok((await entries.innerText()).includes(type));
    }
    await entries.locator('summary').click();
    assert.match(await entries.innerText(),/S001.*T1.*显示查费金额.*S002.*T2.*支付回执.*S003.*T3.*核验车牌放行/s);
    await button('定位 T2').click();
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.point),'T2');
    assert.match(await view.locator('.cr-submit button').innerText(),/（4）/);
    await button('业务场景').click();
    assert.equal(await entries.count(),5);
    await button('业务流程').click();
    assert.equal(await entries.count(),3);
    await open();
    await search.waitFor();
    await page.setViewportSize({width:390,height:840});
    assert.ok(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1440,height:960});
    await undo.click();
    await aggregate.waitFor();
    assert.equal(await entries.count(),5);
    assert.equal(await search.count(),0);
    assert.deepEqual(posts[1],[endpoint,{revision:5,undo:true}]);
    conflict=true;
    await aggregate.click();
    await view.getByText(/版本已更新/).waitFor();
    assert.equal(await entries.count(),5);
    await button('原测试点').click();
    await view.locator('.cr-row').first().getByRole('checkbox').first().uncheck();
    assert.equal(await aggregate.count(),0);
    card={...card,scenarios:{...scenarios,flows},_submitted:true};
    await open();
    await search.waitFor();
    assert.equal(await undo.count(),0);
    assert.equal(await view.locator('.cr-submit').count(),0);
    assert.equal(posts.length,3);
    assert.ok(posts.every(([p])=>p===endpoint));
    assert.deepEqual(errors,[]);
    console.log('PASS business flows: group, inspect, filter, locate, restore, undo, conflicts, no generation');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
