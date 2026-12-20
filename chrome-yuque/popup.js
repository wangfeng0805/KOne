const get = id => document.getElementById(id);
const setup = location.search === '?setup=1';
const {suggestedOrigin, webOrigin, requiredAccess, isWorkbench} = KasiWorkbench;
const statusLine = get('status');
let origin, targetTab;
get('version').textContent = 'v' + chrome.runtime.getManifest().version;

function showStatus(text, error=false) {
  statusLine.textContent = text;
  statusLine.classList.toggle('error', error);
}
function render(approved) {
  get('heading').textContent = approved ? '已授权的工作台' : '已识别 KasiQA 工作台';
  get('origin').textContent = origin;
  get('origin').hidden = false;
  get('connect').textContent = approved ? '更新授权并连接' : '授权并连接';
  get('remove').hidden = !approved;
}
async function init() {
  if (setup) {
    origin = await suggestedOrigin();
  } else {
    const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
    if (webOrigin(tab?.url)) {
      const [frame] = await chrome.scripting.executeScript({target:{tabId:tab.id},func:isWorkbench});
      if (frame?.result) origin = webOrigin(tab.url);
    }
  }
  if (!origin) throw new Error('未识别工作台');
  const {trustedOrigins=[]} = await chrome.storage.local.get(['trustedOrigins']);
  const approved = trustedOrigins.includes(origin);
  render(approved);
  get('connect').disabled = false;
}
init().catch(()=>{
  get('heading').textContent = '请先打开 KasiQA 工作台';
  get('hint').textContent = '切换到工作台标签页，再点击语雀助手图标即可识别地址。';
  get('connect').hidden = true;
});

async function update(connect) {
  if (!origin) return;
  get('connect').disabled = get('remove').disabled = true;
  get('return').hidden = true;
  showStatus('');
  try {
    // Request permission directly in the user gesture, before any async lookup.
    if (connect && !await chrome.permissions.request(requiredAccess(origin)))
      throw new Error('未获授权，请核对工作台地址后重试。');
    const result = await chrome.runtime.sendMessage({op:'configure',origin,connect,setup});
    if (!result || result.error) throw new Error(result?.error || '连接失败，请重试');
    render(connect);
    if (!connect) return showStatus('已撤销，当前工作台已断开。');
    targetTab = result.tabId;
    get('return').hidden = !setup || targetTab==null;
    showStatus('已授权，正在连接工作台…');
    if (targetTab!=null) {
      for (let n=0; n<15; n++) {
        const [frame] = await chrome.scripting.executeScript({
          target:{tabId:targetTab},func:()=>document.documentElement.dataset.kasiqaConnection
        }).catch(()=>[]);
        if (frame?.result==='connected')
          return showStatus('已连接，可读取正文和附件清单。');
        if (frame?.result==='login') return showStatus('已授权，登录工作台后会自动连接。');
        await new Promise(r=>setTimeout(r,160));
      }
    }
    showStatus('已授权，请在工作台查看连接状态。');
  } catch(e) { showStatus(e.message,true); }
  finally { get('connect').disabled = get('remove').disabled = false; }
}
get('connect').onclick = ()=>update(true);
get('remove').onclick = ()=>update(false);
get('return').onclick = async ()=>{
  const tab = await chrome.tabs.get(targetTab).catch(()=>null);
  if (webOrigin(tab?.url)===origin) {
    await chrome.tabs.update(targetTab,{active:true});
    await chrome.windows.update(tab.windowId,{focused:true});
  } else await chrome.tabs.create({url:origin+'/'});
  window.close();
};
