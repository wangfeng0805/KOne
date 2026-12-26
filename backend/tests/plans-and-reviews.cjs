// Real browser + isolated HTTP & SQLite end-to-end verification for Test Plans, Multi-Dimensional Stats, Online Case Reviews, and Stale Case Governance.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kasi-gov-'));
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
from datetime import datetime, timedelta
from app.main import app
from app.config import require_test_database
from app.db import Base, engine, SessionLocal
from app.models import Library, TestCase, UserRequirement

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

    // Login and seed 2 test cases + 1 cancelled Zentao requirement via API
    const login = await page.request.post(origin + '/api/auth/login', {
      data: { username: 'qa_lead', password: 'qa_fixture_123' },
    });
    const { token } = await login.json();
    const authHeaders = { Authorization: 'Bearer ' + token };

    const c1Res = await page.request.post(origin + '/api/cases', {
      headers: authHeaders,
      data: {
        library_id: 1,
        product: '会员卡',
        module_name: '次卡',
        menu_l1: '转赠',
        title: '次卡转赠后原码核销拦截',
        precondition: '已持有3次有效卡',
        steps: [
          { step: '发起转赠并由好友领取', expected: '转赠成功' },
          { step: '原持有人出示旧核销码', expected: '提示核销码已失效' },
        ],
        priority: 1,
        version: 'V3.2',
        requirement_ids: '7701',
      },
    });
    assert.equal(c1Res.status(), 200);
    const c1 = (await c1Res.json()).id;

    // Create two test plans referencing the exact same case c1 to verify UI flow
    const pA = await (await page.request.post(origin + '/api/test-plans', {
      headers: authHeaders,
      data: { library_id: 1, name: 'V3.2 会员回归计划', version: 'V3.2', product: '会员卡', case_ids: [c1], default_assignee: 'qa_lead' },
    })).json();
    const pB = await (await page.request.post(origin + '/api/test-plans', {
      headers: authHeaders,
      data: { library_id: 1, name: 'V3.3 预发布冒烟计划', version: 'V3.3', product: '会员卡', case_ids: [c1], default_assignee: 'qa_lead' },
    })).json();

    await page.addInitScript(t => localStorage.setItem('tc_token', t), token);
    await page.goto(origin);

    // 1. Navigate to Test Agent -> 测试计划与执行
    await page.getByRole('button', { name: '测试 Agent', exact: false }).first().click();
    // Ensure 自动化测试 remains disabled while 测试计划与执行 and 用例评审与复核 are enabled
    assert.ok(await page.locator('.ks-menu:visible').getByRole('button', { name: '自动化测试', exact: true }).isDisabled());
    await page.locator('.ks-menu:visible').getByText('测试计划与执行', { exact: true }).click();
    const tg = page.locator('.tg-page');
    await tg.getByText('V3.2 会员回归计划').waitFor();
    await tg.getByText('V3.3 预发布冒烟计划').waitFor();

    // Open Plan A and mark Passed
    await tg.getByText(`#${pA.id} V3.2 会员回归计划`).click();
    await tg.getByText('次卡转赠后原码核销拦截').waitFor();
    await tg.locator('.tg-exec-btn', { hasText: '通过' }).first().click();
    await tg.locator('.tg-exec-btn.is-passed').waitFor();

    // Return to Plan list, open Plan B, verify c1 is still unexecuted, and mark Failed
    await tg.getByRole('button', { name: /返回计划列表/ }).click();
    await tg.getByText(`#${pB.id} V3.3 预发布冒烟计划`).click();
    assert.equal(await tg.locator('.tg-exec-btn.is-passed').count(), 0);
    await tg.locator('.tg-exec-btn', { hasText: '失败' }).first().click();
    await tg.locator('.tg-exec-btn.is-failed').waitFor();

    // 2. Switch to 多维统计报告（版本 / 模块 / 执行人）
    await tg.getByRole('button', { name: /多维统计报告/ }).click();
    await tg.getByText('按版本统计执行情况').waitFor();
    await tg.getByText('按模块统计执行情况').waitFor();
    await tg.getByText('按执行人统计执行情况').waitFor();
    await tg.getByText('会员卡 / 次卡').waitFor();

    // 3. Navigate to 用例管理 -> Select case -> Initiate Online Review from batch menu
    await page.locator('.ks-menu:visible').getByText('用例管理', { exact: true }).click();
    await page.locator('.case-grid').getByText('2计划·2次').waitFor();
    await page.locator('.case-grid .el-table__header-wrapper .el-checkbox').first().click();
    await page.getByRole('button', { name: /批量操作/ }).click();
    await page.getByRole('menuitem', { name: '发起在线评审…' }).click();
    await page.getByRole('button', { name: '发起并打开评审单' }).click();

    // 4. Inside Online Case Review workspace: post step comment & approve
    await tg.getByText('操作步骤与预期结果').waitFor();
    await tg.getByRole('button', { name: '评预期' }).nth(1).click();
    await tg.getByPlaceholder(/提出具体评审意见/).fill('请确认旧码扫码后的错误码为 409');
    await tg.getByRole('button', { name: '发表评论' }).click();
    await tg.getByText('步骤 #2 · 预期结果').first().waitFor();
    await tg.getByRole('button', { name: '确认已解决' }).click();
    await tg.getByPlaceholder(/填写评审结论说明/).fill('步骤与预期完整，评审通过');
    await tg.getByRole('button', { name: /评审通过/ }).click();
    await tg.getByText('已完成').first().waitFor();

    // 5. Switch to 长期未使用自动复核 tab and verify clean render
    await tg.getByRole('button', { name: /长期未使用自动复核/ }).click();
    await tg.getByText('自动识别条件：').waitFor();

    // 6. Open Case Editor drawer and check 「评审与执行」 tab
    await page.locator('.ks-menu:visible').getByText('用例管理', { exact: true }).click();
    await page.locator('.case-rev-pill.st-approved').waitFor();
    await page.locator('.case-grid').getByText('次卡转赠后原码核销拦截').click();
    await page.getByRole('tab', { name: '评审与执行' }).click();
    await page.getByText('各测试计划独立执行结果（2 个计划引用）').waitFor();

    assert.deepEqual(errors, []);
  } finally {
    await browser?.close();
    proc.kill('SIGTERM');
    fs.rmSync(tmp, { recursive: true, force: true });
  }
})();
