'use strict';
// Login, plan, board, report and asset reuse against a fresh isolated server.
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');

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
from app.services import execution_reports
execution_reports._summary = lambda _: ""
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
  const tmp = fs.mkdtempSync(path.join(cwd, '.execution-reports-test-'));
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
    const batch = await api('execution/batches', { name:'次卡转赠首轮', version:'V1', environment:'UAT',
      plan_id:plan.id, case_ids:[item.id] });
    const url = 'execution/runs/' + batch.runs[0].id;
    await api(url+'/manual',{outcome:'passed',actual:'持有人和次数正确',reference:'QA-01'});
    await api(url+'/confirm',{confirmed:true});
    await page.addInitScript(value => localStorage.setItem('tc_token', value), token);
    await page.goto(origin);
    const button = name => page.getByRole('button', { name, exact: true });
    await button('测试 Agent').first().click();
    await page.locator('.ks-menu:visible').getByText('测试执行中心', { exact: true }).click();
    const capture = async name => {
      if (process.env.KONE_UI_OUTPUT) await page.screenshot({path:path.join(process.env.KONE_UI_OUTPUT,name+'.png')});
    };
    await button('测试看板').click();
    await page.locator('.er-view').getByText('次卡转赠',{exact:true}).first().waitFor();
    await capture('board');
    await button('生成测试报告').click();
    await page.getByPlaceholder('填写剩余风险、影响范围和跟进安排').fill('仍需核验高峰并发与出现超时后的处理');
    await page.locator('.er-view').getByText('建议发布',{exact:true}).click();
    await page.getByText('我已核对执行证据和剩余风险', {exact:true}).click();
    await button('确认签核').click();
    await page.getByText(/当前资料库未启用飞书归档/).waitFor();
    await capture('signed');
    const receiving = page.waitForEvent('download');
    await button('下载报告和证据').click();
    const download = await receiving;
    assert.match(download.suggestedFilename(),/\.zip$/);
    const bytes = fs.readFileSync(await download.path());
    assert.equal(bytes.subarray(0,2).toString(), 'PK');
    await button('证据中心').click();
    await button('沉淀业务规则').click();
    await button('保存草稿').click();
    await button('测试资产').click();
    await button('审核通过').click();
    await button('确认审核通过').click();
    await button('复用').click();
    await button('创建执行批次').click();
    await button('开始核验').waitFor();
    const current = await api('execution/batches?library_id=1');
    assert.equal(current.items.length,2);
    assert.equal(current.items[0].metrics.coverage,0);
    await checkUnchanged();
    await button('测试看板').click();
    await page.locator('.er-view').getByText('次卡转赠',{exact:true}).first().waitFor();
    await page.setViewportSize({width:1050,height:860});
    const view = page.locator('.er-view');
    assert.ok(await view.evaluate(e=>e.scrollWidth<=e.clientWidth+2));
    assert.deepEqual(errors, []);
    console.log('PASS version board, signed ZIP, approved asset reuse, coverage isolation');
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
