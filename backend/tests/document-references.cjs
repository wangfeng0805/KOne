// Exercise the saved decision card and its actual confirmation payload.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440, height:940}});
    const errors = [], posts = [];
    page.setDefaultTimeout(6000);
    page.on('pageerror', e => errors.push(e.message));
    const card = {type:'decision_card', job_id:'one', title:'生成前确认', show_hierarchy:true,
      hierarchy:{product:'企业管理员系统'}, scope_options:['邮件发送'], questions:[],
      meta:{requirement_ids:'#4482', prd_doc:'邮件说明；#4482；产品规格', design_doc:'TASK-11407'}};
    const job = {title:'邮件对接', status:'decision', id:'one', messages:[{role:'bot', cards:[card]}]};
    await page.route('**/*', route => {
      const req = route.request(), p = new URL(req.url()).pathname;
      if (p === '/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root, p === '/' ? 'index.html' : p.slice(8))});
      if (p === '/api/chat/stream') {
        posts.push(req.postDataJSON().card_action);
        return route.fulfill({contentType:'text/event-stream', body:'data: {"type":"done"}\n\n'});
      }
      const data = {'/api/auth/me':{username:'test'}, '/api/libraries':[{id:1}],
        '/api/meta':{case_types:[], stages:[]}, '/api/libraries/1/modules':[],
        '/api/jobs':[job], '/api/jobs/one':job, '/api/cases':{items:[], total:0},
        '/api/integrations/status':{zentao:true, zentao_base_url:'https://zentao.example.org/'}};
      return route.fulfill({json:data[p] || {}});
    });
    await page.addInitScript(() => localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    await page.locator('.job-row').click();
    const panel = page.locator('.decision-card:visible');
    const prd = panel.getByRole('textbox',{name:'PRD 文档',exact:true});
    const design = panel.getByRole('textbox',{name:'研发设计文档',exact:true});
    assert.equal(await prd.inputValue(), '邮件说明\n产品规格');
    assert.equal(await design.inputValue(), '');
    await prd.fill(' 邮件配置 \n邮件配置\n产品说明\n兼容性\n配置变更记录');
    await design.fill('接口说明\nTask ID: 123');
    const confirm = panel.getByRole('button', {name:/确认.*分析测试点/});
    await confirm.click();
    await panel.locator('.doc-error').getByText(/第 2 行/).waitFor();
    assert.equal(posts.length, 0);
    await design.fill('https://zentao.example.org/task-view-11407.html');
    await panel.locator('.doc-error').getByText(/第 1 行/).waitFor();
    const url = 'https://www.yuque.com/example/spec/task-view-123?a=1;b=2';
    await design.fill(url);
    await design.press('End');
    await design.press('Enter');
    await design.pressSequentially('SMTP');
    await panel.locator('.doc-heading').getByText('4 份').waitFor();
    await panel.locator('.doc-heading').getByText('2 份').waitFor();
    if (process.env.KASI_SHOTS) await panel.locator('.dc-documents').screenshot({path:path.join(process.env.KASI_SHOTS,'docs.png')});
    await panel.getByPlaceholder('补充说明或其他要求（选填）').press('Enter');
    assert.equal(posts.length,0);
    await page.locator('.write-confirm:visible').getByText('确认执行').click();
    await panel.getByText('已确认',{exact:true}).waitFor();
    assert.equal(posts.length, 1);
    assert.equal(posts[0].meta.prd_doc,'邮件配置；产品说明；兼容性；配置变更记录');
    assert.equal(posts[0].meta.design_doc,url + '；SMTP');
    assert.equal(posts[0].meta.requirement_ids,'#4482');
    assert.ok(await prd.isDisabled());
    assert.deepEqual(errors, []);
    console.log('Document references passed');
  } finally { await browser.close(); }
})().catch(e => {console.error(e); process.exitCode = 1;});
