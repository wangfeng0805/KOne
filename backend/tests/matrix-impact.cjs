// Exercise the actual workbench against a synthetic, browser-local job only.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../../frontend');
const job={id:'example',title:'停车场对接',status:'coverage'};
const names=['车牌支付','车票查费','停车费回调','异常退款审核','历史记录导出'];
const items=names.map((point,i)=>({
  id:'T'+i,point,action:i===2?'待确认':'新增',selected:![2,3].includes(i),case_ids:[],evidence_ids:[],
  refinement:{system:'深富士',kind:'业务场景',priority:i?'P1':'P0',decision:i===2?'待确认':'保留'}
}));
const groups=items.map(({refinement,id,point},i)=>({...refinement,id:'S'+i,title:point,point_ids:[id]}));
const makePlan=(title,total,pending)=>({title,total,pending,ready:total-pending,summary:title+'说明',point_count:total,ready_points:total-pending});
const risk={original:5,strategies:{smoke:makePlan('冒烟测试',1,0),standard:makePlan('标准测试',4,1),full:makePlan('完整测试',5,1)},
  ratings:Object.fromEntries(['smoke','standard','standard','standard','full'].map((minimum,i)=>['F'+i,{minimum,reason:'基础风险 '+i}]))};
const impact={baseline:4,total:3,ready:2,pending:1,point_count:3,ready_points:2,deferred:1,summary:'仅依据本次需求和任务。',
  ratings:Object.fromEntries(['核心保障','暂缓','直接影响','关联回归','完整测试'].map((category,i)=>['F'+i,{included:![1,4].includes(i),category,reason:'影响依据 '+i}]))};
const flows={original:5,total:5,ready:4,pending:1,grouped:0,singles:5,protected:0,
  groups:groups.map((g,i)=>({...g,id:'F'+i,kind:'独立场景',scene_ids:[g.id]}))};
const endpoint='/api/jobs/example/matrix/impact';
let revision=4,assessed=false,submitted=false,conflict=false;
const card=()=>({job_id:job.id,type:'coverage',revision,items,total_parts:1,cursor:1,_submitted:submitted,
  scenarios:{original:5,total:5,ready:4,pending:1,grouped:0,singles:5,groups,flows:{...flows,risk:assessed?{...risk,impact}:risk}},
  refinement:{original:5,retained:5,ready:4,pending:1,technical:0,merged:0,out_of_scope:0,excluded:0,method:'模拟评估'}});
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try{
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    const errors=[],posts=[];
    page.setDefaultTimeout(5000);
    page.on('pageerror',e=>errors.push(e.message));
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
      if(p==='/api/guide') return route.fulfill({json:{articles:[
        {id:'impact',title:'变更影响',group:'测试',summary:'裁剪',steps:[],tips:[],keywords:[],related:[]}
      ]}});
      if(p==='/api/guide/ask') {
        assert.match(req.postData(),/name="job_id"\s+example/);
        return route.fulfill({json:{route:'data',answer:'标准测试 4 项 → 3 项',impact:{
          job_id:job.id,revision,story:'123',items:[{id:'F1',title:names[1],reason:'影响依据 1'}]
        }}});
      }
      if(req.method()==='POST') posts.push([p,req.postDataJSON()]);
      if(p===endpoint){
        if(conflict) return route.fulfill({status:409,json:{detail:'审核版本冲突'}});
        assessed=!req.postDataJSON().undo;
        revision++;
        return route.fulfill({json:card()});
      }
      const data={
        '/api/enterprise/features/tree':{products:[],feature_total:0,verified_total:0,archive_total:0},
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}], '/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0}, '/api/jobs':[job],
        '/api/jobs/example':{...job,messages:[{role:'bot',text:'测试点',cards:[card()]}]}
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    const view=page.locator('.cr-review:visible'),entries=view.locator('.cr-scenario');
    const button=name=>view.getByRole('button',{name,exact:true});
    const open=async()=>{
      await page.goto('http://fixture.test/');
      await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
      await page.locator('.job-row').filter({hasText:job.title}).click();
      await view.waitFor();
    };
    const checked=async()=>view.locator('.cr-row:has(input[type=checkbox]:checked)').evaluateAll(rows=>rows.map(r=>r.dataset.point));
    const assess=button('分析变更影响'),undo=button('撤销影响评估'),standard=button('标准测试');
    const apply=button('按策略预选'),restore=button('撤销预选');
    await open();
    assert.equal(await assess.count(),1);
    await assess.click();
    await undo.waitFor();
    assert.deepEqual(posts,[[endpoint,{revision:4,undo:false}]]);
    assert.equal(await button('撤销策略评估').count(),0);
    assert.equal(await standard.getAttribute('aria-pressed'),'true');
    assert.match(await standard.innerText(),/3 项.*保留.*2.*待确认.*1/s);
    assert.match(await view.innerText(),/4 → 3 项/);
    assert.match(await view.innerText(),/仅依据本次需求/);
    assert.equal(await entries.count(),3);
    await entries.nth(1).locator('summary').click();
    assert.match(await entries.nth(1).innerText(),/直接影响.*影响依据 2/s);
    await button('本次暂缓').click();
    assert.equal(await entries.count(),1);
    await entries.first().locator('summary').click();
    assert.match(await entries.innerText(),/F1.*暂缓.*影响依据 1/s);
    await button('仅完整测试').click();
    assert.equal(await entries.count(),1);
    assert.match(await entries.innerText(),/F4/);
    await button('原标准范围').click();
    assert.equal(await entries.count(),4);
    assert.match(await standard.innerText(),/4 项/);
    await standard.click();
    assert.match(await standard.innerText(),/4 项/);
    assert.equal(await button('本次暂缓').count(),0);
    await button('冒烟测试').click();
    assert.equal(await entries.count(),1);
    await button('完整测试').click();
    assert.equal(await entries.count(),5);
    await button('原测试点').click();
    assert.deepEqual(await checked(),['T0','T1','T4']);
    await button('业务流程').click();
    await button('原标准范围').click();
    await button('按变更影响裁剪').click();
    await view.getByLabel('搜索业务流程').fill('T3');
    await apply.click();
    await restore.waitFor();
    assert.match(await view.innerText(),/标准测试.*变更影响.*未保存/s);
    assert.deepEqual(await checked(),['T0']);
    await restore.click();
    await button('原测试点').click();
    assert.deepEqual(await checked(),['T0','T1','T4']);
    assert.equal(posts.length,1);
    await open();
    assert.equal(await standard.getAttribute('aria-pressed'),'true');
    await page.setViewportSize({width:390,height:840});
    assert.ok(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1440,height:960});
    await undo.click();
    await assess.waitFor();
    assert.deepEqual(posts[1],[endpoint,{revision:5,undo:true}]);
    await standard.click();
    assert.equal(await entries.count(),4);
    assert.equal(await button('按变更影响裁剪').count(),0);
    conflict=true;
    await assess.click();
    await view.getByText('审核版本冲突').waitFor();
    assert.equal(await entries.count(),4);
    submitted=assessed=true;
    await open();
    await button('本次暂缓').click();
    assert.equal(await entries.count(),1);
    assert.equal(await apply.count(),0);
    assert.equal(await undo.count(),0);
    await page.locator('.operation-guide-trigger').click();
    const q=page.getByRole('textbox',{name:'操作问题'});
    await q.fill('本次暂缓了哪些？');
    await q.press('Enter');
    await page.getByText('需求数据直答 · 未调用模型').waitFor();
    assert.match(await page.locator('.og-impact li').innerText(),/F1.*车票查费.*影响依据 1/s);
    const href=await page.getByRole('link',{name:/打开本次暂缓/}).getAttribute('href');
    assert.equal(href,'#guide-impact/example/'+revision);
    await page.goto('http://fixture.test/?jump'+href);
    await view.locator('[aria-label="本次暂缓"][aria-pressed="true"]').waitFor();
    assert.equal(await entries.count(),1);
    assert.match(await entries.innerText(),/F1/);
    revision++;
    await page.reload();
    await page.getByText(/审核记录已变化/).waitFor();
    assert.equal(await view.count(),0);
    assert.equal(posts.length,3);
    assert.ok(posts.every(([p])=>p===endpoint));
    assert.deepEqual(errors,[]);
    console.log('PASS change impact, prior standard, deferred vs full, narrow/restore, reload, conflict, read-only, no generation');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
