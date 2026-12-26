// Exercise the bundled PRD editor in a completely intercepted workspace.
const {chromium} = require('playwright');
const path = require('node:path');
const assert = require('node:assert/strict');
const origin = 'http://fixture.test';
const root = path.resolve(__dirname,'../../frontend');
const endpoint = '/api/enterprise/features/501';
const image = endpoint+'/images/'+'b'.repeat(32)+'?library_id=1';
const file = 'https://www.figma.com/design/KasiTestFile/Example';
const node = file+'?node-id=12-34';
const proto = 'https://figma.com/proto/KasiTestFile/Example?node-id=2%3A3';
const empty = 'https://figma.com/file/Empty';
const unavailable = file+'?node-id=9-9';
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');

(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(5000);
    const errors=[], reads=[], saves=[];
    const doc={id:501,name:'次卡转赠',product:'会员卡',module_name:'次卡',status:'draft',
      updated_at:'2026-12-22T08:00:00+00:00',current_prd:'尚未保存的内容',docs:[],suggested_docs:[],cases:[],stories:[]};
    let resume;
    const paused = new Promise(resolve=>{resume=resolve;});
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',async route=>{
      const req=route.request(), url=new URL(req.url()), p=url.pathname;
      const ok=json=>route.fulfill({json});
      if(url.origin!==origin){errors.push(url.origin);return route.abort();}
      if(p==='/'||p.startsWith('/static/'))return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/auth/me')return ok({id:1,username:'admin',role:'admin',agents:{kasiqa:{name:'测试 Agent'}}});
      if(p==='/api/libraries')return ok([{id:1,name:'样例库'}]);
      if(p==='/api/meta')return ok({case_types:[],stages:[],statuses:{active:'正常'},sources:{}});
      if(p==='/api/platform')return ok({agents:{},spaces:[]});
      if(p.endsWith('/features/tree'))return ok({products:[{product:doc.product,category:'标准产品',modules:[]}]});
      if(p.endsWith('/features'))return ok({items:[doc]});
      if(p.endsWith('/features/ensure-scope'))return ok(doc);
      if(p===endpoint){
        if(req.method()==='PUT'){saves.push(req.postDataJSON().current_prd);doc.current_prd=saves.at(-1);}
        return ok(doc);
      }
      if(p===endpoint+'/figma'){
        if(req.method()!=='POST'||url.search!=='?library_id=1'||req.headers().authorization!=='Bearer fixture')errors.push('invalid request');
        const body=req.postDataJSON();
        reads.push(body);
        if(body.url===proto)return route.fulfill({status:403,json:{detail:'无权读取该设计稿'}});
        if(body.url===empty)return ok({frames:[],title:'空文件',version:'1'});
        if(body.url===unavailable)return ok({node_id:'9:9',source_url:unavailable});
        if(body.url===file)return ok({title:'次卡',version:'42',frames:[{name:'入口',url:proto},{name:'转赠',url:node}]});
        await paused;
        return ok({title:'次卡 [转赠]',url:image,source_url:node,node_id:'12:34',version:'42',fetched_at:'2026-12-23T08:10:00Z',frames:[]});
      }
      if(p+url.search===image){
        if(req.headers().authorization!=='Bearer fixture')errors.push('unprotected image');
        return route.fulfill({contentType:'image/png',body:png});
      }
      if(p.endsWith('/archive/stats'))return ok({products:[],by_status:{},repos:[],doc_types:[]});
      if(p.endsWith('/scope'))return ok({projects:[],customers:[],tags:[]});
      return ok(['/api/jobs','/api/libraries/1/modules'].includes(p)?[]:{items:[],total:0,options:{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    const button=name=>page.getByRole('button',{name,exact:true}).first();
    const body=page.locator('.prd-editor .ProseMirror');
    const dialog=page.getByRole('dialog',{name:'插入 Figma 设计稿'});
    const input=dialog.getByRole('textbox',{name:'Figma 链接'});
    async function open(){
      await page.goto(origin);
      await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click();
      await page.locator('.ft-label').first().click();
      await button('查看 / 编辑现行 PRD').click();
      await body.waitFor();
    }
    async function paste(text,target=body){
      await target.click();
      await page.keyboard.press('End');
      await body.evaluate((el,text)=>{
        const dt=new DataTransfer();
        dt.setData('text/plain',text);
        el.dispatchEvent(new ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData:dt}));
      },text);
    }
    await open();
    await paste('正文里有 '+node);
    assert.equal(await dialog.count(),0);
    await paste('https://figma.com.example.com/design/foreign/file');
    assert.equal(await dialog.count(),0);
    const before=await body.textContent();
    await paste(proto);
    await input.waitFor();
    assert.equal(await input.inputValue(),proto);
    assert.deepEqual(reads,[]);
    await button('插入快照').click();
    await dialog.getByText('无权读取该设计稿').waitFor();
    await dialog.getByRole('button',{name:'取消',exact:true}).click();
    await dialog.waitFor({state:'hidden'});
    assert.equal(await body.textContent(),before);
    await paste('https://figma.com/file/KasiTestFile/Example');
    await button('仅插入链接').click();
    await dialog.waitFor({state:'hidden'});
    assert.deepEqual(reads,[{url:proto}]);
    await body.locator('a[href*="/file/KasiTestFile"]').waitFor();
    await page.keyboard.press('Enter');
    await button('格式工具栏').click();
    await button('插入 Figma 设计稿').click();
    await input.fill('https://figma.com.example.com/design/foreign/file');
    await button('插入快照').click();
    await dialog.getByText(/请填写有效的 Figma/).waitFor();
    await input.fill(empty);
    await button('读取画框').click();
    await dialog.getByText(/未找到可用画框/).waitFor();
    await input.fill(unavailable);
    await button('插入快照').click();
    await dialog.getByText(/未获取到设计节点/).waitFor();
    await input.fill(file);
    await button('读取画框').click();
    await dialog.getByRole('combobox',{name:'画框'}).selectOption({label:'转赠'});
    await button('插入快照').click();
    await dialog.getByText('正在读取 Figma…').waitFor();
    assert(await button('保存现行口径').isDisabled());
    resume();
    await body.locator('img[src^="blob:"]').waitFor();
    assert.deepEqual(reads,[proto,empty,unavailable,file,node].map(url=>({url})));
    assert.deepEqual(saves,[]);
    await button('撤销').click();
    assert.equal(await body.locator('.pd-picture img').count(),0);
    await button('重做').click();
    await body.locator('.pd-picture img').click();
    await button('图片说明').click();
    await page.locator('.el-message-box input').fill('转赠确认页');
    await page.locator('.el-message-box').getByRole('button',{name:'确定'}).click();
    await button('Markdown').click();
    const markdown=await page.getByRole('textbox',{name:'Markdown 正文'}).inputValue();
    assert(markdown.includes('![转赠确认页]('+image+')') && markdown.includes('[Figma 原稿]('+node+')'),markdown);
    assert(markdown.includes('版本 42')&&markdown.includes('2026-12-23')&&!/blob:|Bearer/.test(markdown),markdown);
    await button('保存现行口径').click();
    await page.waitForFunction(()=>!document.querySelector('.fw-actions button.is-loading'));
    assert.deepEqual(saves,[markdown]);
    await open();
    await button('预览').click();
    await body.locator('img[alt="转赠确认页"]').waitFor();
    const original=body.getByRole('paragraph').filter({hasText:'版本 42'}).getByRole('link',{name:'Figma 原稿'});
    assert.equal(await original.getAttribute('href'),node);
    assert.equal(await original.getAttribute('target'),'_blank');
    assert.equal(reads.length,5);
    // In a table the snapshot and source must stay in the same Markdown cell.
    await button('Markdown').click();
    await page.getByRole('textbox',{name:'Markdown 正文'}).fill('| 链接 | 备注 |\n|---|---|\n| | 完成 |');
    await button('编辑').click();
    await page.setViewportSize({width:375,height:800});
    await paste(node,body.locator('td').first());
    await input.waitFor();
    assert(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await button('插入快照').click();
    await body.locator('td img[src^="blob:"]').waitFor();
    await button('Markdown').click();
    const table=page.getByRole('textbox',{name:'Markdown 正文'});
    await table.fill((await table.inputValue())+'\n\n正文');
    await button('预览').click();
    await body.locator('td img[src^="blob:"]').waitFor();
    assert.equal(await body.locator('td').count(),2);
    assert.equal(await body.locator('td a').getAttribute('href'),node);
    assert.equal(await body.locator('td').last().textContent(),'完成');
    assert.equal(reads.length,6);
    assert.equal(saves.length,1);
    assert.deepEqual(errors,[]);
    console.log('OK PRD Figma paste, error, link only, frame selection, undo, caption, saved preview, mobile, Markdown table');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
