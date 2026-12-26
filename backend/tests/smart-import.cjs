// Exercise a real Excel import from a QA account against an isolated, local-only test database.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kasi-inbox-'));
  const env = {
    ...process.env,
    TMPDIR: tmp,
    KASIQA_TEST_MODE: '1',
    KASIQA_TEST_USER: 'qa_lead',
    KASIQA_TEST_PASSWORD: 'qa_fixture_123',
  };
  delete env.DATABASE_URL;

  const proc = require('node:child_process').spawn(process.env.KASI_PYTHON || 'python3', ['-c', `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import Base, engine
from app.services import llm
llm.embedding_enabled = lambda: False
llm.embed = lambda *a, **kw: None

from openpyxl import Workbook
import os
wb = Workbook()
ws = wb.active
ws.title = "退款流程"
ws.append(["验收测试 · 订单管理"])
ws.append(["用例名称", "操作步骤", "预期结果", "所属模块", "优先级"])
ws.append(["整单退款后显示已退款", "打开已退款订单", "退款状态为已退款", "订单管理系统/退款", "P1"])
ws.append(["部分退款时显示剩余金额", "退款 10 元", "可退金额减少 10 元", "", "P2"])
wb.save(os.path.join(os.environ["TMPDIR"], "订单管理回归.xlsx"))

require_test_database(str(engine.url))
Base.metadata.create_all(engine)

sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`], { cwd: path.join(__dirname, '..'), stdio: ['ignore', 'pipe', 'inherit'], env });

  let browser;
  try {
    const stream = require('node:readline').createInterface({ input: proc.stdout });
    const [port] = await once(stream, 'line', { signal: AbortSignal.timeout(20000) });
    assert.ok(Number(port));
    const origin = 'http://127.0.0.1:' + port;

    browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_EXECUTABLE });
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const errors = [];
    page.setDefaultTimeout(8000);
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('response', r => { if (r.status() >= 400) errors.push(r.status() + ' ' + r.url()); });

    // Admin creates the test user and checks saved records. A QA member performs all imports.
    const login = await page.request.post(origin + '/api/auth/login', {
      data: { username: 'qa_lead', password: 'qa_fixture_123' },
    });
    const { token } = await login.json();
    const authHeaders = { Authorization: 'Bearer ' + token };

    const req=async (url,data)=>{
      const response=await page.request[data?'post':'get'](origin+'/api/'+url,{headers:authHeaders,data})
      const value=await response.json()
      assert.ok(response.ok(),JSON.stringify(value))
      return value
    }
    const username='inbox_qa', password='isolated_test_111';
    await req('users',{username,password,role:'member',display_name:'用例导入验收',jobs:['QA']});
    await page.goto(origin);
    await page.getByPlaceholder('用户名').fill(username);
    await page.getByPlaceholder('密码',{exact:true}).fill(password);
    await page.locator('.login-card button[type=submit]').click();
    const btn=(root,name)=>root.getByRole('button',{name,exact:true});
    const open=btn(page,'智能导入');
    await open.click();
    const dialog=page.locator('.smart-import:visible');
    const capture=async name=>{
      if(process.env.KASI_SHOTS)await dialog.screenshot({
        path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'});
    };
    const read=()=>req('cases?kw='+encodeURIComponent('部分退款时显示剩余金额'));
    assert.equal((await read()).total,0);
    const load=async()=>{
      await dialog.locator('input[type=file]').setInputFiles(path.join(tmp,'订单管理回归.xlsx'));
      const question=dialog.getByRole('combobox',{name:/未注明模块/});
      await question.waitFor();
      assert.ok(await btn(dialog,'确认导入').isDisabled());
      await capture('模块确认');
      await question.selectOption({label:'订单管理系统 / 门票退单管理'});
      await dialog.getByText('部分退款时显示剩余金额',{exact:true}).waitFor();
    };
    await capture('智能导入用例');
    await load();
    assert.equal((await read()).total,0);
    await btn(dialog,'导入设置').click();
    await dialog.getByLabel('入库状态',{exact:true}).selectOption('draft');
    await dialog.getByText('部分退款时显示剩余金额',{exact:true}).waitFor();
    await btn(dialog,'收起设置').click();
    await dialog.getByText(/将按表格创建/).waitFor();
    await capture('用例预览');
    const details=dialog.getByText('查看步骤与预期',{exact:true});
    await details.click();
    await dialog.getByText('打开已退款订单',{exact:true}).waitFor();
    await dialog.getByLabel('选择预览用例',{exact:true}).selectOption('1');
    await dialog.getByText('可退金额减少 10 元',{exact:true}).waitFor();
    await details.click();
    await btn(dialog,'确认导入').click();
    await btn(page,'确认执行').click();
    await dialog.getByText(/导入完成/).first().waitFor();
    assert.equal(await dialog.getByText(/将按表格创建/).count(),0,'完成后不再展示计划创建提示');
    const state=await read();
    assert.equal(state.total,1);
    assert.equal(state.items[0].status,'draft');
    assert.equal(state.items[0].module_path,'/订单管理系统/门票退单管理');
    assert.equal((await req('cases?kw='+encodeURIComponent('整单退款后显示已退款'))).items[0].module_path,'/订单管理系统/退款');
    await btn(dialog,'完成').click();
    await open.click();
    await load();
    assert.equal(await dialog.locator('.el-table__body').getByText('更新',{exact:true}).count(),2);
    await btn(dialog,'取消').click();
    assert.equal((await read()).items[0].status,'draft');
    assert.deepEqual(errors,[]);
    console.log('PASS QA browser import, module confirmation, draft persistence, repeat detection, cancellation');
  } finally {
    if(browser)await browser.close()
    proc.kill('SIGTERM')
    if(proc.exitCode===null)await Promise.race([once(proc,'exit'),new Promise(r=>setTimeout(r,1800))])
    fs.rmSync(tmp,{force:true,recursive:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
