// Exercise the real archive dialog with local Vue/Element Plus and simulated archive endpoints.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');
const file = 'https://www.figma.com/design/ExampleFigma123';
const frame = file + '?node-id=2-35';

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 920 } });
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    let payload;
    const doc = {
      id: 41, library_id: 2, source_type: 'figma', title: '会员卡入口 · 版本 1523',
      url: frame, doc_type: '设计稿', status: 'unverified', char_count: 85, repo: '设计文件',
      body_text: '[打开 Figma 原稿](' + frame + ')\n\n![画板预览](preview.png)',
      local_images: [{ ref: 'preview.png', exists: true }], linked_stories: [],
    };
    const outline = { ...doc, id: 42, title: '会员卡目录 · 版本 1523', url: file,
      body_text: '- [会员卡入口](' + frame + ')', local_images: [] };
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: '<main id="app"></main>' });
      if (url.pathname === '/api/enterprise/archive/41/asset') {
        assert.equal(url.searchParams.get('library_id'), '2');
        assert.equal(url.searchParams.get('ref'), 'preview.png');
        return route.fulfill({ contentType: 'image/png',
          body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64') });
      }
      return route.abort();
    });
    await page.goto('http://fixture.test/');
    for (const file of ['vendor/vue.global.prod.js', 'vendor/index.full.min.js', 'archive-knowledge.js']) {
      await page.addScriptTag({ path: path.join(root, file) });
    }
    await page.addStyleTag({ path: path.join(root, 'vendor/index.css') });
    await page.exposeFunction('archiveApi', (url, options) => {
      if (url.endsWith('/import-links')) {
        payload = options.json;
        const items = [outline, doc].map(d => ({ status: 'ok', action: 'imported', doc_id: d.id,
          source_type: 'figma', title: d.title, warning: d === outline ? '请指定画板链接获取截图' : '',
          char_count: 85, archive_status: 'unverified' }));
        items.push({ status: 'failed', source_type: 'figma', from_story: '6001', input: file + 'X',
          message: 'Figma 读取权限不足' });
        return { items, ok_count: 2, kb_count: 0, failed_count: 1 };
      }
      if (url.endsWith('/search')) return { items: payload ? [outline, doc] : [], total: payload ? 2 : 0 };
      if (url.endsWith('/41?library_id=2')) return doc;
      if (url.endsWith('/42?library_id=2')) return outline;
      return {};
    });
    await page.evaluate(() => void Vue.createApp(ArchiveKnowledge, {
      api: (url,opts) => url.includes('/asset?') ? fetch(url,opts) : window.archiveApi(url,opts), libraryId: 2, canManage: true,
    }).provide('canDownloadOriginal',Vue.ref(true)).use(ElementPlus).mount('#app'));
    await page.getByRole('button', {name: /上传文档.*Figma/}).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByText(/Figma.*待核验/).first().waitFor();
    await dialog.locator('textarea').fill([file, frame, '#6001'].join('\n'));
    await dialog.getByRole('button', {name: '一键拉取并入库'}).click();
    await dialog.getByText('请指定画板链接获取截图', { exact: true }).waitFor();
    assert.match(await dialog.innerText(), /禅道 #6001/);
    assert.deepEqual(payload.urls, [file, frame, '#6001']);
    assert.equal(payload.library_id, 2);
    await dialog.getByRole('button', {name: '查看归档'}).first().click();
    const body = page.locator('.ak-md-view');
    await body.getByRole('link', {name: /会员卡入口/}).waitFor();
    assert.equal(await body.getByRole('link', {name: /会员卡入口/}).getAttribute('href'), frame);
    assert.equal(await body.locator('img').count(), 0);
    await page.keyboard.press('Escape');
    await body.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: doc.title, exact: true }).click();
    await body.locator('img').scrollIntoViewIfNeeded();
    await page.waitForFunction(() => document.querySelector('.ak-md-view img')?.naturalWidth === 1);
    assert.deepEqual(errors, []);
    console.log('figma-archive.cjs PASSED');
  } finally {
    await browser.close();
  }
})();
