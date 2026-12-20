// Real browser, isolated HTTP and SQLite. Clipboard is local to this page.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(),'kasi-step-'));
  const proc = require('node:child_process').spawn(process.env.KASI_PYTHON || 'python3', ['-c', `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import engine
require_test_database(str(engine.url))
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`], {cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',
      KASIQA_TEST_USER:'qa_test',KASIQA_TEST_PASSWORD:'qa_fixture_123'}});
  let browser;
  try {
    const stream = require('node:readline').createInterface({input:proc.stdout});
    const [port] = await once(stream,'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin='http://127.0.0.1:'+port;
    browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE});
    const page=await browser.newPage({viewport:{width:1440,height:1000}});
    const errors=[];
    page.setDefaultTimeout(6000);
    page.on('pageerror', e=>errors.push(e.message));
    page.on('response', r=>{if(r.status()>=400) errors.push(r.status()+' '+r.url())});
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:'qa_test',password:'qa_fixture_123'}});
    await page.addInitScript(t=>{
      localStorage.setItem('tc_token',t);
      Object.defineProperty(navigator,'clipboard',{value:{write: async ([item])=>{
        window.copied=(await item.getType('image/png')).size;
      }}});
    },(await login.json()).token);
    await page.goto(origin);
    const button = name=>page.getByRole('button',{name,exact:true});
    const confirm=()=>page.locator('.write-confirm').getByText('确认执行').click();
    await button('测试 Agent').click();
    await page.locator('.ks-menu:visible').getByText('用例管理',{exact:true}).click();
    await page.getByText('手动创建用例',{exact:false}).first().click();
    const form=page.locator('.case-form');
    const rows=form.locator('.steps-table tbody tr');
    const title='商品报表切换筛选条件';
    await form.getByPlaceholder(/功能点-场景/).fill(title);
    await rows.first().locator('textarea').first().fill('打开报表');
    await rows.first().locator('textarea').last().fill('显示全部商品');
    await form.getByText('添加步骤',{exact:false}).click();
    await rows.nth(1).locator('textarea').first().fill('切换筛选');
    await rows.nth(1).locator('textarea').last().fill('仅列表中显示指定商品');
    const paste=async target=>target.evaluate(async el=>{
      const canvas=document.createElement('canvas');canvas.width=32;canvas.height=24;
      const data=new DataTransfer();
      const blob=await new Promise(resolve=>canvas.toBlob(resolve));
      data.items.add(new File([blob],'test.png',{type:'image/png'}));
      el.dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));
    });
    await paste(rows.nth(1).locator('textarea').last());
    await confirm();
    await rows.nth(1).locator('.step-file img').waitFor();
    await rows.nth(1).getByText('复制图片').click();
    await page.waitForFunction(()=>window.copied>0);
    await rows.nth(1).locator('.step-file img').click();
    await page.locator('.el-image-viewer__close').click();
    const chooser=page.waitForEvent('filechooser');
    await rows.nth(1).getByText('添加附件').click();
    await (await chooser).setFiles({name:'核对.txt',mimeType:'text/plain',buffer:Buffer.from('case')});
    await confirm();
    await rows.nth(1).getByText('核对.txt').waitFor();
    await rows.nth(1).getByTitle('上移步骤').click();
    assert.equal(await rows.first().locator('.step-file').count(),2);
    if(process.env.KASI_SHOTS) await form.locator('.steps-table').screenshot({path:path.join(process.env.KASI_SHOTS,'steps.png')});
    await form.getByRole('button',{name:'保存',exact:true}).click();
    await confirm();
    await form.getByText(/第 1 版/).waitFor();
    assert.ok(await form.getByRole('button',{name:/自动执行/}).isDisabled());
    await form.getByRole('button',{name:'返回',exact:true}).click();
    await page.locator('.case-grid').getByText(title).click();
    await rows.first().getByText('核对.txt').waitFor();
    assert.equal(await rows.first().locator('.step-file').count(),2);
    assert.equal(await rows.nth(1).locator('.step-file').count(),0);
    await rows.first().getByTitle('解除步骤关联').first().click();
    assert.equal(await rows.first().locator('.step-file').count(),1);
    await form.getByRole('button',{name:'保存',exact:true}).click();
    await confirm();
    await form.getByText(/第 2 版/).waitFor();
    await page.getByRole('tab',{name:'版本历史'}).click();
    await page.getByText('步骤 1 附件',{exact:true}).waitFor();
    await page.keyboard.press('Escape');
    await form.waitFor({state:'hidden'});
    await page.locator('.case-grid tbody .el-checkbox').first().click();
    await page.getByRole('button',{name:/批量操作/}).click();
    await page.locator('[role=menuitem][aria-disabled=true]').getByText(/自动执行/).first().waitFor();
    await page.keyboard.press('Escape');
    await button('筛选条件').click();
    await page.getByText('步骤完整性',{exact:true}).click();
    const filtered=page.waitForResponse(r=>r.url().includes('step_gap=incomplete'));
    await page.getByRole('option',{name:'步骤或预期待补充'}).click();
    assert.equal((await (await filtered).json()).total,0);
    await button('重置筛选').click();
    await page.locator('.case-grid').getByText(title).waitFor();
    assert.deepEqual(errors,[]);
    console.log('PASS step paste, upload, preview, copy, reorder, persistence, history and disabled execution');
  } finally {
    if(browser) await browser.close();
    proc.kill();
    if(proc.exitCode===null) await Promise.race([once(proc,'exit'),new Promise(r=>setTimeout(r,1500))]);
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
