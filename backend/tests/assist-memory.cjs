// Real browser and API, temporary database only.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kasi-assist-'));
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

    // Authenticate only against the isolated service.
    const login = await page.request.post(origin + '/api/auth/login', {
      data: { username: 'qa_lead', password: 'qa_fixture_123' },
    });
    const { token } = await login.json();
    await page.addInitScript(t=>{
      localStorage.setItem('tc_token',t);
      localStorage.setItem('kasi.uiStyle','ai');
    },token);
    const requests=[];
    page.on('request',r=>{if(r.method()==='POST') requests.push(new URL(r.url()).pathname)});
    const home=page.locator('.ai-native-home');
    const input=home.locator('.hc-composer textarea');
    const hint=home.locator('.assist-ghost');
    const shortcuts=home.locator('.ai-native-shortcuts');
    const more=shortcuts.getByRole('button',{name:'更多操作',exact:true});
    const menu=page.locator('.home-more-menu:visible');
    const has=async word=>{
      await hint.waitFor({state:'visible'});
      assert.ok((await hint.innerText()).includes(word),await hint.innerText());
    };
    const noHint=()=>hint.waitFor({state:'hidden'});
    const shot=async name=>{
      if (process.env.ASSIST_SHOTS) await page.screenshot({path:path.join(process.env.ASSIST_SHOTS,name+'.png')});
    };
    await page.goto(origin);
    await input.waitFor();
    assert.equal(await page.evaluate(()=>!!window.AssistMemory),true);
    assert.deepEqual(await shortcuts.getByRole('button').allInnerTexts(),['继续对话','需求池','用例库','知识库','更多操作']);
    await input.fill('保留未提交的问题');
    await more.click();
    await menu.getByRole('menuitem',{name:'查研发进度',exact:true}).waitFor();
    await menu.getByRole('menuitem',{name:'近一周发版风险',exact:true}).waitFor();
    await menu.getByRole('menuitem',{name:'研发决策驾驶舱',exact:true}).waitFor();
    assert.equal(await menu.getByRole('menuitem',{name:'需求池',exact:true}).count(),0);
    await more.click();
    await menu.waitFor({state:'hidden'});
    assert.equal(await input.inputValue(),'保留未提交的问题');
    assert.ok(!requests.includes('/api/home/assistant'));

    // A real response supplies the suggestion, Tab fills it, only Enter submits.
    const question='我今天有哪些待办？';
    await input.fill(question);
    const reply=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant');
    await input.press('Enter');
    const response=await (await reply).json();
    await home.locator('.desk-result').waitFor();
    await input.focus();
    await has(response.hints[0]);
    await shot('followup');
    const before=requests.length;
    await input.press('Tab');
    assert.equal(await input.inputValue(),response.hints[0]);
    assert.equal(await input.evaluate(el=>el===document.activeElement),true);
    assert.equal(requests.length,before);

    await page.reload();
    await input.focus();
    await has(question);
    await has('上次');
    await input.press('Escape');
    await noHint();
    await input.press('Tab');
    assert.equal(await input.evaluate(el=>el===document.activeElement),false);
    await input.fill('我');
    await noHint();
    await input.fill('我今');
    await has('天有哪些待办？');
    await shot('prefix');
    await input.press('ArrowLeft');
    await noHint();
    await input.press('End');
    await has('天有哪些待办？');
    await input.selectText();
    await noHint();
    await input.fill('我今天');
    await input.dispatchEvent('compositionstart');
    await noHint();
    await input.dispatchEvent('compositionend');
    await has('有哪些待办？');
    await hint.click();
    assert.equal(await input.inputValue(),question);
    await input.fill('我今\n天');
    await noHint();
    await input.fill('我今天还');
    await noHint();
    await input.fill('我今天');
    await has('有哪些待办？');
    await input.press('Shift+Tab');
    assert.equal(await input.inputValue(),'我今天');
    assert.equal(await input.evaluate(el=>el===document.activeElement),false);

    await page.evaluate(()=>{
      const m=window.AssistMemory;
      m.remember('home','退款规则');
      m.remember('home','退款规则');
      m.remember('home','退款金额');
      m.remember('other','退款时间');
      m.remember('home','密码 abc123');
      m.remember('home','客户电话 18812345678');
      m.remember('home','联系 qa@example.com');
      m.remember('home','打开 https://example.com/?key=secret');
    });
    await input.fill('退款');
    await has('规则');
    await page.setViewportSize({width:390,height:844});
    await shot('mobile');
    await hint.click();
    assert.equal(await input.inputValue(),'退款规则');
    for (const word of ['密码','客户','联系','打开']){
      await input.fill(word);
      await noHint();
    }
    await input.fill('退款');
    await has('规则');
    // A covered suggestion must not capture a user's native Tab navigation.
    await page.evaluate(()=>{
      const mask=document.createElement('div');
      mask.id='cover-hint';
      mask.style='position:fixed;inset:0;z-index:65535;background:white';
      document.body.append(mask);
    });
    await input.press('Tab');
    assert.equal(await input.inputValue(),'退款');
    await page.locator('#cover-hint').evaluate(el=>el.remove());
    await input.focus();
    await has('规则');
    await page.evaluate(()=>window.AssistMemory.scope({id:901},50));
    await noHint();
    await page.evaluate(()=>window.AssistMemory.remember('home','退款测试'));
    await has('测试');
    await page.evaluate(()=>window.AssistMemory.scope({id:901},51));
    await noHint();
    await page.evaluate(()=>window.AssistMemory.scope({id:902},50));
    await noHint();
    await page.evaluate(()=>window.AssistMemory.scope({id:901},50));
    await has('测试');
    assert.deepEqual(await page.evaluate(()=>{
      const m=window.AssistMemory, value=Vue.computed(()=>m.get('recent'));
      const before=value.value;
      m.set('recent','订单');
      const saved=value.value;
      m.clear();
      return [before,saved,value.value];
    }),[null,'订单',null]);
    await noHint();
    await page.evaluate(()=>{
      const m=window.AssistMemory;
      m.remember('home','退款测试');
      m.toggle(false);
      m.remember('home','退款被禁用');
    });
    await noHint();
    await page.evaluate(()=>window.AssistMemory.toggle(true));
    await noHint();
    await page.evaluate(()=>{
      const m=window.AssistMemory;
      m.remember('home','退款时间');
      for(let i=0;i<30;i++)m.remember('home','功能查询 '+i);
    });
    await noHint();
    await input.fill('功能');
    await has('查询 29');
    await page.evaluate(()=>{
      const now=Date.now;
      try {
        Date.now=()=>now()+31*86400000;
        window.AssistMemory.scope(null,null);
        window.AssistMemory.scope({id:901},50);
      } finally { Date.now=now; }
    });
    await noHint();
    await page.evaluate(()=>window.AssistMemory.scope(null,null));
    assert.equal(requests.filter(s=>s==='/api/home/assistant').length,1);
    assert.deepEqual(errors,[]);
    console.log('PASS memory, context, visible-only Tab, click, IME, native navigation, mobile, clearing and isolation');
  } finally {
    await browser?.close();
    if(proc.exitCode===null){proc.kill();await once(proc,'exit')}
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1});
