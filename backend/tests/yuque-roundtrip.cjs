// Offline E2E. Own temporary user, database, extension copy and Chromium profile.
// The Yuque list is a fixture. File selection uses the real manual upload API. Set KASIQA_TEST_DOC
// to a local .doc to check Word extraction without putting a document in git.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn,execFileSync} = require('node:child_process');
const {once} = require('node:events');
const crypto = require('node:crypto');
const root = path.resolve(__dirname,'../..');
const python = process.env.PYTHON || path.join(root,'.venv/bin/python');
const input = process.env.KASIQA_TEST_DOC;
if (input) assert.equal(path.extname(input).toLowerCase(),'.doc');
const data = input ? fs.readFileSync(input) : Buffer.from('停车接口确认\n'.repeat(27000));
const uploadName = input ? path.basename(input) : '接口说明 (1).txt';
const name = uploadName.replace(/ \(\d+\)(?=\.[^.]+$)/,'');
const files = [[name, Math.round(data.length/1000)+' kB'],['未选文档.pdf','41.6 MB'],['未选说明.docx','1.1 MB']];
const encode = s=>s.replaceAll('&','&amp;').replaceAll('"','&quot;').replaceAll('<','&lt;');
const doc = 'https://www.yuque.com/team/book/parking?singleDoc';
const html = '<!doctype html><meta charset="utf-8"><title>停车接口</title><article><div class="ne-viewer-body">' +
  files.map(([n,s],i)=>'<ne-p style="display:block"><ne-card data-card-name="file"><div class="ne-card-container">'+
    '<span class="ne-card-file" onmouseover="showFile('+i+')"><span class="ne-card-file-name" title="'+encode(n)+'">'+
    encode(n)+'</span> <span class="ne-card-file-size">('+s+')</span></span></div></ne-card></ne-p>').join('') +
  '</div></article><button hidden data-testid="ne-card-toolbar-item-download">下载</button>'+
  '<script>history.replaceState(null,"","/team/moved/parking");function showFile(i){const b=document.querySelector("button");'+
  'b.hidden=false;b.onclick=()=>{const a=document.createElement("a");a.href="/test-download/"+i;a.download="";a.click()}}</script>';

async function run() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(),'kasiqa-e2e-'));
  const ext = path.join(tmp, 'chrome-yuque');
  const password=crypto.randomUUID();
  const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',
    KASIQA_TEST_USER:'fixture',KASIQA_TEST_PASSWORD:password};
  let server,ctx;
  try {
    // Link the fixture document to an isolated Story, with no live ZenTao requests.
    const boot = `
import uvicorn
from app.config import settings
from app.services.zentao import ZentaoClient
settings.ZENTAO_BASE_URL = 'https://test.chandao.net/'
settings.ZENTAO_ACCOUNT = settings.ZENTAO_PASSWORD = 'fixture'
ZentaoClient.login = lambda self: None
ZentaoClient.get_story = lambda self, sid, eid: self._story_out(
    dict(id=sid, title='停车接口', spec=${JSON.stringify(doc)}), '', '', [])
uvicorn.run('app.main:app', host='127.0.0.1', port=0, access_log=False)
`;
    server=spawn(python,['-c',boot],
      {cwd:path.join(root,'backend'),env,stdio:['ignore','ignore','pipe']});
    const origin=await new Promise((ok,fail)=>{
      const t=setTimeout(()=>fail(new Error('test server startup timeout')),30000);
      server.stderr.on('data',buf=>{const m=String(buf).match(/http:\/\/127\.0\.0\.1:\d+/);if(m){clearTimeout(t);ok(m[0]);}});
      server.once('exit',()=>{clearTimeout(t);fail(new Error('test server stopped'));});
    });
    const responseZip=await fetch(origin+'/static/kasiqa-yuque-extension.zip');
    assert.equal(responseZip.status,200);
    const zip=path.join(tmp,'assistant.zip');
    fs.writeFileSync(zip,Buffer.from(await responseZip.arrayBuffer()));
    execFileSync('unzip',['-q',zip,'-d',tmp]);
    assert.deepEqual(JSON.parse(fs.readFileSync(path.join(ext,'workbench.json'))),{origin});
    const file=path.join(ext,'manifest.json');
    const manifest=JSON.parse(fs.readFileSync(file));
    assert.equal(manifest.version,'1.5.1');
    assert.ok(!manifest.content_scripts && !manifest.permissions.includes('tabs'));
    assert.ok(!manifest.optional_permissions && !manifest.permissions.includes('downloads'));
    // Pre-grant the workbench host in the disposable profile.
    manifest.host_permissions.push('http://127.0.0.1/*');
    fs.writeFileSync(file,JSON.stringify(manifest));
    ctx=await chromium.launchPersistentContext('',{channel:'chromium',headless:true,chromiumSandbox:true,
      executablePath:process.env.CHROMIUM_EXECUTABLE,downloadsPath:path.join(tmp,'downloads'),
      args:['--disable-extensions-except='+ext,'--load-extension='+ext]});
    const worker=ctx.serviceWorkers()[0] || await ctx.waitForEvent('serviceworker');
    const setupURL=new URL('popup.html?setup=1',worker.url()).href;
    const setup=ctx.pages().find(p=>p.url()===setupURL) ||
      await ctx.waitForEvent('page',{predicate:p=>p.url()===setupURL,timeout:7000});
    setup.setDefaultTimeout(6000);
    await setup.getByText(origin,{exact:true}).waitFor();
    assert.deepEqual(await worker.evaluate(()=>chrome.storage.local.get('trustedOrigins')),{});
    const requests=[], reviews=[],chunks=[],errors=[];
    await ctx.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(url.hostname==='127.0.0.1' && url.origin!==origin)
        return route.fulfill({contentType:'text/html',body:'<meta name="kasiqa-workbench" content="1">'});
      if(url.origin===origin) {
        if(url.pathname.endsWith('/review-files')) reviews.push(route.request().postDataJSON());
        return route.continue();
      }
      if(url.href===doc) return route.fulfill({contentType:'text/html',body:html});
      if(url.origin==='https://www.yuque.com' && url.pathname.startsWith('/test-download/')) {
        requests.push(url.pathname);
        if(url.pathname==='/test-download/0')
          return route.fulfill({contentType:'application/octet-stream',headers:{
            'content-disposition':"attachment; filename*=UTF-8''"+encodeURIComponent(name)},body:data});
      }
      return route.abort();
    });
    const page=await ctx.newPage();
    page.setDefaultTimeout(8000);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('websocket',socket=>socket.on('framesent',frame=>{
      const m=JSON.parse(frame.payload);
      if(m.type==='file_chunk') chunks.push([m.seq,Buffer.from(m.data,'base64').length]);
    }));
    await page.goto(origin);
    await page.getByPlaceholder('用户名').fill('fixture');
    await page.getByPlaceholder('密码').fill(password);
    await page.getByRole('button',{name:/登\s*录/}).click();
    await page.getByRole('button',{name:'测试 Agent',exact:true}).click();
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    const inputBox=page.getByPlaceholder(/禅道研发需求.*编号或链接/);
    await inputBox.fill('4482');
    await page.getByText('语雀助手未连接',{exact:true}).waitFor();
    // Simulate a page opened before the upgrade with a stale marker from
    // an invalidated extension. There is no live bridge at this point.
    await page.evaluate(()=>{
      document.title="Kasi QA Agent平台"; // Pre-marker deployments used this title.
      document.querySelector('meta[name="kasiqa-workbench"]').remove();
      document.documentElement.dataset.kasiqaYuque='ready';
    });
    const other=await ctx.newPage();
    await other.goto(origin+'/healthz');
    const second=await ctx.newPage();
    await second.goto(origin);
    const wrong=await ctx.newPage();
    await wrong.goto('http://127.0.0.1:'+(new URL(origin).port==='9999'?'9998':'9999'));
    let navigations=0, readers=0;
    page.on('websocket',ws=>{if(ws.url().endsWith('/yuque/reader')) readers++;});
    page.on('framenavigated',()=>navigations++);
    await setup.bringToFront();
    const grant=()=>setup.locator('#connect').click();
    await grant();
    const label=page.getByText(/语雀自动读取已连接/);
    await label.waitFor().catch(async error=>{throw new Error(await setup.locator('#status').innerText()+' '+error.message);});
    await second.waitForSelector('html[data-kasiqa-connection="connected"]',{timeout:5000});
    await setup.locator('#status').getByText(/已连接/).waitFor();
    assert.equal(await wrong.locator('html').getAttribute('data-kasiqa-yuque'),null);
    assert.equal(await other.locator('html').getAttribute('data-kasiqa-yuque'),null);
    await second.close();
    await other.close();
    await wrong.close();
    await setup.locator('#remove').click();
    await page.getByText('语雀助手未连接',{exact:true}).waitFor();
    assert.equal(await page.locator('html').getAttribute('data-kasiqa-yuque'),null);
    await grant();
    await label.waitFor();
    await grant();
    await setup.locator('#status').getByText(/已连接/).waitFor();
    assert.equal(readers,2,'re-applying the same grant must not duplicate a reader');
    assert.equal(await inputBox.inputValue(),'4482');
    assert.equal(navigations,0);
    const future=await ctx.newPage();
    await future.goto(origin);
    await future.waitForSelector('html[data-kasiqa-connection="connected"]',{timeout:5000});
    await future.close();
    console.log('PASS auto setup, two open tabs, exact origin, non-app rejection, revoke, reconnect, future tabs, no reload, draft preserved');
    await label.waitFor();
    const info=await label.innerText();
    assert.ok(info.includes(manifest.version));
    assert.ok(info.includes('正文和附件清单'));
    await page.bringToFront();
    await page.getByRole('button',{name:'读取内容'}).click();
    await page.locator('.write-confirm').getByText('确认执行').click();
    const panel=page.locator('.file-review');
    await panel.waitFor({timeout:20000});
    assert.equal(await panel.locator('.review-row').count(),3);
    assert.equal(await panel.locator('input[type=file]').count(),2);
    assert.match(await panel.locator('.review-row').filter({hasText:'未选文档.pdf'}).innerText(), /超过单文件 .* MB 上限/);
    assert.equal(await panel.locator('input[type=checkbox]').count(),0);
    assert.match(await panel.innerText(),/暂不支持自动下载语雀附件/);
    assert.equal(await panel.getByRole('button',{name:/下载并解析/}).count(),0);
    assert.deepEqual(requests,[]);
    const [picker]=await Promise.all([page.waitForEvent('filechooser'),
      panel.getByRole('button',{name:'上传附件 · '+name,exact:true}).click()]);
    await picker.setFiles({name:uploadName,mimeType:input?'application/msword':'text/plain',buffer:data});
    const result=page.waitForResponse(r=>r.url().endsWith('/upload'),{timeout:70000});
    await page.locator('.write-confirm').getByText('确认执行').click();
    const response=await result;
    assert.equal(response.status(),200);
    const card=await response.json();
    const rows=card.sources.find(s=>s.source_type==='yuque').files;
    assert.deepEqual(rows.map(f=>f.status),['ok','pending','pending'],rows[0].message);
    assert.deepEqual(reviews,[]);
    assert.equal(rows[0].manual,true);
    assert.equal(rows[0].actual_bytes,data.length);
    assert.ok(rows[0].chars>0);
    await panel.getByText(/已解析 \d+ 字/).waitFor();
    assert.equal(await panel.locator('input:checked').count(),0);
    const analyze=page.locator('.material-review').getByRole('button',{name:/分析测试范围/});
    await analyze.waitFor();
    assert.ok(await analyze.isEnabled());
    assert.deepEqual(requests,[]);
    assert.deepEqual(chunks,[]);
    const check=JSON.parse(execFileSync(python,['-c',[
      'import hashlib,json,sqlite3,sys,pathlib',
      '[db_path]=pathlib.Path(sys.argv[1]).glob("kasiqa-test-*/t.db")',
      'db=sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True)',
      '[(p,t)]=db.execute("select stored_path,extracted_text from attachments where source_type=\'yuque_file\'")',
      'assert db.execute("select status from generation_jobs").fetchall()==[("tasks",)]',
      'print(json.dumps([hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest(),len(t),t.count(chr(65533))]))'
    ].join('\n'),tmp],{encoding:'utf8'}));
    assert.deepEqual(check,[crypto.createHash('sha256').update(data).digest('hex'),rows[0].chars,0]);
    await analyze.click();
    const dialog=page.locator('.write-confirm:visible');
    await dialog.waitFor();
    assert.deepEqual(reviews,[], 'no change before confirming');
    const skip=page.waitForResponse(r=>r.url().endsWith('/review-files'));
    const stream=page.waitForResponse(r=>r.url().endsWith('/api/chat/stream'));
    await dialog.getByRole('button',{name:'跳过并分析'}).click();
    const saved=await (await skip).json();
    assert.deepEqual(reviews,[{pending:rows.slice(1).map(f=>f.key),selected:[],skip_rest:true}]);
    assert.deepEqual(saved.sources.find(s=>s.source_type==='yuque').files.map(f=>f.status),['ok','skipped','skipped']);
    const started=await stream;
    assert.equal(started.status(),200);
    assert.deepEqual(started.request().postDataJSON().attachment_ids,card.attachment_ids);
    await page.locator('.decision-card').waitFor({timeout:20000});
    assert.deepEqual(requests,[]);
    assert.deepEqual(chunks,[]);
    assert.deepEqual(errors,[]);
    await page.close();
    await setup.locator('#remove').click();
    await setup.getByText(/已撤销/).waitFor();
    const opened = ctx.waitForEvent('page',{timeout:5000});
    await grant();
    const fresh = await opened;
    await fresh.waitForSelector('html[data-kasiqa-connection="connected"]',{timeout:5000});
    assert.equal(fresh.url(),origin+'/');
    console.log('PASS opens the workbench when none is open');
    console.log('PASS',manifest.version,{manualUploadBytes:data.length,characters:rows[0].chars,
      sha256Match:true,otherFilesFetched:0,otherFilesSkipped:2,firstFileRequests:requests.length});
  } finally {
    await ctx?.close();
    if(server && server.exitCode==null){const stopped=once(server,'exit');server.kill('SIGTERM');await stopped;}
    fs.rmSync(tmp,{recursive:true,force:true});
  }
}
run().catch(e=>{console.error(e);process.exitCode=1});
