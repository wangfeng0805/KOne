// Only rendered document text is returned. Chrome manages its own persistent session.
const { chromium } = require('playwright');
const [profile, link] = process.argv.slice(2);

async function extract(page, url) {
  const target = new URL(url);
  const path = target.pathname.replace(/\/$/, '');
  const valid = u => u.protocol === 'https:' && ['www.yuque.com', 'yuque.com'].includes(u.host)
    && !u.username && !u.password && u.pathname.replace(/\/$/, '') === path;
  if (!valid(target) || !/^\/[\w-]+\/[\w-]+\/[\w-]+$/.test(path)) {
    throw new Error('请粘贴语雀文档详情链接');
  }
  await page.goto(target.origin + path, { waitUntil: 'domcontentloaded', timeout: 25000 });
  const article = page.locator('article.article-content .ne-viewer-body:visible, article .lake-content:visible').first();
  await article.waitFor({ state: 'visible', timeout: 14000 }).catch(() => {});
  if (!valid(new URL(page.url())) || !(await article.isVisible())) {
    throw new Error('未能打开语雀正文，请登录语雀并确认有权查看该文档');
  }
  await page.waitForFunction(el => el.innerText.trim().length > 0,
    await article.elementHandle(), { timeout: 4000 }).catch(() => {});
  const title = await page.locator('.doc-article-title:visible').first().innerText({ timeout: 1000 })
    .catch(() => page.title());
  const text = (await article.innerText()).trim();
  if (!valid(new URL(page.url())) || !text) throw new Error('语雀正文为空或页面已跳转，请重新读取');
  return { title: title.trim() || '语雀文档', text };
}

async function main() {
  const context = await chromium.launchPersistentContext(profile, {
    channel: 'chrome', chromiumSandbox: true, headless: !!link, acceptDownloads: false, timeout: 12000,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  try {
    const page = context.pages()[0] || await context.newPage();
    if (!link) {
      await page.goto('https://www.yuque.com/login', {waitUntil: 'domcontentloaded', timeout: 25000});
      process.stdout.write('ready\n');
      await new Promise(resolve => {
        context.once('close', resolve);
        page.once('close', resolve);
      });
    } else {
      process.stdout.write(JSON.stringify(await extract(page, link)));
    }
  } finally {
    await context.close();
  }
}

if (require.main === module) {
  main().catch(error => {
    const message = /^[\u4e00-\u9fff]/.test(error.message) ? error.message : '语雀浏览器启动或加载失败，请检查 Chrome、网络或登录窗口';
    process.stdout.write(JSON.stringify({error:message}));
    process.exitCode = 1;
  });
}
module.exports = {extract};
