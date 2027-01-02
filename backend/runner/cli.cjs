'use strict';
const { parseArgs } = require('node:util');
const { readFileSync } = require('node:fs');
const { Writable } = require('node:stream');
const { createInterface } = require('node:readline');
const { launch, execute, checkConfig, trustedURL } = require('./transfer.cjs');

function ask(message, { secret, signal } = {}) {
  if (!process.stdin.isTTY) throw new Error('需要交互终端');
  signal?.throwIfAborted();
  const muted = new Writable({ write(_chunk, _encoding, done) { done(); } });
  const rl = createInterface({ input: process.stdin, output: secret ? muted : process.stdout, terminal: true });
  if (secret) process.stdout.write(message);
  return new Promise((resolve, reject) => {
    const stop = () => rl.close();
    signal?.addEventListener('abort', stop, { once: true });
    rl.once('SIGINT', stop);
    rl.once('close', () => {
      signal?.removeEventListener('abort', stop);
      reject(new Error('操作取消'));
    });
    rl.question(secret ? '' : message, answer => {
      if (secret) process.stdout.write('\n');
      resolve(answer.trim());
      rl.close();
    });
  });
}

function matchesClaim(c, claim) {
  return Number.isSafeInteger(c.caseId) && c.caseId > 0 && c.caseId === claim.case_id &&
    typeof c.version === 'string' && !!c.version.trim() && c.version === claim.version &&
    typeof c.environment === 'string' && !!c.environment.trim() && c.environment === claim.environment;
}

async function pair(url, mode) {
  if (url.href !== url.origin + '/') throw new Error('中心地址格式错误');
  let token;
  const state = { cancelled: false };
  async function post(action, data) {
    if (state.cancelled) throw new Error('会话已停止');
    const headers = { 'Content-Type': 'application/json' };
    if (token) headers.Authorization = 'Bearer ' + token;
    try {
      const res = await fetch(url.origin + '/api/execution/runner/' + action, {
        method: 'POST', headers, redirect: 'error', body: JSON.stringify(data), signal: AbortSignal.timeout(15000),
      });
      if (!res.ok) throw new Error();
      const result = await res.json();
      if (action === 'event' && result.ok !== true) throw new Error();
      return result;
    } catch {
      state.cancelled = true;
      throw new Error('中心未确认');
    }
  }
  const code = process.env.KONE_PAIR_CODE || await ask('请输入一次性配对码（不回显）', { secret: true });
  delete process.env.KONE_PAIR_CODE;
  const claim = await post('claim', { code, mode });
  token = claim.token;
  if (!token || typeof token !== 'string') throw new Error('配对失败');
  state.event = (event, data = {}) => post('event', { event, ...data });
  state.claim = claim;
  return state;
}

function evidence(report, label) {
  const readback = report.readback ? '重新加载后持有人与剩余次数已核对' : '重新加载后持有人或剩余次数不符';
  const notice = report.notice === true ? '本次保存的成功提示匹配'
    : report.notice === false ? '未显示预期的成功提示' : '成功提示取证中断';
  const items = (report.shots || []).map(({ lang, width, image, after }) => ({
    kind: 'page', title: label + ' · ' + lang + ' · ' + width + ' px',
    detail: after ? notice + '，' + readback : '已核对语言、标题、布局、测试卡和转赠表单',
    ok: !after || (report.readback && report.notice === true), png: image,
    ...(after ? { notice: report.notice ?? null, readback: report.readback } : {}),
  }));
  const check = value => value ? '匹配' : '未匹配';
  if (report.http) items.push({
    kind: 'api', title: label + ' · 转赠接口',
    ok: report.request && report.http === 200 && report.business && report.result,
    detail: 'POST 卡号和受赠人' + check(report.request) + '，HTTP ' + report.http +
      '（预期 200），业务码 ' + report.code + '（' + check(report.business) + '），返回持有人与次数' + check(report.result),
  });
  return items;
}

function finishResult(report, label) {
  const items = evidence(report, label);
  const failed = report.http && report.shots.length && items.some(item =>
    !item.ok && (item.kind === 'api' || item.readback === false || item.notice === false));
  const passed = report.ok && report.notice === true && report.readback === true;
  const outcome = passed ? 'passed' : failed ? 'failed' : 'blocked';
  return { outcome, actual: label + ' · ' + report.reason, evidence: items };
}

async function run(config, demo, center) {
  const label = demo ? '本机模拟' : '测试环境实测';
  const event = center?.event || (async () => {});
  const heartbeat = () => event('heartbeat');
  let report = { reason: '用例、版本或环境与本机授权不一致' };
  const shutdown = new AbortController();
  const handoff = async (step, page) => {
    const message = step === 'login' ? '请在浏览器登录指定测试账号，完成后回车' :
      '请核对测试卡、受赠人和剩余次数，亲自点击一次保存，保持页面可见，待提示出现或观察期结束后回车。请勿重试';
    await event('pause', { message: demo ? '模拟' + (step === 'login' ? '登录' : '人工保存') : message });
    if (demo) await demo.handoff(step, page);
    else await ask(message + '（Ctrl+C 中止）', { signal: shutdown.signal });
    await event('resume', { message: label + '继续核验' });
  };
  if (demo || matchesClaim(config, center.claim)) {
    let browser, timer;
    try {
      report.reason = '未确认授权或无法启动浏览器';
      if (!demo) {
        console.log('请确认已获授权，测试环境 %s，版本 %s，用例 #%d，站点 %s',
          config.environment, config.version, config.caseId, new URL(config.url).origin);
        if (await ask('仅限隔离测试数据。输入 TEST 允许打开页面并上传遮挡后的证据 ') !== 'TEST') throw new Error();
      }
      await heartbeat();
      browser = await launch(Boolean(demo));
      if (!demo) timer = setInterval(() => heartbeat().catch(() => {
        shutdown.abort();
        browser.close().catch(() => {});
      }), 20000);
      report = await execute(browser, config, { handoff, beforeSave: heartbeat });
    } catch {
      // Keep potentially sensitive launch and session exceptions off the console.
    } finally {
      clearInterval(timer);
      await browser?.close().catch(() => {});
    }
  }
  const result = finishResult(report, label);
  await event('finish', result);
  console.log('%s · %s · %d 张截图', result.outcome, result.actual, report.shots?.length || 0);
  if (!report.ok) process.exitCode = 1;
}

async function main() {
  const { values: options } = parseArgs({ options: {
    demo: { type: 'boolean' }, center: { type: 'string' }, config: { type: 'string' },
    'allow-http': { type: 'boolean' },
  } });
  if (!!options.demo === !!options.config || (!options.demo && !options.center)) {
    console.error('用法 node backend/runner/transfer.cjs --demo [--center URL] 或 --config FILE --center URL');
    process.exitCode = 1;
    return;
  }
  const demo = options.demo ? await require('./simulation.cjs').simulation() : null;
  try {
    const config = demo?.config || JSON.parse(readFileSync(options.config, 'utf8'));
    config.allowHttp = options['allow-http'] === true;
    checkConfig(config);
    const center = options.center && await pair(trustedURL(options.center, config.allowHttp), demo ? 'simulation' : 'live');
    await run(config, demo, center);
  } finally {
    demo?.close();
  }
}

module.exports = { main, matchesClaim, finishResult };
