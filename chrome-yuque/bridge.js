// Every injection checks the page and its precise origin, even on shared hosts.
// Keep exactly one listener in this extension's isolated world per workbench.
(async () => {
  if (!KasiWorkbench.isWorkbench()) return false;
  const data = document.documentElement.dataset;
  const handle = {};
  globalThis.kasiqaBridge?.dispose();
  globalThis.kasiqaBridge = handle;
  function dispose() {
    window.removeEventListener('message', receive);
    chrome.storage.onChanged.removeListener(changed);
  }
  handle.dispose = dispose;
  function detach() {
    if (globalThis.kasiqaBridge !== handle) return;
    dispose();
    delete globalThis.kasiqaBridge;
    if (!data.kasiqaYuque) return;
    delete data.kasiqaYuque;
    delete data.kasiqaAuto;
    delete data.kasiqaVersion;
    delete data.kasiqaFiles;
    window.dispatchEvent(new Event('kasiqa-reader-disconnected'));
  }
  async function receive(event) {
    if (event.origin !== location.origin || event.source !== window ||
        event.data?.type !== 'kasiqa-read-yuque') return;
    const {id,url,file,op,transfer,seq,maxBytes} = event.data;
    if (op && op !== 'chunk') return;
    let result;
    try { result = await chrome.runtime.sendMessage({url,file,op,transfer,seq,maxBytes}); }
    catch { result = {error:'语雀助手已断开，请重新连接工作台'}; }
    if (result) window.postMessage({type:'kasiqa-yuque-preview',id,result},location.origin);
  }
  function changed(changes,area) {
    if (area==='local' && changes.trustedOrigins && !changes.trustedOrigins.newValue?.includes(location.origin))
      detach();
  }
  chrome.storage.onChanged.addListener(changed);
  let info;
  try { info = await chrome.runtime.sendMessage({op:'status'}); } catch {}
  if (globalThis.kasiqaBridge !== handle) return false;
  if (!info?.version) { detach(); return false; }
  window.addEventListener('message', receive);
  data.kasiqaYuque = 'ready';
  data.kasiqaAuto = '3';
  data.kasiqaVersion = info.version;
  data.kasiqaFiles = info.files ? 'yes' : 'no';
  window.dispatchEvent(new Event('kasiqa-reader-ready'));
  return true;
})();
