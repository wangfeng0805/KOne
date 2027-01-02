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
    const upload=(name,content)=>form.locator('input[type=file]').setInputFiles({name,mimeType:'text/plain',buffer:Buffer.from(content)})
    const input=form.locator('textarea')
    const rows=async()=> (await (await page.request.get(origin+'/api/cases?library_id=1',{headers:authHeaders})).json()).total
    const drawer=page.locator('.hc-panel:visible')
    const shortcuts=[]
    page.on('request',r=>{
      const url=new URL(r.url())
      if(url.pathname==='/api/home/items' && r.method()==='GET')shortcuts.push(url.searchParams.get('shortcut'))
    })
    const fileCard=home.locator('.hc-result')
    const rail=page.locator('.hcx-rail')
    const detail=page.locator('.hcx-dialog:visible')
    const refund=rail.locator('.hcx-task').filter({hasText:'退款.txt'}).first()
    const imported=rail.locator('.hcx-task').filter({hasText:'离线用例.csv'})
    const pinned=rail.locator('.hcx-row.pinned').filter({hasText:'离线用例.csv'})
    const preview=async (row,kind)=>{
      await row.click()
      const meta=detail.locator('.hcx-preview .hcx-meta').first()
      await meta.filter({hasText:kind}).waitFor()
      assert.match(await meta.innerText(),/\b(?:[01]\d|2[0-3]):[0-5]\d\b/,'详情应显示时分')
    }
    const closeDetail=async()=>{
      await page.keyboard.press('Escape')
      await detail.waitFor({state:'hidden'})
    }
    await page.goto(origin)
    await button('上传文件',form).waitFor()
    const initialHint=await input.getAttribute('placeholder')
    await shot('home')
    await input.fill('帮我解析这份 PROD 文档')
    await input.press('Enter')
    await form.getByText('请上传文档，或直接拖入这里').waitFor()
    await button('新对话',form).click()
    await input.fill('退款时怎样计算已退金额？')
    await button('常用提问',form).click()
    await button('收藏当前提问',drawer).click()
    await button('关闭',drawer).click()
    await input.fill('')
    await button('常用提问',form).click()
    await drawer.getByText('退款时怎样计算已退金额？',{exact:true}).first().click()
    assert.equal(await input.inputValue(),'退款时怎样计算已退金额？')
    await input.fill('')
    await button('技能',form).click()
    await button('新建 Skill',drawer).click()
    await drawer.getByLabel('技能名称').fill('退款检查')
    await drawer.getByLabel('处理方式').selectOption('prd')
    await drawer.getByLabel('技能指令').fill('只看异常')
    await button('保存技能',drawer).click()
    await drawer.getByText('退款检查',{exact:true}).waitFor()
    await page.reload()
    await button('技能',form).click()
    await shot('skills')
    await drawer.getByText('退款检查',{exact:true}).click()
    assert.ok(shortcuts.includes('skill') && shortcuts.includes('prompt'))
    assert.ok(shortcuts.every(kind=>kind==='prompt'||kind==='skill'),'常用提问和技能不应读取历史列表')
    assert.match(await input.getAttribute('placeholder'),/可补充分析要求/)
    const analysis=page.waitForRequest(r=>r.url().endsWith('/home/documents/analyze'))
    await upload('退款.txt','# 退款查询\n退款金额为零时，展示未退款。\n异常：超时不重复提交')
    await analysis
    await fileCard.getByText('只看异常',{exact:true}).waitFor()
    assert.match(await input.getAttribute('placeholder'),/继续追问这份文档/)
    await fileCard.getByText(/超时不重复提交/).first().waitFor()
    await home.locator('.hc-question').first().waitFor()
    await shot('prd')
    await home.locator('.hc-question').first().getByRole('button').first().click()
    await button('确认并继续',home).click()
    await fileCard.getByText(/已确认/).first().waitFor()
    await button('新对话',form).click()
    assert.equal(await input.getAttribute('placeholder'),initialHint)
    await upload('汇总.txt','字段A 和 字段B')
    await button('设计文档',home.locator('.hc-clarify')).click()
    await fileCard.getByText(/字段A/).first().waitFor()
    // Preview another document while the current temporary file still belongs to the composer.
    await preview(refund,'文档分析')
    await detail.getByText('请先移除临时附件，再切换任务。',{exact:true}).waitFor()
    assert.ok(await button('继续原任务',detail).isDisabled())
    await shot('recent-attachment')
    await closeDetail()
    const attachment=form.getByTitle('移除附件')
    assert.match(await attachment.innerText(),/汇总.txt/)
    await attachment.click()
    await preview(refund,'文档分析')
    assert.ok(await button('继续原任务',detail).isEnabled())
    await button('继续原任务',detail).click()
    await home.locator('.hc-turn').getByText(/超时不重复提交/).first().waitFor()
    await button('新对话',form).click()
    await input.fill('帮我导入离线测试用例')
    await input.press('Enter')
    const dialog=page.getByRole('dialog',{name:'智能导入用例'})
    await dialog.waitFor()
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    await upload('离线用例.csv','用例名称,步骤,预期\n订单退款,点击确认,已退回')
    await dialog.waitFor()
    const skip=button('暂不分模块',dialog)
    await skip.first().waitFor()
    await shot('import')
    await skip.first().click()
    const confirm=button('确认导入',dialog)
    assert.equal(await rows(),0)
    await confirm.click()
    await button('确认执行').click()
    await page.waitForFunction(()=>document.body.innerText.includes('导入完成'))
    await button('完成',dialog).click()
    await dialog.waitFor({state:'hidden'})
    await button('关闭回复卡片',home).click()
    await button('关闭提问卡片',home).click()
    assert.equal(await home.locator('.hc-turn').count(),0)
    assert.equal(await rows(),1)
    await page.reload()
    await rail.locator('.hcx-recent-head').getByText('最长支持一年',{exact:true}).waitFor()
    assert.equal(await button('历史对话',form).count(),0)
    await preview(imported,'导入记录')
    await detail.locator('.hcx-turns summary').click()
    await detail.getByText(/导入完成，新增 1 条/).waitFor()
    await button('置顶',detail).click()
    await pinned.waitFor()
    await page.reload()
    await pinned.waitFor()
    await shot('recent-import')
    await preview(imported,'导入记录')
    await button('取消置顶',detail).click()
    await pinned.waitFor({state:'hidden'})
    await closeDetail()
    await page.reload()
    await imported.waitFor()
    assert.equal(await pinned.count(),0)
    await preview(refund,'文档分析')
    await detail.locator('.hcx-turns summary').click()
    await detail.getByText(/超时不重复提交/).first().waitFor()
    await button('继续原任务',detail).click()
    await home.locator('.hc-turn').getByText(/超时不重复提交/).first().waitFor()
    assert.equal(await rows(),1)
    await button('新对话',form).click()
    await upload('用例.md','| 用例名称 | 步骤 | 预期结果 |\n| --- | --- | --- |\n| 订单明细 | 查看订单 | 显示金额 |')
    await button('预览并导入用例',home).click()
    await dialog.waitFor()
    await button('暂不分模块',dialog).first().click()
    await dialog.getByText('订单明细',{exact:true}).first().waitFor()
    assert.equal(await rows(),1)
    await page.keyboard.press('Escape')
    await page.setViewportSize({width:390,height:844})
    await dialog.waitFor({state:'hidden'})
    assert.equal(await button('历史对话',form).count(),0)
    assert.ok(await home.evaluate(n=>n.scrollWidth<=n.clientWidth+1))
    await shot('mobile')
    // Product permission allows read-only document analysis, with no import action or other user's shortcuts.
    const who=await page.request.post(origin+'/api/users',{headers:authHeaders,
      data:{username:'pm_home',display_name:'产品演练',role:'member',jobs:['PM'],password:'test_pm_123'}})
    assert.ok(who.ok())
    const pm=await (await page.request.post(origin+'/api/auth/login',{
      data:{username:'pm_home',password:'test_pm_123'}})).json()
    const other=await browser.newPage()
    other.setDefaultTimeout(8000)
    other.on('pageerror', e=>errors.push(e.message))
    await other.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},pm.token)
    await other.goto(origin)
    const pmForm=other.locator('.hc-composer')
    await button('技能',pmForm).click()
    assert.equal(await button('历史对话',pmForm).count(),0)
    await other.getByText('暂无个人记录',{exact:true}).waitFor()
    assert.equal(await other.getByText('退款检查',{exact:true}).count(),0)
    await button('关闭',other.locator('.hc-panel')).click()
    await pmForm.locator('input[type=file]').setInputFiles({name:'用例.md',mimeType:'text/plain',
      buffer:Buffer.from('| 用例名称 | 步骤 | 预期结果 |\n| 退款 | 提交 | 已退款 |')})
    await other.locator('.hc-table').waitFor()
    assert.equal(await button('预览并导入用例',other).count(),0)
    await button('新对话',pmForm).click()
    await pmForm.locator('textarea').fill('导入离线用例')
    await pmForm.locator('textarea').press('Enter')
    await other.getByText('导入用例需要测试权限。').waitFor()
    assert.equal(await rows(),1)
    await other.close()
    assert.deepEqual(errors,[])
    console.log('PASS home documents, QA CSV + Markdown import, clarification, skills, recent sidebar, attachment guard, prompts, mobile')
  } finally {
    await browser?.close()
    proc.kill()
    await once(proc,'exit')
    fs.rmSync(tmp,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
