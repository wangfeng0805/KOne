// Run only against a child process using the application's temporary test database.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const path = require('node:path');

(async()=>{
  const cwd = path.resolve(__dirname,'..');
  const service = spawn(path.join(cwd,'../.venv/bin/python'),['-B','-m','uvicorn','app.main:app','--host','127.0.0.1','--port','0'],
    {cwd,env:{...process.env,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'admin',KASIQA_TEST_PASSWORD:'rules-only-test'}});
  let browser, page;
  try {
    const url = await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(new Error('temporary API startup timeout')),30000);
      let log='';
      service.stderr.on('data',chunk=>{
        log+=chunk;
        const match=log.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
        if(match){clearTimeout(timer); resolve(match[1]);}
      });
      service.on('exit',()=>{clearTimeout(timer); reject(new Error(log))});
      service.on('error',reject);
    });
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    page=await browser.newPage({viewport:{width:1380,height:820}});
    page.setDefaultTimeout(6000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*', route=>new URL(route.request().url()).origin===url ? route.continue() : route.abort());
    await page.goto(url);
    await page.getByPlaceholder('用户名').fill('admin');
    await page.getByPlaceholder('密码',{exact:true}).fill('rules-only-test');
    await page.getByPlaceholder('密码',{exact:true}).press('Enter');
    await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click();
    if(await page.getByRole('dialog',{name:'产品知识问答'}).isVisible()) await page.keyboard.press('Escape');
    const menu=page.locator('.ks-knowledge-menu');
    await menu.getByRole('button',{name:'业务规则'}).click();
    const view=page.locator('.br-view');
    const click=async name=>page.getByRole('button',{name,exact:true}).click();
    await click('新建规则');
    const dialog=page.locator('.br-modal:visible');
    await dialog.getByLabel('规则编号').fill('card-limit');
    await dialog.getByLabel('规则名称').fill('转赠次数');
    await dialog.getByLabel('适用产品').fill('会员卡');
    await page.getByRole('option',{name:'会员卡',exact:true}).click();
    await dialog.getByLabel('规则内容').fill('每张卡最多转赠两次');
    await dialog.getByLabel('规则依据').fill('标准版产品说明第 2 条');
    await dialog.getByLabel('责任人').fill('示例产品组');
    await click('保存草稿');
    await view.getByText('每张卡最多转赠两次').waitFor();
    await click('批准设计');
    await dialog.getByText('允许 PRD 预检和小卡引用').click();
    await dialog.getByText('允许产品助手引用').click();
    await click('确认批准');
    await click('登记上线');
    await dialog.getByLabel('上线凭据').fill('上线记录 #100');
    await click('确认上线');
    await view.getByText('已上线 R1').waitFor();
    await click('核对适用规则');
    await dialog.getByLabel('适用产品').fill('会员卡');
    await page.getByRole('option',{name:'会员卡',exact:true}).click();
    await click('核对范围');
    await dialog.getByText('每张卡最多转赠两次').waitFor();
    await page.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    await click('版本历史');
    await dialog.getByText(/上线记录 #100/).waitFor();
    await dialog.getByText(/已授权预检、小卡及产品助手/).waitFor();
    await page.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    await page.setViewportSize({width:390,height:820});
    assert(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1380,height:820});
    for(const old of ['文档资料','全部知识','测试用例','图片附件','用例管理','小卡助手'])
      assert.equal(await menu.getByRole('button',{name:old,exact:true}).count(),0);
    assert.equal(await menu.locator('.ft-nav').count(),0);
    assert.equal(await page.locator('.ft-aside .ft-nav').isVisible(),false);
    await menu.getByRole('button',{name:'知识检索'}).click();
    await page.locator('.ft-aside .ft-nav').waitFor({state:'visible'});
    assert.equal(await page.locator('.ft-aside .ft-nav button').first().evaluate(el=>getComputedStyle(el).borderTopWidth),'0px');
    await page.locator('.ak-panel').waitFor();
    await menu.getByRole('button',{name:'业务规则'}).click();
    await click('停用');
    await dialog.getByLabel('停用原因').fill('已终止');
    await click('确认停用');
    await view.getByText('已停用',{exact:true}).first().waitFor();
    assert.deepEqual(errors,[]);
    console.log('Business rules: new → approve → release → resolve → history → mobile → documents → retire passed');
  } catch (e) {
    if(page) console.error((await page.locator('body').innerText()).slice(-900));
    throw e;
  } finally {
    await browser?.close();
    service.kill('SIGTERM');
  }
})().catch(e=>{console.error(e);process.exitCode=1});
