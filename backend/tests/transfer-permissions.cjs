// Verify independent grants, persisted checkboxes and current-session revocation on a temporary database.
const assert = require('node:assert/strict');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const { chromium } = require('playwright');

(async () => {
  const cwd = path.resolve(__dirname, '..');
  const password = 'transfer-fixture';
  const env = {...process.env, KASIQA_TEST_MODE:'1', KASIQA_TEST_USER:'admin', KASIQA_TEST_PASSWORD:password};
  delete env.DATABASE_URL;
  const proc = spawn(process.env.KASI_PYTHON || path.join(cwd,'../.venv/bin/python'), ['-B', '-c', `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import engine
require_test_database(str(engine.url))
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`], {cwd, env, stdio:['ignore','pipe','inherit']});
  let browser;
  try {
    const stream = require('node:readline').createInterface({input:proc.stdout});
    const [port] = await once(stream, 'line', {signal:AbortSignal.timeout(20000)});
    assert(Number(port));
    const origin = 'http://127.0.0.1:' + port;
    browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
    const errors = [];
    async function visit(username) {
      const page = await browser.newPage({viewport:{width:1440, height:960}});
      page.setDefaultTimeout(7500);
      page.on('pageerror', e => errors.push(e.message));
      page.on('response', r => { if (r.status() >= 400) errors.push(r.status()+' '+r.url()); });
      await page.route('**/*', r => new URL(r.request().url()).origin === origin ? r.continue() : r.abort());
      const login = await page.request.post(origin+'/api/auth/login', {data:{username,password}});
      assert(login.ok());
      const {token} = await login.json();
      await page.addInitScript(t => localStorage.setItem('tc_token', t), token);
      await page.goto(origin);
      return [page, {Authorization:'Bearer ' + token}];
    }
    const [admin, headers] = await visit('admin');
    for (const job of ['QA', 'PM']) {
      const user = await admin.request.post(origin+'/api/users', {
        data:{username:'transfer_'+job, password, jobs:[job]}, headers
      });
      assert(user.ok(), await user.text());
    }
    await admin.locator('.workspace-nav').getByText('平台管理',{exact:true}).click();
    const tab = name => admin.getByRole('navigation',{name:'平台管理菜单'}).getByRole('button',{name,exact:true}).click();
    await tab('文件与导出授权');
    const row = admin.locator('.kw-staff').filter({hasText:'transfer_QA'});
    await admin.locator('.kw-staff').filter({hasText:'transfer_PM'}).getByText('请先在「用户与角色」分配测试角色').waitFor();
    const grant = name => row.getByRole('checkbox', {name, exact:true});
    const save = async () => {
      const saved = admin.waitForResponse(r => r.url().endsWith('/api/platform/transfer'));
      await row.getByRole('button',{name:'保存权限'}).click();
      assert((await saved).ok());
      await tab('用户与角色');
      await tab('文件与导出授权');
      await row.waitFor();
    };
    assert(!(await grant('下载原件').isChecked()) && !(await grant('导出用例').isChecked()));
    const [qa, qaHeaders] = await visit('transfer_QA');
    async function cases() {
      await qa.locator('.ks-menu button.current').filter({hasText:'用例管理'}).waitFor();
    }
    await cases();
    await qa.getByRole('button',{name:'导出未授权'}).waitFor();
    await row.getByText('导出用例',{exact:true}).click();
    await save();
    assert((await grant('导出用例').isChecked()) && !(await grant('下载原件').isChecked()));
    await qa.goto(origin);
    await cases();
    await qa.getByRole('button',{name:'导出Excel'}).waitFor();
    await row.getByText('下载原件',{exact:true}).click();
    await row.getByText('导出用例',{exact:true}).click();
    await save();
    assert((await grant('下载原件').isChecked()) && !(await grant('导出用例').isChecked()));
    const revoked = await qa.request.get(origin+'/api/cases/export',{headers:qaHeaders});
    assert.equal(revoked.status(),403);
    assert.deepEqual(errors,[]);
    console.log('PASS: separate download and export grants, non-QA restrictions, persistence and live revocation');
  } finally {
    if (browser) await browser.close();
    proc.kill();
  }
})().catch(e => {console.error(e); process.exitCode=1});
