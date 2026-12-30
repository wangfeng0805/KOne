'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { launch, execute, checkConfig } = require('./transfer.cjs');
const { simulation } = require('./simulation.cjs');

let browser;
test.before(async () => { browser = await launch(true); });
test.after(async () => { await browser?.close(); });

async function run(t, changes = {}, override = {}) {
  const site = await simulation(changes);
  t.after(() => site.close());
  const calls = [];
  const config = { ...site.config, ...override };
  const report = await execute(browser, config, {
    async handoff(step, page) {
      calls.push(step);
      if (step === 'login') await page.locator('#login').click();
      else await page.locator('#save').click();
    },
  });
  return { calls, report, site };
}

test('same login through review, localized screenshots, save, captured response and fresh readback', async t => {
  const { calls, report, site } = await run(t);
  assert.deepEqual(calls, ['login', 'save']);
  assert.equal(site.writes, 1);
  assert.equal(report.ok, true);
  assert.equal(report.http, 200);
  assert.equal(report.code, '0');
  assert.equal(report.readback, true);
  assert.doesNotMatch(JSON.stringify(report), /SECRET|SIM-ACCOUNT|SIM-CARD|SIM-RECEIVER/);
  assert.equal(report.shots.length, 5);
  for (const shot of report.shots) {
    assert.match(shot.image, /^iVBOR/);
    assert.ok(Buffer.from(shot.image, 'base64').readUInt32BE(16) <= shot.width);
  }
  assert.equal(browser.contexts().length, 0);
  // Decode a real screenshot in Chromium. Verify that masks were rendered,
  // not just requested through the Playwright options.
  const sample = await browser.newPage();
  t.after(() => sample.close());
  const masked = await sample.evaluate(async base64 => {
    const image = new Image();
    image.src = 'data:image/png;base64,' + base64;
    await image.decode();
    const canvas = document.createElement('canvas');
    canvas.width = image.width;
    canvas.height = image.height;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(image, 0, 0);
    const pixels = ctx.getImageData(0, 0, image.width, image.height).data;
    let count = 0;
    for (let i = 0; i < pixels.length; i += 4)
      if (pixels[i] === 39 && pixels[i + 1] === 54 && pixels[i + 2] === 74) count++;
    return count;
  }, report.shots[0].image);
  assert.ok(masked > 3000);
});

test('mismatched login and wrong card stop before save', async t => {
  for (const override of [{ account: 'other' }, { card: 'other' }]) {
    const { calls, site, report } = await run(t, {}, override);
    assert.equal(report.ok, false);
    assert.deepEqual(calls, ['login']);
    assert.equal(site.writes, 0);
  }
});

test('incorrect request is intercepted, never forwarded', async t => {
  const { report, site } = await run(t, { wrongRecipient: true });
  assert.equal(report.ok, false);
  assert.equal(site.writes, 0);
});

test('HTTP 200 alone cannot pass a business error or stale page', async t => {
  for (const changes of [{ code: '410' }, { stale: true }, { wrongResult: true }]) {
    const { report } = await run(t, changes);
    assert.equal(report.http, 200);
    assert.equal(report.ok, false);
    assert.equal(report.code, changes.code || '0');
    const result = require('./cli.cjs').finishResult(report, '本机模拟');
    assert.equal(result.outcome, 'failed');
    assert.ok(result.evidence.some(item => !item.ok && item.kind === (changes.stale ? 'page' : 'api')));
  }
});

test('insecure origins, authorisation gaps and external API rejected before execution', async t => {
  const site = await simulation();
  t.after(() => site.close());
  for (const override of [
    { authorized: false }, { account: '' }, { url: 'http://example.test' },
    { url: 'https://user:pass@qa.example.test' }, { api: '//other.test/transfer' },
  ]) assert.throws(() => checkConfig({ ...site.config, ...override }));
});

test('bad HTTP and wrong locale never pass', async t => {
  const http = await run(t, { http: 500 });
  assert.equal(http.report.http, 500);
  assert.equal(http.report.ok, false);
  const locale = await run(t, { wrongLanguage: true });
  assert.equal(locale.report.ok, false);
  assert.equal(locale.site.writes, 0);
});

test('revoked central permission prevents forwarding a save', async t => {
  const site = await simulation();
  t.after(() => site.close());
  const report = await execute(browser, site.config, {
    handoff: site.handoff,
    beforeSave: async () => { throw new Error('SIM-SECRET'); },
  });
  assert.equal(site.writes, 0);
  assert.equal(report.ok, false);
  assert.doesNotMatch(JSON.stringify(report), /SECRET/);
});

test('page script cannot submit on behalf of a human or change the account before saving', async t => {
  for (const action of ['script', 'account']) {
    const site = await simulation();
    t.after(() => site.close());
    const report = await execute(browser, site.config, {
      async handoff(step, page) {
        if (step === 'login') return site.handoff(step, page);
        if (action === 'script') return page.locator('#save').evaluate(button => button.click());
        await page.locator('#account').evaluate(element => { element.textContent = 'different'; });
        await page.locator('#save').click();
      },
    });
    assert.equal(site.writes, 0);
    assert.equal(report.ok, false);
  }
});

test('missing privacy mask blocks upload and save', async t => {
  const config = require('./transfer.example.json');
  const { report, site } = await run(t, {}, { selectors: { ...config.selectors, mask: ['#missing'] } });
  assert.equal(report.shots.length, 0);
  assert.equal(site.writes, 0);
});

test('plain HTTP outside loopback requires opt-in and a private address', () => {
  const config = { ...require('./transfer.example.json'), authorized: true, url: 'http://192.168.10.20' };
  assert.throws(() => checkConfig(config));
  assert.doesNotThrow(() => checkConfig({ ...config, allowHttp: true }));
  assert.throws(() => checkConfig({ ...config, allowHttp: true, url: 'http://8.8.8.8' }));
});

test('a second save is never forwarded, even after an HTTP failure', async t => {
  for (const http of [200, 500]) {
    const site = await simulation({ http });
    t.after(() => site.close());
    const report = await execute(browser, site.config, {
      async handoff(step, page) {
        if (step === 'login') return site.handoff(step, page);
        const response = page.waitForResponse(res => new URL(res.url()).pathname === site.config.api);
        await page.locator('#save').click();
        await response;
        const refused = page.waitForEvent('requestfailed');
        await page.locator('#save').click();
        await refused;
      },
    });
    assert.equal(site.writes, 1);
    assert.equal(report.http, http);
    assert.equal(report.ok, http === 200);
  }
});
