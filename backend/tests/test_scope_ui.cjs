// Offline browser check for catalog filtering, batch and editor payloads.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname,'../../frontend');
(async()=>{
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:840}});
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror',e=>errors.push(e.message));
    const row = {id:1,title:'核对退款',projects:['客户A/项目一'],tags:['线上漏测'],priority:1,status:'active',steps:[],attachments:[]};
    await page.route('**/*', route=>{
      const request = route.request();
      const {pathname:p} = new URL(request.url());
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      const data = {
        '/api/auth/me':{username:'test'}, '/api/libraries':[{id:1}],
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[], '/api/libraries/1/scope':{projects:row.projects,customers:['客户A'],tags:['线上漏测','核心回归']},
        '/api/cases':{items:[row],total:1},'/api/cases/1':row,'/api/cases/1/history':[], '/api/cases/batch':{updated:1},
        '/api/search':{items:[row],total:1}, '/api/cases/similar':[]
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    const button = name=>page.getByRole('button',{name,exact:true});
    const option = name=>page.getByRole('option',{name,exact:true});
    const nextList = ()=>page.waitForRequest(r=>new URL(r.url()).pathname==='/api/cases');
    await button('筛选条件').click();
    await page.locator('.el-select').filter({has:page.getByRole('combobox',{name:'筛选适用项目'})}).click();
    const [pr] = await Promise.all([nextList(),option('客户A/项目一').click()]);
    assert.equal(new URL(pr.url()).searchParams.get('project'),'客户A/项目一');
    await page.locator('.el-select').filter({has:page.getByRole('combobox',{name:'筛选标签'})}).click();
    const [tr] = await Promise.all([nextList(),option('线上漏测').click()]);
    assert.deepEqual(new URL(tr.url()).searchParams.getAll('tags'),['线上漏测']);
    await page.keyboard.press('Escape');
    await page.locator('.search-box input').fill('退款');
    const [sr] = await Promise.all([page.waitForRequest('**/api/search'),button('搜索').click()]);
    assert.equal(sr.postDataJSON().filters.project,row.projects[0]);
    assert.deepEqual(sr.postDataJSON().filters.tags,row.tags);
    await page.locator('.case-grid .el-table__body .el-checkbox').first().click();
    await page.getByRole('button',{name:/批量操作/}).click();
    await page.getByText('批量添加标签…').click();
    await page.locator('.el-dialog:visible .el-select').click();
    await option('核心回归').click();
    await page.keyboard.press('Escape');
    await button('核对修改').click();
    const [br] = await Promise.all([page.waitForRequest('**/api/cases/batch'),button('确认执行').click()]);
    assert.deepEqual(br.postDataJSON(),{ids:[1],add_tags:['核心回归']});
    await page.locator('.case-grid .title-cell a').first().click();
    const drawer = page.locator('.el-drawer:visible');
    await drawer.getByText('适用项目',{exact:true}).waitFor();
    assert.match(await drawer.innerText(),/客户A\/项目一/);
    assert.match(await drawer.innerText(),/线上漏测/);
    assert.deepEqual(errors,[]);
    console.log('Scope filters, batch and editor verified');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
