const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const ui = path.resolve(__dirname,'../../frontend');
(async()=>{
  const browser = await chromium.launch({channel:'chromium',headless:true,chromiumSandbox:true,
    executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:820}});
    page.setDefaultTimeout(4000);
    const errors=[], posts=[];
    let rejectSkip=false;
    page.on("pageerror",e=>errors.push(e.message));
    const files = [{name:'博思高对接文档.doc',size:'561 kB',bytes:561000},
      {name:'飞进车辆管理系统方案说明.pdf',size:'41.6 MB',bytes:41600000},
      {name:'深富士接口文档.docx',size:'1.1 MB',bytes:1100000}].map((f,i)=>({...f,key:'f'+i,status:'pending'}));
    files[0].status='failed';
    files[0].message='语雀未提供附件下载按钮，请检查权限或手动上传';
    const zfiles=[{name:'禅道样本.txt',size:'6 B',bytes:6,status:'pending',key:'z1'}];
    const card={type:'zentao_story',story:{id:1225,title:'3个停车场系统对接'},job_id:'one',meta:{},
      taskSources:[{title:'对接文档',url:'https://www.yuque.com/team/book/test',source_type:'yuque',type_label:'语雀文档',status:'ok',chars:0,files,scan:{complete:true,blocks:1}}],
      sources:[{title:'禅道需求',url:'https://fixture.test/story',source_type:'zentao_story',status:'ok',chars:166,files:zfiles}],attachment_ids:[1],tasks:[{id:4443,name:'测试'}],_phase:'done'};
    const job={title:'#1225 停车场',status:'tasks',id:'one',messages:[{role:'bot',cards:[card]}]};
    await page.route('**/*',route=>{
      const req=route.request(), {pathname} = new URL(req.url());
      // The intentionally rejected request emits a diagnostic, not a second business operation.
      if (pathname === '/api/platform/runtime-logs/browser' && req.method() === 'POST') {
        const diagnostic = req.postDataJSON();
        assert.equal(diagnostic.kind, 'http');
        assert.equal(diagnostic.status, 409);
        return route.fulfill({json:{ok:true}});
      }
      if(pathname==='/' || pathname.startsWith('/static/'))
        return route.fulfill({path:path.join(ui,pathname==='/'?'index.html':pathname.slice(8))});
      if(pathname.endsWith('/review-files/f0/upload')){
        assert.match(req.headers()['content-type'],/multipart/);
        posts.push('manual');
        Object.assign(files[0],{status:'ok',chars:812,manual:true,attachment_id:3});
        card.attachment_ids.push(3);
        return route.fulfill({json:card});
      }
      if(req.method()==='POST') posts.push(req.postDataJSON());
      if(pathname==='/api/chat/stream'){
        return route.fulfill({contentType:'text/event-stream',body:'data: {"type":"done"}\n\n'});
      }
      if(pathname.endsWith('/review-files')){
        const body=req.postDataJSON();
        if(rejectSkip) return route.fulfill({status:409,json:{detail:'附件清单已变化，请重新打开任务'}});
        for(const f of [...files,...zfiles]){
          if(body.selected.includes(f.key))Object.assign(f,{status:'ok',chars:812});
          else if(body.skip_rest && f.status==='pending') f.status='skipped';
        }
        return route.fulfill({json:card});
      }
      const responses={'/api/auth/me':{username:'test'},'/api/libraries':[{id:1}],'/api/meta':{},
        '/api/libraries/1/modules':[],'/api/jobs':[job],'/api/jobs/one':job,
        '/api/integrations/status':{zentao:true},'/api/cases':{items:[],total:0}};
      return route.fulfill({json:responses[pathname]||{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await page.locator('.ks-qa:visible').getByText('AI对话',{exact:true}).click();
    await page.locator('.job-row').click();
    const panel=page.locator('.file-review');
    await panel.waitFor();
    const btn=name=>page.getByRole('button',{name});
    assert.equal(await panel.locator('input:checked').count(),0);
    assert.match(await panel.innerText(),/41.6 MB/);
    const materials=page.locator('.material-review');
    const analyze=materials.getByRole('button',{name:/分析测试范围/});
    const box=page.locator('.write-confirm:visible');
    assert.ok(await analyze.isEnabled(),'optional files must not disable analysis');
    assert.match(await materials.innerText(),/选填/);
    assert.doesNotMatch(await panel.innerText(),/未提供附件下载按钮/);
    assert.match(await panel.innerText(),/暂不支持自动下载/);
    assert.equal(await panel.getByRole('link',{name:/打开语雀/}).getAttribute('href'),'https://www.yuque.com/team/book/test');
    assert.equal(await panel.locator('input[type=checkbox]').count(),1);
    assert.equal(await panel.getByRole('button',{name:/上传附件/}).count(),3);
    await panel.getByText('禅道样本.txt',{exact:true}).click();
    assert.ok(await analyze.isDisabled(),'selected files must not be silently skipped');
    assert.match(await materials.innerText(),/已勾选.*禅道附件/);
    const [chooser]=await Promise.all([page.waitForEvent('filechooser'),
      panel.getByRole('button',{name:/上传附件.*博思高/}).click()]);
    await chooser.setFiles({name:files[0].name,mimeType:'application/msword',buffer:Buffer.alloc(561000)});
    assert.equal(posts.length,0);
    await page.locator('.write-confirm').getByText('确认执行').click();
    await panel.getByText(/812 字/).waitFor();
    assert.deepEqual(posts,['manual']);
    assert.equal(await panel.locator('input:checked').count(),1);
    await btn(/下载并解析所选/).click();
    await page.locator('.write-confirm').getByText('确认执行').click();
    await panel.getByText(/812 字/).nth(1).waitFor();
    assert.deepEqual(posts[1].selected,['z1']);
    assert.equal(posts[1].skip_rest,false);
    assert.equal(await panel.getByRole('button',{name:/下载并解析所选/}).count(),0);
    await analyze.waitFor();
    assert.ok(await analyze.isEnabled());
    assert.match(await materials.innerText(),/2 份.*附件/);
    const link=materials.locator('input[type=text]');
    await link.fill('https://www.yuque.com/team/book/unread');
    assert.ok(await analyze.isDisabled());
    assert.match(await materials.innerText(),/读取补充资料.*清空/);
    await box.waitFor({state:'hidden'});
    const note=materials.locator('textarea');
    await note.fill('核对正常场景');
    await note.press('Shift+Enter');
    assert.equal(await note.inputValue(),'核对正常场景\n');
    await note.press('Enter');
    assert.equal(await box.isVisible(),false,'an unread link must block the keyboard action');
    await link.clear();
    await note.press('Enter');
    await box.waitFor();
    for(const f of files.slice(1)){
      assert.ok((await box.innerText()).includes(f.name));
      assert.ok((await box.innerText()).includes(f.size));
    }
    assert.doesNotMatch(await box.innerText(),/博思高/);
    if(process.env.KASI_SHOTS) await box.screenshot({path:path.join(process.env.KASI_SHOTS,'confirm.png'),animations:'disabled'});
    await box.getByText('取消').click();
    assert.equal(posts.length,2,'cancel must not change the job');
    await note.clear();
    assert.ok(await analyze.isEnabled());
    if(process.env.KASI_SHOTS) {
      await page.setViewportSize({width:1500,height:1150});
      await page.locator('.conversation-view-actions button').click();
      await materials.screenshot({path:path.join(process.env.KASI_SHOTS,'materials.png'),animations:'disabled'});
      await page.locator('.conversation-view-actions button').click();
    }
    rejectSkip=true;
    await analyze.click();
    await box.getByText('跳过并分析',{exact:true}).click();
    await materials.getByText(/附件清单已变化/).waitFor();
    assert.equal(posts.length,3,'rejecting skip must not launch analysis');
    rejectSkip=false;
    await analyze.click();
    const sent=page.waitForResponse(r=>r.url().endsWith('/api/chat/stream'));
    await box.getByText('跳过并分析',{exact:true}).click();
    await sent;
    await panel.getByText('已跳过',{exact:true}).first().waitFor();
    assert.equal(posts.length,5);
    assert.deepEqual(posts[3],{pending:['f1','f2'],selected:[],skip_rest:true});
    assert.equal(posts[4].job_id,'one');
    assert.deepEqual(posts[4].attachment_ids,[1,3]);
    assert.equal(posts[4].message,'');
    // The original explicit skip action remains available.
    for(const f of files.slice(1)) f.status='pending';
    await page.locator('.job-row').click();
    await btn(/跳过剩余/).click();
    await page.locator('.write-confirm').getByText('确认执行').click();
    await panel.getByText('已跳过',{exact:true}).first().waitFor();
    assert.equal(posts.length,6);
    assert.deepEqual(posts[5].selected,[]);
    assert.ok(await analyze.isEnabled());
    const direct=page.waitForResponse(r=>r.url().endsWith('/api/chat/stream'));
    await analyze.click();
    await direct;
    assert.equal(posts.length,7);
    assert.deepEqual(posts[6].attachment_ids,[1,3]);
    card.taskSources[0].scan_error='读取不完整';
    await page.locator('.job-row').click();
    await materials.getByText(/语雀.*未读/).first().waitFor();
    assert.ok(await analyze.isDisabled());
    card.taskSources=[];
    card._phase='confirm';
    zfiles[0].status='pending';
    await page.locator('.job-row').click();
    const skipTasks=btn('跳过，仅用需求分析');
    await skipTasks.waitFor();
    assert.ok(await skipTasks.isEnabled(),'unselected optional files can be handled after task selection');
    await skipTasks.click();
    await box.getByText('确认执行').click();
    await materials.waitFor();
    assert.ok(await analyze.isEnabled());
    assert.equal(posts.length,7);
    assert.deepEqual(errors,[]);
    console.log('PASS: Yuque manual upload, no stale errors, ZenTao selection preserved, optional materials, explicit skip, stale review and direct analysis');
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
