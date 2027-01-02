// Exercise the saved decision card manual PRD / design document upload and confirmation payload.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440, height:940}});
    const errors = [], posts = [], uploads = [];
    let nextId = 500;
    page.setDefaultTimeout(6000);
    page.on('pageerror', e => errors.push(e.message));
    const card = {type:'decision_card', job_id:'one', title:'生成前确认', show_hierarchy:true,
      hierarchy:{product:'企业管理员系统'}, scope_options:['邮件发送'], questions:[],
      attachment_ids:[10],
      meta:{requirement_ids:'#4482', version:'202507', prd_doc:'邮件说明；#4482；产品规格', design_doc:'TASK-11407'}};
    const job = {title:'邮件对接', status:'decision', id:'one', messages:[{role:'bot', cards:[card]}]};
    await page.route('**/*', async route => {
      const req = route.request(), p = new URL(req.url()).pathname;
      if (p === '/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root, p === '/' ? 'index.html' : p.slice(8))});
      if (p === '/api/attachments' && req.method() === 'POST') {
        const form = await new Response(req.postDataBuffer(), {headers:{'content-type':req.headers()['content-type']}}).formData();
        const file = form.get('file'), kind = form.get('kind');
        const att = {id:++nextId, filename:file.name, kind};
        uploads.push(att);
        return route.fulfill({json:att});
      }
      if (p === '/api/chat/stream') {
        posts.push(req.postDataJSON());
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
    const prdBox = panel.locator('.doc-upload-box[aria-label="PRD 文档"]');
    const designBox = panel.locator('.doc-upload-box[aria-label="研发设计文档"]');
    await prdBox.getByText('邮件说明').waitFor();
    await prdBox.getByText('产品规格').waitFor();
    await designBox.getByText('暂未上传文档').waitFor();
    assert.equal(await prdBox.locator('textarea').count(), 0);
    assert.equal(await designBox.locator('textarea').count(), 0);
    await prdBox.locator('input[type=file]').setInputFiles([
      {name:'停车场PRD.docx', mimeType:'application/octet-stream', buffer:Buffer.from('prd')},
      {name:'临时草稿.md', mimeType:'text/markdown', buffer:Buffer.from('tmp')},
    ]);
    await prdBox.getByText('停车场PRD.docx').waitFor();
    await prdBox.getByText('临时草稿.md').waitFor();
    await prdBox.locator('.dc-doc-item').filter({hasText:'临时草稿.md'}).getByRole('button', {name:'移除'}).click();
    assert.equal(await prdBox.getByText('临时草稿.md').count(), 0);
    await designBox.locator('input[type=file]').setInputFiles([
      {name:'深富士接口设计.pdf', mimeType:'application/pdf', buffer:Buffer.from('design')},
    ]);
    await designBox.getByText('深富士接口设计.pdf').waitFor();
    await prdBox.locator('.doc-heading').getByText('3 份').waitFor();
    await designBox.locator('.doc-heading').getByText('1 份').waitFor();
    assert.deepEqual(uploads.map(u => [u.kind, u.filename]), [
      ['prd', '停车场PRD.docx'],
      ['prd', '临时草稿.md'],
      ['design', '深富士接口设计.pdf'],
    ]);
    if (process.env.KASI_SHOTS) await panel.locator('.dc-documents').screenshot({path:path.join(process.env.KASI_SHOTS,'docs.png')});
    await panel.getByPlaceholder('补充说明或其他要求（选填）').press('Enter');
    assert.equal(posts.length, 0);
    await page.locator('.write-confirm:visible').getByText('确认执行').click();
    await panel.getByText('已确认',{exact:true}).waitFor();
    assert.equal(posts.length, 1);
    assert.equal(posts[0].card_action.meta.prd_doc, '邮件说明；产品规格；停车场PRD.docx');
    assert.equal(posts[0].card_action.meta.design_doc, '深富士接口设计.pdf');
    assert.equal(posts[0].card_action.meta.requirement_ids, '#4482');
    assert.deepEqual(posts[0].attachment_ids, [10, 501, 503]);
    assert.equal(await prdBox.locator('.dc-doc-upload').count(), 0);
    assert.deepEqual(errors, []);
    console.log('Document upload references passed');
  } finally { await browser.close(); }
})().catch(e => {console.error(e); process.exitCode = 1;});
