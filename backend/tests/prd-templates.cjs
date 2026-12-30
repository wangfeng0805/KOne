// Real API and editor, ephemeral database and local-only browser.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const path = require('node:path');
const boot = `
import socket, uvicorn
from app.main import app
sock = socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`;
(async()=>{
  const proc=spawn(process.env.KASI_PYTHON||'python3',['-B','-c',boot],{
    cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'prd_test',KASIQA_TEST_PASSWORD:'prd_fixture_123'}});
  let browser;
  try {
    const stream=require('node:readline').createInterface({input:proc.stdout});
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin='http://127.0.0.1:'+port;
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    const page=await browser.newPage({viewport:{width:1250,height:980}});
    page.setDefaultTimeout(6500);
    const errors=[];
    page.on('pageerror', e=>errors.push(e.message));
    await page.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:'prd_test',password:'prd_fixture_123'}});
    const {token}=await login.json();
    assert(token);
    await page.addInitScript(t=>localStorage.setItem('tc_token',t),token);
    const home=async()=>{
      await page.goto(origin);
      await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click();
      if(await page.getByRole('dialog',{name:'产品知识问答'}).isVisible()) await page.keyboard.press('Escape');
    };
    const button=name=>page.getByRole('button',{name,exact:true});
    await home();
    await button('＋ 新建 PRD').click();
    const dialog=page.getByRole('dialog',{name:'新建 PRD'});
    await dialog.getByLabel('文档标题').fill('次卡退款规则');
    await dialog.getByLabel('当前版本').fill('V2.1');
    await dialog.locator('.el-select__wrapper').first().click();
    await dialog.getByRole('combobox',{name:'所属产品'}).fill('会员卡');
    await page.getByRole('option',{name:'会员卡',exact:true}).click();
    await button('创建并编辑').click();
    const body=page.locator('.ProseMirror');
    await body.locator('th[colspan="4"]').getByText('文档信息').waitFor();
    await body.getByText('会员卡V2.1').waitFor();
    await body.getByText('修订信息').waitFor();
    if(process.env.PRD_SCREENSHOT){
      await button('专注模式').click();
      await page.locator('.el-message').first().waitFor({state:'hidden'});
      await page.screenshot({path:process.env.PRD_SCREENSHOT});
      await button('退出专注').click();
    }
    await body.locator('td[colspan="3"]').last().click();
    await page.keyboard.type('https://example.org/demo');
    await Promise.all([
      page.waitForResponse(r=>r.request().method()==='PUT' && r.url().includes('/features/') && r.ok()),
      button('保存 PRD').click()
    ]);
    await home();
    await page.locator('.prd-file-list').getByText('次卡退款规则').click();
    await body.locator('td[colspan="3"]').getByText('https://example.org/demo').waitFor();
    assert.equal(await body.locator('th[colspan="5"]').count(),1);
    assert.deepEqual(errors,[]);
    console.log('OK default PRD header, table editing, persistence and reload');
  } finally {
    await browser?.close();
    proc.kill();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
