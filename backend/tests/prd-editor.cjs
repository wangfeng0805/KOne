// Exercise the real workspace and bundled editor. No login, third-party assets or AI calls.
const { chromium } = require('playwright');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '../../frontend');
const origin = 'http://fixture.test';
const base = '/api/enterprise/features';
const img = base + '/501/images/' + 'a'.repeat(32) + '?library_id=1';
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
  try {
    const page = await browser.newPage({ viewport:{width:1440,height:960} });
    page.setDefaultTimeout(5000);
    const errors = [], writes = [], authorizations = [], checks = [];
    let pm = false, file, precheckConflict;
    const header = {id:'header-202701',name:'202701抬头样式',builtin:true,
      body:'# 次卡退款\n\n| 文档信息 | | | |\n|---|---|---|---|\n| 产品名称： | 会员卡 | 文档版本号： | 1.0 |\n| 产品负责： | 产品甲 | 文档创建日期： | 2027-01-01 |\n| 产品评审通过日期： | | 技术评审通过日期： | |\n| 禅道迭代链接 | | | |\n| 设计链接 | | | |\n| 参考交互链接 | | | |\n\n| 修订信息 | | | | |\n|---|---|---|---|---|\n| 版本编号 | 时间 | 修改者 | 修订内容 | 备注 |\n| 1.0 | 2027-01-01 | 产品甲 | 文档创建 | |\n| | | | | |\n| | | | | |'};
    let templates = {items:[header],default_id:header.id,revision:0};
    const productUser = {id:2,username:'product',role:'member',jobs:['PM'],agents:{product:{name:'产品 Agent',readonly:true}}};
    page.on('pageerror', e => errors.push(e.message));
    const time = '2026-12-22T08:00:00+00:00';
    const original = '## 转赠规则\n\n每张次卡只能转赠一次。\n\n|条件|结果|\n|---|---|\n|已转赠|禁止再次转赠|';
    const doc = { id:501, name:'次卡转赠', product:'会员卡', module_name:'次卡', status:'draft',
      updated_at:time, current_prd:original, docs:[{id:1,title:'历史需求'}], suggested_docs:[], cases:[], stories:[] };
    await page.route('**/*', route => {
      const req=route.request(), url=new URL(req.url()), p=url.pathname;
      const ok=json=>route.fulfill({json});
      if(url.origin!==origin){ errors.push(url.origin); return route.abort(); }
      if(p==='/' || p.startsWith('/static/'))return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/auth/me')return ok(pm ? productUser : {id:1,username:'admin',role:'admin',agents:{kasiqa:{name:'测试 Agent'}}});
      if(p==='/api/libraries')return ok([{id:1,name:'样例库'}]);
      if(p==='/api/meta')return ok({case_types:[],stages:[],statuses:{active:'正常'},sources:{}});
      if(p==='/api/platform')return ok({agents:{},spaces:[]});
      if(p===base+'/file-options')return ok({
        product_groups:{标准产品:['会员卡','停车管理']},product_modules:{会员卡:['次卡','权益卡'],停车管理:['车场']}
      });
      if(p===base+'/templates'){
        if(req.method()==='PUT'){
          const change=req.postDataJSON();
          templates={...change,items:[header,...change.items],revision:templates.revision+1};
        }
        return ok(templates);
      }
      if(p===base+'/502/template')return ok({body:templates.items.find(t=>t.id===req.postDataJSON().template_id).body});
      if(p===base+'/files'){
        if(req.method()==='GET')return ok({items:file?[file]:[]});
        file={...req.postDataJSON(),id:502,is_file:true,updated_at:time,status:'draft',current_prd:header.body,
          docs:[],suggested_docs:[],stories:[],cases:[]};
        return ok(file);
      }
      if(p===base+'/502'){
        if(req.method()==='PUT'){
          if(pm && 'status' in req.postDataJSON())errors.push('PM attempted to change verification');
          Object.assign(file,req.postDataJSON());
        }
        return ok(file);
      }
      if(p===base+'/tree')return ok({products:[{product:doc.product,category:'标准产品',modules:[]}]});
      if(p===base)return ok({items:[doc]});
      if(p===base+'/ensure-scope')return ok(doc);
      if(p===base+'/501'){
        if(req.method()==='PUT'){writes.push(req.postDataJSON());Object.assign(doc,writes.at(-1));}
        return ok(doc);
      }
      if(p===base+'/501/images')return ok({url:img});
      if(p===base+'/501/precheck' && req.method()==='POST'){
        checks.push(req.postDataJSON());
        if(precheckConflict)return route.fulfill({status:409,json:{detail:precheckConflict}});
        return ok({mode:'local',warnings:['未接入模型'],findings:[],rule_count:0,token:'fixture'});
      }
      if(p+url.search===img){
        if(req.headers().authorization!=='Bearer fixture')errors.push('unprotected read');
        return route.fulfill({contentType:'image/png',body:png});
      }
      if(p===base+'/501/revisions')return ok({items:[
        {id:7,created_at:time,actor:'test',chars:6,publication_status:'current'},
        {id:1,created_at:time,actor:'test',chars:5,publication_status:'archived'}
      ]});
      if(p===base+'/501/revisions/7')return ok({id:7,current_prd:'## 评审版正文',created_at:time,actor:'test'});
      if(p===base+'/501/revisions/1')return ok({id:1,current_prd:'## 旧版正文',created_at:time,actor:'test'});
      if(p===base+'/501/promote'){
        authorizations.push(req.postDataJSON());
        doc.review_publication.status='current';
        return ok({feature:doc,source:doc.promoted_source});
      }
      if(p.endsWith('/engagement'))return ok({likes_count:0,liked:false,likers:[],comments:[]});
      if(p.endsWith('/like'))return ok({likes_count:1,liked:true,likers:['admin']});
      if(p.endsWith('/comments') && req.method()==='POST')return ok({id:99,actor:'admin',actor_name:'管理员',content:req.postDataJSON().content,images:[],created_at:time});
      if(p.endsWith('/ask'))return ok({answer:'小卡建议：补充并发锁异常边界。',memories_used:1,sources:[]});
      if(p===base+'/501/synthesize')return ok({draft_prd:'## 补充规则',doc_refs:[]});
      if(p.endsWith('/archive/stats'))return ok({products:[],by_status:{},repos:[],doc_types:[]});
      if(p.endsWith('/scope'))return ok({projects:[],customers:[],tags:[]});
      return ok(['/api/jobs','/api/libraries/1/modules'].includes(p)?[]:{items:[],total:0,options:{}});
    });
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    const button=name=>page.getByRole('button',{name,exact:true}).first();
    async function open(){
      await page.goto(origin);
      await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click();
      if(await page.getByRole('dialog',{name:'产品知识问答'}).isVisible()) await page.keyboard.press('Escape');
      await page.locator('.ft-label').first().click();
      await button('查看 / 编辑现行 PRD').click();
      await page.locator('.prd-editor .ProseMirror').waitFor();
    }
    await open();
    const body=page.locator('.prd-editor .ProseMirror');
    assert.equal(await body.locator('h2').textContent(),'转赠规则');
    assert.equal(await body.locator('td').count(),2);
    const precheck=page.getByRole('dialog',{name:'PRD 预检'});
    await button('AI 预检').click();
    await precheck.waitFor();
    assert.match(await precheck.innerText(),/已保存.*正文/);
    assert.match(await precheck.innerText(),/次卡转赠/);
    assert.match(await precheck.innerText(),/当前模型.*脱敏.*现行规则/);
    assert.deepEqual(checks,[]);
    await button('开始预检').click();
    await precheck.getByText(/未接入模型/).waitFor();
    assert.match(await precheck.innerText(),/未匹配到可引用的现行规则/);
    assert.deepEqual(checks,[{library_id:1,expected_updated_at:time,confirmed:true}]);
    assert.equal(writes.length,0);
    await page.keyboard.press('Escape');
    await precheck.waitFor({state:'hidden'});
    await button('AI 预检').click();
    await button('开始预检').waitFor();
    assert.doesNotMatch(await precheck.innerText(),/未接入模型/);
    precheckConflict='现行规则已变化，请重新预检。';
    await button('开始预检').click();
    await precheck.getByRole('alert').filter({hasText:'现行规则已变化'}).waitFor();
    precheckConflict='';
    await precheck.getByRole('button',{name:'重试',exact:true}).click();
    await precheck.getByText(/未接入模型/).waitFor();
    precheckConflict='PRD 已更新，请重新加载。';
    doc.summary='更新后的摘要';
    await button('重新预检').click();
    await button('重新加载正文').click();
    await precheck.waitFor({state:'hidden'});
    await page.waitForFunction(()=>document.querySelector('input[placeholder^="一句话概述"]')?.value==='更新后的摘要');
    assert.ok(await button('保存现行口径').isEnabled());
    precheckConflict='';
    // Clean Feishu canvas: classic toolbar hidden by default, toggleable on demand
    assert.equal(await page.locator('.pd-tools').count(), 0);
    await button('格式工具栏').click();
    assert(await button('撤销').isDisabled());
    assert(await body.locator('table').evaluate(t=>t.offsetWidth>t.parentElement.clientWidth*0.7));
    await button('预览').click();
    await button('Markdown').click();
    const source=page.getByRole('textbox',{name:'Markdown 正文'});
    assert.equal(await source.inputValue(),original);
    await button('编辑').click();
    await body.locator('p').first().click();
    await page.keyboard.press('End');
    await page.keyboard.press('Enter');
    await page.keyboard.type('/');
    await page.locator('.prd-slash').getByText('二级标题').click();
    await page.keyboard.insertText('验收条件');
    await page.keyboard.press('Enter');
    await button('表格').click();
    await page.waitForFunction(()=>document.querySelectorAll('.prd-editor table').length===2);
    await button('添加一行').click();
    assert.equal(await body.locator('table').first().locator('tr').count(),4);
    await body.locator('h2').first().click();
    await page.keyboard.press('End');
    await page.keyboard.press('Enter');
    await body.evaluate((el,data)=>{
      const dt=new DataTransfer();
      dt.items.add(new File([Uint8Array.from(data)],'test.png',{type:'image/png'}));
      el.dispatchEvent(new ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData:dt}));
    }, [...png]);
    await body.locator('img[src^="blob:"]').waitFor();
    await body.locator('.pd-picture img').click();
    await button('图片说明').click();
    await page.locator('.el-message-box input').fill('转赠入口');
    await page.locator('.el-message-box').getByRole('button',{name:'确定'}).click();
    await body.locator('img[alt="转赠入口"]').waitFor();
    assert.equal(await page.locator('.knowledge-filters .el-tag').count(),0);
    assert(await button('同步至 AI 知识库').isDisabled());
    await button('AI 预检').click();
    await page.getByText(/请先保存.*再预检/).first().waitFor();
    assert.ok(!await precheck.isVisible());
    assert.equal(checks.length,4);
    console.log('PASS editor precheck requires confirmation and a saved PRD');
    await button('保存现行口径').click();
    await page.waitForFunction(()=>!document.querySelector('.fw-actions button.is-loading'));
    assert.equal(writes.length,1);
    const saved=writes[0].current_prd;
    assert.equal(writes[0].expected_updated_at,time);
    assert(saved.includes('## 验收条件') && saved.includes(img) && saved.includes("![转赠入口]") && !/blob:|token=/.test(saved));
    // The approved PRD version differs from both the working copy and the search index revision.
    doc.review_publication={status:'current',revision_id:7,published_at:time};
    doc.promoted_source={id:10,revision:22,folder:'会员卡',content_current:false,parts:1};
    await open();
    assert.match(await page.locator('.fw-title-row').innerText(),/AI 知识库生效中 · R7/);
    assert.doesNotMatch(await page.locator('.fw-head').innerText(),/R22|重新同步|待更新/);
    assert.match(await page.locator('.fw-head').innerText(),/保存草稿不影响已发布版本/);
    await body.locator('img[src^="blob:"]').waitFor();
    assert.equal(await body.locator('table').count(),2);
    await button('Markdown').click();
    await source.fill(original+'\n\n~~~mermaid\nflowchart LR\n A[提交] --> B[审核]\n~~~\n\n![外部图片](https://external.invalid/a.png)\n\n<img src=x onerror=alert(1)>');
    await button('预览').click();
    await body.locator('img[alt="流程图"]').waitFor();
    // Exercise Feishu-style whiteboard (dblclick diagram image, floating rail, 8 preset templates, theme switcher)
    await button('编辑').click();
    await body.locator('.pd-diagram').first().dblclick();
    const dg = page.getByRole('dialog',{name:'可视化画板（支持拖拉拽）'});
    await dg.waitFor();
    assert.equal(await dg.locator('.dg-node').count(), 2);
    await dg.getByRole('button',{name:'图形'}).click();
    await dg.locator('.dg-pop-shape').first().click();
    assert.equal(await dg.locator('.dg-node').count(), 3);
    await dg.getByRole('button',{name:'主题配色'}).click();
    await dg.getByRole('button',{name:'简约蓝'}).click();
    await dg.getByRole('button',{name:'模板库'}).click();
    assert.equal(await dg.locator('.dg-tpl-card').count(), 8);
    await dg.locator('.dg-tpl-card').first().click();
    await dg.getByRole('button',{name:'应用到 PRD'}).click();
    await dg.waitFor({state:'hidden'});
    await body.locator('img[alt="流程图"]').waitFor();
    await button('Markdown').click();
    const dgSrc = await source.inputValue();
    assert(dgSrc.includes('%% @kone-diagram ') && dgSrc.includes('打开应用'));
    await button('预览').click();
    await body.locator('img[alt="流程图"]').waitFor();
    // Exercise Feishu bottom Like, Comment & right-side Ask Xiaoka drawer
    await button('编辑').click();
    await page.locator('.pd-like-btn').click();
    await page.locator('.pd-like-caption').getByText('1 人已赞').waitFor();
    await page.locator('.pd-comment-input-row input').fill('这里补充下异常场景');
    await page.locator('.pd-comment-send').click();
    await page.locator('.pd-comment-body').getByText('这里补充下异常场景').waitFor();
    await button('问问小卡').click();
    await page.locator('.pd-ai-panel').getByRole('button',{name:'基于这段描述提炼核心测试点'}).click();
    await page.locator('.pd-ai-panel').getByText('补充并发锁异常边界').waitFor();
    await page.locator('.pd-ai-panel').getByRole('button',{name:'关闭小卡'}).click();
    await button('版本历史').click();
    const history=page.locator('.pd-history');
    await history.getByRole('button',{name:/R7.*AI 知识库生效中/}).waitFor();
    await page.setViewportSize({width:320,height:568});
    assert.ok(await history.locator('.pd-hist-tabs').evaluate(el=>el.clientHeight<40));
    await history.getByRole('button',{name:/R1.*AI 知识库已归档/}).click();
    await page.locator('.pd-hist-preview h2').getByText('旧版正文').waitFor();
    assert.match(await history.locator('.pd-hist-topbar').innerText(),/历史版本 R1/);
    assert.ok(await history.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.setViewportSize({width:1440,height:960});
    await page.locator('.pd-hist-tabs').getByRole('button',{name:'差异对比'}).click();
    await page.getByText('## 旧版正文',{exact:false}).first().waitFor();
    await button('恢复至编辑区').click();
    await page.getByRole('button',{name:'确认恢复'}).click();
    await body.getByText('旧版正文').waitFor();
    assert.equal(writes.length,1);
    await button('AI 合成现行 PRD').click();
    await button('开始合成初稿').click();
    await button('追加到正文末尾').click();
    await body.getByText('补充规则').waitFor();
    assert(await body.getByText('旧版正文').isVisible());
    assert.equal(writes.length,1);
    await button('专注模式').click();
    await page.setViewportSize({width:390,height:800});
    assert(await page.locator('.prd-editor').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.keyboard.press('Escape');
    await page.setViewportSize({width:1440,height:960});
    for(const [status,label] of [['restricted','仅限人工查阅'],['revoked','AI 知识库已撤回']]) {
      doc.review_publication.status=status;
      await open();
      await page.locator('.fw-title-row').getByText(label,{exact:false}).waitFor();
      assert.equal(await button('重新同步 AI 知识库').count(),0);
      await button('恢复评审版授权').click();
      const auth=page.getByRole('dialog',{name:'恢复评审版授权'});
      assert.match(await auth.innerText(),/R7.*草稿/);
      const confirm=auth.getByRole('button',{name:'确认恢复授权'});
      assert.ok(await confirm.isDisabled());
      await auth.getByText('确认恢复团队共享并允许小卡引用该评审版').click();
      if(status==='revoked')await auth.getByText('同时允许产品知识助手引用').click();
      await confirm.click();
      await auth.waitFor({state:'hidden'});
      assert.equal(authorizations.at(-1).expected_source_revision,22);
      assert.equal(authorizations.at(-1).allow_ai,true);
      assert.equal(authorizations.at(-1).allow_product,status==='revoked');
      assert.ok(!('current_prd' in authorizations.at(-1)));
      assert.match(await page.locator('.fw-title-row').innerText(),/AI 知识库生效中 · R7/);
    }
    assert.equal(authorizations.length,2);
    for (const productOnly of [false, true]) {
      pm = productOnly;
      file = null;
      await page.setViewportSize({width:1440,height:960});
      await page.goto(origin);
      await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click();
      if(await page.getByRole('dialog',{name:'产品知识问答'}).isVisible()) await page.keyboard.press('Escape');
      if(!pm) await page.locator('.ft-label').first().click();
      await button('＋ 新建 PRD').click();
      const dialog = page.getByRole('dialog',{name:'新建 PRD'});
      const product = dialog.getByRole('combobox',{name:'所属产品'});
      const module = dialog.getByRole('combobox',{name:'所属模块'});
      const pick = async (control, name) => {
        await control.locator('xpath=ancestor::div[contains(@class,"el-select__wrapper")]').click();
        await control.fill(name.slice(0,1));
        await page.getByRole('option',{name, exact:true}).click();
      };
      if(pm) {
        await module.waitFor();
        assert(await module.isDisabled());
        await pick(product,'停车管理');
        await pick(module,'车场');
        await pick(product,'会员卡');
        assert.equal(await dialog.getByText('车场',{exact:true}).count(),0);
      } else await dialog.getByText('会员卡',{exact:true}).waitFor();
      await dialog.getByRole('combobox',{name:'文档模板'}).locator('option:checked').waitFor({state:'attached'});
      assert.equal(await dialog.getByRole('combobox',{name:'文档模板'}).inputValue(),header.id);
      await dialog.getByLabel('文档标题').fill('次卡退款');
      await pick(module,'次卡');
      await dialog.getByRole('button',{name:'创建并编辑'}).click();
      await body.waitFor();
      assert.ok(await button('AI 预检').isEnabled());
      await body.locator('th[colspan="4"]').getByText('文档信息').waitFor();
      assert.equal(await body.locator('td[colspan="3"]').count(),3);
      await body.locator('th[colspan="5"]').getByText('修订信息').waitFor();
      await body.locator('td[colspan="3"]').first().click();
      await page.keyboard.type('https://example.org/iteration');
      // Verify table width/size controls & reset on template header table
      const infoTable = body.locator('table[data-prd-table="info"]');
      const fullW = await infoTable.evaluate(t => t.getBoundingClientRect().width);
      await button('窄 70%').click();
      assert.equal(await infoTable.getAttribute('data-table-width'), '70');
      const narrowW = await infoTable.evaluate(t => t.getBoundingClientRect().width);
      assert(narrowW < fullW * 0.85, `expected narrow table (${narrowW}) < 85% of full (${fullW})`);
      await button('紧凑').click();
      assert.equal(await infoTable.getAttribute('data-table-size'), 'sm');
      await button('重置列宽').click();
      assert.equal(await infoTable.getAttribute('data-table-width'), null);
      assert.equal(await infoTable.getAttribute('data-table-size'), null);
      await button('Markdown').click();
      assert((await source.inputValue()).includes('https://example.org/iteration'));
      await button('编辑').click();
      await body.locator('td[colspan="3"]').first().getByText('https://example.org/iteration').waitFor();
      const chooser=page.locator('.pd-head').getByLabel('加载 PRD 模板');
      await chooser.waitFor();
      if(!pm){
        await button('模板管理').click();
        const manage=page.getByRole('dialog',{name:'PRD 模板管理'});
        // Builtin template defaults to visual preview with styled header tables
        await manage.locator('.pt-preview-doc table[data-prd-table="info"] th[colspan="4"]').getByText('文档信息').waitFor();
        await manage.locator('.pt-preview-doc table[data-prd-table="log"] th[colspan="5"]').getByText('修订信息').waitFor();
        await manage.getByRole('button',{name:'新建模板'}).click();
        await manage.getByLabel('模板名称').fill('简版需求');
        await manage.getByLabel('模板正文').fill('# 验收标准');
        await manage.getByRole('button',{name:'保存设置'}).click();
        await manage.waitFor({state:'hidden'});
      }else assert.equal(await button('模板管理').count(),0);
      await chooser.selectOption({label:'简版需求'});
      await page.locator('.el-message-box').getByRole('button',{name:'取消',exact:true}).click();
      await body.getByText('文档信息').waitFor();
      await chooser.selectOption({label:'简版需求'});
      await button('替换正文').click();
      await body.getByText('验收标准').waitFor();
      assert.equal(file.current_prd,header.body);
      assert.equal(file.product, '会员卡');
      assert.equal(file.module_name, '次卡');
      if(pm) {
        assert.equal(await button('AI 合成现行 PRD').count(),0);
        assert.equal(await page.locator('.ak-panel').count(),0);
      }
      await button('Markdown').click();
      await source.fill('## 退款规则');
      await button('保存 PRD').click();
      await page.waitForFunction(()=>!document.querySelector('.fw-actions button.is-loading'));
      assert.equal(file.current_prd,'## 退款规则');
      await button('＋ 新建 PRD').click();
      assert.equal(await dialog.getByLabel('文档标题').inputValue(),'');
      await dialog.getByText('次卡',{exact:true}).waitFor();
      await dialog.getByRole('button',{name:'取消'}).click();
      await button('← 返回文档列表').click();
      if(pm)file.review_publication={status:'revoked',revision_id:31,published_at:time};
      await page.locator('.prd-file-list').getByText('次卡退款').click();
      await body.getByText('退款规则').waitFor();
      if(pm) {
        assert.match(await page.locator('.fw-head').innerText(),/AI 知识库已撤回 · R31/);
        assert.equal(await button('恢复评审版授权').count(),0);
      }
    }
    pm=false;
    await page.goto(origin);
    await page.locator('.workspace-nav').getByText('平台管理',{exact:true}).click();
    await page.getByRole('navigation',{name:'平台管理菜单'}).getByRole('button',{name:'PRD 模板管理'}).click();
    const settings=page.getByRole('dialog',{name:'PRD 模板管理'});
    await settings.getByRole('button',{name:'简版需求'}).click();
    await settings.getByLabel('默认模板').selectOption({label:'简版需求'});
    await settings.getByRole('button',{name:'保存设置'}).click();
    await settings.waitFor({state:'hidden'});
    assert.equal(templates.default_id,templates.items[1].id);
    assert.deepEqual(errors,[]);
    console.log('OK PRD rich editor, Markdown, table, slash, clipboard, preview, revision, mobile');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
