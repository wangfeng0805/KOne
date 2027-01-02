'use strict';
const { chromium } = require('playwright');
const { watchNotice } = require('./notice.cjs');
const { existsSync } = require('node:fs');

async function launch(headless) {
  const executablePath = process.env.CHROMIUM_EXECUTABLE;
  const channel = executablePath || existsSync(chromium.executablePath()) ? 'chromium' : 'chrome';
  return chromium.launch({ executablePath, channel, headless });
}

function requireCheck(condition) {
  if (!condition) throw new Error('检查未通过');
}

function trustedURL(value, allowHttp) {
  const url = new URL(value);
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  const internal = /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)\d+(\.\d+){1,2}$/.test(url.hostname);
  requireCheck(!url.username && !url.password && (url.protocol === 'https:' ||
    (url.protocol === 'http:' && (local || (allowHttp && internal)))));
  return url;
}

function checkConfig(c) {
  const url = trustedURL(c.url, c.allowHttp);
  requireCheck(c.authorized === true && !url.search && !url.hash);
  const nonempty = x => typeof x === 'string' && x.trim().length > 0;
  requireCheck([c.account, c.card, c.recipient, c.languageParam,
    ...['account','card','owner','remaining','heading','recipient','save','evidence','notice'].map(k => c.selectors[k]),
    c.request.card, c.request.recipient, c.response.code, c.response.owner, c.response.remaining,
  ].every(nonempty));
  requireCheck(c.account !== c.recipient && Number.isSafeInteger(c.remaining) && c.remaining > 0);
  requireCheck(c.request.card !== c.request.recipient && ['string','number'].includes(typeof c.response.success));
  requireCheck(Array.isArray(c.selectors.mask) && c.selectors.mask.every(nonempty));
  for (const path of [c.api, c.loginApi]) {
    requireCheck(nonempty(path) && path.startsWith('/') && new URL(path, url).pathname === path);
  }
  requireCheck(c.api !== c.loginApi && !c.api.startsWith('//') && !c.loginApi.startsWith('//'));
  const languages = Object.entries(c.languages);
  requireCheck(languages.length && languages.every(([lang, title]) => /^[a-z]{2}(-[A-Za-z]{2,4})?$/.test(lang) && nonempty(title)));
  requireCheck(languages.every(([lang]) => nonempty(c.successNotices?.[lang])));
  requireCheck(c.noticeTimeoutMs === undefined || (Number.isInteger(c.noticeTimeoutMs) &&
    c.noticeTimeoutMs >= 1000 && c.noticeTimeoutMs <= 10000));
  requireCheck(Array.isArray(c.widths) && c.widths.length && c.widths.length * languages.length <= 10);
  requireCheck(c.widths.every(w => Number.isInteger(w) && w >= 320 && w <= 2560));
  return url;
}

function field(object, path) {
  return path.split('.').reduce((value, key) => value && Object.hasOwn(value, key) ? value[key] : undefined, object);
}

function matchesRequest(request, c) {
  if (!/^application\/json\b/i.test(request.headers()['content-type'] || '')) return false;
  const body = request.postDataJSON();
  return body && Object.keys(body).length === 2 && body[c.request.card] === c.card &&
    body[c.request.recipient] === c.recipient;
}

// Keep the live request in the browser's own session. Only project assertions into report.
async function installGuard(context, page, c, gate, report, beforeSave) {
  const origin = new URL(c.url).origin;
  await context.routeWebSocket('**/*', socket => socket.close());
  await context.route('**/*', async route => {
    const req = route.request();
    const url = new URL(req.url());
    const transfer = url.pathname === c.api;
    const login = url.pathname === c.loginApi;
    let accepted = false;
    try {
      requireCheck(origin === url.origin && req.frame() === page.mainFrame());
      if (transfer) {
        requireCheck(!url.search && gate.phase === 'save' && req.method() === 'POST');
        gate.phase = 'closed';
        accepted = true;
        report.request = Boolean(matchesRequest(req, c));
        requireCheck(report.request && await gate.review.evaluate(state => state.confirmed));
        await beforeSave();
      } else if (login) {
        requireCheck(!url.search && gate.phase === 'login' && req.method() === 'POST');
      } else {
        requireCheck(['GET', 'HEAD'].includes(req.method()));
      }
      // Route interception does not run again on an HTTP redirect.
      const response = await route.fetch({ maxRedirects: 0, timeout: 15000 });
      if (transfer) {
        report.http = response.status();
        const json = await response.json().catch(() => null);
        const code = field(json, c.response.code);
        report.code = ['number', 'string'].includes(typeof code) && /^\d{1,6}$/.test(String(code))
          ? String(code) : code === c.response.success ? '匹配' : '不匹配';
        report.business = code === c.response.success;
        report.result = field(json, c.response.owner) === c.recipient &&
          field(json, c.response.remaining) === c.remaining;
      }
      requireCheck(response.status() < 300 || response.status() >= 400);
      const inspect = transfer && report.http === 200 && report.business && report.result;
      if (inspect) report.notice = null;
      const monitor = inspect && await watchNotice(gate.review, c).catch(() => null);
      await route.fulfill({ response });
      if (monitor) report.notice = await monitor.evaluate(s => s.result).catch(() => null);
    } catch {
      await route.abort().catch(() => {});
    } finally {
      if (accepted) gate.done();
    }
  });
}

async function checkPage(page, c, lang, owner) {
  const loc = key => page.locator(c.selectors[key]);
  await loc('heading').waitFor({ state: 'visible' });
  requireCheck(await page.locator('html').getAttribute('lang') === lang);
  for (const [key, value] of Object.entries({
    heading: c.languages[lang], account: c.account, card: c.card,
  })) {
    requireCheck(await loc(key).isVisible() && (await loc(key).innerText()).trim() === value);
  }
  requireCheck(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  requireCheck(await loc('owner').isVisible() && await loc('remaining').isVisible());
  return (await loc('owner').innerText()).trim() === owner &&
    (await loc('remaining').innerText()).trim() === String(c.remaining);
}

async function capture(page, c, report, lang, width, after = false) {
  const s = c.selectors;
  const mask = [s.notice, s.account, s.card, s.owner, s.recipient, 'input,textarea,[contenteditable]', ...s.mask];
  for (const selector of s.mask) requireCheck(await page.locator(selector).count() > 0);
  const region = page.locator(s.evidence);
  const box = await region.boundingBox();
  requireCheck(box && box.width <= width && box.height <= 1600);
  const png = await region.screenshot({
    animations: 'disabled', mask: mask.map(selector => page.locator(selector)), maskColor: '#27364a',
  });
  report.bytes += png.length;
  requireCheck(png.length <= 2 * 1024 ** 2 && report.bytes <= 6 * 1024 ** 2);
  report.shots.push({ lang, width, after, image: png.toString('base64') });
}

// A valid POST alone isn't consent. Observe the user's click on the reviewed
// button, including account and card at click time, before releasing one POST.
function observeSave(page, { selectors, account, card, recipient, remaining }) {
  return page.locator(selectors.save).evaluateHandle((button, expected) => {
    // Validate the selector before authorizing a real write. Toasts may mount later.
    if (document.querySelectorAll(expected.selectors.notice).length > 1) throw new Error();
    const review = { confirmed: false };
    button.addEventListener('click', event => {
      const element = key => document.querySelector(expected.selectors[key]);
      const same = key => element(key)?.innerText.trim() === String(expected[key]);
      review.confirmed = event.isTrusted && same('account') && same('card') && same('remaining') &&
        element('owner')?.innerText.trim() === expected.account && element('recipient')?.value === expected.recipient;
    }, { once: true, capture: true });
    return review;
  }, { selectors, account, card, recipient, remaining });
}

async function execute(browser, c, { handoff, beforeSave = async () => {} }) {
  const url = checkConfig(c);
  const langs = Object.keys(c.languages);
  const context = await browser.newContext({ serviceWorkers: 'block', acceptDownloads: false,
    locale: langs[0], viewport: { width: c.widths[0], height: 900 } });
  context.setDefaultTimeout(10000);
  const gate = { phase: 'login' };
  const submitted = new Promise(resolve => { gate.done = resolve; });
  const report = { ok: false, shots: [], bytes: 0, reason: '登录或测试页检查失败' };
  try {
    const page = await context.newPage();
    await installGuard(context, page, c, gate, report, beforeSave);
    const open = async lang => {
      url.searchParams.set(c.languageParam, lang);
      const response = await page.goto(url.href);
      requireCheck(response?.ok() && page.url() === url.href);
    };
    await open(langs[0]);
    await handoff('login', page);
    await page.locator(c.selectors.account).waitFor({ state: 'visible' });
    gate.phase = 'closed';
    report.reason = '登录账号、卡片、次数、语言或页面布局不符';
    for (const lang of langs) {
      await open(lang);
      for (const width of c.widths) {
        await page.setViewportSize({ width, height: 900 });
        requireCheck(await checkPage(page, c, lang, c.account));
        const recipient = page.locator(c.selectors.recipient);
        await recipient.fill(c.recipient);
        const save = page.locator(c.selectors.save);
        requireCheck(await save.isVisible() && await save.isEnabled() && await recipient.inputValue() === c.recipient);
        await capture(page, c, report, lang, width);
      }
    }
    report.reason = '未完成保存或请求参数不符，禁止自动重试';
    gate.review = await observeSave(page, c);
    gate.phase = 'save';
    await handoff('save', page);
    let timer;
    try {
      await Promise.race([submitted, new Promise(resolve => { timer = setTimeout(resolve, 17000 + (c.noticeTimeoutMs ?? 2000)); })]);
    } finally { clearTimeout(timer); }
    requireCheck(report.http);
    report.reason = '接口状态、业务码或返回值不符合预期';
    requireCheck(report.http === 200 && report.business && report.result);
    report.reason = '转赠接口成功，保存后页面核验未完成，请勿重复提交';
    const lang = langs.at(-1);
    // Navigation may have destroyed the observation context just before commit.
    if (report.notice === null) await page.locator('body').waitFor({ state: 'attached' });
    await open(lang);
    report.readback = await checkPage(page, c, lang, c.recipient);
    await capture(page, c, report, lang, c.widths.at(-1), true);
    if (!report.readback) report.reason = '保存后重新打开页面，持有人或次数回读不符';
    requireCheck(report.readback);
    report.reason = report.notice === false
      ? '接口及回读成功，保存后未显示预期的成功提示，请勿重复提交'
      : '接口及回读成功，未取得本次保存的成功提示证据，请先核查记录，勿重复提交';
    requireCheck(report.notice === true);
    report.ok = true;
    report.reason = '转赠请求、响应、本次保存的成功提示和页面回读均符合预期';
  } catch {
    // Playwright error text can contain credentials, DOM, URLs and account data.
  } finally {
    gate.phase = 'closed';
    await context.close().catch(() => {});
  }
  return report;
}

module.exports = { launch, execute, checkConfig, trustedURL };
if (require.main === module) require('./cli.cjs').main().catch(() => {
  console.error('执行中止，未确认中心记录。请核对配对码、配置、浏览器和批次状态。请勿重复转赠。');
  process.exitCode = 1;
});
