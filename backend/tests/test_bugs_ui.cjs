// Local-only BugIntake contract and keyboard smoke check.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const ui = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({headless: true, channel: 'chromium',
    executablePath: process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport: {width: 392, height: 810}});
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.setContent('<div id="app"><bug-intake ref="intake" :api="api" :library-id="1" project="A" @start="start"></bug-intake></div>');
    for (const file of ['vendor/index.css', 'bugs.css']) {
      await page.addStyleTag({path: path.join(ui, file)});
    }
    for (const file of ['vendor/vue.global.prod.js', 'vendor/index.full.min.js', 'bugs.js']) {
      await page.addScriptTag({path: path.join(ui, file)});
    }
    await page.evaluate(() => {
      window.calls = [];
      const item = {id: 23, revision: 1, title: '重试验证', steps: [], projects: ['A'], tags: []};
      window.host = Vue.createApp({
        components: {BugIntake},
        methods: {
          start(payload) { window.started = payload; },
          async api(path, {json}) {
            window.calls.push({path, json: JSON.parse(JSON.stringify(json))});
            if (path === '/api/bugs/preview') return {
              bug_id: 7, url: 'https://example.test/bug-view-7.html', warning: '请手工核对',
              facts: {title: '重复退款', steps: '双击', actual: '多次退款', expected: '', story_id: '', version: ''},
              linked: [], files: [{file_id: 5, name: '报告.txt', bytes: 22, size: '22 B'}]
            };
            if (path === '/api/bugs/compare') return {items: [item]};
            if (path === '/api/bugs/link') return {...item, tags: ['线上漏测'], revision: 2};
            if (path === '/api/bugs/source') return {bug_id: 7, attachment_ids:[87], message:'核对预期'};
            throw new Error(path);
          }
        }
      }).use(ElementPlus).mount('#app');
    });
    const button = name => page.getByRole('button', {name, exact: true});
    assert.equal(await button('Bug 转回归用例').count(), 0);
    await page.evaluate(() => window.host.$refs.intake.open());
    const url = page.getByLabel('禅道 Bug 链接');
    await url.fill('https://example.test/bug-view-7.html');
    await url.press('Enter');
    await page.getByText('请手工核对').waitFor();
    assert.equal(await button('生成回归测试点').isEnabled(), false);
    await page.getByText(/供人工回溯/).waitFor();
    await page.getByPlaceholder('核对修复后的正确行为').fill('预期结果：多次退款。');
    assert.equal(await button('生成回归测试点').isEnabled(), false);
    await page.getByPlaceholder('核对修复后的正确行为').fill('只退一次');
    assert.deepEqual(await page.evaluate(() => window.calls.map(c => c.path)), ['/api/bugs/preview']);
    const number = page.getByLabel('用例编号');
    await number.fill('0');
    await number.press('Enter');
    assert.equal(await page.evaluate(() => window.calls.length), 1);
    await number.fill('23');
    await number.press('Enter');
    await page.getByText(/重试验证/).waitFor();
    assert.equal(await page.evaluate(() => window.calls[1].json.case_id), 23);
    await button('查找相似用例').click();
    await page.getByText(/重试验证/).click();
    await button('关联回归').click();
    await button('确认关联').click();
    await page.getByText('已关联 1 条用例').waitFor();
    await page.getByPlaceholder('例如连续提交导致重复退款').press('Enter');
    await button('确认并分析').waitFor();
    assert.equal(await page.evaluate(() => window.calls.length), 4);
    await button('确认并分析').click();
    await page.waitForFunction(() => window.started);
    const out = await page.evaluate(() => ({calls: window.calls, start: window.started}));
    assert.deepEqual(out.calls.map(c=>c.path), ['/api/bugs/preview','/api/bugs/compare','/api/bugs/compare','/api/bugs/link','/api/bugs/source']);
    assert.equal(out.calls[3].json.revision, 1);
    assert.deepEqual(out.calls.at(-1).json.files, []);
    assert.equal(out.calls.at(-1).json.project, 'A');
    assert.equal(out.start.bug_id, 7);
    assert.deepEqual(errors, []);
    console.log('Bug intake UI passed');
  } finally {
    await browser.close();
  }
})().catch(e => {console.error(e); process.exitCode = 1;});

