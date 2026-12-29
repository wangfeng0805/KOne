// Standalone offline guide contract. No network, real screenshots or model calls.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const frontend = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:768}});
    page.setDefaultTimeout(3500);
    const errors = [];
    page.on('pageerror', e=>errors.push(e.message));
    await page.setContent('<div id="app"><input id="draft" value="未保存"/><button @click="open=true">打开</button><operation-guide v-if="open" :api="api" :mode="mode" @close="open=false"></operation-guide></div>');
    for (const file of ['vendor/index.css','app.css','platform.css','workbench.css','model-modes.css','operation-guide.css']) await page.addStyleTag({path:path.join(frontend,file)});
    for (const file of ['vendor/vue.global.prod.js','operation-guide.js']) await page.addScriptTag({path:path.join(frontend,file)});
    await page.evaluate(() => {
      window.calls = [];
      const articles = [
        {id:'intro',title:'快速入门',group:'导读',summary:'先选任务',steps:['进入工作台'],tips:['保存草稿'],keywords:[],related:['tests'],questions:[{text:'如何入门？',answer:['先选任务']}]},
        {id:'tests',title:'生成用例',group:'测试',summary:'阅读 <b>文档</b>',steps:['填写编号'],tips:['确认测试点'],keywords:['Story'],related:['intro'],questions:[{text:'怎么输入需求号？',answer:['填写编号']},{text:'下一步做什么？',answer:['确认测试点']}]}
      ];
      async function api(url,opts) {
        if (url==='/api/guide') {
          if(window.offline) throw Error('无法读取手册');
          return {articles};
        }
        if (url!=='/api/guide/ask' || opts.method!=='POST') throw Error('错误请求');
        const data = opts.body;
        window.calls.push([data.get('question'),data.get('article_id'),data.get('image')?.type||'', [...data.keys()]]);
        window.latestGrant = data.get('allow_cloud_image');
        if (window.rejectAsk) throw Error('请重试');
        const sources = [{id:'tests',title:'生成用例'}];
        if (window.manual) return {answer:'请先填写需求编号',sources,route:'manual',model:'',fallback:false};
        await new Promise(resolve => {window.finishAnswer=resolve});
        const route = window.fallback ? 'fallback' : 'model';
        return {answer:'<em>答案</em>',sources,route,model:window.fallback?'':'Qwen',fallback:!!window.fallback};
      }
      window.vm = Vue.createApp({components:{OperationGuide}, data:()=>({open:true,mode:'hybrid'}), methods:{api}}).mount('#app');
    });
    const b = name => page.getByRole('button',{name,exact:true});
    const question = page.getByRole('textbox',{name:'操作问题'});
    const search = page.getByRole('searchbox');
    const modal = page.getByRole('dialog');
    const call = () => page.evaluate(()=>window.calls);
    const settle = async () => { await page.evaluate(()=>window.finishAnswer()); await page.getByText('<em>答案</em>').waitFor(); };
    await modal.waitFor();
    await page.getByRole('heading',{name:'快速入门'}).waitFor();
    assert.ok(await b('发送').isDisabled());
    assert.ok(await question.evaluate(el=>document.activeElement===el));
    for (const width of [1366, 1024]) {
      await page.setViewportSize({width,height:720});
      for (const selector of ['.og-dialog','.og-nav','.og-reader','.og-ask']) {
        assert.ok(await page.locator(selector).evaluate(el=>el.scrollWidth<=el.clientWidth),selector);
      }
    }
    await page.getByText(/文字提问先查手册/).waitFor();
    await page.getByText(/未匹配的文字问题/).waitFor();
    await question.fill('还没写完');
    await b('如何入门？').click();
    const faqAnswer = page.locator('.og-faq-answer');
    assert.equal(await faqAnswer.innerText(),'先选任务');
    await page.locator('.og-nav button').filter({hasText:'生成用例'}).click();
    await b('下一步做什么？').press('Enter');
    assert.equal(await faqAnswer.innerText(),'确认测试点');
    await search.fill('需求号');
    await search.press('Enter');
    assert.equal(await faqAnswer.innerText(),'填写编号');
    assert.equal(await b('下一步做什么？').count(),0);
    await b('阅读本章 →').click();
    assert.equal(await question.inputValue(),'还没写完');
    assert.deepEqual(await call(),[]);
    await search.fill('story');
    await search.press('Enter');
    await page.getByRole('heading',{name:'生成用例'}).waitFor();
    await page.getByText('阅读 <b>文档</b>').waitFor();
    await page.locator('.og-related').getByText('快速入门').click();
    await question.fill('如何生成用例');
    await question.dispatchEvent('keydown',{key:'Enter', isComposing:true});
    await question.press('Shift+Enter');
    assert.equal(await question.inputValue(),'如何生成用例\n');
    assert.equal((await call()).length,0);
    await question.press('Enter');
    assert.ok(await b('发送中').isDisabled());
    assert.deepEqual(await call(),[['如何生成用例','intro','',['question','article_id']]]);
    await page.locator('.og-instant').getByText('生成用例').click({timeout:2000});
    await page.getByRole('heading',{name:'生成用例'}).waitFor();
    assert.equal((await call()).length, 1);
    await settle();
    assert.equal(await page.locator('.og-source-label').innerText(),'模型解答 · Qwen');
    await page.evaluate(()=>window.manual=true);
    await question.fill('怎么填写编号？');
    await question.press('Enter');
    await page.getByText('请先填写需求编号').waitFor();
    assert.equal(await page.locator('.og-source-label').innerText(),'手册直答 · 未调用模型');
    assert.equal((await call()).length, 2);
    assert.equal(await page.locator('.og-instant').count(),0);
    assert.ok(await b('发送').isDisabled());
    await page.evaluate(()=>window.manual=false);
    await page.locator('.og-sources').getByText('生成用例').click();
    await page.getByRole('heading',{name:'生成用例'}).waitFor();
    const file = page.locator('input[type=file]');
    await file.setInputFiles({name:'text.txt',mimeType:'text/plain',buffer:Buffer.from('abc')});
    await page.getByRole('alert').filter({hasText:'PNG'}).waitFor();
    await file.setInputFiles({name:'large.jpg',mimeType:'image/jpeg',buffer:Buffer.alloc(5*1024*1024+1)});
    await page.getByRole('alert').filter({hasText:'5 MB'}).waitFor();
    const image = await page.evaluate(()=>document.createElement('canvas').toDataURL().split(',')[1]);
    await file.setInputFiles({name:'a.png',mimeType:'image/png',buffer:Buffer.from(image,'base64')});
    await page.locator('.og-faq-toggle').click();
    await b('怎么输入需求号？').click();
    assert.equal(await faqAnswer.innerText(),'填写编号');
    await b('阅读本章 →').click();
    await page.getByAltText('待发送截图').waitFor();
    assert.equal((await call()).length,2);
    await b('移除截图').click();
    assert.ok(await b('发送').isDisabled());
    for (const action of ['drop','paste']) {
      await question.evaluate((el,{action,image})=>{
        const data = new DataTransfer();
        data.items.add(new File([Uint8Array.from(atob(image),c=>c.charCodeAt(0))],'demo.png',{type:'image/png'}));
        el.dispatchEvent(action==='paste'?new ClipboardEvent(action,{clipboardData:data,bubbles:true}):new DragEvent(action,{dataTransfer:data,bubbles:true}));
      },{action,image});
      await page.getByAltText('待发送截图').waitFor();
      if(action==='drop') await b('移除截图').click();
    }
    await page.evaluate(()=>window.rejectAsk=true);
    await b('发送').click();
    await page.getByRole('alert').filter({hasText:'请重试'}).waitFor();
    await page.getByAltText('待发送截图').waitFor();
    await page.evaluate(()=>{window.rejectAsk=false; window.fallback=true});
    await b('发送').click();
    await settle();
    assert.equal(await page.locator('.og-source-label').innerText(),'手册参考 · 模型未能作答');
    assert.deepEqual((await call()).at(-1),['','tests','image/png',['question','article_id','image']]);
    assert.equal(await page.evaluate(()=>window.latestGrant),null);
    assert.equal(await b('下载手册').count(),0);
    await page.keyboard.press('Escape');
    await modal.waitFor({state:'detached'});
    assert.equal(await page.locator('#draft').inputValue(),'未保存');
    await page.setViewportSize({width:375,height:667});
    await page.evaluate(()=>{window.vm.mode='cloud'; window.offline=true});
    await b('打开').click();
    await page.getByRole('alert').filter({hasText:'无法读取手册'}).waitFor();
    await page.evaluate(()=>window.offline=false);
    await b('重试').click();
    await page.locator('.og-faq-toggle').filter({hasText:'3'}).click();
    await b('查看其他章节').click();
    await search.fill('需求号');
    await page.locator('.og-nav button').filter({hasText:'生成用例'}).click();
    await b('怎么输入需求号？').click();
    assert.equal(await faqAnswer.innerText(),'填写编号');
    assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await b('阅读本章 →').click();
    await b('提问').click();
    await question.waitFor();
    await page.getByText(/云端视觉模型/).waitFor();
    await page.getByText(/需求数据直答和手册直答不会发往云端/).waitFor();
    assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth));
    const consent=page.getByRole('checkbox',{name:/同意本次将截图发送到云端/});
    const putPicture=()=>file.setInputFiles({name:'a.png',mimeType:'image/png',buffer:Buffer.from(image,'base64')});
    await putPicture();
    assert.ok(await b('发送').isDisabled());
    const before=(await call()).length;
    await question.press('Enter');
    assert.equal((await call()).length,before);
    await consent.check();
    await putPicture();
    assert.ok(!await consent.isChecked(),'更换图片后不能复用之前的授权');
    await consent.check();
    await page.evaluate(()=>{window.vm.mode='chatgpt';window.rejectAsk=true});
    assert.ok(await b('发送').isDisabled(),'切换模型模式后重新确认截图传输');
    await consent.check();
    await b('发送').click();
    await page.getByRole('alert').filter({hasText:'请重试'}).waitFor();
    assert.equal(await page.evaluate(()=>window.latestGrant),'true');
    assert.ok(!await consent.isChecked(),'重试时须重新授权');
    await page.evaluate(()=>window.rejectAsk=false);
    for(const mode of ['chatgpt','cloud']){
      await page.evaluate(mode=>window.vm.mode=mode,mode);
      if(mode==='cloud')await putPicture();
      await consent.check();
      await b('发送').click();
      await settle();
      assert.equal(await page.evaluate(()=>window.latestGrant),'true');
      assert.equal(await consent.count(),0);
    }
    await b('目录').click();
    await search.fill('测试');
    await page.locator('.og-nav').getByText('生成用例').click();
    await page.getByRole('heading',{name:'生成用例'}).waitFor();
    await b('关闭操作指引').click();
    await modal.waitFor({state:'detached'});
    assert.deepEqual(errors,[]);
    console.log('operation-guide browser checks passed');
  } finally {
    await browser.close();
  }
})().catch(e=>{console.error(e);process.exitCode=1});
