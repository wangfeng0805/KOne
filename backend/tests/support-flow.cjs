// Exercise real uploads, permissions and replies in a private, temporary workspace.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright');

const boot = String.raw`
import socket, uvicorn
from app.config import require_test_database
from app.db import engine
require_test_database(str(engine.url))
from app.main import app

class Server(uvicorn.Server):
    async def startup(self, sockets):
        await super().startup(sockets=sockets)
        if self.started:
            print(sockets[0].getsockname()[1], flush=True)

with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`;

async function snapshot(page, name) {
  if (!process.env.KASI_SHOTS) return;
  fs.mkdirSync(process.env.KASI_SHOTS, {recursive:true});
  await page.locator('.el-message:visible').first().waitFor({state:'hidden'});
  await page.evaluate(() => Promise.allSettled(document.getAnimations()
    .filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished)));
  await page.screenshot({path:path.join(process.env.KASI_SHOTS, 'support-'+name+'.png')});
}

const button = (scope, name) => scope.getByRole('button', {name, exact:true});
async function checkAccountMenu(page, admin=false) {
  await button(page, '个人设置').click();
  const item = name => page.getByRole('menuitem', {name, exact:true});
  await item('退出登录').waitFor();
  assert.equal(await item('提意见').count(), 0);
  assert.equal(await item('意见管理').count(), 0);
  await item('我的意见').click();
  const history = await supportDialog(page, admin);
  assert.equal(await button(history, '我的意见').getAttribute('aria-pressed'), 'true');
  await history.locator('.el-dialog__headerbtn').click();
  await history.waitFor({state:'hidden'});
}

async function supportDialog(page, admin=false) {
  const dialog = page.getByRole('dialog').filter({has:button(page, '我的意见')});
  await dialog.waitFor();
  assert.equal(await button(dialog, '意见管理').count(), admin ? 1 : 0);
  return dialog;
}

async function openSupport(page, admin=false) {
  const topbar = page.locator('.topbar');
  const trigger = button(topbar, '提意见');
  await trigger.waitFor();
  const guide = await button(topbar, '系统操作指引').boundingBox();
  const feedback = await trigger.boundingBox();
  assert.ok(guide && feedback && feedback.x >= guide.x+guide.width &&
    Math.abs(feedback.y+feedback.height/2-guide.y-guide.height/2) < 4,
    'Feedback should appear to the right of the guide');
  await trigger.click();
  const dialog = await supportDialog(page, admin);
  assert.equal(await button(dialog, '提意见').getAttribute('aria-pressed'), 'true');
  await dialog.locator('textarea[aria-label="意见内容"]').waitFor();
  return dialog;
}

async function checkImage(dialog) {
  const image = dialog.locator('img:visible').first();
  await image.waitFor();
  await image.evaluate(el => el.decode());
  assert.ok(await image.evaluate(el => el.naturalWidth > 0 && el.naturalHeight > 0));
}

(async()=>{
  assert.ok(!process.env.DATABASE_URL, 'Unset DATABASE_URL before running isolated tests');
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kasiqa-support-'));
  const admin = 'support_admin', member = 'support_member', password = 'fixture_123';
  const server = spawn(process.env.KASI_PYTHON || 'python3', ['-c', boot], {
    cwd:path.join(__dirname, '..'), stdio:['ignore','pipe','inherit'],
    env:{...process.env, TMPDIR:tmp, KASIQA_TEST_MODE:'1', KASIQA_TEST_USER:admin, KASIQA_TEST_PASSWORD:password}
  });
  let browser;
  try {
    const output = createInterface({input:server.stdout});
    const [port] = await once(output, 'line', {signal:AbortSignal.timeout(30000)});
    assert.match(port, /^\d+$/);
    const origin = 'http://127.0.0.1:'+port;
    browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    const errors = [];
    async function login(username) {
      const page = await browser.newPage({viewport:{width:1366,height:768}, serviceWorkers:'block'});
      page.setDefaultTimeout(10000);
      page.on('pageerror', e => errors.push(e.message));
      page.on('response', r => {if (r.status() >= 400) errors.push(r.status()+' '+new URL(r.url()).pathname);});
      await page.route('**/*', route => new URL(route.request().url()).origin===origin ?
        route.continue() : route.abort());
      const res = await page.request.post(origin+'/api/auth/login', {data:{username,password}, maxRedirects:0});
      assert.equal(res.status(), 200);
      const {token} = await res.json();
      await page.addInitScript(t => {
        localStorage.setItem('tc_token', t);
        localStorage.setItem('kasi.uiStyle', 'ai');
      }, token);
      await page.goto(origin);
      await button(page.locator('.ai-native-home'), '展开工作概览').waitFor();
      return {page,token};
    }

    const {page:manager,token} = await login(admin);
    const created = await manager.request.post(origin+'/api/users', {
      headers:{Authorization:'Bearer '+token}, maxRedirects:0,
      data:{username:member,display_name:'测试同事',role:'member',jobs:['QA'],password}
    });
    assert.equal(created.status(), 200);
    const {page:user} = await login(member);
    await button(user.locator('.ai-native-home'), '继续对话').waitFor();
    assert.doesNotMatch(await user.locator('.topbar').innerText(), /返回 AI 对话/);
    assert.match(await user.locator('.ai-native-home').innerText(), /KASI ONE\s*·\s*AI NATIVE WORKSPACE/);
    await snapshot(user, 'home');
    const screenshot = await user.locator('.work-report').screenshot();
    const content = '希望工作概览支持按日期切换，方便核对昨天生成的测试用例数量。';
    const reply = '已记录需求，日期筛选将随下一版工作台发布。感谢反馈！';
    await checkAccountMenu(user);
    await button(user, '平台管理').click();
    const memberMenu = user.getByRole('navigation', {name:'平台管理菜单'});
    await memberMenu.waitFor();
    assert.equal(await button(memberMenu, '意见管理').count(), 0);
    await button(user, '首页').click();
    const mine = await openSupport(user);
    await mine.locator('textarea[aria-label="意见内容"]').fill(content);
    await mine.locator('input[type=file]').setInputFiles({name:'工作概览.png', mimeType:'image/png',buffer:screenshot});
    await checkImage(mine);
    await snapshot(user, 'compose');
    await button(mine, '提交意见').click();
    await mine.getByText(content).first().waitFor();
    await mine.getByText('处理中', {exact:true}).filter({visible:true}).first().waitFor();
    await checkImage(mine);

    const compose = await openSupport(manager, true);
    await compose.locator('.el-dialog__headerbtn').click();
    await compose.waitFor({state:'hidden'});
    await checkAccountMenu(manager, true);
    await button(manager, '平台管理').click();
    const management = manager.getByRole('navigation', {name:'平台管理菜单'});
    await button(management, '意见管理').click();
    const all = await supportDialog(manager, true);
    assert.equal(await button(all, '意见管理').getAttribute('aria-pressed'), 'true');
    await all.getByText(content).first().waitFor();
    await checkImage(all);
    const claimed = manager.waitForResponse(r => r.request().method()==='PATCH' && r.url().startsWith(origin+'/api/support/'));
    await all.locator('select[aria-label="处理状态"]').selectOption('processing');
    await button(all, '保存处理结果').click();
    assert.equal((await claimed).status(), 200);
    await manager.goto(origin);
    const followUp = manager.getByRole('list',{name:'优先待办'}).getByRole('button',{name:/意见反馈 #/});
    await followUp.click();
    await button(all, '查看全部意见').waitFor();
    await all.getByText(content).first().waitFor();
    await all.locator('select[aria-label="处理状态"]').selectOption('resolved');
    await all.locator('textarea[aria-label="回复内容"]').fill(reply);
    await all.locator('.support-summary').first().click();
    await all.locator('.support-summary').first().click();
    assert.equal(await all.locator('textarea[aria-label="回复内容"]').inputValue(),reply);
    assert.equal(await all.locator('select[aria-label="处理状态"]').inputValue(),'resolved');
    await checkImage(all);
    await snapshot(manager, 'admin');
    const saved = manager.waitForResponse(r => r.request().method()==='PATCH' && r.url().startsWith(origin+'/api/support/'));
    await button(all, '保存处理结果').click();
    assert.equal((await saved).status(), 200);
    await manager.goto(origin);
    await manager.locator('.work-report[aria-busy=false]').waitFor();
    assert.equal(await followUp.count(),0);

    await user.reload();
    await user.setViewportSize({width:390,height:844});
    const history = await openSupport(user);
    await user.setViewportSize({width:1366,height:768});
    await button(history, '我的意见').click();
    await history.getByText(reply).first().waitFor();
    await history.getByText('已处理', {exact:true}).filter({visible:true}).first().waitFor();
    await checkImage(history);
    await snapshot(user, 'mine');
    await user.setViewportSize({width:390,height:844});
    assert.ok(await history.evaluate(el => el.scrollWidth<=el.clientWidth+1 &&
      el.getBoundingClientRect().left>=0 && el.getBoundingClientRect().right<=innerWidth+1));
    await snapshot(user, 'mobile');
    assert.deepEqual(errors, []);
    console.log('PASS: homepage, topbar feedback for both roles, admin-only management, screenshot upload and persisted reply on desktop and mobile');
  } finally {
    if (browser) await browser.close();
    if (server.exitCode===null && server.signalCode===null) {
      server.kill();
      await once(server, 'exit');
    }
    fs.rmSync(tmp, {recursive:true,force:true});
  }
})().catch(error => { console.error(error); process.exitCode=1; });
