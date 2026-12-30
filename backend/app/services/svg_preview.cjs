// One isolated, offline Chrome process per image. No profile, links or document HTML from callers.
const { chromium } = require('playwright');

// Playwright's process-exit handler kills its detached Chrome process group and removes the profile.
setTimeout(() => process.exit(2), 12000).unref();

async function main() {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    if (size > 2 * 1024 ** 2) return process.exitCode = 4;
    chunks.push(chunk);
  }
  const browser = await chromium.launch({
    channel: 'chrome', headless: true, chromiumSandbox: true, timeout: 6000,
    args: ['--disable-background-networking', '--disable-component-update', '--host-resolver-rules=MAP * ~NOTFOUND'],
  });
  try {
    const context = await browser.newContext({
      offline: true, javaScriptEnabled: false, serviceWorkers: 'block', acceptDownloads: false,
      viewport: {width: 2048, height: 2048},
    });
    await context.route('**/*', route => route.abort());
    const page = await context.newPage();
    await page.setContent('<!doctype html><meta http-equiv="Content-Security-Policy" ' +
      'content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; font-src data:">' +
      '<body style="margin:0"><img width="1" height="1" style="display:block">');

    // Only the trusted sizing function runs via DevTools. Image mode preserves Mermaid's
    // foreignObject labels but never navigates to, inserts or executes the SVG as a document.
    const clip = await page.evaluate(async base64 => {
      const img = document.querySelector('img');
      img.src = 'data:image/svg+xml;base64,' + base64;
      try { await img.decode(); } catch { return null; }
      const {naturalWidth: w, naturalHeight: h} = img;
      if (!w || !h) return null;
      const scale = Math.min(1, 2048 / Math.max(w, h));
      img.width = Math.max(1, Math.round(w * scale));
      img.height = Math.max(1, Math.round(h * scale));
      return {x: 0, y: 0, width: img.width, height: img.height};
    }, Buffer.concat(chunks).toString('base64'));
    if (!clip) return process.exitCode = 4;
    const png = await page.screenshot({type: 'png', clip, timeout: 3000});
    process.stdout.write(png);
  } finally {
    await browser.close();
  }
}
main().catch(() => { process.exitCode = 2; });
