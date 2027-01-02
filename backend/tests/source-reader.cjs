// A real browser plus an in-memory, actor-scoped reader stub. No business endpoints.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const root = path.resolve(__dirname,'../../frontend')
;(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page = await browser.newPage({viewport:{width:390,height:700}})
    page.setDefaultTimeout(4000)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.setContent('<main id="app"></main>')
    await page.addStyleTag({path:path.join(root,'ai-activity.css')})
    for (const file of ['vendor/vue.global.prod.js','ai-activity.js'])
      await page.addScriptTag({path:path.join(root,file)})
    await page.evaluate(()=>{
      const url='/api/jobs/test/process/'+'f'.repeat(32)+'/sources/1'
      const doc={kind:'knowledge',title:'退款审批',usage:'match',revision:3,location:'第 801 行',reader:url}
      window.items=Vue.ref([doc,{...doc,title:'危险链接',reader:'https://example.invalid/'},
        {...doc,title:'其他接口',reader:'/api/me'}, {kind:'knowledge',title:'已核准的问答摘要'}])
      window.requests=[]
      const api=async(path,opts)=>{
        requests.push([path,opts.cache])
        if(path!==url)throw Error('unexpected URL')
        if(window.revoked)throw Error('内部路径NEVER')
        const text='来源内容\n'.repeat(800)
        return {title:doc.title,body_text:text+'<img id="unsafe">同一笔订单只退一次。'+'尾文'.repeat(1000),offset:text.length}
      }
      Vue.createApp({render:()=>Vue.h(AiActivity.Sources,{sources:items.value})})
        .provide('activityAccess',{api,libraryId:Vue.ref(1),canQA:Vue.ref(true)}).mount('#app')
    })
    const link=page.locator('.aia-doc-link')
    const dialog=page.getByRole('dialog',{name:'查看资料'})
    assert.equal(await link.count(),1)
    await link.click()
    await dialog.getByText(/同一笔订单只退一次/).first().waitFor()
    assert.equal(await dialog.locator('img,a').count(),0)
    assert.equal(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth),true)
    const visible=()=>dialog.locator('mark').evaluate(m=>{
      const bounds=m.parentElement.getBoundingClientRect(), rect=m.getBoundingClientRect()
      return rect.top>=bounds.top&&rect.top<bounds.bottom
    })
    assert.ok(await visible())
    await dialog.getByRole('button',{name:'回到开头'}).click()
    assert.equal(await visible(),false)
    await dialog.getByRole('button',{name:'定位引用'}).click()
    assert.ok(await visible())
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    assert.ok(await link.evaluate(el=>document.activeElement===el))
    await page.evaluate(()=>window.revoked=true)
    await link.click()
    await dialog.getByRole('alert').waitFor()
    assert.doesNotMatch(await dialog.innerText(),/NEVER|同一笔订单/)
    await page.evaluate(()=>window.revoked=false)
    await dialog.getByRole('button',{name:'重试'}).click()
    await dialog.getByText(/同一笔订单只退一次/).first().waitFor()
    await page.evaluate(()=>items.value=[])
    await dialog.waitFor({state:'hidden'})
    const calls=await page.evaluate(()=>requests)
    assert.equal(calls.length,3)
    assert.ok(calls.every(([url,cache])=>url.startsWith('/api/jobs/test/process/') && cache==='no-store'))
    // Segmented sources hide raw character ranges and support inline 查看原文 / 收起原文.
    await page.evaluate(()=>{
      const base='/api/jobs/test/process/'+'f'.repeat(32)+'/sources/'
      items.value=[
        {kind:'story',title:'禅道需求 #1225',usage:'read',location:'字符 1–15',reader:base+'1'},
        {kind:'document',title:'确认卡',usage:'read',location:'字符 1–51',reader:base+'1'},
      ]
    })
    const bodyText=await page.locator('.aia-sources').innerText()
    assert.doesNotMatch(bodyText,/字符\s*\d+/)
    assert.match(bodyText,/第 1 段 · 禅道需求 #1225/)
    assert.match(bodyText,/第 2 段 · 文档 确认卡/)
    const toggleBtn=page.getByRole('button',{name:'查看原文'}).nth(1)
    await toggleBtn.click()
    const excerpt=page.locator('.aia-excerpt')
    await excerpt.waitFor()
    assert.match(await excerpt.innerText(),/来源内容/)
    assert.equal(await excerpt.locator('img,a').count(),0)
    await page.getByRole('button',{name:'收起原文'}).click()
    await excerpt.waitFor({state:'hidden'})
    assert.deepEqual(errors,[])
    console.log('Source reader mobile preview, navigation, escaping, retry, inline excerpt and revocation passed')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
