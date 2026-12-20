// Only the extension service worker may change trust or register scripts.
const {suggestedOrigin, webOrigin, requiredAccess, pattern} = KasiWorkbench;
const scriptId = 'kasiqa-approved';
async function registerWorkbenches(origins) {
  const matches = [...new Set(origins.map(pattern))];
  const existing = await chrome.scripting.getRegisteredContentScripts({ids:[scriptId]});
  if (!matches.length) {
    if (existing.length) await chrome.scripting.unregisterContentScripts({ids:[scriptId]});
    return;
  }
  const script = {id:scriptId, matches, js:['workbench.js', 'bridge.js'], persistAcrossSessions:true};
  if (existing.length) await chrome.scripting.updateContentScripts([script]);
  else await chrome.scripting.registerContentScripts([script]);
}

async function attachOpenTabs(origin) {
  const tabs = await chrome.tabs.query({url:pattern(origin)});
  const attached = await Promise.all(tabs.filter(t=>webOrigin(t.url)===origin).map(async tab => {
    try {
      const [frame] = await chrome.scripting.executeScript({
        target:{tabId:tab.id}, files:['workbench.js','bridge.js']
      });
      return frame?.result ? tab.id : null;
    } catch { return null; } // A closed or navigating tab may disappear during setup.
  }));
  return attached.filter(id=>id!=null);
}

async function restoreWorkbenches(install=false) {
  const {trustedOrigins=[],fileOrigins=[]} = await chrome.storage.local.get(['trustedOrigins','fileOrigins']);
  const trusted = [];
  for (const origin of trustedOrigins) {
    if (origin && webOrigin(origin)===origin && await chrome.permissions.contains(requiredAccess(origin)))
      trusted.push(origin);
  }
  if (trusted.length!==trustedOrigins.length || fileOrigins.length)
    await chrome.storage.local.set({trustedOrigins:trusted,fileOrigins:[]});
  await registerWorkbenches(trusted);
  await Promise.all(trusted.map(attachOpenTabs));
  if (!install) return;
  const origin = await suggestedOrigin();
  if (origin && !trusted.includes(origin))
    await chrome.tabs.create({url:chrome.runtime.getURL('popup.html?setup=1')});
}

async function configureWorkbench({origin,connect,setup}) {
  if (!origin || origin!==webOrigin(origin) || (setup && origin!==await suggestedOrigin()))
    throw new Error('工作台地址无效');
  if (connect && !await chrome.permissions.contains(requiredAccess(origin)))
    throw new Error('Chrome 未授予所需权限，请重新授权');
  const {trustedOrigins=[]} = await chrome.storage.local.get(['trustedOrigins']);
  const trusted = trustedOrigins.filter(o=>o!==origin);
  if (connect) trusted.push(origin);
  await registerWorkbenches(trusted);
  await chrome.storage.local.set({trustedOrigins:trusted,fileOrigins:[]});
  if (!connect && !trusted.some(o=>pattern(o)===pattern(origin)))
    await chrome.permissions.remove(requiredAccess(origin)).catch(()=>{});
  if (!connect) return {};
  const ids = await attachOpenTabs(origin);
  // No matching workbench left open. Open a new tab only on explicit approval.
  if (!ids.length && setup) {
    const tab = await chrome.tabs.create({url:origin+'/'});
    return {tabId:tab.id};
  }
  return {tabId:ids[0]};
}

function listenForSetup() {
  // Serialise setup and permission changes, including revocation through Chrome.
  let changes = Promise.resolve();
  function schedule(action) {
    const task = changes.then(action);
    changes = task.catch(e=>console.warn('KasiQA 工作台连接失败', e.message));
    return task;
  }
  chrome.runtime.onInstalled.addListener(({reason})=>{
    schedule(()=>restoreWorkbenches(reason==='install' || reason==='update'));
  });
  chrome.runtime.onStartup.addListener(()=>schedule(()=>restoreWorkbenches()));
  chrome.permissions.onRemoved.addListener(()=>schedule(()=>restoreWorkbenches()));
  chrome.runtime.onMessage.addListener((request,sender,reply)=>{
    if (request?.op!=='configure' || sender.id!==chrome.runtime.id ||
        sender.url?.split('?')[0]!==chrome.runtime.getURL('popup.html')) return;
    schedule(()=>configureWorkbench(request)).then(reply, e=>reply({error:e.message}));
    return true;
  });
}

listenForSetup();
