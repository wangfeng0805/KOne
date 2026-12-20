// Used by the setup UI, service worker and isolated workbench bridge.
// Packaged addresses are suggestions only. No site grant is made here.
globalThis.KasiWorkbench = (() => {
  const fileAccess = {
    permissions: ['downloads', 'webRequest'],
    origins: ['https://*.yuque.com/*', 'https://*.yuquecdn.com/*',
              'https://*.nlark.com/*', 'https://*.aliyuncs.com/*']
  };
  function webOrigin(raw) {
    try {
      const u = new URL(raw);
      if (['http:', 'https:'].includes(u.protocol) && !u.username && !u.password) return u.origin;
    } catch {}
    return '';
  }
  async function suggestedOrigin() {
    try {
      const resp = await fetch(chrome.runtime.getURL('workbench.json'));
      const {origin} = await resp.json();
      return webOrigin(origin);
    } catch { return ''; } // A portable source checkout has no download origin.
  }
  function pattern(origin) {
    const u = new URL(origin);
    return u.protocol + '//' + u.hostname + '/*';
  }
  function requiredAccess(origin) {
    return {origins:[pattern(origin)]};
  }

  // This function also runs in an isolated content script. Recognise already-open
  // pages from earlier deployments that predate the explicit marker.
  function isWorkbench() {
    return !!document.querySelector('meta[name="kasiqa-workbench"][content="1"]') ||
      (document.title === 'Kasi QA Agent平台' && !!document.getElementById('app') &&
       Array.from(document.scripts).some(s => s.src && new URL(s.src).pathname === '/static/yuque-reader.js'));
  }

  return {suggestedOrigin, webOrigin, requiredAccess, isWorkbench, pattern, fileAccess};
})();
