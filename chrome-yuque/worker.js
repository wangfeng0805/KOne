if (typeof importScripts === 'function') {
  importScripts('workbench.js', 'setup.js');
}

// One disposable rendering window per document. Never touch the user's existing tabs.
const hosts = ['https://yuque.com', 'https://www.yuque.com'];
function documentPath(raw) {
  const url = new URL(raw);
  if (!hosts.includes(url.origin) || url.username || url.password ||
      !/^\/[\w-]+\/[\w-]+\/[\w-]+\/?$/.test(url.pathname)) {
    throw new Error('仅支持语雀 HTTPS 文档详情链接');
  }
  return url.pathname.replace(/\/$/, '');
}

// Executed in the isolated world of the temporary tab. Only rendered article text is read.
// Yuque hides offscreen ne-hole contents again, so a final innerText alone is lossy.
async function readArticle(path, requested) {
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const start = Date.now();
  const valid = () => location.pathname.replace(/\/$/, '') === path;
  const select = () => document.querySelector('article .ne-viewer-body, article .lake-content');
  let article;
  while (Date.now() - start < 14000 && valid()) {
    article = select();
    if (article?.offsetHeight && article.innerText.trim()) break;
    await wait(200);
  }
  if (!valid() || !article?.offsetHeight || !article.innerText.trim())
    return {error:'未找到语雀正文，请检查当前 Chrome 登录状态和阅读权限'};
  const loading = s => /^(?:加载中|正在加载|loading|加载失败|点击重试)[.。…\s]*$/i.test(s.trim());
  const slots = [];
  const fileSelector = '.ne-card-file';
  function fileInfo(el) {
    const label = el.querySelector('.ne-card-file-name');
    const name = (label?.title || label?.innerText || '').trim();
    const size = (el.querySelector('.ne-card-file-size')?.innerText || '').replace(/[()（）]/g,'').trim();
    return {name, size};
  }
  // Yuque can mount a portal outside the file card. Accept only a new portal
  // after hovering this card. Never click an unrelated visible toolbar.
  function forSelectedCard(el, button, previous) {
    const selector = 'ne-card, .ne-card-container';
    const owner = button.closest(selector);
    return owner ? owner === el.closest(selector) || owner.contains?.(el) === true : !previous.has(button);
  }
  // Only act on the selected rendered card. No attachment URLs or browser credentials leave Chrome.
  async function startDownload(el, file) {
    if (!valid() || !el?.isConnected || !file.name ||
        file.name !== requested.name || file.size !== requested.size || requested.path !== path)
      return {error:'语雀附件已变化，请重新读取清单'};
    el.scrollIntoView({block:'center',behavior:'instant'});
    const target = el.querySelector('.ne-card-file-name');
    if (!target) return {error:'语雀附件名称未加载，请重新读取清单'};
    const visibleButtons = () => [...document.querySelectorAll('[data-testid="ne-card-toolbar-item-download"]')]
      .filter(b=>b.getClientRects().length && !b.disabled && b.getAttribute('aria-disabled') !== 'true');
    const previous = new Set(visibleButtons());
    const box = target.getBoundingClientRect();
    const hover = {bubbles:true,view:window,clientX:box.left+3,clientY:box.top+3};
    target.dispatchEvent(new PointerEvent('pointerover',hover));
    target.dispatchEvent(new MouseEvent('mouseover',hover));
    target.dispatchEvent(new MouseEvent('mousemove',hover));
    for (let i=0; i<25; i++) {
      await wait(120);
      const buttons = visibleButtons().filter(b=>forSelectedCard(el,b,previous));
      if (buttons.length !== 1) continue;
      const now = fileInfo(el);
      if (!valid() || !el.isConnected || now.name !== requested.name || now.size !== requested.size)
        return {error:'语雀附件已变化，未触发下载'};
      buttons[0].click();
      await wait(1800);
      return {started:true,path,index:requested.index,name:now.name,size:now.size};
    }
    return {error:'语雀未提供附件下载按钮，请检查权限或手动上传'};
  }
  const cardSelector = '.ne-card-container';
  let changed = false;
  function sample() {
    if (!valid() || article !== select()) { changed = true; return; }
    const nodes = Array.from(article.childNodes).filter(n =>
      n.nodeType === 3 ? n.textContent.trim() : n.nodeType === 1 && !['SCRIPT','STYLE','TEMPLATE'].includes(n.tagName));
    if (nodes.length < slots.length) changed = true;
    for (const [i, node] of nodes.entries()) {
      const tag = node.nodeName;
      const slot = slots[i] ??= {tag,text:'', cards:0, images:0, pending:false};
      if (slot.tag !== tag) { changed = true; return; }
      const el = node.nodeType === 1;
      const cards = el ? [...node.querySelectorAll(cardSelector)] : [];
      if (el && node.matches(cardSelector)) cards.push(node);
      slot.cards = Math.max(slot.cards, cards.length);
      slot.images = Math.max(slot.images, el ? node.querySelectorAll('img').length + Number(tag==='IMG') : 0);
      const visible = !el || node.getClientRects().length > 0;
      const text = visible ? (el ? node.innerText : node.textContent) || '' : '';
      const elements = el ? [...node.querySelectorAll(fileSelector)] : [];
      if (el && node.matches(fileSelector)) elements.unshift(node);
      const files = elements.map(fileInfo);
      const pending = files.some(f=>!f.name) || loading(text) || cards.some(c => {
        const value = c.innerText.trim();
        // The toolbar is mounted even before Yuque's code renderer paints the body.
        const code = c.querySelector('.ne-codeblock, .ne-code-viewer');
        if (code && !code.querySelector('.ne-codeblock-inner')?.innerText.trim()) return true;
        return !c.getClientRects().length || loading(value) ||
          (!value && !c.querySelector('img,video,canvas'));
      }) || (tag === 'NE-HOLE' && !cards.length && !text.trim() && !slot.images);
      if (pending && !slot.text.trim()) slot.pending = true;
      if (!pending && text.trim() && text.trim().length >= slot.text.trim().length) {
        slot.text = text;
        if (files.length) {
          slot.files = files;
          slot.elements = elements;
          let body = text;
          for (const el of elements) body = body.replace(el.innerText, '');
          slot.body = body.replace(/[\u200B\uFEFF]/g,'').trim();
        }
        slot.pending = false;
      }
      slot.node = node;
    }
  }
  let container = article;
  while (container && container !== document.body &&
         !(container.scrollHeight > container.clientHeight && /auto|scroll/.test(getComputedStyle(container).overflowY)))
    container = container.parentElement;
  if (!container || container === document.body) container = document.scrollingElement;
  const root = container === document.scrollingElement;
  const view = () => root ? innerHeight : container.clientHeight;
  const top = () => root ? 0 : container.getBoundingClientRect().top;
  const move = y => container.scrollTo({top:Math.max(0,y),behavior:'instant'});
  move(container.scrollTop + article.getBoundingClientRect().top - top() - 80);
  let end = false, passes = 0;
  while (!changed && Date.now()-start < 62000 && passes++ < 180) {
    await wait(240);
    sample();
    const bottom = article.getBoundingClientRect().bottom - top();
    if (bottom <= view()+4 || container.scrollTop + view() >= container.scrollHeight-2) {
      const height = container.scrollHeight;
      await wait(480);
      sample();
      if (container.scrollHeight === height) { end = true; break; }
    } else {
      move(container.scrollTop + Math.max(120, Math.floor(view()*0.75)));
    }
  }
  // Some cards render later than the scroll pass. Give each unresolved block a second visit.
  for (const slot of slots) {
    if (!end || changed || !slot.pending || Date.now()-start >= 67000) continue;
    slot.node.scrollIntoView?.({block:'center',behavior:'instant'});
    for (let i=0;i<12 && slot.pending;i++) {
      await wait(300);
      sample();
      if (i === 5 && slot.pending) slot.node.scrollIntoView?.({block:'start',behavior:'instant'});
    }
  }
  if (!end || changed || !valid() || slots.some(s => s.pending))
    return {error:changed ? '语雀文档结构已变化，请重试' : !end ? '语雀分段读取未到达末尾' :
      '语雀正文第 '+slots.flatMap((s,i)=>s.pending?[i+1]:[]).slice(0,8).join('、')+' 段未加载，已暂停分析'};
  const files = slots.flatMap(s=>s.files||[]).map((file,index)=>({...file,index}));
  if (requested) {
    const file = files[requested.index], slot = slots.find(s=>s.files?.some(f=>f.name===requested.name));
    if (!file || !slot) return {error:'语雀附件未找到，请重新读取清单'};
    const ix = requested.index;
    let element = slots.flatMap(s=>s.elements||[])[ix];
    if (!element?.isConnected) {
      slot.node.scrollIntoView?.({block:'center',behavior:'instant'});
      await wait(550);
      sample();
      element = slots.flatMap(s=>s.elements||[])[ix];
    }
    if (changed) return {error:'语雀文档结构已变化，请重试'};
    return startDownload(element,file);
  }
  const text = slots.map(s=>s.body ?? s.text).join('\n').replace(/[\u200B\uFEFF]/g,'').trim();
  if ((!text && !files.length) || loading(text) || text.length > 1000000) return {error:'语雀正文为空或超过 100 万字'};
  const title = document.querySelector('.doc-article-title')?.innerText.trim() || document.title;
  return {title,text,path,files,scan:{complete:true,blocks:slots.length,
    cards:slots.reduce((n,s)=>n+s.cards,0),images:slots.reduce((n,s)=>n+s.images,0)}};
}

async function read(raw, file, maxBytes = 50*1024*1024) {
  const path = documentPath(raw);
  const original = new URL(raw);
  const url = original.origin + path + (original.searchParams.has('singleDoc') ? '?singleDoc' : '');
  // On macOS occluded Chrome windows can also suspend Yuque's code renderer.
  // A short-lived visible popup keeps the original tabs and scroll positions intact.
  const popup = await chrome.windows.create({url:'about:blank',type:'popup',focused:true,
    width:1100,height:840});
  const [tab] = popup.tabs || await chrome.tabs.query({windowId:popup.id});
  let timeout;
  try {
    await chrome.tabs.update(tab.id, {url});
    const start = Date.now();
    while (Date.now()-start < 18000) {
      const current = await chrome.tabs.get(tab.id);
      if (current.url && current.url !== 'about:blank' && current.status === 'complete') {
        const resolved = documentPath(current.url);
        const [,team,,slug] = path.split('/');
        const [,actualTeam,,actualSlug] = resolved.split('/');
        if (team !== actualTeam || slug !== actualSlug || (file && file.path !== resolved))
          throw new Error('语雀团队、文档编号或附件所在位置已变化，请重新核对链接');
        const capture = file ? captureDownload(raw, file, tab.id) : null;
        let frame;
        try {
          [frame] = await Promise.race([
          chrome.scripting.executeScript({target:{tabId:tab.id},func:readArticle,args:[resolved,file || null]}),
          new Promise((_,reject) => {timeout=setTimeout(()=>reject(new Error('语雀分段读取超时')),75000);}),
        ]);
          if (file && frame?.result?.started) {
            const result = await capture.result;
            const payload = await fetchAttachment(result, maxBytes);
            frame.result = {...frame.result, transfer:storeTransfer(payload), bytes:payload.length};
          }
        } finally { capture?.close(); }
        const after = await chrome.tabs.get(tab.id);
        if (!after.url || documentPath(after.url)!==resolved || !frame?.result)
          throw new Error('语雀页面已变化，未保存内容');
        return frame.result;
      }
      await new Promise(resolve=>setTimeout(resolve,200));
    }
    throw new Error('语雀未加载，请检查网络、登录状态和文档权限');
  } finally {
    clearTimeout(timeout);
    await chrome.tabs.remove(tab.id).catch(()=>{});
  }
}
const transfers = new Map();
let downloadQueue = Promise.resolve();
function storeTransfer(bytes) {
  const id = crypto.randomUUID();
  transfers.set(id,{bytes,expires:Date.now()+110000,next:0});
  setTimeout(()=>transfers.delete(id),110000);
  return id;
}
function transferChunk(request, sender) {
  const transfer = transfers.get(request.transfer);
  if (!transfer || Date.now()>transfer.expires || transfer.owner !== sender.origin+':'+sender.tab.id ||
      request.seq !== transfer.next) throw new Error('语雀附件传输已失效');
  const begin = request.seq * 192 * 1024;
  const chunk = transfer.bytes.subarray(begin, begin+192*1024);
  if (!chunk.length) throw new Error('语雀附件分块无效');
  let text='';
  for (let i=0;i<chunk.length;i+=8192) text+=String.fromCharCode(...chunk.subarray(i,i+8192));
  transfer.next++;
  const done=begin+chunk.length===transfer.bytes.length;
  if (done) transfers.delete(request.transfer);
  return {data:btoa(text),done};
}
function sameFileName(actual, expected) {
  const dot = expected.lastIndexOf('.');
  return actual === expected || (dot > 0 && actual.endsWith(expected.slice(dot)) &&
    actual.slice(0,actual.lastIndexOf('.')).replace(/ \(\d+\)$/,'') === expected.slice(0,dot));
}
function captureDownload(raw, file, tabId) {
  let resolve, reject, timer;
  const start=Date.now();
  const requestedURLs=new Set();
  const track = request => requestedURLs.add(request.url);
  chrome.webRequest.onBeforeRequest.addListener(track,{urls:['https://*/*'],tabId});
  const result=new Promise((ok,fail)=>{resolve=ok;reject=fail;});
  result.catch(()=>{});
  const listener=item=>{
    try {
      let sameDocument=false;
      try {sameDocument=documentPath(item.referrer)===file.path;} catch {}
      const sameRequest=requestedURLs.has(item.url) || requestedURLs.has(item.finalUrl);
      if ((!sameDocument && !sameRequest) || Date.parse(item.startTime)<start-1000) return;
      const filename=(item.filename || '').split(/[\\/]/).pop();
      if (filename && !sameFileName(filename,file.name)) return;
      resolve(item);
    } catch {}
  };
  chrome.downloads.onCreated.addListener(listener);
  timer=setTimeout(()=>reject(new Error('语雀未返回附件下载，请检查权限后重试')),20000);
  return {result,close(){clearTimeout(timer);chrome.downloads.onCreated.removeListener(listener);chrome.webRequest.onBeforeRequest.removeListener(track);}};
}
async function fetchAttachment(item,maxBytes) {
  const url=new URL(item.finalUrl || item.url);
  const allowed=['yuque.com','yuquecdn.com','nlark.com','aliyuncs.com'];
  if (url.protocol!=='https:' || url.username || url.password ||
      !allowed.some(h=>url.hostname===h || url.hostname.endsWith('.'+h)))
    throw new Error('语雀附件下载域名不受支持');
  // The URL is captured from this browser's authenticated Yuque download, not supplied by the server.
  const response=await fetch(url.href,{credentials:'include',signal:AbortSignal.timeout(45000),redirect:'error'});
  if (!response.ok || /text\/html/i.test(response.headers.get('content-type') || ''))
    throw new Error('语雀附件下载失败或登录已失效');
  const reader=response.body.getReader();
  const chunks=[];let length=0;
  try {
    while(true) {
      const {done,value}=await reader.read();if(done) break;
      length+=value.length;
      if(length>Math.min(maxBytes || 50*1024*1024,50*1024*1024)) throw new Error('语雀附件超过上传限制');
      chunks.push(value);
    }
  } finally {await reader.cancel().catch(()=>{});}
  if (!length) throw new Error('语雀附件为空');
  const bytes=new Uint8Array(length);let offset=0;
  for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.length;}
  return bytes;
}
chrome.runtime.onMessage.addListener((request,sender,reply)=>{
  if (request.op === 'configure' || sender.frameId !== 0 || !sender.tab || !sender.origin) return;
  chrome.storage.local.get({trustedOrigins:[],fileOrigins:[]}).then(async ({trustedOrigins,fileOrigins}) => {
    if (!trustedOrigins.includes(sender.origin) || new URL(sender.tab.url).origin !== sender.origin)
      throw new Error('工作台地址未授权');
    const manifest=chrome.runtime.getManifest?.();
    // The current release declares neither download permission. Keep older
    // transport code dormant while only the manual workflow is available.
    const files=[...(manifest?.permissions || []), ...(manifest?.optional_permissions || [])].includes('downloads') &&
      fileOrigins?.includes(sender.origin) &&
      await chrome.permissions.contains(KasiWorkbench.fileAccess);
    if (request.op === 'status') return {version:manifest.version,files:Boolean(files)};
    if ((request.file || request.op === 'chunk') && !files)
      throw new Error('语雀附件请自行下载并上传到工作台');
    if (request.op === 'chunk') return transferChunk(request, sender);
    let operation;
    if (request.file) {
      operation = downloadQueue.then(()=>read(request.url,request.file,request.maxBytes));
      downloadQueue = operation.catch(()=>{});
    } else operation = read(request.url,null,request.maxBytes);
    const result = await operation;
    if (result.transfer) transfers.get(result.transfer).owner = sender.origin + ':' + sender.tab.id;
    return result;
  }).then(reply, e=>reply({error:e.message?.startsWith('语雀') ? e.message : '语雀读取失败，请检查工作台授权、链接和当前 Chrome 登录状态'}));
  return true;
});
