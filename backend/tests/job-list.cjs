// Actual workbench and pointer events, with local fixtures for the session and catalog.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:840},hasTouch:true});
    page.setDefaultTimeout(20000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    let user = {id:1,username:'qa',display_name:'测试员',agents:{kasiqa:{name:'测试 Agent'}}};
    const rows = Array.from({length:20}, (_,i)=>({
      id:100-i, priority:2, title:'核对退款手续费及实付金额', status:'active', projects:[], tags:[], steps:[]
    }));
    await page.route('**/*',route=>{
      const p = new URL(route.request().url()).pathname;
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      const data = {
        '/api/auth/me':user, '/api/libraries':[{id:1}],
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[], '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/cases':{items:rows,total:574}, '/api/jobs':[
          {id:'a',title:'#20 邮件对接',updated_at:'2026-12-19T10:00:00',status:'tasks'},
          {id:'b',title:'#3 图片上传',updated_at:'2026-12-18T10:00:00',status:'tasks'},
          {id:'c',title:'#20 邮件日志',updated_at:'2026-12-17T10:00:00',status:'tasks'},
          {id:'d',title:'手动文档分析',updated_at:'2026-12-16T10:00:00',status:'tasks'}]
      };
      return route.fulfill({json:data[p]||{}});
    });
    const launch = page.getByRole('button',{name:'打开小卡助手',exact:true});
    const panel = page.locator('.ai-panel.embedded');
    const cases = page.locator('.ks-menu:visible').getByText('用例管理',{exact:true});
    const capture = async name => {
      if (process.env.KASI_SHOTS) await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png')});
    };
    await page.goto('http://fixture.test/');
    await page.locator('.login-wrap').waitFor();
    assert.equal(await launch.count(),0);
    await page.evaluate(()=>localStorage.setItem('tc_token','fixture'));
    await page.reload();
    await page.locator('.case-grid').waitFor();
    await launch.waitFor();
    await launch.click();
    await panel.waitFor();
    const titles = () => page.locator('.job-row strong').allTextContents();
    await page.waitForFunction(()=>document.querySelectorAll('.job-row').length===4);
    assert.deepEqual(await titles(),['#20 邮件对接','#3 图片上传','#20 邮件日志','手动文档分析']);
    await page.getByRole('textbox',{name:'搜索需求名称',exact:true}).fill('邮件');
    assert.equal((await titles()).length,2);
    await page.getByRole('textbox',{name:'搜索禅道ID',exact:true}).fill('#3');
    assert.equal((await titles()).length,0);
    await page.getByRole('textbox',{name:'搜索需求名称',exact:true}).fill('');
    assert.deepEqual(await titles(),['#3 图片上传']);
    await page.getByRole('textbox',{name:'搜索禅道ID',exact:true}).fill('');
    await page.locator('.job-controls .el-select__wrapper').click();
    await page.getByRole('option',{name:'禅道号：从小到大',exact:true}).click();
    assert.deepEqual(await titles(),['#3 图片上传','#20 邮件对接','#20 邮件日志','手动文档分析']);
    await page.locator('.job-controls .el-select__wrapper').click();
    await page.getByRole('option',{name:'更新日期：最早优先',exact:true}).click();
    assert.deepEqual(await titles(),['手动文档分析','#20 邮件日志','#3 图片上传','#20 邮件对接']);
    user = {...user,agents:{development:{name:'研发 Agent'}}};
    await page.reload();
    await page.locator('.kw-body').waitFor();
    assert.equal(await launch.count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS: task name/ID combined search, numeric ID sorting, date sorting, no-ID tasks and empty results');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
