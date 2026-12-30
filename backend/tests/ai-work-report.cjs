// Use the real UI with deterministic fixtures. Nothing is sent to ZenTao or an AI provider.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../../frontend');
// A decision-only report can appear after an idle interval, independently of QA.
async function checkPatrolPolling(browser){
  const page=await browser.newPage({viewport:{width:390,height:760}});
  page.setDefaultTimeout(3000);
  await page.setContent('<main id="app"><work-report v-if="live" :api="api" @patrol-update="rows=$event" @patrol="chosen=$event"></work-report></main>');
  for(const f of ['vendor/vue.global.prod','vendor/index.full.min','workbench','work-report'])
    await page.addScriptTag({path:path.join(root,f+'.js')});
  await page.clock.install();
  await page.evaluate(()=>{
    const item = {key:'sprint:92',project_id:23,target_id:92,title:'协调迭代交付',project_name:'工作台',reason:'已延期 3 天'};
    window.reportApp=Vue.createApp({
      components:{WorkReport},
      data:()=>({live:true,rows:[],chosen:null,calls:0}),
      methods:{api(){
        this.calls++;
        if(this.calls===1) return Promise.resolve({});
        if(this.calls===2) return Promise.resolve({patrol:[item]});
        if(this.calls===3) return Promise.reject(new Error('unavailable'));
        return new Promise(resolve=>window.finishReport=()=>resolve({patrol:[item]}));
      }}
    }).use(ElementPlus);
    window.activity=reportApp.mount('#app');
  });
  await page.clock.fastForward(60000);
  const inbox=page.getByRole('region',{name:'巡检待办'});
  await inbox.waitFor();
  await inbox.getByRole('button').click();
  assert.equal(await page.evaluate(()=>activity.rows[0].key),'sprint:92');
  assert.equal(await page.evaluate(()=>activity.chosen.target_id),92);
  await page.clock.fastForward(60000);
  await page.getByRole('alert').waitFor();
  assert.deepEqual(await page.evaluate(()=>activity.rows),[]);
  await page.getByRole('button',{name:'刷新'}).click();
  await page.evaluate(async()=>{
    activity.live=false;
    await Vue.nextTick();
    finishReport();
  });
  await page.clock.fastForward(61000);
  assert.deepEqual(await page.evaluate(()=>[activity.rows,activity.calls]),[[],4]);
  // Personal inbox works for people without QA and dispatches a delivery action, not a QA job.
  await page.evaluate(()=>{
    reportApp.unmount();
    window.inboxApp=Vue.createApp({
      components:{AgentHub,SplitPane:{template:'<aside><slot/></aside>'}},
      data:()=>({user:{agents:{}},rows:[activity.chosen],selected:null}),
      template:'<agent-hub :user="user" :jobs="[]" :patrol="rows" @patrol="selected=$event"/>'
    }).mount('#app');
  });
  await page.getByRole('button',{name:'我的待办'}).click();
  await inbox.getByRole('button').click();
  assert.equal(await page.evaluate(()=>inboxApp.selected.key),'sprint:92');
  assert.equal(await page.locator('.ks-task').count(),0);
  await page.close();
}

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    await checkPatrolPolling(browser);
    const page=await browser.newPage({viewport:{width:1440,height:900}});
    page.setDefaultTimeout(6000);
    const errors=[],questions=[],chats=[],delegations=[],reads=[];
    page.on('pageerror',err=>errors.push(err.message));
    const agents={product:{name:'产品 Agent'},kasiqa:{name:'测试 Agent'},development:{name:'研发 Agent',planned:true}};
    const job={id:'sample',worker_id:'w0',worker_name:'小卡 01',title:'核对退票规则',status:'decision',reviews:0,conflicts:0,clarifications:2,reason:'核对业务口径'};
    const second={...job,id:'second',worker_id:'w1',worker_name:'小卡 02',title:'确认联票购票数量',reason:'请确认业务问题，确认后小卡将继续分析测试范围。'};
    const workers=Array.from({length:5},(_,i)=>({
      id:'w'+i, number:i+1, name:'小卡 0'+(i+1), assigned:i<3?1:0, running:[], queued:[],
      tasks:i===0?[job]:i===1?[second]:[], completed:i===2?[{id:'done',title:'已核对发票',status:'completed'}]:[]
    }));
    const personal={id:'mine',title:'手动分析的需求',status:'tasks'};
    const running=[];
    const decision={key:'release:37',project_id:7,project_name:'票务新版',kind:'versions',target_id:37,owner:1,
      title:'确认 V2 发布安排',reason:'迭代尚未完成',advice:'核实阻塞项，再决定是否调整发布日期。'};
    let patrol=[];
    let assigned=[];
    let release;
    const allowResponse=new Promise(resolve=>{release=resolve;});
    let visible=agents, failed=false;
    await page.route('**/*',async route=>{
      const request=route.request(),url=new URL(request.url()).pathname;
      if(url==='/' || url.startsWith('/static/'))
        return route.fulfill({path:path.join(root,url==='/'?'index.html':url.slice(8))});
      if(url==='/api/platform/work-report'){
        if(failed)return route.fulfill({status:503,json:{detail:'测试服务不可用'}});
        const report={date:'2026-12-20'};
        if(patrol.length)report.patrol=patrol;
        if(visible.kasiqa && !visible.kasiqa.planned){
          report.case_reviews=assigned;
          report.kasiqa={analyses:1,generated:5,reused:0,conflicts:0,clarifications:0,reviews:0,tasks:[personal]};
          report.delegated={analyses:3,generated:36,reused:12,conflicts:0,clarifications:4,reviews:0,tasks:[job,second],running,assigned:3,workers,
            completed:[{id:'done',title:'已核对发票',status:'completed'}]};
        }
        if(visible.product)report.product={model:questions.length,extract:0,empty:0};
        return route.fulfill({json:report});
      }
      if(url==='/api/platform/product'){
        questions.push(request.postDataJSON().question);
        return route.fulfill({json:{answer:'查询到退票规则',sources:[]}});
      }
      if(url==='/api/chat/stream'){
        chats.push(request.postDataJSON().message);
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"done"}\n\n'});
      }
      if(url==='/api/zentao/delegate'){
        const body=request.postDataJSON();
        delegations.push(body);
        if(delegations.length===1)await allowResponse;
        const id='delegated-'+delegations.length;
        running.push({id,status:'reading',title:'委派需求 #'+body.url});
        return route.fulfill({json:{job_id:id,status:'reading'}});
      }
      if(url==='/api/zentao/story'){
        const body=request.postDataJSON();
        reads.push(body);
        return route.fulfill({json:{job_id:personal.id,story:{id:4482,title:personal.title,url:'https://test.chandao.net/story-view-4482.html'},
          tasks:[],sources:[{title:personal.title,source_type:'zentao_story',status:'ok',chars:54,files:[]}],
          attachment_ids:[1],meta:{requirement_ids:'#4482'}}});
      }
      const data={
        '/api/platform':{spaces:[{id:'test',name:'测试知识空间',options:{}}]},
        '/api/auth/me':{id:1,username:'qa',agents:visible},
        '/api/libraries':[{id:1}], '/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0}, '/api/jobs':[job,personal,...running],
        '/api/jobs/sample':{...job,messages:[{role:'bot',text:'正在核对范围',cards:[]}]}
      };
      return route.fulfill({json:data[url]||{}});
    });
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture');
      if (!localStorage.getItem('kasi.uiStyle')) localStorage.setItem('kasi.uiStyle','ai');
      // Old choices must not hide a valid task or trigger delegation.
      localStorage.setItem('kasi.aiHome.dispatch.v1.1','["product"]');
    });
    await page.goto('http://fixture.test/');
    const home=page.locator('.ai-native-home'), report=home.locator('.work-report'), form=home.locator('form');
    const input=form.locator('textarea'), submit=form.locator('button[type=submit]');
    const button=name=>page.getByRole('button',{name,exact:true});
    const switchStyle=async name=>{
      await button('个人设置').click();
      await page.getByRole('menuitem',{name,exact:true}).click();
    };
    const tab=(panel,name)=>panel.getByRole('button',{name,exact:true});
    const mine='本人工作', managed='数字人管理';
    const checkRoles=async (panel,selected,single=false)=>{
      const roles=panel.locator('.wr-roles');
      await roles.waitFor();
      if(single){
        assert.equal((await roles.innerText()).trim(),selected);
        assert.equal(await roles.locator('button').count(),0);
        return;
      }
      assert.deepEqual(await roles.locator('button').allInnerTexts(),['测试','产品']);
      for(const role of ['测试','产品'])
        assert.equal(await tab(roles,role).getAttribute('aria-pressed'),String(role===selected));
    };
    const checkProductAssistant=async (panel,single=false)=>{
      await panel.getByText('产品知识助手',{exact:true}).waitFor();
      await tab(panel,'打开产品问答').waitFor();
      assert.equal(await tab(panel,managed).getAttribute('aria-pressed'),'true');
      await checkRoles(panel,'产品',single);
      assert.equal(await panel.locator('.wr-members,.wr-assign,.wr-tasks,.wr-progress').count(),0);
      assert.doesNotMatch(await panel.innerText(),/小卡|核对退票规则|确认联票购票数量|手动分析的需求|生成用例草稿/);
    };
    const checkPersonal=async panel=>{
      await panel.getByText(personal.title).waitFor();
      const tabs=panel.locator('.wr-people button');
      assert.equal(await tabs.count(),2);
      for(const [index,name,count] of [[0,mine,1],[1,managed,2]]){
        const item=tabs.nth(index);
        assert.equal(await item.getAttribute('aria-pressed'),String(index===0));
        assert.equal(await item.locator('[aria-hidden=true]').innerText(),String(count));
        assert.ok((await item.innerText()).startsWith(name));
      }
      await checkRoles(panel,'测试');
      assert.equal(await panel.locator('.wr-assign,.wr-members').count(),0);
      assert.doesNotMatch(await panel.innerText(),/核对退票规则|确认联票购票数量|我自己测试|产品数字员工/);
    };
    const option=name=>page.getByRole('checkbox',{name});
    const task='禅道需求 #4482 创建用例，重点检查退款';
    const start=async text=>{await input.fill(text);await submit.click();};
    const shot=async name=>{if(process.env.SHOTS){
      await page.evaluate(async()=>{await new Promise(r=>requestAnimationFrame(r));await Promise.allSettled(document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).map(a=>a.finished));});
      await page.screenshot({path:'/tmp/kasi-delegation-'+name+'.png'});
    }};
    // Online reviews are distinct from draft approval, even when a QA job shares an ID.
    const pending=report.getByRole('list',{name:'优先待办'});
    assigned=[
      {id:2,library_id:1,title:'次卡转赠',status:'open',status_label:'待评审',counts:{pending:50,total:50}},
      {id:1,library_id:1,title:'会员卡复审',status:'in_progress',status_label:'评审中',counts:{pending:9,total:13,modified:1,open_comments:2}}
    ];
    patrol=[decision];
    await tab(report,'刷新').click();
    await pending.getByText(/次卡转赠/).waitFor();
    assert.equal(await pending.locator('li').count(),3);
    assert.match(await pending.innerText(),/评审单 #2 次卡转赠\s*待评审 · 待审 50\/50/);
    await button('查看全部待办（6）').click();
    assert.equal(await pending.getByRole('button',{name:/去评审/}).count(),2);
    assert.match(await pending.innerText(),/评审单 #1 会员卡复审\s*评审中 · 待审 9\/13 · 待复审 1 · 待确认意见 2/);
    for(const title of [personal.title,job.title,second.title,decision.title])await pending.getByText(title,{exact:true}).waitFor();
    await button('展开工作概览').click();
    await report.getByText('指派给我的评审单（2）').waitFor();
    assert.equal(await tab(report,mine).locator('small').innerText(),'3');
    assert.equal(await report.locator('dl div').filter({hasText:'待审核用例'}).locator('dd').innerText(),'0条');
    await page.setViewportSize({width:390,height:844});
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await tab(report,managed).click();
    assert.doesNotMatch(await report.innerText(),/次卡转赠|会员卡复审/);
    await tab(report,mine).click();
    assigned=[];
    patrol=[];
    await tab(report,'刷新').click();
    await report.getByText(/指派给我的评审单/).waitFor({state:'detached'});
    await page.setViewportSize({width:1440,height:900});
    await button('收起工作概览').click();
    assert.equal(await pending.getByRole('button',{name:/去评审/}).count(),0);
    await button('展开工作概览').click();
    await report.getByText('生成用例草稿').waitFor();
    assert.doesNotMatch(await form.innerText(),/我的下属数字员工|智能分配|请选择数字员工|当前为您服务的数字员工/);
    assert.equal(await form.locator('.el-select').count(),0);
    await checkPersonal(report);
    await shot('personal');
    // Inspection decisions are separate from personal/delegated QA counts and job actions.
    const inbox=scope=>scope.getByRole('region',{name:'巡检待办'});
    assert.equal(await inbox(report).count(),0);
    patrol=[decision,{...decision,key:'release:38',target_id:38,project_name:'多门店',title:'V3-'+('release'.repeat(30))}];
    await tab(report,'刷新').click();
    await inbox(report).getByText(decision.title,{exact:true}).waitFor();
    assert.equal(await inbox(report).getByRole('button').count(),2);
    assert.match(await inbox(report).innerText(),/票务新版/);
    assert.match(await inbox(report).innerText(),/迭代尚未完成/);
    await checkPersonal(report);
    await page.setViewportSize({width:390,height:844});
    assert.ok(await inbox(report).evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    patrol=[];
    await page.setViewportSize({width:1440,height:900});
    await tab(report,'刷新').click();
    await inbox(report).waitFor({state:'detached'});
    await tab(report,'产品').click();
    await report.getByText('今日产品问答').waitFor();
    assert.equal(await report.locator('.wr-tasks').count(),0);
    // The two sections remember independent roles, even when the report refreshes.
    await tab(report,managed).click();
    await report.getByText(job.title).waitFor();
    assert.equal(await tab(report,managed).getAttribute('aria-pressed'),'true');
    await checkRoles(report,'测试');
    await tab(report,'查看小卡 02').click();
    await tab(report,'产品').click();
    await checkProductAssistant(report);
    const refreshed=page.waitForResponse('**/api/platform/work-report');
    await tab(report,'刷新').click();
    await refreshed;
    await home.locator('.work-report[aria-busy=false]').waitFor();
    await checkProductAssistant(report);
    await tab(report,mine).click();
    await report.getByText('今日产品问答').waitFor();
    await checkRoles(report,'产品');
    await tab(report,'测试').click();
    await checkPersonal(report);
    await tab(report,managed).click();
    await checkProductAssistant(report);
    await tab(report,'测试').click();
    assert.equal(await tab(report,'查看小卡 02').getAttribute('aria-pressed'),'true');
    assert.equal(await report.locator('.wr-task-row').count(),1);
    await report.getByText(second.title).waitFor();
    await tab(report,'查看全部').click();
    await report.getByText(job.title).waitFor();
    await checkRoles(report,'测试');
    assert.equal(await tab(report,'打开产品问答').count(),0);
    assert.match(await report.innerText(),/36/);
    assert.match(await report.innerText(),/我的待办/);
    assert.doesNotMatch(await report.innerText(),/手动分析的需求/);
    assert.equal(await report.locator('.wr-members button').count(),6);
    assert.equal(await page.locator('.topbar').getByText('返回 AI 对话').count(),0);
    assert.equal(await home.getByRole('button',{name:'继续对话'}).count(),1);
    assert.match(await home.locator('.ai-native-identity').innerText(),/KASI ONE · AI NATIVE WORKSPACE/);
    // Compact mode should show all three priority actions without scrolling.
    assert.equal(await report.locator('.wr-task-row .wr-open:visible').count(),2);
    assert.equal(await report.locator('.wr-task-row .wr-assign:visible').count(),2);
    await tab(report,'收起工作概览').click();
    for (const [width,height] of [[1366,768],[1280,720]]) {
      await page.setViewportSize({width,height});
      const title=await home.locator('h1').boundingBox();
      const hint=await home.getByText(/直接描述目标/).boundingBox();
      const card=await report.boundingBox();
      assert.ok(hint.x>=title.x+title.width && Math.abs((hint.y+hint.height/2)-(title.y+title.height/2))<4,
        'The heading and hint should be on one line');
      assert.equal(await report.locator('.nw-list button:visible').count(),3);
      assert.ok(card.y+card.height<=height, 'Work overview extends below '+height+'px');
    }
    await tab(report,'展开工作概览').click();
    assert.equal(await report.getAttribute('aria-label'),'今日工作概览');
    assert.equal(await report.locator('.wr-heading strong').innerText(),'今日工作概览');
    assert.match(await report.locator('.wr-heading').innerText(), /^今日工作概览\s*刷新\s*收起工作概览$/);
    await shot('home');
    await page.setViewportSize({width:390,height:844});
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    assert.ok(await home.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await shot('mobile');
    await tab(report,mine).click();
    await checkPersonal(report);
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1440,height:900});
    patrol=[decision];
    await switchStyle('传统风格');
    const traditional=page.locator('.kw .work-report');
    await traditional.getByText('生成用例草稿').waitFor();
    assert.match(await traditional.locator('.wr-heading').innerText(), /^今日工作概览\s*刷新$/);
    await checkPersonal(traditional);
    await inbox(traditional).getByText(decision.title).waitFor();
    if(process.env.KASI_SHOTS)
      await traditional.screenshot({path:path.join(process.env.KASI_SHOTS,'巡检待办-今日工作概览.png')});
    await button('我的待办').click();
    const hub=page.locator('.kw-content');
    await inbox(hub).getByText(decision.title).waitFor();
    await hub.locator('button.ks-task').filter({hasText:job.title}).waitFor();
    assert.equal(await hub.locator('button.ks-task').count(),2);
    if(process.env.KASI_SHOTS)
      await page.screenshot({path:path.join(process.env.KASI_SHOTS,'巡检待办-传统工作台.png')});
    await button('首页概览').click();
    patrol=[];
    await tab(traditional,'刷新').click();
    await inbox(traditional).waitFor({state:'detached'});
    await button('我的待办').click();
    assert.equal(await inbox(hub).count(),0);
    await button('首页概览').click();
    await tab(traditional,managed).click();
    await traditional.getByText(job.title).waitFor();
    await checkRoles(traditional,'测试');
    assert.equal(await traditional.locator('.wr-assign').count(),2);
    await tab(traditional,'产品').click();
    await checkProductAssistant(traditional);
    await tab(traditional,mine).click();
    await traditional.getByText(personal.title).waitFor();
    assert.equal(await traditional.locator('.wr-assign').count(),0);
    await switchStyle('AI Native 风格');
    await button('展开工作概览').click();
    await tab(report,managed).click();

    // The textarea must submit once, and only on a plain Enter after composition.
    await input.fill('  ');
    await input.press('Enter');
    assert.equal(await input.inputValue(),'  ');
    await input.fill('退票规则');
    await input.press('Shift+Enter');
    assert.equal(await input.inputValue(),'退票规则\n');
    await input.fill('退票规则是什么？');
    for (const extra of [{isComposing:true},{keyCode:229},{repeat:true},{ctrlKey:true},{metaKey:true},{altKey:true}]) {
      await input.dispatchEvent('keydown',{key:'Enter',code:'Enter',...extra});
    }
    assert.ok(await input.isEnabled());
    assert.equal(await input.inputValue(),'退票规则是什么？');
    assert.equal(questions.length,0);
    await input.press('Enter');
    await home.getByText('查询到退票规则').waitFor();
    await report.getByText('今日产品问答').waitFor();
    assert.equal(await tab(report,mine).getAttribute('aria-pressed'),'true');
    assert.equal(await tab(report,'产品').getAttribute('aria-pressed'),'true');
    await report.locator('dd').first().getByText('1').waitFor();
    assert.deepEqual(questions,['退票规则是什么？']);
    const link='https://test.chandao.net/story-view-5739.html，分析测试';
    await input.fill(link);
    await input.press('Enter');
    await button('自己测试').waitFor();
    assert.equal(await page.locator('.assign-goal').innerText(),link);
    assert.equal(reads.length+delegations.length,0);
    await button('返回修改').click();
    await start(task);
    await button('自己测试').waitFor();
    assert.match(await page.getByRole('dialog').innerText(),/测试身份|测试角色/);
    await shot('choose');
    await button('交给数字员工').click();
    await button('上一步').click();
    await button('返回修改').click();
    assert.equal(await input.inputValue(),task);
    assert.equal(reads.length+delegations.length,0);

    // A new QA delegation must surface its progress even after viewing the product assistant.
    await tab(report,managed).click();
    await tab(report,'产品').click();
    await checkProductAssistant(report);
    await submit.click();
    await button('交给数字员工').click();
    for(const label of [/历史用例库/,/公司知识库/])await option(label).setChecked(true,{force:true});
    assert.equal(reads.length+delegations.length,0);
    await shot('options');
    const confirm=button('确认委派');
    // Fire a second click before the first response, including on a slow connection.
    const sent=page.waitForRequest('**/api/zentao/delegate');
    await confirm.evaluate(el=>{el.click();el.click();});
    await sent;
    release();
    await report.getByText('委派需求 #4482').waitFor();
    assert.equal(await tab(report,managed).getAttribute('aria-pressed'),'true');
    await checkRoles(report,'测试');
    assert.equal(delegations.length,1);
    const first=delegations[0];
    assert.deepEqual([...first.sources].sort(),['database','knowledge']);
    assert.equal(first.url,'4482');
    assert.equal(first.library_id,1);
    assert.equal(typeof first.include_tasks,'boolean');
    assert.match(first.note,/重点检查退款/);
    assert.match(first.request_id,/^[0-9a-f]{32}$/i);
    assert.equal(await input.inputValue(),'');
    assert.ok(await home.isVisible());
    await start('禅道需求 #4483 创建用例');
    await button('交给数字员工').click();
    for(const label of [/历史用例库/,/公司知识库/])await option(label).setChecked(false,{force:true});
    await confirm.click();
    await report.getByText('委派需求 #4483').waitFor();
    assert.equal(delegations.length,2);
    assert.match(delegations[1].request_id,/^[0-9a-f]{32}$/i);
    assert.notEqual(delegations[1].request_id,first.request_id);
    assert.deepEqual(delegations[1].sources,[]);
    await report.getByText('委派需求 #4482').waitFor();
    assert.doesNotMatch(await report.locator('.wr-tasks').first().innerText(),/委派需求/);
    assert.equal(reads.length,0);
    await shot('running');
    await report.getByText(job.title).click();
    await page.getByText('正在核对范围').first().waitFor();
    assert.equal(questions.length,1);
    assert.equal(chats.length,0);

    visible={kasiqa:agents.kasiqa};
    await page.reload();
    await button('展开工作概览').click();
    await report.getByText(personal.title).waitFor();
    await checkRoles(report,'测试',true);
    assert.doesNotMatch(await report.innerText(),/产品/);
    assert.equal(await tab(report,managed).count(),1);
    assert.doesNotMatch(await report.innerText(),/委派需求|核对退票规则/);
    await tab(report,managed).click();
    await report.getByText(job.title).waitFor();
    await checkRoles(report,'测试',true);
    assert.equal(await report.locator('.wr-members button').count(),6);
    assert.doesNotMatch(await report.innerText(),/产品|手动分析的需求/);
    await tab(report,mine).click();
    await start(task);
    await button('自己测试').click();
    await page.locator('.zt-card').filter({hasText:personal.title}).waitFor();
    assert.equal(reads.length,1);
    assert.equal(reads[0].url,'4482');
    assert.equal(delegations.length,2);
    await page.reload();
    await start('退款场景怎么测？');
    await page.locator('.job-row:visible').first().waitFor();
    assert.deepEqual(chats,['退款场景怎么测？']);

    visible={product:agents.product,kasiqa:{...agents.kasiqa,planned:true}};
    await page.reload();
    await button('展开工作概览').click();
    await report.getByText('今日产品问答').waitFor();
    assert.equal(await tab(report,mine).getAttribute('aria-pressed'),'true');
    await checkRoles(report,'产品',true);
    assert.doesNotMatch(await report.innerText(),/测试|小卡/);
    await tab(report,managed).click();
    await checkProductAssistant(report,true);
    assert.doesNotMatch(await report.innerText(),/测试|小卡/);
    await start(task);
    await home.locator('.el-alert').waitFor();
    assert.equal(await button('交给数字员工').count(),0);
    assert.equal(questions.length,1);
    assert.equal(chats.length,1);
    assert.equal(delegations.length,2);
    assert.equal(reads.length,1);
    await tab(report,'打开产品问答').click();
    const dialog=page.getByRole('dialog',{name:'产品知识问答'});
    await dialog.getByRole('textbox',{name:'产品问题'}).fill('联票如何退票？');
    await tab(dialog,'提问').click();
    await dialog.getByText('查询到退票规则').waitFor();
    assert.equal(questions.at(-1),'联票如何退票？');
    const updated=page.waitForResponse('**/api/platform/work-report');
    await page.keyboard.press('Escape');
    await updated;
    await checkProductAssistant(report,true);
    await tab(report,mine).click();
    await report.locator('dd').first().getByText('2').waitFor();
    failed=true;
    await report.getByText('刷新').click();
    await report.getByText(/暂时无法获取/).waitFor();
    visible={development:agents.development};
    await page.reload();
    await home.getByText(/当前角色尚无/).waitFor();
    assert.equal(await report.count(),0);
    await input.fill(task);
    assert.ok(await submit.isDisabled());
    await input.press('Enter');
    assert.equal(await input.inputValue(),task);
    assert.equal(await home.locator('.el-alert').count(),0);
    assert.equal(await page.locator('.assign-story:visible').count(),0);
    // A single-role engineer can own a delivery decision without any enabled AI employee.
    failed=false;
    patrol=[decision];
    await page.reload();
    await inbox(home).getByText(decision.title).waitFor();
    assert.ok(await submit.isDisabled());
    await switchStyle('传统风格');
    await page.reload();
    await page.locator('.kw-title').getByText('研发 Agent').waitFor();
    await inbox(hub).getByText(decision.title).waitFor();
    await button('返回首页').click();
    await button('我的待办').click();
    await inbox(hub).getByText(decision.title).waitFor();
    assert.equal(await hub.locator('.ks-task').count(),0);
    visible={product:agents.product};
    await page.reload();
    await page.locator('.kw-title').getByText('产品 Agent').waitFor();
    await inbox(hub).getByText(decision.title).waitFor();
    assert.equal(await hub.locator('.wr-roles:visible').count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS: patrol notifications, employee reporting, manual work, delegation, task isolation, role checks, ordinary questions and error handling');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
