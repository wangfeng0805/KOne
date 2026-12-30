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
from pathlib import Path
from os import environ
from openpyxl import Workbook
from pypdf import PdfWriter
from app.main import app
from app.config import require_test_database
from app.db import Base, engine

require_test_database(str(engine.url))
Base.metadata.create_all(engine)

fixtures = Path(environ["TMPDIR"])
book = Workbook()
book.active.append(["旧码核销", "已失效"])
book.save(fixtures / "results.xlsx")
pdf = PdfWriter()
pdf.add_blank_page(width=200, height=300)
pdf.write(fixtures / "instructions.pdf")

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

    // Seed a case with distinct attachments on two steps and no files on the third.
    const login = await page.request.post(origin + '/api/auth/login', {
      data: { username: 'qa_lead', password: 'qa_fixture_123' },
    });
    const { token } = await login.json();
    const authHeaders = { Authorization: 'Bearer ' + token };

    async function upload(name, mimeType, buffer) {
      const res = await page.request.post(origin + '/api/attachments', {
        headers: authHeaders, multipart: {file: {name, mimeType, buffer}},
      });
      assert.equal(res.status(), 200);
      return (await res.json()).id;
    }
    const image = await page.evaluate(() => document.createElement('canvas').toDataURL().split(',')[1]);
    const screenId = await upload('转赠.png', 'image/png', Buffer.from(image, 'base64'));
    const pdfId = await upload('转赠流程.pdf', 'application/pdf', fs.readFileSync(path.join(tmp, 'instructions.pdf')));
    const sheet = fs.readFileSync(path.join(tmp, 'results.xlsx'));
    const noteId = await upload('旧码核对.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', sheet);
    async function checkStepFiles(view) {
      const table = view.locator('.tg-steps-table');
      const steps = table.locator('tbody');
      const first = steps.filter({hasText: '发起转赠并由好友领取'});
      const second = steps.filter({hasText: '原持有人出示旧核销码'});
      await first.locator('.step-file img').waitFor();
      await first.getByText('复制图片', {exact: true}).waitFor();
      await first.locator('.step-file').getByText('转赠流程.pdf', {exact: true}).waitFor();
      const noteName = second.locator('.step-file').getByText('旧码核对.xlsx', {exact: true});
      await noteName.waitFor();
      await second.getByText('复制链接', {exact: true}).waitFor();
      assert.equal(await steps.count(), 3);
      assert.ok(await table.evaluate(el => el.scrollWidth <= el.parentElement.clientWidth + 1));
      assert.equal(await table.locator('[href*="token="],[src*="token="]').count(), 0);
      assert.equal(await first.locator('.step-file').count(), 2);
      assert.equal(await second.locator('.step-file').count(), 1);
      assert.equal(await steps.filter({hasText: '重新进入卡包'}).locator('.step-files').count(), 0);
      assert.equal(await steps.getByText(/添加附件|关联已有/).count(), 0);
      assert.equal(await steps.getByTitle('解除步骤关联').count(), 0);
      await noteName.click();
      const viewer = page.locator('.case-file-preview:visible');
      await viewer.getByText(/旧码核销.*已失效/).waitFor();
      const download = page.waitForEvent('download');
      await viewer.getByText('下载', {exact: true}).click();
      const note = await download;
      assert.equal(note.suggestedFilename(), '旧码核对.xlsx');
      assert.deepEqual(fs.readFileSync(await note.path()), sheet);
      await viewer.getByText('关闭', {exact: true}).click();
      await viewer.waitFor({state: 'hidden'});
    }
    const c1Res = await page.request.post(origin + '/api/cases', {
      headers: authHeaders,
      data: {
        library_id: 1,
        product: '会员卡',
        module_name: '次卡',
        menu_l1: '转赠',
        title: '次卡转赠后原码核销拦截',
        precondition: '已持有3次有效卡',
        attachment_ids: [screenId, pdfId, noteId],
        steps: [
          { attachment_ids: [screenId, pdfId], step: '发起转赠并由好友领取', expected: '转赠成功', expected_overrides: [
            { project: '甲/门店', environment: 'UAT', expected: '模拟转赠成功' },
          ] },
          { attachment_ids: [noteId], step: '原持有人出示旧核销码', expected: '提示核销码已失效' },
          { step: '重新进入卡包', expected: '显示已转赠' },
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
      data: { library_id: 1, name: 'V3.2 会员回归计划', version: 'V3.2', product: '会员卡',
              project: '甲/门店', environment: 'UAT', default_assignee: 'qa_lead' },
    })).json();
    const pB = await (await page.request.post(origin + '/api/test-plans', {
      headers: authHeaders,
      data: { library_id: 1, name: 'V3.3 预发布冒烟计划', version: 'V3.3', product: '会员卡', case_ids: [c1], default_assignee: 'qa_lead' },
    })).json();

    await page.addInitScript(t => localStorage.setItem('tc_token', t), token);
    await page.goto(origin);

    // 1. Navigate to Test Agent -> 测试计划与执行
    await page.locator('.ks-menu:visible').getByRole('button',{name:'我的待办'}).click();
    const planCard = page.getByRole('list',{name:'指派与审核'}).getByRole('button',{name:/预发布冒烟计划/});
    await planCard.waitFor();
    const scoped = page.waitForRequest(r=>r.url().includes('/api/test-plans/'+pB.id+'?'));
    await planCard.click();
    const query = new URL((await scoped).url()).searchParams;
    assert.equal(query.get('assignee'),'qa_lead');
    assert.equal(query.get('exec_status'),'unexecuted');
    await page.locator('.tg-page').getByText('次卡转赠后原码核销拦截',{exact:true}).waitFor();
    await page.goto(origin);
    await page.getByRole('button', { name: '测试 Agent', exact: false }).first().click();
    const menu = page.locator('.ks-menu:visible');
    assert.ok(await menu.getByRole('button', { name: '测试执行中心', exact: true }).isEnabled());
    assert.equal(await menu.getByText('自动化测试', { exact: true }).count(), 0);
    await menu.getByText('测试计划与执行', { exact: true }).click();
    const tg = page.locator('.tg-page');
    await tg.getByText('V3.2 会员回归计划').waitFor();
    await tg.getByText('V3.3 预发布冒烟计划').waitFor();
    await tg.getByText(/执行进度含阻塞和跳过/).waitFor();
    await tg.getByRole('button', { name: '打开测试执行中心', exact: true }).click();
    await page.getByRole('button', { name: '新建执行批次', exact: true }).waitFor();
    await menu.getByText('测试计划与执行', { exact: true }).click();

    // A scoped plan can reference the same unclassified case and resolve its UAT override.
    await tg.getByText(`#${pA.id} V3.2 会员回归计划`).click();
    await tg.getByRole('button', { name: /添加引用用例/ }).click();
    const picker = page.locator('.el-dialog:visible');
    await picker.getByText('次卡转赠后原码核销拦截').waitFor();
    await picker.locator('.el-table__body .el-checkbox').first().click();
    await picker.getByText('加入当前计划', { exact: true }).click();
    await tg.getByText('次卡转赠后原码核销拦截').waitFor();
    await tg.getByText('定制预期', { exact: true }).waitFor();
    await tg.getByText('分步执行', { exact: true }).first().click();
    const drawer = page.locator('.el-drawer:visible');
    await drawer.getByText('模拟转赠成功', { exact: true }).waitFor();
    await checkStepFiles(drawer);
    await drawer.getByText('标准预期', { exact: true }).click();
    await drawer.getByText('转赠成功', { exact: true }).waitFor();
    await drawer.getByText('保存本计划执行结果', { exact: true }).click();
    await drawer.waitFor({ state: 'hidden' });
    await tg.locator('.tg-exec-btn.is-passed').waitFor();
    await tg.getByText('分步执行', { exact: true }).first().click();
    await drawer.getByText('上次执行预期 · 甲/门店 · UAT').click();
    await drawer.getByText('发起转赠并由好友领取 → 模拟转赠成功').waitFor();
    await drawer.getByText('取消', { exact: true }).click();
    await drawer.waitFor({ state: 'hidden' });

    // Return to Plan list, open Plan B, verify c1 is still unexecuted, and mark Failed
    await tg.getByRole('button', { name: /返回计划列表/ }).click();
    await tg.getByText(`#${pB.id} V3.3 预发布冒烟计划`).click();
    await tg.getByText('次卡转赠后原码核销拦截').waitFor();
    assert.equal(await tg.getByText('定制预期', { exact: true }).count(), 0);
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
    // Use the actual assignment and homepage API. Opening an inbox item must not submit a decision.
    const heading = await tg.locator('h1').innerText();
    await page.evaluate(() => localStorage.setItem('kasi.uiStyle', 'ai'));
    await page.goto(origin);
    const inbox = page.getByRole('list', { name: '优先待办' });
    const assigned = inbox.getByRole('button', { name: /去评审/ });
    await assigned.waitFor();
    assert.ok((await assigned.innerText()).includes(heading));
    assert.match(await assigned.innerText(), /待评审 · 待审 1\/1/);
    await assigned.click();
    await tg.getByRole('heading', { name: heading, exact: true }).waitFor();
    await tg.getByText('待评审', {exact: true}).first().waitFor();
    await checkStepFiles(tg);
    await tg.getByRole('button', { name: '评预期' }).nth(1).click();
    await tg.getByPlaceholder(/提出具体评审意见/).fill('请确认旧码扫码后的错误码为 409');
    await tg.getByRole('button', { name: '发表评论' }).click();
    await tg.getByText('步骤 #2 · 预期结果').first().waitFor();
    await tg.getByRole('button', { name: '确认已解决' }).click();
    await tg.getByPlaceholder(/填写评审结论说明/).fill('步骤与预期完整，评审通过');
    await tg.getByRole('button', { name: /评审通过/ }).click();
    await tg.getByText('已完成').first().waitFor();
    await page.goto(origin);
    await page.locator('.work-report[aria-busy=false]').getByText('暂无待处理事项').waitFor();
    assert.equal(await assigned.count(), 0);
    await page.evaluate(() => localStorage.setItem('kasi.uiStyle', 'traditional'));
    await page.goto(origin);
    await page.getByRole('button', { name: '测试 Agent', exact: false }).first().click();
    await page.locator('.ks-menu:visible').getByText('用例评审与复核', { exact: true }).click();
    await tg.getByRole('button', { name: '进入评审' }).click();
    await tg.getByRole('heading', { name: heading, exact: true }).waitFor();

    // Closing a review preserves the result and thread but hides all writes until reopened.
    await tg.getByRole('button', { name: '关闭评审单' }).click();
    await tg.getByRole('button', { name: '重新开启' }).waitFor();
    const review = tg.locator('.tg-review-detail');
    await review.getByText('步骤与预期完整，评审通过', { exact: true }).waitFor();
    await review.getByText('请确认旧码扫码后的错误码为 409', { exact: true }).waitFor();
    await checkStepFiles(review);
    assert.equal(await review.locator('button:not(.step-files *)').count(), 0);
    assert.equal(await review.getByRole('textbox').count(), 0);
    assert.equal(await tg.getByRole('button', { name: '标记评审完成' }).count(), 0);
    await tg.getByRole('button', { name: '重新开启' }).click();
    await review.getByRole('button', { name: '发表评论' }).waitFor();
    await review.getByRole('button', { name: '回复', exact: true }).waitFor();
    await review.getByRole('button', { name: /评审通过/ }).waitFor();

    // 5. Switch to 长期未使用自动复核 tab and verify clean render
    await tg.getByRole('button', { name: /长期未使用自动复核/ }).click();
    await tg.getByText('自动识别条件：').waitFor();

    // 6. Open Case Editor drawer and check 「评审与执行」 tab
    await page.locator('.ks-menu:visible').getByText('用例管理', { exact: true }).click();
    await page.locator('.case-rev-pill.st-approved').waitFor();
    await page.locator('.case-grid').getByText('次卡转赠后原码核销拦截').click();
    await page.getByRole('tab', { name: '评审与执行' }).click();
    await page.getByText('各测试计划独立执行结果（2 个计划引用）').waitFor();

    const history = page.locator('.expectation-history');
    await history.locator(':scope > summary').click();
    await history.locator('details summary').filter({hasText:'V3.2 会员回归计划'}).click();
    await history.locator('details[open]').getByText('定制预期 模拟转赠成功', {exact:true}).waitFor();
    await history.locator('details[open]').getByText('标准预期 转赠成功', {exact:true}).waitFor();
    // 7. Both kinds of removal must preserve the log and the expected result at execution.
    const removed = await page.request.post(origin + '/api/test-plans/' + pA.id + '/cases/remove', {
      headers: authHeaders, data: {case_ids: [c1]},
    });
    assert.equal((await removed.json()).removed, 1);
    const deleted = await page.request.delete(origin + '/api/test-plans/' + pB.id, {headers: authHeaders});
    assert.ok(deleted.ok());
    await page.goto(origin);
    await page.getByRole('button', {name: '测试 Agent', exact: false}).first().click();
    await page.locator('.ks-menu:visible').getByText('用例管理', {exact: true}).click();
    await page.locator('.case-grid').getByText('0计划·2次').waitFor();
    await page.locator('.case-grid').getByText('次卡转赠后原码核销拦截').click();
    await page.getByRole('tab', {name: '评审与执行'}).click();
    await history.locator(':scope > summary').click();
    await history.locator('details summary').filter({hasText:/V3.3 预发布冒烟计划.*计划已删除/}).waitFor();
    await history.locator('details summary').filter({hasText:/V3.2 会员回归计划.*已移出计划/}).click();
    await history.locator('details[open]').getByText('定制预期 模拟转赠成功', {exact:true}).waitFor();
    assert.deepEqual(errors, []);
    console.log('PASS step-scoped read-only attachments in execution and open/closed review, execution history and statistics');
  } finally {
    await browser?.close();
    proc.kill('SIGTERM');
    fs.rmSync(tmp, { recursive: true, force: true });
  }
})();
