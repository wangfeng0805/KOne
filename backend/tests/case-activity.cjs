// Regression check for activity columns, local date ranges and search filters.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const ui = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440, height:940}, timezoneId:'Asia/Shanghai'});
    page.setDefaultTimeout(5000);
    await page.clock.setFixedTime(new Date('2026-12-18T10:00:00+08:00'));
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const item = {id:3040,title:'核对邮件配置',status:'active',priority:1,projects:[],tags:[],
      created_at:'2026-12-09T00:00:00', updated_at:'2026-12-15T23:59:59',
      created_by:'李小明', updated_by:'赵小玲', owner:'李小明'};
    await page.route('**/*', route => {
      const p = new URL(route.request().url()).pathname;
      if (p === '/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(ui,p==='/' ? 'index.html' : p.slice(8))});
      const replies = {
        '/api/auth/me':{id:1,username:'qa'}, '/api/libraries':[{id:1}], '/api/libraries/1/modules':[],
        '/api/libraries/1/scope':{creators:[item.created_by],updaters:[item.updated_by],projects:[],tags:[],customers:[]},
        '/api/meta':{statuses:{active:'正常'},sources:{},case_types:[],stages:[]},
        '/api/cases':{items:[item],total:1}, '/api/search':{items:[item],total:1}
      };
      return route.fulfill({json:replies[p] || {}});
    });
    await page.addInitScript(() => {
      localStorage.setItem('tc_token','fixture');
      localStorage.setItem('kasi.caseColumns.v1',JSON.stringify([
        {key:'title'}, {key:'owner',width:115}, {key:'updated_at'}
      ]));
    });
    await page.goto('http://fixture.test/');
    const grid = page.locator('.case-grid');
    for (const label of ['创建人','更新人','创建日期','更新日期'])
      await grid.getByRole('button',{name:'隐藏「'+label+'」列'}).waitFor({state:'attached'});
    for (const text of ['李小明','赵小玲','2026-12-09 00:00','2026-12-15 23:59'])
      await grid.locator('tbody').getByText(text,{exact:true}).waitFor();
    await page.getByRole('button',{name:'筛选条件'}).click();
    const groups = page.locator('.case-activity-group');
    const choose = async (i, name, start, end) => {
      await groups.nth(i).locator('.el-select').click();
      await page.getByRole('option',{name,exact:true}).click();
      await groups.nth(i).getByPlaceholder('开始日期').click();
      const month = page.locator('.el-date-range-picker:visible .el-date-table').first();
      for (const day of [start,end]) await month.locator('td.available').getByText(day,{exact:true}).click();
    };
    const list = page.waitForRequest(r => new URL(r.url()).searchParams.has('updated_to'));
    await choose(0, '李小明', '9','9');
    await choose(1, '赵小玲', '12','15');
    const expected = {created_from:'2026-12-09',created_to:'2026-12-09',updated_from:'2026-12-12',
                      updated_to:'2026-12-15',created_by:'李小明',updated_by:'赵小玲'};
    const params = new URL((await list).url()).searchParams;
    for (const [k,v] of Object.entries(expected)) assert.equal(params.get(k),v,k);
    await page.locator('.el-date-range-picker:visible').waitFor({state:'hidden'});
    if (process.env.KASI_SHOTS) await page.screenshot({path:path.join(process.env.KASI_SHOTS,'activity.png')});
    await page.locator('.search-box input').fill('邮件');
    async function search(action) {
      const pending = page.waitForRequest(r => new URL(r.url()).pathname === '/api/search');
      await action();
      return (await pending).postDataJSON().filters;
    }
    const body = await search(() => page.getByRole('button',{name:'搜索',exact:true}).click());
    for (const [k,v] of Object.entries(expected)) assert.equal(body[k],v,k);
    const reset = await search(() => page.getByRole('button',{name:'重置筛选'}).click());
    for (const k of Object.keys(expected)) assert.ok(!reset[k],k);
    assert.deepEqual(errors, []);
    console.log('PASS: case authors, revision dates, legacy columns, day and range filters, search and reset');
  } finally { await browser.close(); }
})().catch(e => {console.error(e);process.exitCode=1;});
