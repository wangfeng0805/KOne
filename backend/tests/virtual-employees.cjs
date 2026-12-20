// Actual workbench and pointer events, with local fixtures for the session and catalog.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:840},hasTouch:true});
    page.setDefaultTimeout(3500);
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
        '/api/cases':{items:rows,total:574}, '/api/jobs':[]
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
    const input = panel.locator('textarea').last();
    await input.fill('助手一的禅道任务');
    await page.getByRole('button',{name:'＋ 添加助手',exact:true}).click();
    await input.fill('助手二的禅道任务');
    await page.locator('.employee-bar .employee-select').filter({hasText:'测试助手1'}).click();
    assert.equal(await input.inputValue(),'助手一的禅道任务');
    await page.locator('.employee-bar .employee-select').filter({hasText:'测试助手2'}).click();
    assert.equal(await input.inputValue(),'助手二的禅道任务');
    assert.equal(await page.locator('.employee-bar strong').count(),2);
    let requests = [];
    await page.route('**/api/chat/stream', async route => {
      const body = route.request().postDataJSON();
      requests.push(body);
      await new Promise(resolve => setTimeout(resolve, body.message.includes('二') ? 100 : 700));
      await route.fulfill({contentType:'text/event-stream',body:
        'data: ' + JSON.stringify({type:'token',text:'回复：'+body.message}) + '\n\n' +
        'data: {"type":"done"}\n\n'});
    });
    await panel.getByRole('button',{name:'提问',exact:true}).click();
    await page.locator('.employee-bar .employee-select').filter({hasText:'测试助手1'}).click();
    await panel.getByRole('button',{name:'提问',exact:true}).click();
    const confirm = page.getByRole('button',{name:'确认执行',exact:true});
    if (await confirm.isVisible()) await confirm.click();
    await page.waitForFunction(() => [...document.querySelectorAll('.employee-bar span')].every(e=>!e.textContent.includes('工作中')));
    assert.equal(requests.length,2);
    assert.notEqual(requests[0].session_id,requests[1].session_id);
    assert.ok((await panel.innerText()).includes('回复：助手一的禅道任务'));
    assert.ok(!(await panel.innerText()).includes('回复：助手二的禅道任务'));
    await page.locator('.employee-bar .employee-select').filter({hasText:'测试助手2'}).click();
    assert.ok((await panel.innerText()).includes('回复：助手二的禅道任务'));
    assert.ok(!(await panel.innerText()).includes('回复：助手一的禅道任务'));

    await page.getByRole('button',{name:'重命名测试助手2',exact:true}).click();
    const dialog = page.locator('.el-message-box');
    await dialog.locator('input').fill('退款测试专员');
    await dialog.getByRole('button',{name:'保存',exact:true}).click();
    await page.getByRole('button',{name:'删除退款测试专员',exact:true}).click();
    await dialog.getByRole('button',{name:'取消',exact:true}).click();
    assert.equal(await page.locator('.employee-card').count(),2);
    await page.getByRole('button',{name:'删除退款测试专员',exact:true}).click();
    await dialog.getByRole('button',{name:'确认执行',exact:true}).click();
    assert.equal(await page.locator('.employee-card').count(),1);
    assert.ok((await panel.innerText()).includes('回复：助手一的禅道任务'));
    assert.ok(await page.getByRole('button',{name:'删除测试助手1',exact:true}).isDisabled());
    assert.equal(await page.locator('.employee-card').count(),1);
    assert.equal(await input.inputValue(),'');
    user = {...user,agents:{development:{name:'研发 Agent'}}};
    await page.reload();
    await page.locator('.kw-body').waitFor();
    assert.equal(await launch.count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS: virtual employee creation, switching, private inputs and QA access');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
