// Local UI regression test with two branches containing identically named menus.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const ui = path.resolve(__dirname,'../../frontend');
const branch = (id,name) => [
  {id,name,count:2,children:[
    {id:id+1,name:'开票',count:2,children:[
      {id:id+2,name:'抬头',count:2,children:[
        {id:id+3,name:'企业',count:1,children:[]},
        {id:id+4,name:'个人',count:1,children:[]}
      ]}
    ]}
  ]}
];
(async () => {
  const browser = await chromium.launch({channel:'chromium',headless:true,chromiumSandbox:true,
    executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:800}});
    page.setDefaultTimeout(4500);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>{
      const {pathname} = new URL(route.request().url());
      if(pathname==='/' || pathname.startsWith('/static/'))
        return route.fulfill({path:path.join(ui,pathname==='/'?'index.html':pathname.slice(8))});
      const replies={
        '/api/auth/me':{username:'test'},'/api/libraries':[{id:1}],'/api/meta':{},
        '/api/libraries/1/modules':[...branch(10,'甲产品'),...branch(20,'乙产品')],
        '/api/cases':{items:[],total:0},'/api/search':{items:[],total:0}
      };
      return route.fulfill({json:replies[pathname]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await page.getByRole('button',{name:'筛选条件'}).click();
    const fields=page.locator('.scope-filters .el-select');
    const pick=async(i,name)=>{
      await fields.nth(i).click();
      await page.getByRole('option',{name,exact:typeof name==='string'}).click();
    };
    const assertScope=async(id, action, search=false)=>{
      const req=page.waitForRequest(r=>new URL(r.url()).pathname===(search?'/api/search':'/api/cases'));
      const [r]=await Promise.all([req, action()]);
      if(search) assert.equal(r.postDataJSON().filters.module_id,id);
      else assert.equal(new URL(r.url()).searchParams.get('module_id'),id===null?null:String(id));
    };
    await assertScope(23,()=>pick(3,/企业.*乙产品/));
    assert.match(await page.locator('.section-head h1').innerText(),/乙产品.*开票.*抬头.*企业/);
    await assertScope(10,()=>pick(0,'甲产品'));
    await assertScope(11,()=>pick(1,'开票'));
    await assertScope(12,()=>pick(2,'抬头'));
    await assertScope(14,()=>pick(3,'个人'));
    await fields.nth(2).hover();
    await assertScope(11,()=>fields.nth(2).locator('.el-select__clear').click());
    await page.locator('.search-box input').fill('发票');
    await assertScope(11,()=>page.getByRole('button',{name:'搜索',exact:true}).click(),true);
    await assertScope(12,()=>pick(2,'抬头'),true);
    await assertScope(null,()=>page.getByRole('button',{name:'重置筛选'}).click(),true);
    await assertScope(20,()=>page.locator('.tree-label').filter({hasText:'乙产品'}).click(),true);
    assert.match(await fields.nth(0).innerText(),/乙产品/);
    assert.deepEqual(errors,[]);
    console.log('PASS: level 4, duplicate names, parent fallback, tree sync, search and reset');
  } finally { await browser.close(); }
})().catch(e=>{ console.error(e);process.exitCode=1; });
