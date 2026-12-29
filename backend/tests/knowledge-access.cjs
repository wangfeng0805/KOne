// Run the real component against synthetic options, with no customer data or network access.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const root = path.resolve(__dirname, '../../frontend');
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
  try {
    const page = await browser.newPage({viewport:{width:1024,height:780}});
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.setContent('<main id="app"></main>');
    await page.addStyleTag({path:path.join(root,'vendor/index.css')});
    for (const src of ['vendor/vue.global.prod.js','vendor/index.full.min.js','enterprise.js'])
      await page.addScriptTag({path:path.join(root,src)});
    await page.evaluate(() => {
      window.requests = [];
      const api = async (url, cfg) => {
        if (cfg?.method === 'PUT') { requests.push({url, ...cfg.json}); return {}; }
        if (url.includes('/sources')) return {can_manage:true, active:1,
          items:[{id:7,title:'会员转赠',project:'试点',revision:4,allow_ai:true}]};
        if (url.includes('/access')) return {users:[{id:2,username:'qa'}],projects:['试点'],grants:[],
          policies:[{source_id:7,revision:3,allow_cloud:true,summary:'旧版未核准摘要',expected:5,level:'internal',allow_original:true}]};
        throw new Error(url);
      };
      Vue.createApp(EnterpriseKnowledge,{api}).use(ElementPlus).mount('#app');
      window.dispatchEvent(new Event('kone:knowledge-access'));
    });
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('tab',{name:'项目授权'}).waitFor();
    const save = () => dialog.getByRole('button',{name:'保存策略'}).click();
    const choose = async (i, text) => {
      await dialog.locator('.el-tab-pane:visible .el-select').nth(i).click();
      await page.locator('.el-select-dropdown__item:visible').filter({hasText:text}).first().click();
    };
    await choose(0,'qa');
    await choose(1,'试点');
    await dialog.getByText('仅问答',{exact:true}).click();
    await save();
    await dialog.getByRole('tab',{name:'文档密级'}).click();
    await choose(0,'会员转赠');
    await dialog.getByText(/文档已换版/).waitFor();
    assert.equal(await dialog.locator('textarea').inputValue(),'');
    assert.ok(!await dialog.getByRole('checkbox',{name:/云端/}).isChecked());
    assert.ok(await dialog.getByRole('radio',{name:'公开'}).isDisabled());
    await dialog.getByText('机密',{exact:true}).click();
    assert.ok(await dialog.getByRole('checkbox',{name:/云端/}).isDisabled());
    await save();
    const [grant, doc] = await page.evaluate(() => requests);
    assert.deepEqual(grant, {url:'/api/enterprise/access/grant',library_id:1,user_id:2,project:'试点',access:'answer',
      revision:0,confidential:false});
    assert.deepEqual(doc,{url:'/api/enterprise/access/document',library_id:1,source_id:7,expected:5,revision:4,
      level:'confidential',allow_original:true,allow_cloud:false,summary:''});
    assert.deepEqual(errors,[]);
    console.log('Knowledge access UI passed');
  } finally { await browser.close(); }
})().catch(e => {console.error(e);process.exitCode=1;});
