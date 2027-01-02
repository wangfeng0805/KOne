// 使用独立临时库和真实调度器，关闭模型网络调用，检查本地 PRD 提交的每个边界。
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const { chromium } = require('playwright');

const bootstrap = `
import socket, uvicorn
from app.config import require_test_database
from app.db import engine
require_test_database(str(engine.url))
from app.main import app
from app.agent import loop
loop.chat_client = lambda: None
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`;

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kone-home-prd-'));
  const username = 'test_prd_upload', password = 'fixture-test-prd';
  const env = {...process.env, TMPDIR:tmp, KASIQA_TEST_MODE:'1',
    KASIQA_TEST_USER:username, KASIQA_TEST_PASSWORD:password};
  delete env.DATABASE_URL;
  const proc = spawn(process.env.KASI_PYTHON || 'python3', ['-B', '-c', bootstrap], {
    cwd:path.join(__dirname,'..'), stdio:['ignore','pipe','inherit'], env
  });
  let browser;
  try {
    const stream = require('node:readline').createInterface({input:proc.stdout});
    const [port] = await once(stream, 'line', {signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin = 'http://127.0.0.1:' + port;
    browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    const page = await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(10000);
    const errors = [], turns = [], uploads = [];
    page.on('pageerror', e=>errors.push(e.message));
    page.on('response', r=>{if (r.status()>=400) errors.push(r.status()+' '+r.url());});
    page.on('request', r=>{
      const endpoint = new URL(r.url()).pathname;
      if (endpoint==='/api/chat/stream') turns.push(r.postDataJSON());
      if (endpoint==='/api/home/documents/test-job') uploads.push(endpoint);
      if (['/api/home/documents/analyze','/api/zentao/story','/api/zentao/delegate'].includes(endpoint)) errors.push(endpoint);
    });
    const login = await page.request.post(origin+'/api/auth/login', {data:{username,password}});
    assert.equal(login.status(),200);
    const {token} = await login.json();
    const headers = {Authorization:'Bearer '+token};
    await page.addInitScript(t=>{
      localStorage.setItem('tc_token',t);
      localStorage.setItem('kasi.uiStyle','ai');
    },token);
    await page.goto(origin);
    const button = (scope, name)=>scope.getByRole('button',{name,exact:true});
    const composer = page.locator('.hc-composer');
    await button(composer, '技能').click();
    const panel = page.locator('.hc-panel:visible');
    await panel.getByRole('checkbox',{name:'测试驱动',exact:true}).check();
    await button(panel, '完成').click();
    await button(composer, '移除测试驱动').waitFor();
    await button(page.locator('.home-actions'), '写用例').click();
    const picker = page.locator('.home-picker');
    const name = '转赠 PRD.md', source = '# 会员转赠\n转赠成功后原持有人不得继续核销。';
    await picker.locator('input[type=file]').setInputFiles({name,mimeType:'text/markdown',buffer:Buffer.from(source)});
    const upload = button(picker, '上传并核对');
    await upload.waitFor();
    assert.deepEqual(uploads,[]);
    // 只观察上传的实际参数，仍由隔离服务创建任务并等待确认。
    await page.route('**/api/home/documents/test-job', r=>r.continue(), {times:1});
    const receiving = page.waitForResponse(origin+'/api/home/documents/test-job');
    await upload.click();
    const response = await receiving;
    assert.equal(response.status(),201);
    assert.ok(response.request().postDataBuffer().toString().includes('name="skill_ids"\r\n\r\n["tdd"]\r\n'));
    const {job_id} = await response.json();
    const detail = async ()=>(await page.request.get(origin+'/api/jobs/'+job_id,{headers})).json();
    const card = page.locator('.local-prd-card:visible');
    await card.waitFor();
    assert.ok((await card.innerText()).includes(name));
    const pending = await detail();
    const material = pending.messages[0].cards[0];
    assert.equal(pending.status,'tasks');
    assert.equal(material.type,'local_prd');
    assert.equal(material.preview,source);
    assert.deepEqual(turns,[]);
    const confirmation = page.locator('[data-case-step="2"] .local-prd-actions');
    const note = confirmation.locator('textarea');
    const hasNote = await note.count();
    if (hasNote) await note.fill('请覆盖重复核销');
    await button(confirmation,'确认资料并分析').click();
    await page.locator('.decision-card:visible').waitFor();
    assert.equal(uploads.length,1);
    assert.equal(turns.length,1);
    assert.equal(turns[0].job_id,job_id);
    assert.deepEqual(turns[0].attachment_ids,material.attachment_ids);
    if (hasNote) assert.match(turns[0].message,/重复核销/);
    const saved = await detail();
    assert.equal(saved.status,'decision');
    assert.equal(saved.messages[0].cards[0]._phase,'done');
    const decision = saved.messages.flatMap(m=>m.cards).find(c=>c.type==='decision_card');
    assert.equal(decision.meta.prd_doc,name);
    assert.ok(!decision.meta.requirement_ids);
    assert.deepEqual(errors,[]);
    console.log('PASS 首页写用例 → 本地 PRD → 确认资料 → 小卡确认测试范围，未触发禅道或只读文档分析');
  } finally {
    if (browser) await browser.close();
    if (proc.exitCode===null) {proc.kill(); await once(proc,'exit');}
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e); process.exitCode=1;});
