// Exercise the real Vue editor with mock HTTP responses only.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const root=path.resolve(__dirname,'../../frontend');

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1366,height:840}});
    page.setDefaultTimeout(5000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    const row={id:1,title:'核对退款',revision:1,projects:['*'],environments:[],tags:[],priority:1,status:'active',
      steps:[{step_id:'refund',step:'申请退款',expected:'原路退回',level:0,attachment_ids:[7]}],
      attachments:[{id:7,filename:'规则.pdf'}]};
    const history=[{revision:1,snapshot:structuredClone(row)}];
    let lastQuery, search, preview, edits, exported, check;
    await page.route('**/*', route=>{
      const req=route.request();
      const {pathname:p,searchParams}=new URL(req.url());
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/cases') lastQuery=searchParams;
      if(p==='/api/cases/check') check=req.postDataJSON();
      if(p==='/api/search') search=req.postDataJSON();
      if(p==='/api/search/export'){
        exported=req.postDataJSON();
        return route.fulfill({contentType:'application/octet-stream',body:'mock'});
      }
      if(p==='/api/cases/preview-expectations'){
        preview=req.postDataJSON();
        const step=preview.steps[0], rule=step.expected_overrides[0];
        return route.fulfill({json:{steps:[{...step,expected:rule.expected,standard_expected:step.expected,matched_override:rule}]}});
      }
      if(p==='/api/cases/1' && req.method()==='PUT'){
        edits=req.postDataJSON();
        Object.assign(row,edits,{revision:2,attachments:row.attachments});
        history.unshift({revision:2,snapshot:structuredClone(row)});
      }
      const data={
        '/api/auth/me':{username:'tester',transfer:{export:true}},'/api/libraries':[{id:1}],
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[],'/api/libraries/1/scope':{projects:['甲客户/移动端'],customers:['甲客户'],environments:['UAT'],tags:[]},
        '/api/cases':{items:[row],total:1},'/api/cases/1':row,'/api/cases/1/history':history,
        '/api/cases/check':{similar:[],quality:[]},'/api/search':{items:[row],total:1}
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    const button=(name,inEl=page)=>inEl.getByRole('button',{name,exact:true});
    const select=async(label,value)=>{
      await page.locator('.el-select').filter({has:page.getByRole('combobox',{name:label,exact:true})}).click();
      await page.getByRole('option',{name:value,exact:true}).click();
    };
    await button('筛选条件').click();
    await select('筛选适用环境','UAT');
    await page.waitForLoadState('networkidle');
    assert.equal(lastQuery.get('environment'),'UAT');
    await page.locator('.mode-switch').getByText('关键词搜索').click();
    await page.locator('.search-box input').fill('退款');
    await Promise.all([page.waitForResponse('**/api/search'),button('搜索').click()]);
    assert.equal(search.filters.environment,'UAT');
    await Promise.all([page.waitForResponse('**/api/search/export'),button('导出搜索结果 (1)').click()]);
    assert.equal(exported.filters.environment,'UAT');
    await page.locator('.case-grid .title-cell a').first().click();
    const drawer=page.locator('.el-drawer:visible');
    await select('适用环境','UAT');
    await page.keyboard.press('Escape');
    await button('定制预期',drawer).click();
    const modal=page.locator('.expectation-modal:visible');
    await select('规则项目','甲客户/移动端');
    await select('规则环境','UAT');
    await modal.getByRole('textbox',{name:'定制预期内容'}).fill('退至余额');
    await button('应用到步骤').click();
    await button('预览生效预期').click();
    await select('预览项目','甲客户/移动端');
    await button('查看结果').click();
    await modal.getByText('退至余额',{exact:true}).waitFor();
    assert.equal(preview.project,'甲客户/移动端');
    assert.equal(preview.customer,'甲客户');
    assert.equal(preview.environment,'UAT');
    await button('关闭预览').click();
    await button('保存',drawer).click();
    await button('确认执行').click();
    await drawer.getByText(/第 2 版/).waitFor();
    assert.deepEqual(edits.environments,['UAT']);
    assert.deepEqual(check.environments,['UAT']);
    assert.equal(check.steps[0].expected_overrides[0].expected,'退至余额');
    assert.equal(edits.steps[0].step_id,'refund');
    assert.deepEqual(edits.steps[0].attachment_ids,[7]);
    assert.equal(edits.steps[0].expected,'原路退回');
    assert.deepEqual(edits.steps[0].expected_overrides,[{project:'甲客户/移动端',customer:'甲客户',environment:'UAT',expected:'退至余额'}]);
    await page.getByRole('tab',{name:'版本历史'}).click();
    await page.locator('.revision-diff').getByText(/退至余额/).waitFor();
    await page.locator('.revision-diff').getByText('适用环境').waitFor();
    assert.deepEqual(errors,[]);
    console.log('PASS environment filter, step override, context preview, standard and attachment preservation, history');
  } finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
