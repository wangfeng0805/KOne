// UI regression: only manually acknowledged issues can pass the admission controls.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../../frontend');
const review={status:'attention',checked:2,fixed:1,model_available:false,acknowledged:false,
  issues:[{draft_id:'a',message:'请确认退票手续费'},{draft_id:'',message:'核对不同门店的规则'}]};
const drafts={type:'case_drafts',job_id:'drafts',items:['a','b'].map((id,i)=>({
  draft_id:id,title:['退票','转赠'][i],steps:[{step:'查看权益',expected:'展示最新权益'}],product:'门票',priority:'P2'
})),self_review:review};
const decision={type:'decision_card',job_id:'scope',questions:[
  {id:'reason',question:'是否允许转赠？',options:['禁止','允许']},
  {id:'cancel',question:'能否取消？',options:['可以','不可以']},
  {id:'channels',question:'核对渠道',options:['前台','线上'],multi:true}],
  _answers:{reason:'允许'},pending_ids:['cancel','channels'],
  auto_decisions:[{subject:'转赠限制',answer:'允许',basis:'规则第一条明确允许'}]};
const coverage={type:'coverage',job_id:'drafts',_submitted:true,items:[
  {id:'T01',point:'核对转赠',action:'新增',selected:true}],pending_ids:[],
  auto_decisions:[{subject:'T01',answer:'新增',basis:'未匹配到历史用例'}]};
const jobs=[
  {id:'drafts',title:'退票规则',status:'drafts',reviews:2,self_review:{...review,issue_count:2}},
  {id:'scope',title:'转赠渠道',status:'decision',clarifications:2},
  {id:'checking',title:'门票入口',status:'reviewing'}];
const detail=(item,cards)=>({...item,delegation:{employee:'kasiqa',sources:[]},library_id:1,
  messages:[{role:'bot',text:'任务结果',cards}]});
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1360,height:900}});
    page.setDefaultTimeout(4500);
    const errors=[],admissions=[],actions=[],ack=[];
    page.on('pageerror',err=>errors.push(err.message));
    const discarded=[];
    await page.route('**/*',async route=>{
      const request=route.request(), url=new URL(request.url()).pathname;
      if(url.endsWith('/skip-missing')){
        assert.deepEqual(request.postDataJSON(),{missing:['T02']});
        Object.assign(jobs[0],{status:'drafts',retryable:false});
        delete drafts.recovery;
        return route.fulfill({json:{}});
      }
      if(url.endsWith('/discard')){
        discarded.push(request.postDataJSON());
        return route.fulfill({json:{}});
      }
      if(url==='/' || url.startsWith('/static/'))
        return route.fulfill({path:path.join(root,url==='/'?'index.html':url.slice(8))});
      const report={generated:2,reused:0,analyses:2,reviews:2,conflicts:0,clarifications:2,tasks:jobs.slice(0,2),
        running:jobs.slice(2),completed:[]};
      if(url==='/api/jobs/drafts/review-ack'){
        ack.push([request.method(),request.postDataJSON()]);
        if(ack.length===1)return route.fulfill({status:409,json:{detail:'请重新核对'}});
        review.acknowledged=true;
        return route.fulfill({json:{acknowledged:true}});
      }
      if(url==='/api/drafts/accept'){
        admissions.push(request.postDataJSON());
        return route.fulfill({json:{created:[11],accepted_ids:[11]}});
      }
      if(url==='/api/chat/stream'){
        actions.push(request.postDataJSON().card_action);
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"done"}\n\n'});
      }
      const data={
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/platform/work-report':{date:'2026-12-20',delegated:report},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0},'/api/jobs':jobs,
        '/api/jobs/drafts':detail(jobs[0],[coverage,drafts]),'/api/jobs/scope':detail(jobs[1],[decision])
      };
      return route.fulfill({json:data[url]||{}});
    });
    await page.addInitScript(()=>{localStorage.setItem('tc_token','fixture');localStorage.setItem('kasi.uiStyle','ai');});
    await page.goto('http://fixture.test/');
    const report=page.locator('.ai-native-home .work-report');
    const btn=(name,within=page)=>within.getByRole('button',{name,exact:true});
    await btn('展开工作概览').click();
    await report.getByText(/自检中/).waitFor();
    assert.match(await report.locator('button').filter({hasText:'退票规则'}).innerText(),/自检/);
    await report.getByText('转赠渠道').click();
    const panel=page.locator('.decision-card');
    await panel.locator('.auto-decisions summary').click();
    await panel.getByText('规则第一条明确允许').waitFor();
    const q=i=>panel.locator('.dc-q').nth(i);
    assert.equal(await q(0).locator('input:checked').inputValue(),'允许');
    assert.equal(await q(1).locator('input:checked').count(),0);
    assert.equal(await q(2).locator('input:checked').count(),0);
    const submit=btn('确认范围并分析测试点');
    assert.ok(await submit.isDisabled());
    await q(1).getByText('不可以').click();
    assert.ok(await submit.isDisabled());
    await q(2).locator('.dc-ignore').click();
    await submit.click();
    await btn('确认执行').click();
    await panel.getByText('已确认',{exact:true}).waitFor();
    assert.deepEqual(actions[0].answers.map(a=>a.answer),['允许','不可以']);
    assert.deepEqual(actions[0].ignored_question_ids,['channels']);
    await page.reload();
    await btn('展开工作概览').click();
    await report.getByText('退票规则').click();
    await page.locator('.cr-review .auto-decisions summary').click();
    await page.getByText('未匹配到历史用例').waitFor();
    const summary=page.locator('.draft-review').first();
    assert.match(await summary.innerText(),/基础检查/);
    assert.match(await summary.innerText(),/请确认退票手续费/);
    assert.match(await summary.innerText(),/核对不同门店的规则/);
    assert.match(await summary.innerText(),/退票/);
    const draft=page.locator('.draft').first();
    assert.ok(await btn('采纳',draft).isDisabled());
    assert.ok(await btn('全部采纳').isDisabled());
    assert.ok(await page.getByRole('button',{name:/采纳已勾选/}).isDisabled());
    assert.ok(await btn('丢弃',draft).isEnabled());
    assert.ok(await page.locator('.job-entry').filter({hasText:'门票入口'}).locator('.job-remove').isDisabled());
    await btn('编辑后采纳',draft).click();
    const drawer=page.locator('.el-drawer:visible');
    assert.ok(await btn('保存并入库',drawer).isDisabled());
    await btn('返回',drawer).click();
    await drawer.waitFor({state:'hidden'});
    const confirm=btn('确认已核对自检问题',summary);
    await confirm.click();
    await page.getByText('请重新核对',{exact:true}).first().waitFor();
    assert.ok(await btn('采纳',draft).isDisabled());
    assert.equal(admissions.length,0);
    await confirm.click();
    await summary.locator('strong').filter({hasText:'已核对自检问题'}).waitFor();
    assert.deepEqual(ack,[['POST',{}],['POST',{}]]);
    assert.ok(await btn('全部采纳').isEnabled());
    await btn('采纳',draft).click();
    await btn('确认执行').click();
    await draft.getByText('已入库').waitFor();
    assert.equal(admissions.length,1);
    assert.equal(admissions[0].drafts[0].draft_id,'a');
    await btn('反选').click();
    assert.ok(await page.getByRole('button',{name:/采纳已勾选/}).isDisabled());
    assert.equal(await btn('全部丢弃').count(),0);
    await btn('丢弃').click();
    await btn('取消').click();
    assert.deepEqual(discarded,[]);
    await btn('丢弃').click();
    await btn('确认执行').click();
    await page.getByText('已丢弃',{exact:true}).first().waitFor();
    assert.deepEqual(discarded,[{draft_id:'b'}]);
    assert.ok(await btn('反选').isDisabled());
    Object.assign(review,{status:'unavailable',issues:[],acknowledged:false});
    await page.reload();
    await btn('展开工作概览').click();
    await report.getByText('退票规则').click();
    await summary.getByText(/人工复核/).waitFor();
    assert.ok(await btn('采纳',draft).isEnabled());
    Object.assign(jobs[0],{status:'failed',retryable:true});
    delete drafts.self_review;
    drafts.recovery={missing:['T02'],total:2};
    await page.reload();
    await btn('展开工作概览').click();
    await report.getByText('退票规则').click();
    const inline=page.locator('.generation-recovery');
    await btn('继续生成剩余 1 个测试点',inline).waitFor();
    assert.equal(await btn('重试').count(),0);
    assert.ok(await btn('采纳',draft).isEnabled());
    await btn('继续生成剩余 1 个测试点',inline).click();
    await btn('确认执行').click();
    await inline.waitFor();
    assert.equal(actions.at(-1).type,'retry');
    await btn('跳过失败项',inline).click();
    await btn('确认跳过').click();
    await inline.waitFor({state:'detached'});
    await btn('采纳',draft).waitFor();
    assert.deepEqual(errors,[]);
    console.log('PASS: delegated decisions, review status, risk acknowledgement, editing, acceptance and model fallback');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
