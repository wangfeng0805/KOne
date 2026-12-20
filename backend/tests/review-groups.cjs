// A grouped review must preserve raw messages and navigate within its own card.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../../frontend');
const review={
  status:'attention',checked:3,fixed:1,model_available:true,acknowledged:false,
  issues:[{draft_id:'a',message:'第 1 步，页面入口缺乏依据'}, {draft_id:'',message:'待核实后台权限'}, {draft_id:'b',message:'保存按钮没有依据'}],
  groups:[{title:'页面操作依据',indexes:[0,2]},{title:'其他核对项',indexes:[1]}],
  repairs:[{draft_id:'c',kind:'rewrite',point_ids:['T03']}],repair_attempted:2,
  initial_issues:[{draft_id:'c',message:'最初的预期缺少依据'}]
};
const card={type:'case_drafts',job_id:'drafts',items:['a','b','c'].map((id,i)=>({
  draft_id:id,title:['门店信息','保存设置','用户设置'][i],steps:[{step:'查看选项',expected:'展示可用设置'}],product:'管理',priority:'P2'
})),self_review:review};
const job={id:'drafts',title:'基础设置',status:'drafts',reviews:3,reason:'页面操作依据、其他核对项',
  self_review:{status:'attention',issue_count:3,group_count:2,acknowledged:false}};
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1360,height:900}});
    page.setDefaultTimeout(5000);
    const errors=[],writes=[];
    page.on('pageerror',err=>errors.push(err.message));
    await page.route('**/*',async route=>{
      const req=route.request(), url=new URL(req.url()).pathname;
      if(req.method()!=='GET') writes.push(url);
      if(url==='/' || url.startsWith('/static/'))
        return route.fulfill({path:path.join(root,url==='/'?'index.html':url.slice(8))});
      const data={
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/platform/work-report':{date:'2026-12-20',delegated:{generated:3,reused:0,analyses:1,reviews:3,conflicts:0,clarifications:0,
          tasks:[job],running:[],completed:[],queued:[]}},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0},'/api/jobs':[job],
        '/api/jobs/drafts':{...job,delegation:{employee:'kasiqa',sources:[]},library_id:1,
          messages:[{role:'bot',text:'生成结果',cards:[card]}]}
      };
      return route.fulfill({json:data[url]||{}});
    });
    await page.addInitScript(()=>{localStorage.setItem('tc_token','fixture');localStorage.setItem('kasi.uiStyle','ai');});
    await page.goto('http://fixture.test/');
    const pending=page.locator('.ai-native-home .work-report .wr-tasks button').first();
    assert.match(await pending.innerText(),/2 组.*3 条提示/);
    await pending.click();
    const summary=page.locator('.draft-review').first();
    assert.match(await summary.innerText(),/待核实后台权限/);
    assert.equal(await summary.getByText(/保存按钮没有依据/).isVisible(),false);
    await summary.locator('summary').filter({hasText:'页面操作依据'}).click();
    assert.match(await summary.innerText(),/第 1 步，页面入口缺乏依据/);
    assert.match(await summary.innerText(),/保存按钮没有依据/);
    await summary.getByRole('button',{name:/保存设置/}).click();
    await page.locator('.draft[data-draft-id="b"] .draft-body').waitFor();
    assert.equal(await page.locator('.draft-body').count(),1);
    await summary.locator('summary').filter({hasText:/尝试重写 2 条.*复核通过 1 条/}).click();
    await summary.locator('summary').filter({hasText:'初检原文'}).click();
    assert.match(await summary.innerText(),/最初的预期缺少依据/);
    assert.match(await summary.innerText(),/用户设置/);
    assert.ok(await page.getByRole('button',{name:'全部采纳'}).isDisabled());
    assert.deepEqual(writes,[]);
    assert.deepEqual(errors,[]);
    console.log('PASS: review groups, draft navigation, repair records and human review required');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
