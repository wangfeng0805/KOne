// Real unpacked extension, temporary Chromium profile, synthetic local responses only.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const extension=fs.mkdtempSync(path.join(os.tmpdir(),'kasiqa-extension-test-'));
fs.cpSync(path.resolve(__dirname,'../../chrome-yuque'),extension,{recursive:true});
// Test fixture pre-grants the same origin that users grant through the extension popup.
const manifest=JSON.parse(fs.readFileSync(path.join(extension,'manifest.json')));
manifest.host_permissions.push('http://127.0.0.1/*');
manifest.host_permissions.push('https://*.yuque.com/*','https://*.yuquecdn.com/*','https://*.nlark.com/*','https://*.aliyuncs.com/*');
// Legacy transport regression fixture only. The distributed build cannot request these.
manifest.permissions.push('downloads','webRequest');
delete manifest.optional_permissions;
manifest.content_scripts=[{matches:['http://127.0.0.1/*'],js:['workbench.js','bridge.js']}];
fs.writeFileSync(path.join(extension,'manifest.json'),JSON.stringify(manifest));
const fake = name => '<!doctype html><meta charset="utf-8"><title>Doc</title><aside>Noise</aside><article><div class="ne-viewer-body">' +
  (name === 'files' ? '<ne-p><ne-card data-card-name="file"><div class="ne-card-container"><span class="ne-card-file" onmouseover="document.querySelector(\'button\').hidden=false"><span class="ne-card-file-name" title="说明.doc">说明.doc</span> <span class="ne-card-file-size">(561 kB)</span></span></div></ne-card></ne-p><button hidden data-testid="ne-card-toolbar-item-download" onclick="const a=document.createElement(\'a\');a.href=\'/clicked\';a.download=\'说明.doc\';a.click()"></button>' :
   name === 'lazy' ? '<p>same</p><section style="height:1200px"></section><ne-hole style="display:block;height:180px"><div class="ne-card-container"></div></ne-hole><p>same</p><section style="height:1750px"></section><ne-hole style="display:block;height:180px"><div class="ne-card-container"></div></ne-hole><p>end</p>' :
   name === 'buttons' ? '<p>start</p><ne-hole><div class="ne-card-container"><div class="ne-codeblock">Bash 运行代码 复制代码<div class="ne-codeblock-inner"></div></div></div></ne-hole>' :
   name === 'incomplete' ? '<p>start</p><ne-hole><div class="ne-card-container">加载中...</div></ne-hole>' :
   '<p>'+name+'</p>') +
  '</div></article>' + (name !== 'lazy' ? '' : '<script>const cards=document.querySelectorAll(".ne-card-container");' +
   'cards.forEach((el,i)=>new IntersectionObserver(([entry])=>{if(!entry.isIntersecting){el.innerText="";return;}setTimeout(()=>{el.innerText=i?"beta":"alpha"},320)}).observe(el.parentElement))</script>');
(async () => {
  const ctx = await chromium.launchPersistentContext('', {channel:'chromium', headless:true,
    executablePath:process.env.CHROMIUM_EXECUTABLE, chromiumSandbox:true, args:['--disable-extensions-except='+extension, '--load-extension='+extension]});
  try {
    ctx.on('weberror',err=>console.warn(err.error()));
    ctx.on('console',msg=>{ if (msg.type()==='error') console.warn(msg.text()) });
    const worker=ctx.serviceWorkers()[0] || await ctx.waitForEvent('serviceworker');
    await worker.evaluate(()=>chrome.storage.local.set({trustedOrigins:['http://127.0.0.1:8765'],fileOrigins:['http://127.0.0.1:8765']}));
    let clicks=0;
    await ctx.route('**/*', route => {
      const path = new URL(route.request().url()).pathname;
      if (path==='/') return route.fulfill({contentType:'text/html',body:'<meta name="kasiqa-workbench" content="1">'});
      if (path==='/clicked') {clicks++;return route.fulfill({headers:{'content-disposition':'attachment; filename=sample.doc'},contentType:'application/octet-stream',body:Buffer.alloc(561000,65)});}
      if (path==='/team/book/files') return route.fulfill({contentType:'text/html', body:fake('files')+"<script>history.replaceState(null,'','/team/moved/files')</script>"});
      if (path.endsWith('/redirect')) return route.fulfill({contentType:'text/html', body:fake('different')+"<script>history.replaceState(null,'','/team/book/different')</script>"});
      return route.fulfill({contentType:'text/html', body:fake(path.split('/').pop())});
    });
    const doc = 'https://www.yuque.com/team/book/';
    const userTab = await ctx.newPage();
    await userTab.goto(doc+'right');
    const app = await ctx.newPage();
    await app.goto('http://127.0.0.1:8765/');
    await app.waitForSelector('html[data-kasiqa-yuque=ready]',{timeout:5000});
    const read = (url,file) => app.evaluate(({url,file}) => new Promise(resolve => {
      const id = crypto.randomUUID();
      const timeout = setTimeout(()=>resolve({error:'timeout'}),30000);
      function handler(e) {
        if (e.data?.type !== 'kasiqa-yuque-preview' || e.data.id !== id) return;
        clearTimeout(timeout);
        window.removeEventListener('message', handler);
        resolve(e.data.result);
      }
      window.addEventListener('message', handler);
      window.postMessage({type:'kasiqa-read-yuque',id,url,file}, location.origin);
    }),{url,file});
    const listing=await read(doc+'files?singleDoc');
    assert.equal(listing.path,'/team/moved/files',JSON.stringify(listing));
    assert.equal(listing.text,'');
    assert.deepEqual(listing.files.map(f=>[f.name,f.size]),[['说明.doc','561 kB']]);
    assert.equal(clicks,0);
    const requested={...listing.files[0],path:listing.path};
    assert.ok((await read(doc+'files',{...requested,size:'10 kB'})).error);
    assert.equal(clicks,0);
    const download=await read(doc+'files',requested);
    assert.equal(download.started,true,JSON.stringify(download));
    assert.ok(download.transfer,JSON.stringify(download));
    const chunks=await app.evaluate(async transfer=>{
      const output=[];
      for(let seq=0;;seq++) {
        const result=await new Promise(resolve=>{
          const id='chunk-'+seq;
          const fn=e=>{if(e.data?.type==='kasiqa-yuque-preview' && e.data.id===id){window.removeEventListener('message',fn);resolve(e.data.result);}};
          window.addEventListener('message',fn);
          window.postMessage({type:'kasiqa-read-yuque',id,op:'chunk',transfer,seq},location.origin);
        });
        if(result.error) throw new Error(result.error);
        output.push(atob(result.data).length);
        if(result.done) return output;
      }
    },download.transfer);
    assert.equal(chunks.reduce((a,b)=>a+b),561000);
    assert.ok(chunks.length>1);
    const result = await read(doc+'lazy#part');
    assert.equal(result.text?.split(/\s+/).join(' '),'same alpha same beta end', JSON.stringify(result));
    assert.equal(result.scan.cards,2);
    assert.equal(result.scan.complete,true);
    assert.equal(result.path,'/team/book/lazy');
    assert.equal((await read(doc+'right')).text,'right');
    for(const url of [doc+'buttons',doc+'redirect',doc+'incomplete','https://yuque.com.invalid/team/book/doc',
        'https://u:p@yuque.com/team/book/doc','https://www.yuque.com/settings/tokens']) {
      const err = await read(url);
      assert.ok(err.error && err.error !== 'timeout' && !err.text,JSON.stringify(err));
    }
    assert.equal(ctx.pages().length,3);
    assert.equal(userTab.url(),doc+'right');
    assert.equal(await userTab.evaluate(()=>scrollY),0);
    console.log('PASS: real Chromium extension; selected attachment download + multi-chunk bytes; lazy text, isolation, redirects, cleanup');
  } finally { await ctx.close(); fs.rmSync(extension,{recursive:true,force:true}); }
})().catch(e => { console.error(e); process.exitCode=1; });
