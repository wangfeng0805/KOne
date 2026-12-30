// Run against the real workspace with a deterministic, local review task.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');
const job = {id:'sample',title:'图片上传改造',status:'coverage'};
const items = ['上传图片','预览图片','查询历史文件','数量上限是多少？','超时后如何处理？','重复场景'].map((point,i)=>({
  id:'T0'+(i+1),point,dimension:'图片',action:['新增','新增','复用','待确认','待确认','新增'][i],
  selected:i<2,unclear:i===3||i===4,case_ids:i===2?[21]:[],evidence_ids:[],
  candidates:i===2?[{id:21,revision:1,title:point,action:'复用',steps:[]}]:[],
  exclusion:i===5?'并入 T01':''
}));
const card={job_id:job.id,type:'coverage',revision:1,items,total_parts:3,cursor:1,parts:[{title:'文档',range:'1–24',status:'未提取测试点'},{title:'文档',range:'25–48',status:'待分析'},{title:'文档',range:'49–72',status:'待分析'}]};
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:960},hasTouch:true});
    const errors=[],submissions=[];
    page.setDefaultTimeout(4000);
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>{
      const p=new URL(route.request().url()).pathname;
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p.includes('/matrix/parts/'))return route.fulfill({json:{text:'资料原文'+p.split('/').pop()}});
      if(p==='/api/jobs/sample/matrix'){
        const {items}=route.request().postDataJSON();
        card.items=items.map(r=>{
          const old=card.items.find(old=>old.id===r.id);
          // Matching a changed, clear point with no candidates suggests a new case.
          if(old.point!==r.point) Object.assign(r,{selected:!r.exclusion,action:'新增'});
          return {...old,...r};
        });
        card.revision++;
        return route.fulfill({json:card});
      }
      if(p==='/api/chat/stream'){
        submissions.push(route.request().postDataJSON().card_action);
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"done"}\n\n'});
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
    await page.goto('http://fixture.test/');
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    await page.locator('.job-row').filter({hasText:job.title}).click();
    const view=page.locator('.cr-review:visible');
    const button=name=>view.getByRole('button',{name,exact:true});
    const row=id=>view.locator('.cr-row[data-point="'+id+'"]');
    const submit=view.getByRole('button',{name:/^确认测试范围并生成用例/});
    const tip=page.locator('.cr-explanation:visible');
    const shot=async name=>{
      if(!process.env.KASI_SHOTS) return;
      await page.evaluate(()=>Promise.all(document.getAnimations().filter(a=>isFinite(a.effect.getTiming().iterations)).map(a=>a.finished.catch(()=>{}))));
      await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),style:'.el-message{visibility:hidden!important}'});
    };
    await view.waitFor();
    const progress=page.locator('.case-progress');
    await progress.locator('summary').click();
    assert.equal(await progress.locator('.finished').count(),3);
    assert.equal(await progress.locator('li').count(),6);
    await progress.locator('summary').click();
    await view.locator('.cr-warning .cr-link').first().click();
    await view.getByText('资料原文0').waitFor();
    await view.locator('.cr-source summary').click();
    await view.locator('.cr-source .cr-link').nth(1).click();
    await view.getByText('资料原文1').waitFor();
    await view.locator('.cr-source summary').click();
    await view.locator('.cr-reason button').click();
    assert.ok(await view.locator('.cr-pending input').evaluate(input=>input===document.activeElement));
    assert.ok(await submit.isDisabled());
    await submit.hover({force:true});
    await tip.waitFor();
    for(const text of ['2 段资料未分析','T04','T05','待确认','不影响']) assert.ok((await tip.innerText()).includes(text));
    await tip.hover();
    await page.waitForTimeout(750);
    await shot('pending');
    await tip.getByRole('button',{name:/2 段资料未分析/}).click();
    assert.ok(await view.locator('.cr-pending input').evaluate(input=>input===document.activeElement));
    await page.mouse.move(1,1);
    await view.getByPlaceholder('如仅处理当前范围，请填写理由').fill('仅分析图片');
    assert.ok(await submit.isEnabled(),'unselected unresolved rows do not block the selected scope');

    if(process.env.KASI_MANUAL_NEW) {
      await row('T04').locator('.el-select').first().click();
      await page.getByRole('option',{name:'新增',exact:true}).click();
      assert.ok(await row('T04').getByRole('checkbox').first().isChecked());
      await button('待确认 1').click();
      await button('批量操作').click();
      await view.getByLabel('全选本组').check();
      await button('批量设置 ▾').click();
      await page.getByRole('menuitem',{name:'设为新增'}).click();
      await button('新增 4').click();
      assert.ok(await row('T05').getByRole('checkbox').first().isChecked());
      await submit.click();
      await page.getByText(/其中 2 项尚未补充澄清依据/).waitFor();
      await page.getByRole('button',{name:'确认执行',exact:true}).click();
      await view.getByText('已确认',{exact:true}).waitFor();
      assert.deepEqual(submissions[0].items.filter(r=>r.selected).map(r=>r.id),['T01','T02','T04','T05']);
      assert.deepEqual(submissions[0].items.filter(r=>r.confirm_new).map(r=>r.id),['T04','T05']);
      assert.deepEqual(errors,[]);
      console.log('PASS manual new: single, batch, confirmation and payload');
      return;
    }
    await row('T04').locator('.el-select').first().click();
    await page.getByRole('option',{name:'忽略',exact:true}).click();
    assert.match(await row('T04').innerText(),/本轮忽略/);
    await row('T04').getByRole('button',{name:'恢复',exact:true}).click();
    await button('待确认 2').click();
    await button('批量操作').click();
    await view.getByLabel('全选本组').check();
    await shot('batch');
    await button('批量勾选').click();
    assert.equal(await submit.innerText(),'确认测试范围并生成用例（2）','cannot bulk-select unresolved points');
    await button('批量操作').click();
    await view.getByLabel('全选本组').check();
    await button('批量忽略').click();
    assert.equal(await submit.innerText(),'确认测试范围并生成用例（2）');
    await button('已排除 3').click();
    await button('批量操作').click();
    for(const id of ['T04','T05']) await view.getByLabel('批量选择 '+id).check();
    await button('批量恢复').click();
    await button('待确认 2').click();
    await button('批量操作').click();
    await view.getByLabel('全选本组').check();
    await button('批量忽略').click();
    await button('全部 6').click();
    assert.match(await row('T06').innerText(),/并入 T01/);
    await button('批量操作').click();
    await view.getByLabel('批量选择 T01',{exact:true}).check();
    await view.getByLabel('批量选择 T02',{exact:true}).check();
    await button('取消勾选').click();
    assert.ok(await submit.isDisabled());
    await submit.hover({force:true});
    await tip.getByText(/至少勾选/).first().waitFor();
    assert.doesNotMatch(await tip.innerText(),/T04|T05/);
    await page.mouse.move(1,1);
    await button('新增 2').click();
    await button('批量操作').click();
    await view.getByLabel('全选本组').check();
    await button('批量勾选').click();
    assert.equal(await submit.innerText(),'确认测试范围并生成用例（2）');
    await button('批量操作').click();
    await view.getByLabel('全选本组').check();
    await button('批量设置 ▾').click();
    await page.getByRole('menuitem',{name:'设为补充'}).click();
    await button('补充 2').click();
    await row('T01').locator('textarea').fill('仅上传图片');
    await button('复用 1').click();
    await submit.hover({force:true});
    await tip.getByText(/重新匹配/).first().waitFor();
    assert.match(await tip.innerText(),/T01/);
    await shot('reasons');
    await tip.getByRole('button',{name:/T01/}).click();
    await row('T01').waitFor();
    await button('保存并重新匹配').click();
    await page.getByText(/矩阵已保存/).first().waitFor();
    assert.equal(card.items.filter(r=>r.exclusion).length,3);
    assert.ok(!card.items.find(r=>r.id==='T03').selected);
    assert.ok(await submit.isEnabled());
    await page.setViewportSize({width:390,height:840});
    await view.getByPlaceholder('如仅处理当前范围，请填写理由').fill('   ');
    await view.locator('.cr-submit').tap();
    await tip.getByRole('button',{name:/2 段资料未分析/}).tap();
    await view.getByPlaceholder('如仅处理当前范围，请填写理由').fill('仅分析图片');
    await button('批量操作').click();
    assert.ok(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await button('退出批量').click();
    await view.getByPlaceholder('如仅处理当前范围，请填写理由').press('Enter');
    await page.locator('.write-confirm:visible').waitFor();
    assert.equal(submissions.length,0);
    await page.getByRole('button',{name:'确认执行',exact:true}).click();
    await view.getByText('已确认',{exact:true}).waitFor();
    assert.equal(submissions.length,1);
    assert.deepEqual(submissions[0].items.filter(r=>r.selected).map(r=>r.id),['T01','T02']);
    assert.equal(submissions[0].items[1].action,'补充');
    assert.equal(submissions[0].items[5].exclusion,'并入 T01');
    assert.equal(submissions[0].skipped_reason,'仅分析图片');
    assert.equal(await button('批量操作').count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS matrix review: ignore, restore, scoped bulk operations, reasons, locate, recheck, partial submit and read-only');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
