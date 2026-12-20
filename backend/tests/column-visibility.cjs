// Browser-only table preferences. Serve the application with a local list and search response.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname,'../../frontend');

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:890}});
    page.setDefaultTimeout(4500);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    const items=['核对退票金额','核对订单状态'].map((title,i)=>({
      id:2-i,title,priority:i+1,case_type:'功能测试',version:'1',module_path:'/订单管理系统/售后',status:'active',steps:[],tags:[],projects:[]
    }));
    await page.route('**/*',route=>{
      const p=new URL(route.request().url()).pathname;
      if(p==='/' || p.startsWith('/static/'))return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      const data={
        '/api/auth/me':{id:1,username:'qa',display_name:'测试员',agents:{kasiqa:{name:'测试 Agent'}}},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries':[{id:1}],'/api/libraries/1/modules':[], '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/cases':{items,total:items.length},'/api/search':{items,total:items.length},'/api/jobs':[]
      };
      return route.fulfill({json:data[p]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    const grid=page.locator('.case-grid');
    const headers=grid.locator('thead th.is-sortable');
    const header=name=>headers.filter({hasText:name==='ID'?/^ID$/:name});
    const hide=name=>grid.getByRole('button',{name:'隐藏「'+name+'」列',exact:true});
    const customize=page.getByRole('button',{name:'自定义列',exact:true});
    const settings=page.locator('.el-popover:visible');
    const stored=()=>page.evaluate(()=>JSON.parse(localStorage.getItem('kasi.caseColumns.v1')));
    const rows=()=>grid.locator('tbody tr .title-cell').allInnerTexts();
    await header('优先级').waitFor();
    assert.equal(await hide('优先级').count(),1,'case header needs a quick hide action');
    assert.equal(await grid.locator('thead button.case-column-hide').count(),await headers.count());
    assert.equal(await grid.locator('thead th.el-table-column--selection button').count(),0);
    const title=header('用例名称'), moduleName=header('产品 / 模块 / 菜单');
    await title.dragTo(moduleName);
    const moved=await stored();
    assert.equal(moved[3].key,'module_path');
    assert.equal(moved[4].key,'title');
    // Chromium may auto-scroll horizontally when dropping a reordered column.
    await header('优先级').scrollIntoViewIfNeeded();
    const b=await header('优先级').boundingBox();
    await page.mouse.move(b.x+b.width-2,b.y+b.height/2);
    await page.mouse.down();
    await page.mouse.move(b.x+b.width+14,b.y+b.height/2,{steps:4});
    await page.mouse.up();
    assert.ok((await stored()).find(c=>c.key==='priority').width>b.width);
    await customize.click();
    await settings.locator('div[draggable=true]').filter({hasText:'优先级'}).getByText('冻结至此列').click();
    await customize.click();
    await settings.waitFor({state:'hidden'});
    await header('ID').click();
    await page.waitForFunction(()=>document.querySelector('.case-grid th.ascending'));
    const before=await stored(), ordered=await rows();
    await header('优先级').hover();
    await hide('优先级').hover();
    if(process.env.KASI_SHOTS) await page.screenshot({path:path.join(process.env.KASI_SHOTS,'header.png')});
    await hide('优先级').click();
    await header('优先级').waitFor({state:'detached'});
    assert.deepEqual(await rows(),ordered);
    assert.equal(await grid.locator('th.ascending').innerText(),'ID');
    assert.deepEqual(await stored(),before.map(c=>c.key==='priority'?{...c,visible:false}:c));
    await page.reload();
    await header('用例名称').waitFor();
    assert.equal(await header('优先级').count(),0);
    await customize.click();
    const box=settings.getByRole('checkbox',{name:'优先级',exact:true});
    assert.equal(await box.isChecked(),false);
    await settings.getByText('优先级',{exact:true}).click();
    assert.ok(await box.isChecked());
    await customize.click();
    await header('优先级').waitFor();
    assert.deepEqual(await stored(),before);
    await hide('ID').focus();
    await page.keyboard.press('Enter');
    await header('ID').waitFor({state:'detached'});
    await page.locator('.search-box input').fill('核对');
    await page.getByRole('button',{name:'搜索',exact:true}).click();
    await header('相关度').waitFor();
    await header('相关度').hover();
    await hide('相关度 / 匹配字段').click();
    await header('相关度').waitFor({state:'detached'});
    assert.ok(!(await stored()).find(c=>c.key==='similarity').visible);
    assert.deepEqual(errors,[]);
    console.log('PASS header visibility, sorting, reorder, resize, freezing, customization, reload, keyboard and search');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
