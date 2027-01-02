const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const ui = path.resolve(__dirname,'../../frontend');
(async()=>{
  const browser = await chromium.launch({channel:'chromium',headless:true,chromiumSandbox:true,
    executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:820}});
    page.setDefaultTimeout(4000);
    const errors=[], posts=[];
    page.on("pageerror",e=>errors.push(e.message));
    const card={type:'decision_card',job_id:'one',title:'请确认测试范围',show_hierarchy:false,
      scope_options:['邮件发送','环境切换','已有配置回归'],
      questions:[
        {id:'q1',question:'短信回归是否需要测试？',options:['默认包含','只测邮件']},
        {id:'q2',question:'需要验证哪些接收方？',multi:true,options:['员工','客户']},
        {id:'q3',question:'发送失败后如何处理？',options:['记录失败日志并给出明确的错误信息，不影响主业务流程，支持重试','仅记录日志']},
        {id:'q4',question:'需要验证哪些接收方？',multi:true,options:['员工','客户']},
        {id:'q5',question:'需要验证哪些接收方？',multi:true,options:['员工','供应商']},
        {id:'q6',question:'需要验证哪些接收方？',multi:true,options:['员工','客户']},
      ],pending_ids:['q2','q4','q5','q6'],_answers:{q2:['员工']}};
    const job={title:'邮件对接',status:'decision',id:'one',messages:[{role:'bot',cards:[card]}]};
    await page.route('**/*',route=>{
      const req=route.request(), {pathname} = new URL(req.url());
      if(pathname==='/' || pathname.startsWith('/static/'))
        return route.fulfill({path:path.join(ui,pathname==='/'?'index.html':pathname.slice(8))});
      if(pathname==='/api/chat/stream') {
        posts.push(req.postDataJSON().card_action);
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"done"}\n\n'});
      }
      const responses={'/api/auth/me':{username:'test'},'/api/libraries':[{id:1}],'/api/meta':{},
        '/api/libraries/1/modules':[],'/api/jobs':[job],'/api/jobs/one':job,
        '/api/integrations/status':{zentao:true},'/api/cases':{items:[],total:0}};
      return route.fulfill({json:responses[pathname]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    await page.locator('.job-row').click();
    const panel=page.locator('.decision-card');
    await panel.waitFor();
    const scope=i=>panel.locator('.dc-scope').nth(i);
    const question=i=>panel.locator('.dc-q').nth(i);
    const toggle=async row=>row.locator('.dc-ignore').click();
    const checked=async row=>row.locator('input:checked').count();
    const promote = question(2).getByText('将此答复列为必测条款');
    await promote.click();
    await question(2).getByText('仅记录日志').click();
    assert.equal(await checked(question(2)),1,'Changing an answer must clear the prior review');
    await question(2).getByText(card.questions[2].options[0]).click();
    await promote.click();
    await question(0).getByText('只测邮件').click();
    await toggle(question(0));
    assert.equal(await question(0).locator('input').count(),0);
    await toggle(question(0));
    assert.equal(await question(0).locator('input:checked').inputValue(),'只测邮件');
    await toggle(question(0));
    await toggle(question(5));
    await question(1).getByText('客户').click();
    await question(1).getByText('同步到 1 个相同问题').click();
    assert.equal(await checked(question(3)),2);
    assert.equal(await checked(question(4)),0);
    await question(3).getByText('员工').click();
    assert.equal(await checked(question(1)),2);
    assert.equal(await question(1).getByText(/同步到/).count(),0);
    await question(4).getByText('供应商').click();
    await toggle(question(5));
    assert.equal(await checked(question(5)),0);
    await toggle(question(5));
    await toggle(question(1));
    await toggle(question(1));
    assert.equal(await checked(question(1)),2);
    await toggle(scope(1));
    assert.equal(await checked(scope(1)),0);
    assert.ok(await scope(1).locator('input').isDisabled());
    await toggle(scope(1));
    assert.equal(await checked(scope(1)),1);
    await scope(2).getByText('已有配置回归').click();
    await toggle(scope(2));
    await toggle(scope(2));
    assert.equal(await checked(scope(2)),0);
    for(const i of [0,1,2]) await toggle(scope(i));
    await panel.getByText('确认本次不测试').click();
    const dialog=page.locator('.write-confirm:visible');
    await dialog.getByText(/未生成|不生成/).waitFor();
    await dialog.getByText('取消').click();
    assert.equal(posts.length,0);
    await toggle(scope(0));
    await page.setViewportSize({width:1450,height:1180});
    await page.locator('.conversation-view-actions').getByRole('button', {name:/全域对话/}).click();
    await page.locator('.chat-expanded').waitFor();
    assert.equal(await checked(scope(0)),1);
    if(process.env.KASI_SHOTS) await panel.screenshot({animations:'disabled',path:path.join(process.env.KASI_SHOTS,'scope-decision.png')});
    await panel.getByText('确认范围并分析测试点').click();
    await dialog.getByText('确认执行').click();
    await panel.getByText('已确认',{exact:true}).waitFor();
    assert.deepEqual(posts[0].required_answer_ids,['q3']);
    assert.deepEqual(posts[0].selected_scopes,['邮件发送']);
    assert.deepEqual(posts[0].ignored_scopes,['环境切换','已有配置回归']);
    assert.deepEqual(posts[0].ignored_question_ids,['q1','q6']);
    assert.deepEqual(posts[0].answers.map(a=>a.answer),['员工、客户',card.questions[2].options[0],'客户','供应商']);
    assert.equal(await panel.locator('.dc-ignore').count(),0);
    assert.deepEqual(errors,[]);
    console.log('Decision exclusions passed');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
