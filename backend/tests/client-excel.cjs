// Exercise actual workbench, API and download with an isolated SQLite database.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');
const { spawn } = require('node:child_process');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(),'kasiqa-excel-'));
const boot = `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import engine
require_test_database(str(engine.url))
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`;
(async () => {
  const proc = spawn(process.env.KASI_PYTHON || 'python3', ['-c',boot], {
    cwd:path.join(__dirname, '..'), stdio:['ignore','pipe','inherit'],
    env:{...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',
      KASIQA_TEST_USER:'qa_test',KASIQA_TEST_PASSWORD:'qa_fixture_123'}});
  let browser;
  try {
    const lines = require('node:readline').createInterface({input:proc.stdout});
    const [port] = await once(lines,'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin = 'http://127.0.0.1:' + port;
    browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    const page = await browser.newPage({viewport:{width:1440,height:940}});
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror',e => errors.push(e.message));
    page.on('response',r => { if (r.status() >= 400) errors.push(r.status()+' '+r.url()); });
    const button = name => page.getByRole('button', {name,exact:true});
    const login = await page.request.post(origin+'/api/auth/login',
      {data:{username:'qa_test',password:'qa_fixture_123'}});
    const token = (await login.json()).token;
    for (const title of ['客户订单查询','导出售票明细']) {
      const res = await page.request.post(origin+'/api/cases', {headers:{Authorization:'Bearer '+token},
        data:{title, priority:1, projects:['交付客户/一号'], steps:[
          {step:'打开功能',expected:'显示报表'}, {step:'点击导出',expected:'生成文件'}]}});
      assert.ok(res.ok(), await res.text());
    }
    await page.addInitScript(t => localStorage.setItem('tc_token',t),token);
    await page.goto(origin);
    await page.locator('.kw-card').filter({hasText:'进入测试工作台'}).click();
    await button('用例管理').click();
    await page.locator('.case-grid tbody .el-checkbox').first().click();
    await button('客户模板').click();
    const dialog = page.locator('.client-excel');
    await dialog.getByLabel('模板名称').fill('票务 UAT');
    await button('每步一行').click();
    await dialog.getByLabel('P1 映射').fill('紧急');
    await button('添加列').click();
    const last = dialog.locator('.cx-column').last();
    await last.getByLabel('导出列名').fill('项目标记');
    await last.getByLabel('固定值内容').fill('交付一号');
    await last.getByRole('button',{name:'上移'}).click();
    await button('保存模板').click();
    await button('删除模板').waitFor();
    await button('预览导出').click();
    const table = dialog.locator('table');
    await table.getByText('紧急').first().waitFor();
    assert.equal(await table.locator('tbody tr').count(),2);
    assert.equal(await table.locator('th').nth(-2).innerText(),'项目标记');
    assert.equal(await table.locator('tbody tr').first().locator('td').nth(-2).innerText(),'交付一号');
    assert.ok((await table.innerText()).includes('导出售票明细'));
    if (process.env.KASI_SHOTS) await page.screenshot({path:path.join(process.env.KASI_SHOTS,'template-preview.png')});
    const download = page.waitForEvent('download');
    await button('确认导出').click();
    assert.match((await download).suggestedFilename(),/票务 UAT.*xlsx$/);
    await page.reload();
    await page.locator('.kw-card').filter({hasText:'进入测试工作台'}).click();
    await button('用例管理').click();
    await button('客户模板').click();
    await dialog.locator('.cx-presets').selectOption({label:'票务 UAT'});
    assert.equal(await dialog.getByLabel('P1 映射').inputValue(),'紧急');
    if (process.env.KASI_SHOTS) await page.screenshot({animations:'disabled',path:path.join(process.env.KASI_SHOTS,'template-config.png')});
    await page.setViewportSize({width:390,height:820});
    assert.ok(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth+1));
    if (process.env.KASI_SHOTS) await page.screenshot({animations:'disabled',path:path.join(process.env.KASI_SHOTS,'template-mobile.png')});
    await button('预览导出').click();
    await table.getByText('紧急').first().waitFor();
    assert.equal(await table.locator('tbody tr').count(),4);
    assert.ok(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth+1));
    await button('返回配置').click();
    await button('取消').click();
    await page.setViewportSize({width:1440,height:940});
    await page.locator('.mode-switch').getByText('关键词搜索').click();
    await page.locator('.search-box input').fill('订单');
    await button('搜索').click();
    await button('导出搜索结果 (1)').waitFor();
    await button('客户模板').click();
    await dialog.locator('.cx-presets').selectOption({label:'UAT · English'});
    await button('预览导出').click();
    await table.getByText('Critical').first().waitFor();
    assert.equal(await table.locator('tbody tr').count(),2);
    assert.ok((await table.innerText()).includes('客户订单查询'));
    const english = page.waitForEvent('download');
    await button('确认导出').click();
    assert.match((await english).suggestedFilename(),/English.*xlsx$/);
    assert.deepEqual(errors,[]);
    console.log('PASS: selected cases, template mapping/save/reuse, preview, real download and mobile preview');
  } finally {
    if (browser) await browser.close();
    if (proc.exitCode===null) { proc.kill(); await once(proc,'exit'); }
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e => { console.error(e); process.exitCode=1; });
