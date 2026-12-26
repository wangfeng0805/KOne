// Exercise the real workbench against local assets and a fully intercepted, synthetic task.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../frontend');
const job = {id:'sample',title:'停车场模拟审核',status:'coverage'};
const systems = ['深富士','飞进','博思高','跨系统通用'];
const decisions = ['待确认','合并','仅参考','范围外','已排除'];
const rows = Array.from({length:48}, (_,i)=>({
  id:'T'+(i+1),point:'缴费后出场 '+(i+1),source:'示例需求',dimension:'出场',
  action:i===43?'待确认':'新增',selected:i<43||i>43&&i<47,case_ids:[],evidence_ids:[],
  exclusion:i===47?'手工忽略':''
}));
const base = {job_id:job.id,type:'coverage',revision:2,items:rows,total_parts:1,cursor:1};
const refined = {
  ...base, revision:3,
  refinement:{original:48,retained:44,ready:43,pending:1,merged:1,technical:1,out_of_scope:1,excluded:1,method:'按业务条件评估'},
  items:rows.map((r,i)=>({
    ...r,selected:i<43,exclusion:i>43?(r.exclusion||decisions[i-43]+' · 核对出场结果'):'',
    refinement:{system:systems[i<41||i>43?0:i-40],decision:decisions[i-43]||'保留',
      priority:i>43?'P3':i===43?'P2':i===42?'P1':'P0',necessity:i<43?'必测':i===43?'待确认':'不单测',
      kind:i===45?'技术说明':'业务场景',reason:'核对出场结果',duplicate_of:i===44?'T1':undefined,
      merged_ids:i===0?['T45']:undefined}
  }))
};

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(4500);
    const errors=[],posts=[];
    let card=base, release;
    const gate=new Promise(resolve=>{release=resolve;});
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',async route=>{
      const req=route.request(), p=new URL(req.url()).pathname;
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(req.method()==='POST' && p!=='/api/platform/runtime-logs/browser') posts.push({path:p,body:req.postDataJSON()});
      if(p==='/api/jobs/sample/matrix/refine'){
        await gate;
        const body=req.postDataJSON();
        if(!body.undo && body.revision===3)
          return route.fulfill({status:409,json:{detail:'模拟版本冲突'}});
        card=body.undo?{...base,revision:4}:refined;
        return route.fulfill({json:card});
      }
      const data={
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
    const view=page.locator('.cr-review:visible');
    const button=name=>view.getByRole('button',{name,exact:true});
    const row=id=>view.locator('.cr-row[data-point="'+id+'"]');
    const filter=(label,value)=>view.getByLabel(label,{exact:true}).selectOption(value);
    const open=async()=>{
      await page.goto('http://fixture.test/');
      await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
      await page.locator('.job-row').filter({hasText:job.title}).click();
      await view.waitFor();
    };
    await open();
    assert.equal(await button('精简测试点').count(),1);
    await button('精简测试点').click();
    await view.getByText(/正在精简/).first().waitFor();
    assert.ok(await view.locator('.cr-submit button').isDisabled());
    assert.equal(posts.length,1);
    const request=posts[0];
    assert.equal(request.path,'/api/jobs/sample/matrix/refine');
    assert.equal(request.body.revision,2);
    assert.equal(request.body.undo,false);
    assert.equal(request.body.items.length,48);
    assert.equal(request.body.items[47].exclusion,'手工忽略');
    release();
    await button('重新评估').waitFor();
    const summary=view.locator('.cr-refine');
    assert.match(await summary.innerText(),/原始 48.*剩余 44/);
    assert.match(await summary.innerText(),/保留 43.*待确认 1.*合并 1.*仅参考 1.*范围外 1.*已排除 1/s);
    assert.equal(await button('范围内 44').getAttribute('aria-pressed'),'true');
    assert.equal(await view.locator('.cr-row').count(),40);
    assert.match(await row('T1').innerText(),/P0.*必测.*业务场景/s);
    assert.match(await row('T1').innerText(),/T45/);
    assert.match(await row('T1').innerText(),/核对出场结果/);
    for(const system of systems) await button(system+' '+(system===systems[0]?41:1)).waitFor();
    await button('深富士 41').click();
    await button('批量操作').click();
    await view.getByLabel('全选本组').check();
    assert.match(await view.locator('.cr-end').innerText(),/41\/41/);
    await button('取消勾选').click();
    assert.match(await view.locator('.cr-submit button').innerText(),/（2）/);
    await button('重置筛选').click();
    await filter('优先级','P1');
    assert.equal(await view.locator('.cr-row').count(),1);
    await row('T43').waitFor();
    await filter('必要性','待确认');
    await view.getByText('本组暂无测试点').waitFor();
    await button('重置筛选').click();
    await filter('必要性','待确认');
    assert.ok(!await row('T44').getByRole('checkbox').first().isChecked());
    await button('重置筛选').click();
    await filter('评估结论','仅参考');
    await filter('类型','技术说明');
    await row('T46').waitFor();
    await button('重置筛选').click();
    await filter('评估结论','合并');
    assert.match(await row('T45').innerText(),/并入 T1/);
    assert.equal((await row('T45').innerText()).split('核对出场结果').length,2,'show each reason once');
    assert.equal(await row('T45').getByRole('button',{name:'并入 T1'}).count(),1);
    await row('T45').getByRole('button',{name:'并入 T1'}).click();
    await row('T1').waitFor();
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.point),'T1');
    await filter('评估结论','合并');
    await row('T45').getByRole('button',{name:'恢复'}).click();
    await view.getByText(/建议重新评估/).first().waitFor();
    assert.match(await summary.innerText(),/剩余 45/);
    await button('重新评估').click();
    await view.getByText(/模拟版本冲突/).waitFor();
    await button('撤销精简').click();
    await button('精简测试点').waitFor();
    assert.equal(await button('全部 48').getAttribute('aria-pressed'),'true');
    assert.equal(posts[2].body.undo,true);
    assert.equal(posts[2].body.revision,3);
    assert.equal(posts[2].body.items[44].exclusion,'');
    assert.ok(posts[2].body.items.every(r=>!('refinement' in r)));
    assert.equal(await view.getByLabel('优先级',{exact:true}).count(),0);

    card=refined;
    await open();
    await row('T1').locator('summary').last().click();
    const reason=row('T1').getByPlaceholder('排除本项时填写理由');
    await reason.pressSequentially('new-note');
    assert.equal(await reason.inputValue(),'new-note');
    await reason.blur();
    await row('T1').waitFor({state:'hidden'});
    await button('已排除 5').click();
    assert.match(await row('T1').innerText(),/new-note/);
    await row('T1').getByRole('button',{name:'恢复'}).click();
    await button('重置筛选').click();
    await button('深富士 41').click();
    await view.locator('.cr-pages .btn-next').first().click();
    await row('T41').locator('textarea').fill('手工变更');
    assert.ok(await button('重新评估').isDisabled());
    assert.ok(await button('撤销精简').isDisabled());
    await button('博思高 1').click();
    await view.locator('.cr-submit button').hover({force:true});
    await page.locator('.cr-explanation:visible').getByRole('button',{name:/T41/}).click();
    await row('T41').waitFor();
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.point),'T41');
    await page.setViewportSize({width:390,height:840});
    assert.ok(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1));

    await page.setViewportSize({width:1440,height:960});
    for(const test of [{...base,cursor:0},{...base,total_parts:0,cursor:0},
                      {...base,analysis:{status:'failed',partial_history:true}},{...refined,_submitted:true}]){
      card=test;
      await open();
      for(const name of ['精简测试点','重新评估','撤销精简']) assert.equal(await button(name).count(),0);
    }
    assert.equal(await button('范围内 44').getAttribute('aria-pressed'),'true');
    job.status='completed';
    await page.locator('.ks-qa:visible').getByText('测试点覆盖矩阵',{exact:true}).click();
    const board=page.locator('.cm-board');
    await board.getByLabel('搜索矩阵').fill('博思高');
    assert.equal(await board.locator('tbody tr').count(),1);
    assert.match(await board.locator('tbody tr').innerText(),/博思高.*P1.*必测.*业务场景.*保留/);
    await board.getByLabel('搜索矩阵').fill('技术说明');
    assert.equal(await board.locator('tbody tr').count(),1);
    await board.locator('tbody tr summary').click();
    assert.match(await board.locator('tbody tr').innerText(),/评估依据.*核对出场结果/);
    assert.equal(posts.length,3);
    assert.ok(posts.every(r=>r.path.endsWith('/matrix/refine')));
    assert.deepEqual(errors,[]);
    console.log('PASS refine: progress, scope, classification, filters, paging, batch, restore, stale edits, rollback, no generation');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
