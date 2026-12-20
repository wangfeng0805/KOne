// Verify the target tree, duplicate leaf names, preview, cancellation and request guards.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const ui = path.resolve(__dirname, '../../frontend');
const branch = (id, name) => ({id, name, count:1, children:[
  {id:id+1, name:'开票', parent_id:id, count:1, children:[]}
]});
(async () => {
  const browser = await chromium.launch({channel:'chromium',headless:true,chromiumSandbox:true,
    executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:800}});
    page.setDefaultTimeout(4800);
    const errors = [], writes = [];
    page.on('pageerror', e=>errors.push(e.message));
    await page.route('**/*',route=>{
      const req = route.request(), {pathname} = new URL(req.url());
      if(pathname==='/' || pathname.startsWith('/static/'))
        return route.fulfill({path:path.join(ui,pathname==='/'?'index.html':pathname.slice(8))});
      if(req.method()==='POST' || req.method()==='PUT') writes.push([pathname,req.postDataJSON()]);
      const replies = {
        '/api/auth/me':{username:'test'}, '/api/libraries':[{id:1}], '/api/meta':{statuses:{active:'正常'}},
        '/api/libraries/1/modules':[branch(10,'甲产品'),branch(20,'乙产品')],
        '/api/cases':{items:['甲产品','乙产品'].map((name,i)=>({id:i+1,title:'发票'+i,status:'active',
          module_path:'/'+name+'/开票', revision:5+i, priority:2})),total:2},
        '/api/cases/batch':{updated:1}, '/api/modules/10':{updated:1}
      };
      return route.fulfill({json:replies[pathname]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await page.locator('.case-grid thead .el-checkbox').first().click();
    await page.getByRole('button',{name:/批量操作/}).click();
    await page.getByText('移动到菜单路径…',{exact:true}).click();
    const dialog = page.locator('.catalog-move');
    const check = dialog.getByRole('button',{name:'核对移动'});
    assert.ok(await check.isDisabled());
    await dialog.getByPlaceholder('搜索目标目录').fill('开票');
    await dialog.getByText('开票',{exact:true}).nth(1).click();
    assert.match(await dialog.innerText(),/乙产品.*开票/);
    assert.match(await dialog.innerText(),/移动 1 条.*跳过 1 条/);
    await check.click();
    const confirm = page.locator('.write-confirm');
    await confirm.getByRole('button',{name:'取消'}).click();
    assert.deepEqual(writes,[]);
    await check.click();
    await confirm.getByRole('button',{name:'确认执行'}).click();
    await dialog.waitFor({state:'hidden'});
    assert.deepEqual(writes,[['/api/cases/batch',{ids:[1],module_id:21,expected_module_path:'/乙产品/开票',
      expected_revisions:{1:5}}]]);
    const root = page.locator('.aside .tree-node').filter({hasText:'甲产品'}).first();
    await root.hover();
    await root.getByTitle('移动目录').click();
    assert.equal(await dialog.locator('.el-tree').getByText('甲产品',{exact:true}).count(),0);
    await dialog.getByText('乙产品',{exact:true}).click();
    await check.click();
    await confirm.getByRole('button',{name:'确认执行'}).click();
    await dialog.waitFor({state:'hidden'});
    assert.deepEqual(writes[1],['/api/modules/10',{parent_id:20}]);
    assert.deepEqual(errors,[]);
    console.log('PASS: directory reparent, preview, duplicate leaf names, skip unchanged and cancel');
  } finally { await browser.close(); }
})().catch(e=>{ console.error(e);process.exitCode=1; });
