'use strict';
// Offline subprocess entry point. There is deliberately no pairing or site input.
const { launch, execute } = require('./transfer.cjs');
const { simulation } = require('./simulation.cjs');
const { finishResult } = require('./cli.cjs');

async function main(args) {
  if (args.length && (args.length !== 1 || args[0] !== '--fail')) throw new Error();
  const demo = await simulation(args.length ? { code: 410 } : {});
  let browser;
  try {
    browser = await launch(true);
    const report = await execute(browser, demo.config, { handoff: demo.handoff });
    console.log(JSON.stringify(finishResult(report, '本机模拟')));
  } finally {
    demo.close();
    await browser?.close();
  }
}

main(process.argv.slice(2)).catch(() => {
  console.error('离线模拟启动失败，请检查参数、Playwright 和 Chromium。');
  process.exitCode = 1;
});
