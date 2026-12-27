// Workbench integration: no external service or persisted library data.
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../../frontend');
const job={id:'example',title:'消费券活动',status:'coverage'};
const point='验证领券成功后进入券包', url='/api/jobs/example/matrix';
const card={job_id:job.id,type:'coverage',revision:1,total_parts:1,cursor:1,
  items:[{id:'T01',point:'领取活动券',action:'新增',selected:true,case_ids:[],evidence_ids:[]}]};
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1280,height:980}});
    page.setDefaultTimeout(8000);
    const errors=[],saves=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>{
      const req=route.request(),p=new URL(req.url()).pathname;
      if (p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if (p===url+'/regression') {
        const {source_id}=req.postDataJSON();
        return route.fulfill({json:{can_search:true,documents:[{id:14,title:'活动 PRD',revision:1}],
          suggestions:source_id===14?[{id:'picked',point,kind:'流程分支',reason:'待验证',source:'活动 PRD'}]:[],
          total:source_id?1:0,covered:0,rate:0,warnings:[]}});
      }
      if (p===url) {
        saves.push(req.postDataJSON());
        return route.fulfill({json:{...card,revision:2,items:[...card.items,{id:'T02',action:'待确认',selected:false,
          point,unclear:true,source:'活动 PRD',evidence_ids:[],case_ids:[]}]}});
      }
      const data={
        '/api/auth/me':{id:1,username:'qa',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/libraries':[{id:1}], '/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0}, '/api/jobs':[job],
        '/api/jobs/example':{...job,messages:[{role:'bot',text:'测试点',cards:[card]}]}
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    await page.locator('.job-row').filter({hasText:job.title}).click();
    const view=page.locator('.cr-review:visible');
    const button=name=>view.getByRole('button',{name,exact:true});
    await button('流程覆盖与回归建议').click();
    await view.getByLabel('补充已发布资料').selectOption('14');
    await view.getByText('已匹配 0 / 1 条流程连线 · 0%').waitFor();
    assert.equal(await button('加入待确认（0）').isDisabled(),true);
    await view.getByLabel(point,{exact:true}).check();
    await button('加入待确认（1）').click();
    assert.equal(saves.length,0);
    await view.getByText('待保存的回归建议',{exact:false}).waitFor();
    await button('保存并重新匹配').click();
    const item=view.locator('[data-point=T02] input[type=checkbox]').first();
    await item.waitFor();
    assert.equal(await item.isChecked(),false);
    assert.equal(saves.length,1);
    const pick=saves[0].items.find(i=>i.point===point);
    assert.deepEqual(pick.regression_pick,{id:'picked',source_id:14});
    assert.equal(pick.selected,false);
    assert.deepEqual(errors,[]);
    console.log('regression preview, manual selection and explicit save passed');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1});
