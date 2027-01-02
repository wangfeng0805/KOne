'use strict';
// Login, plan, manual review and offline rehearsal against a fresh isolated server.
const assert = require('node:assert/strict');
const { spawn, execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { once } = require('node:events');
const fs = require('node:fs');
const path = require('node:path');
const { createInterface } = require('node:readline');
const { launch } = require('../runner/transfer.cjs');

const boot = `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import Base, engine
from app.services import pilot_defects
pilot_defects._suggest = lambda _: None
require_test_database(str(engine.url))
Base.metadata.create_all(engine)
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
sock.listen()
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`;

async function main() {
  const cwd = path.resolve(__dirname, '..');
  const tmp = fs.mkdtempSync(path.join(cwd, '.execution-center-test-'));
  const env = { ...process.env, TMPDIR: tmp, KASIQA_TEST_MODE: '1',
    KASIQA_TEST_USER: 'qa_lead', KASIQA_TEST_PASSWORD: 'qa_fixture_123' };
  delete env.DATABASE_URL;
  const proc = spawn(env.KASI_PYTHON || 'python3', ['-B', '-c', boot], {
    cwd, env, stdio: ['ignore', 'pipe', 'inherit'],
  });
  let browser;
  try {
    const lines = createInterface({ input: proc.stdout });
    const [port] = await once(lines, 'line', { signal: AbortSignal.timeout(20000) });
    assert.ok(Number(port));
    const origin = 'http://127.0.0.1:' + port;
    browser = await launch(true);
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    page.on('console', m => {
      if (/Failed to resolve component|Unhandled error/.test(m.text())) errors.push(m.text().slice(0,120));
    });
    page.on('response', response => {
      if (response.status() >= 400) errors.push(response.status() + ' ' + new URL(response.url()).pathname);
    });
    let headers = {};
    const api = async (name, data) => {
      const response = await page.request.fetch(origin + '/api/' + name, {
        method: data ? 'POST' : 'GET', headers, data,
      });
      assert.ok(response.ok(), name + ' returned HTTP ' + response.status());
      return response.json();
    };
    const { token } = await api('auth/login', { username: env.KASIQA_TEST_USER, password: env.KASIQA_TEST_PASSWORD });
    headers = { Authorization: 'Bearer ' + token };
    const item = await api('cases', {
      library_id: 1, product: '会员卡', module_name: '次卡', menu_l1: '转赠', title: '次卡转赠',
      version: 'V1', priority: 1, precondition: '仅使用隔离测试卡，剩余三次',
      steps: [{ step: '转赠后重新打开次卡', expected: '归属受赠人，剩余三次' }],
    });
    const plan = await api('test-plans', {
      library_id: 1, name: '会员卡转赠回归', product: '会员卡', version: 'V1', environment: 'UAT',
      status: 'active', case_ids: [item.id], default_assignee: env.KASIQA_TEST_USER,
    });
    const checkUnchanged = async () => {
      const { items } = await api('test-plans/' + plan.id);
      assert.equal(items.length, 1);
      assert.equal(items[0].exec_status, 'unexecuted', '未主动同步时不得改写计划结果');
    };
    const pairedDemo = async () => {
      const batch = await api('execution/batches', {
        plan_id: plan.id, case_ids: [item.id], version: 'V1', environment: 'UAT', name: '模拟演练',
      });
      const endpoint = 'execution/runs/' + batch.runs[0].id;
      const { code } = await api(endpoint + '/pair', { mode: 'simulation' });
      assert.ok(code);
      const { stdout } = await promisify(execFile)(process.execPath, [
        path.join(cwd, 'runner/transfer.cjs'), '--demo', '--center', origin,
      ], { env: { ...env, KONE_PAIR_CODE: code }, timeout: 45000 });
      assert.match(stdout, /passed.*模拟/);
      const result = await api(endpoint);
      assert.equal(result.state, 'review');
      assert.equal(result.outcome, 'passed');
      assert.equal(result.mode, 'simulation');
      assert.ok(result.evidence.some(row => row.kind === 'api' && row.ok));
      assert.ok(result.evidence.some(row => row.kind === 'page' && row.ok && row.notice && row.readback && row.image));
      await checkUnchanged();
      console.log('PASS isolated CLI pairing, handoffs, finish and evidence readback');
    };
    await checkUnchanged();
    if (process.argv.includes('--pair-only')) {
      await pairedDemo();
      return;
    }
    await page.addInitScript(value => localStorage.setItem('tc_token', value), token);
    await page.goto(origin);
    await page.getByRole('button', { name: '测试 Agent' }).first().click();
    await page.locator('.ks-menu:visible').getByText('测试执行中心', { exact: true }).click();
    const button = name => page.getByRole('button', { name, exact: true });
    const capture = async name => {
      if (process.env.KONE_UI_OUTPUT) await page.screenshot({path:path.join(process.env.KONE_UI_OUTPUT,name+'.png')});
    };
    await button('新建执行批次').click();
    await page.getByText('全选本页', { exact: true }).click();
    await button('创建批次').click();
    await page.locator('.ec-main').getByText('次卡转赠', { exact: true }).first().waitFor();
    await button('开始核验').first().click();
    await page.getByPlaceholder('填写实际结果').fill('重新打开后次卡已归属受赠人，剩余三次');
    await page.getByPlaceholder('暂停原因', {exact:false}).fill('请再次核对剩余次数');
    await button('暂停核验').click();
    await button('恢复核验').click();
    await page.getByPlaceholder('填写实际结果').waitFor();
    assert.match(await page.getByPlaceholder('填写实际结果').inputValue(), /剩余三次/);
    await page.getByPlaceholder('填写脱敏记录编号或链接').fill('QA-TRANSFER-001');
    await button('提交复核').click();
    await button('确认结果').waitFor();
    await page.evaluate(() => localStorage.setItem('kasi.uiStyle', 'ai'));
    await page.goto(origin);
    const todo = page.getByRole('list',{name:'优先待办'});
    await todo.getByRole('button',{name:/次卡转赠.*待人工复核/}).click();
    await page.locator('.ec-detail').getByText('执行与证据',{exact:true}).waitFor();
    await button('确认结果').click();
    await button('确认结果').waitFor({ state: 'hidden' });
    assert.equal(await page.locator('.ec-summary strong').last().innerText(), '100%');
    await checkUnchanged();

    await button('演练次卡转赠').click();
    await button('证据中心').first().click({ timeout: 30000 });
    await page.getByText(/HTTP 200/).first().waitFor({ timeout: 30000 });
    await page.waitForFunction(() => [...document.images].some(image =>
      image.complete && image.naturalWidth > 250 && /^(blob:|data:image\/png)/.test(image.src)));
    await page.locator('.ec-proof').getByText(/本次保存的成功提示匹配/).waitFor();
    await capture('center');
    await page.locator('.ec-proof .el-image').first().click();
    await page.locator('.el-image-viewer__wrapper:visible').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('.el-image-viewer__wrapper').waitFor({state:'hidden'});
    await capture('proof');
    await button('确认结果').click();
    await button('确认结果').waitFor({state:'hidden'});
    assert.equal(await page.locator('.ec-summary strong').last().innerText(),'0%');
    await button('模拟接口异常').click();
    await page.locator('.ec-proof').getByText(/业务码 410/).waitFor({timeout:30000}).catch(async err => {
      console.error(errors, await page.locator('.ec-main').innerText());
      throw err;
    });
    await button('确认结果').click();
    await button('确认结果').waitFor({state:'hidden'});
    assert.equal(await button('起草禅道缺陷').count(),0);
    await button('新建执行批次').click();
    await page.getByText('全选本页', {exact:true}).click();
    await button('创建批次').click();
    await button('开始核验').click();
    await page.locator('.ec-detail').getByText('失败',{exact:true}).click();
    await page.getByPlaceholder('填写实际结果').fill('刷新后持有人没有变化');
    await page.getByPlaceholder('填写脱敏记录编号或链接').fill('QA-TRANSFER-002');
    await button('提交复核').click();
    await button('确认结果').click();
    await button('起草禅道缺陷').click();
    await button('保存草稿').waitFor();
    await page.getByPlaceholder('填写修复或复测版本').fill('V1.1');
    await button('复测原用例').click();
    await button('创建复测批次').click();
    await page.locator('.ec-item').getByText(/复测自执行/).waitFor();
    await button('开始核验').click();
    await page.locator('.ec-detail').getByText('浏览器实测',{exact:true}).click();
    await page.locator('.ec-detail').getByText(/本次保存的成功提示/).waitFor();
    await button('生成配对码').click();
    await page.locator('.ec-code').waitFor();
    await page.getByPlaceholder('如需停止，请填写原因').fill('仅验证配对');
    await button('停止执行').click();
    await button('确认结果').click();
    await button('确认结果').waitFor({state:'hidden'});
    await checkUnchanged();
    await pairedDemo();
    assert.deepEqual(errors, []);
    console.log('PASS execution center · manual review and isolated rehearsal with browser/API evidence');
  } finally {
    await browser?.close();
    if (proc.exitCode === null && proc.signalCode === null && proc.pid) {
      proc.kill();
      await once(proc, 'exit');
    }
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
