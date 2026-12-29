// Real browser and API, temporary database only.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const { chromium } = require('playwright');
const { once } = require('node:events');

(async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kasi-delivery-'));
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
from app.models.core import Library, Module
from sqlalchemy.orm import Session
with Session(engine) as db:
    db.add(Library(id=1,name='回归用例库'))
    db.flush()
    db.add(Module(id=1,library_id=1,name='订单管理'))
    db.flush()
    db.add(Module(id=2,library_id=1,parent_id=1,name='退款'))
    db.commit()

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

    // Fixture administration is isolated from the three independent browser contexts.
    const login = await page.request.post(origin + '/api/auth/login', {
      data: { username: 'qa_lead', password: 'qa_fixture_123' },
    });
    const { token } = await login.json();
    const authHeaders = { Authorization: 'Bearer ' + token };

    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token)
    const home=page.locator('.ai-native-home')
    const form=home.locator('.ai-native-composer')
    const button=(name,scope=page)=>scope.getByRole('button',{name,exact:true})
    const shot=async name=>{
      if(!process.env.HOME_SHOTS)return
      await page.evaluate(()=>Promise.allSettled(document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).map(a=>a.finished)))
      await page.screenshot({path:path.join(process.env.HOME_SHOTS,name+'.png')})
    }
    const rows=async()=> (await (await page.request.get(origin+'/api/cases?library_id=1',{headers:authHeaders})).json()).total
    await page.goto(origin)
    await button('上传文件',form).waitFor()
    await shot('home')
    const palette = page.getByRole('dialog',{name:'全部功能'})
    const query = palette.getByRole('combobox')
    const cmd=async text=>{
      await page.keyboard.press('Control+k')
      await query.fill(text)
      await query.press('Enter')
      await palette.waitFor({state:'hidden'})
    }
    const pending=async()=>page.locator('.smart-import:visible').getByRole('combobox',{name:/未注明模块/}).waitFor()
    await page.keyboard.press('Meta+k')
    await query.waitFor()
    await query.fill('用例')
    await query.press('ArrowDown')
    assert.equal(await query.getAttribute('aria-activedescendant'),'sc-item-1')
    await query.press('ArrowUp')
    assert.equal(await query.getAttribute('aria-activedescendant'),'sc-item-0')
    await query.fill('导入用例')
    await shot('command')
    await query.press('Escape')
    await palette.waitFor({state:'hidden'})
    await cmd('业务规则')
    await page.locator('.br-view').waitFor()
    await page.locator('.ks-knowledge-menu').getByText('产品知识问答',{exact:true}).click()
    const productDialog=page.getByRole('dialog',{name:'产品知识问答'})
    await productDialog.getByLabel('产品问题').waitFor()
    await page.keyboard.press('Escape')
    await productDialog.waitFor({state:'hidden'})
    await page.locator('.br-view').waitFor()
    await cmd('研发决策驾驶舱')
    await page.getByLabel('团队筛选').waitFor()
    await cmd('AI 效能评估')
    await page.getByLabel('统计周期').waitFor()
    await cmd('用例库')
    await button('从表格导入').waitFor()
    await cmd('导入用例')
    const dialog=page.locator('.smart-import:visible')
    const csv=async name=>dialog.locator('input[type=file]').setInputFiles({
      name:'退款.csv',mimeType:'text/csv',buffer:Buffer.from('用例名称,步骤,预期\n'+name+',提交退款,显示审核中')
    })
    await csv('用例 A'); await pending()
    const choice=dialog.getByRole('combobox',{name:/未注明模块/})
    const firstDir=await choice.locator('option').evaluateAll(rows=>rows.find(r=>Number(r.value)>0)?.value)
    assert.ok(firstDir)
    await choice.selectOption(firstDir)
    await button('确认导入',dialog).click()
    await button('确认执行').click()
    await button('查看导入目录',dialog).click()
    assert.equal(await rows(),1)
    await page.reload()
    await form.waitFor()
    await cmd('导入用例')
    await csv('用例 B'); await pending()
    await shot('suggest')
    await dialog.getByRole('button',{name:/上次导入/}).click()
    await button('取消',dialog).click()
    assert.equal(await rows(),1)
    await cmd('新建用例')
    const more=button('高级设置',page.locator('.case-editor:visible'))
    await more.waitFor()
    await page.keyboard.press('Control+k')
    assert.equal(await palette.count(),0)
    await more.click()
    await page.keyboard.press('Escape')
    await more.waitFor({state:'hidden'})
    await cmd('企业知识中心')
    await page.getByRole('combobox',{name:'按产品筛选知识'}).waitFor()
    await page.getByRole('combobox',{name:'按产品筛选知识'}).press('ArrowDown')
    const product=page.locator('.el-select-dropdown__item:visible').filter({hasText:'订单管理'}).first()
    await product.waitFor()
    const productName=(await product.innerText()).trim()
    await product.click()
    await page.getByRole('combobox',{name:'按模块筛选知识'}).press('ArrowDown')
    await page.locator('.el-select-dropdown__item:visible').filter({hasText:'退款'}).click()
    await button('同目录用例').waitFor()
    await page.reload()
    await form.waitFor()
    await cmd('企业知识中心')
    const filters=page.locator('.knowledge-filters')
    await filters.getByText(productName,{exact:true}).first().waitFor()
    await filters.getByText('退款',{exact:true}).first().waitFor()
    const find=page.locator('.knowledge-form .el-input__inner').first()
    await find.focus()
    await page.locator('.knowledge-form .assist-ghost').waitFor()
    await find.press('Tab')
    assert.equal(await find.inputValue(),'退款 时限')
    await button('同目录用例').click()
    await cmd('新建用例')
    const editor=page.locator('.case-editor:visible')
    await editor.getByText('退款',{exact:true}).first().waitFor()
    await more.click()
    await editor.getByPlaceholder('如 v3.2').fill('V3.5')
    await more.click()
    await editor.getByPlaceholder(/功能点-场景/).fill('核对退款到账时间')
    await editor.getByPlaceholder('标准预期').fill('展示实际到账日期')
    await button('保存',editor).click()
    await button('确认执行').click()
    await button('加入测试计划',editor).waitFor()
    const saved=(await (await page.request.get(origin+'/api/cases?library_id=1',{headers:authHeaders})).json()).items.find(c=>c.title==='核对退款到账时间')
    assert.equal(saved.module_path,'/订单管理/退款')
    assert.equal(saved.version,'V3.5')
    await page.keyboard.press('Escape')
    await editor.waitFor({state:'hidden'})
    await cmd('本地记忆')
    const prefs=page.locator('.local-options:visible')
    await prefs.getByRole('button',{name:'清空本地记忆'}).waitFor()
    await shot('memory')
    await button('清空本地记忆',prefs).click()
    await page.reload()
    await form.waitFor()
    await cmd('企业知识中心')
    assert.equal(await filters.getByText(productName,{exact:true}).count(),0)
    const answer=page.waitForResponse(r=>r.url()===origin+'/api/home/assistant')
    await cmd('我今天有哪些待办？')
    assert.equal((await answer).status(),200)
    await home.locator('.desk-result').waitFor()
    const created=await page.request.post(origin+'/api/users',{headers:authHeaders,
      data:{username:'pm_compact',display_name:'产品演练',role:'member',jobs:['PM'],password:'test_pm_123'}})
    assert.ok(created.ok())
    const pm=await (await page.request.post(origin+'/api/auth/login',{data:{username:'pm_compact',password:'test_pm_123'}})).json()
    const other=await browser.newPage({viewport:{width:390,height:820}})
    other.setDefaultTimeout(8000)
    other.on('pageerror',e=>errors.push(e.message))
    await other.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},pm.token)
    await other.goto(origin)
    await button('全部功能',other).click()
    const menu=other.locator('#sc-list')
    await menu.getByText('新建 PRD',{exact:true}).waitFor()
    assert.equal(await menu.getByText(/导入用例|新建用例|用例库|用例评审|测试计划/).count(),0)
    assert.ok(await other.locator('.sc-dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await menu.getByText('业务规则',{exact:true}).click()
    await other.locator('.br-view').waitFor()
    await button('全部功能',other).click()
    await menu.getByText('新建 PRD',{exact:true}).click()
    await other.getByRole('dialog',{name:'新建 PRD'}).waitFor()
    await other.close()
    assert.deepEqual(errors,[])
    console.log('PASS command search, forms, confirmed import memory, knowledge restoration')
  } finally {
    await browser?.close()
    proc.kill()
    await once(proc,'exit')
    fs.rmSync(tmp,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
