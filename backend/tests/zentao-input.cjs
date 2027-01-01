// Run the real home and assistant against local fixtures. No external services or writes.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../frontend');
const instruction = '分析禅道需求：#4482，编写测试用例';
const shorthand = '用例编写 禅道号4482';
const link = 'https://lengliwh.chandao.net/story-view-4482.html';
(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:920}});
    page.setDefaultTimeout(5000);
    const errors = [], reads = [], chats = [];
    page.on('pageerror', e => errors.push(e.message));
    let tasks = [], failRead = false;
    const job = {id:'story-job',title:'#4482 邮件对接',status:'tasks'};
    await page.route('**/*', route => {
      const req = route.request(), p = new URL(req.url()).pathname;
      // The intentionally rejected request emits a diagnostic, not a second business operation.
      if (p === '/api/platform/runtime-logs/browser' && req.method() === 'POST') {
        const diagnostic = req.postDataJSON();
        assert.equal(diagnostic.kind, 'http');
        assert.equal(diagnostic.status, 400);
        return route.fulfill({json:{ok:true}});
      }
      if (p === '/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p === '/' ? 'index.html' : p.slice(8))});
      if (p === '/api/zentao/story') {
        reads.push(req.postDataJSON());
        if (failRead) return route.fulfill({status:400,json:{detail:'需求读取失败'}});
        return route.fulfill({json:{
          job_id:job.id, story:{id:4482,title:'邮件对接',url:link}, tasks, attachment_ids:[13],
          sources:[{title:job.title,source_type:'zentao_story',status:'ok',chars:170,files:[]}],
          meta:{requirement_ids:'#4482'}
        }});
      }
      if (p === '/api/chat/stream') {
        chats.push(req.postDataJSON());
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"done"}\n\n'});
      }
      if(p==='/api/enterprise/archive/search')return route.fulfill({json:{items:[],total:0,facets:{}}});
      if (req.method() === 'POST') errors.push('Unexpected request: '+p);
      const data = {
        '/api/auth/me':{id:1,username:'qa',agents:{product:{},kasiqa:{}}},
        '/api/home/contexts':{items:[],total:0,folders:[],projects:[],policy:null},
        '/api/platform':{agents:{product:{},kasiqa:{}},spaces:[]},'/api/enterprise/sources':{items:[],options:{}},
        '/api/enterprise/features/tree':{products:[]},'/api/libraries':[{id:1}], '/api/libraries/1/modules':[], '/api/integrations/status':{zentao:true},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0}, '/api/jobs':reads.length ? [job] : [], '/api/jobs/story-job':job,
        '/api/platform/work-report':{date:'2026-12-20'}
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(() => {
      localStorage.setItem('tc_token','fixture');
      localStorage.setItem('kasi.uiStyle','ai');
    });
    await page.goto('http://fixture.test/');
    const button = name => page.getByRole('button',{name,exact:true});
    await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click();
    const dialog=page.getByRole('dialog',{name:'产品知识问答'});
    await dialog.waitFor();
    await page.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    await page.locator('.workspace-nav').getByText('首页',{exact:true}).click();
    const materials = page.locator('.material-review');
    const options=page.getByRole('group',{name:'辅助设计'});
    const code=options.getByRole('checkbox',{name:'获取公司代码辅助设计',exact:true});
    const knowledge=options.getByRole('checkbox',{name:'获取公司知识库辅助设计',exact:true});
    const refCases=options.getByRole('checkbox',{name:'参考公司用例库'});
    const chat = page.locator('.ai-input textarea'), top = page.locator('.zt-row input');
    const confirm = async (label = '确认执行') => {
      const box = page.locator('.write-confirm:visible');
      await box.getByText(label,{exact:true}).click();
      await box.waitFor({state:'hidden'});
    };
    for (const entry of ['home','chat','top']) {
      for (const text of [shorthand, '用例编写 禅道号\u200b４４\u2060８２', instruction, link]) {
        const count = reads.length;
        if (entry === 'home') {
          await page.locator('.ai-native-home textarea').fill(text);
          await page.locator('.ai-native-home textarea').press('Enter');
          await button('自己测试').click();
        } else {
          assert.ok(await code.isDisabled() && !(await code.isChecked()));
          assert.doesNotMatch(await options.innerText(),/内置样例|模拟/);
          await options.getByText('代码库对接中。',{exact:true}).waitFor();
          await knowledge.check();
          assert.ok(await refCases.isChecked());
          if(entry==='top') await refCases.uncheck();
          const field = entry === 'chat' ? chat : top;
          await field.fill(text);
          if (entry === 'chat') await page.locator('.ai-input').getByRole('button',{name:'读取需求',exact:true}).waitFor();
          if (text !== link) await field.press('Enter');
          else await page.locator(entry === 'chat' ? '.ai-input button' : '.zt-row button').click();
          await confirm();
        }
        await materials.getByText(/Story #4482/).waitFor();
        assert.equal(reads.length, count+1);
        const {request_id,library_id,note,...read}=reads.at(-1);
        assert.deepEqual(read,{url:text===link ? link : '4482',design_sources:entry==='home'?[]:entry==='top'?['knowledge','no_database']:['knowledge']});
        if(entry==='home'){
          assert.match(request_id,/^[0-9a-f]{32}$/);
          assert.equal(library_id,1);
          assert.equal(note,text===link?'':text);
        } else assert.deepEqual([request_id,library_id,note],[undefined,undefined,undefined]);
        assert.equal(await materials.locator('textarea').inputValue(),text===link ? '' : text);
        assert.equal(chats.length,0);
        if (entry==='home' && text!==link) await page.reload();
        else await button('新对话').click();
      }
    }

    await chat.fill('查询用例 #23');
    const question = page.waitForResponse('**/api/chat/stream');
    await chat.press('Enter');
    await question;
    assert.equal(chats[0].card_action.type,'question');
    assert.equal(reads.length,12);
    await chat.fill(shorthand);
    await chat.press('Enter');
    await confirm('取消');
    assert.equal(await chat.inputValue(),shorthand);
    assert.equal(reads.length,12);
    failRead = true;
    await chat.press('Enter');
    await confirm();
    await page.locator('.ai-msgs').getByText(/读取失败/).waitFor();
    assert.equal(await chat.inputValue(),shorthand);
    assert.equal(await materials.count(),0);
    failRead = false;
    tasks = [{id:123,name:'发送邮件'}];
    await chat.press('Enter');
    await confirm();
    await button('跳过，仅用需求分析').waitFor();
    assert.equal(await materials.count(),0);
    await button('跳过，仅用需求分析').click();
    await confirm();
    await materials.waitFor();
    assert.equal(reads.length,14);
    assert.equal(chats.length,1);
    const sent = page.waitForRequest('**/api/chat/stream');
    await button('资料准备完成，分析测试范围').click();
    const body = (await sent).postDataJSON();
    assert.equal(body.message,shorthand);
    assert.equal(body.job_id,job.id);
    assert.deepEqual(body.attachment_ids,[13]);
    await button('新对话').click();
    const goal='编写用例，重点验证退款';
    await chat.fill(goal);
    await chat.press('Enter');
    const prompt=page.locator('.assign-story:visible');
    await prompt.getByRole('button',{name:'取消'}).click();
    await prompt.waitFor({state:'hidden'});
    assert.equal(await chat.inputValue(),goal);
    await chat.press('Enter');
    const field=prompt.getByLabel('禅道需求号或链接');
    await field.fill('＃４４８２');
    await field.press('Enter');
    await page.locator('.write-confirm:visible').getByText(/读取禅道研发需求 #4482/).waitFor();
    assert.equal(reads.length,14);
    await confirm();
    await button('跳过，仅用需求分析').waitFor();
    await button('跳过，仅用需求分析').click();
    await confirm();
    assert.equal(await materials.locator('textarea').inputValue(),goal);
    assert.equal(reads.length,15);
    assert.equal(chats.length,2);

    // A reopened task can still carry the previous code flag. Never forward it on analysis.
    await button('新对话').click();
    job.design_sources=['code','no_database'];
    job.messages=[{role:'bot',cards:[{type:'zentao_story',job_id:job.id,story:{id:4482,title:'邮件对接'},
      sources:[],tasks:[],attachment_ids:[13],meta:{},_phase:'done'}]}];
    const row=page.locator('.job-row').filter({hasText:job.title});
    await row.click();
    await materials.waitFor();
    assert.ok(await code.isDisabled() && !(await code.isChecked()));
    assert.equal(await refCases.isChecked(),false);
    assert.equal(await knowledge.isChecked(),false);
    await knowledge.check();
    const resumed=page.waitForRequest('**/api/chat/stream');
    await button('资料准备完成，分析测试范围').click();
    assert.deepEqual((await resumed).postDataJSON().design_sources,['no_database','knowledge']);

    // Legacy sample data must never be counted as matched knowledge.
    await button('新对话').click();
    job.status='decision';
    job.design_sources=['code','knowledge'];
    const references=[
      {source:'code',label:'公司代码',mock:true,title:'旧代码示例'},
      {source:'knowledge',label:'公司知识库',mock:true,title:'旧知识示例'},
      {id:'doc:1',source:'knowledge',label:'公司知识库',mock:false,title:'发送规则',summary:'仅发给指定收件人'},
      {id:'doc:2',source:'knowledge',label:'公司知识库',mock:false,title:'抄送规则 ' + 'a'.repeat(90),summary:'须经确认'}
    ];
    job.messages=[{role:'bot',cards:[{type:'decision_card',design_references:references}]}];
    await row.click();
    const refs=page.locator('.decision-card .design-references');
    await refs.locator('summary').click();
    assert.match(await refs.locator('summary').innerText(),/2 条/);
    assert.doesNotMatch(await refs.innerText(),/旧代码示例|旧知识示例|模拟/);
    assert.deepEqual(await refs.locator('li div').allTextContents(),['仅发给指定收件人','须经确认']);
    assert.ok(await code.isDisabled() && !(await code.isChecked()));
    assert.ok(await knowledge.isDisabled() && await knowledge.isChecked());
    await page.setViewportSize({width:390,height:830});
    assert.ok(await refs.evaluate(e=>e.clientWidth>0 && e.clientWidth<=innerWidth && e.scrollWidth<=e.clientWidth+1),
      'long knowledge titles must fit on mobile');
    await page.setViewportSize({width:1440,height:920});

    await button('新对话').click();
    job.design_sources=['knowledge'];
    job.messages[0].cards[0].design_references=[];
    await row.click();
    const decision=page.locator('.decision-card');
    await decision.getByText(/公司知识库未匹配到/).waitFor();
    assert.equal(await refs.count(),0);

    for(const previous of [references.filter(item=>item.mock),undefined]){
      await button('新对话').click();
      job.design_sources=[];
      job.messages[0].cards[0].design_references=previous;
      await row.click();
      await decision.waitFor();
      assert.equal(await refs.count(),0);
      assert.doesNotMatch(await decision.innerText(),/公司知识库未匹配到/);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: home, chat and Story field → read once → optional tasks → confirm materials, cancel/retry, saved design sources and knowledge references');
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode=1; });
