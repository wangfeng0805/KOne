// 在真实页面分段送出进度，确认首个事件无需等待最终回复。所有文档和账号均为测试夹具。
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {once}=require('node:events')
const fs=require('node:fs'),path=require('node:path'),os=require('node:os')
const server=`
import socket,uvicorn
from app.main import app
from app.db import Base,engine,SessionLocal
from app.models import User,Library
from app.services.auth import hash_password
from app.ai_platform.records import Profile
from app.services import external_docs
from app.config import require_test_database
from app.services import llm
require_test_database(str(engine.url))
llm.chat_client=lambda:None
llm.embed_info=lambda:dict(enabled=False,provider='off',model='')
external_docs.fetch_feishu=lambda url:dict(title='示例转赠时限',text='示例转赠时限为 3 天')
Base.metadata.create_all(engine)
with SessionLocal() as db:
    learner=User(username="learner",display_name="员工",role="member",password_hash=hash_password("test-flow-only"))
    db.add_all([learner, Library(id=1,name="员工测试库")])
    db.flush()
    db.add(Profile(user_id=learner.id,jobs=["DEV"]))
    db.commit()
s=socket.socket()
s.bind(('127.0.0.1',0))
print(s.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[s])
`
;(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kone-product-'))
  const username='product_test',password='test-flow-only'
  const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:username,KASIQA_TEST_PASSWORD:password}
  delete env.DATABASE_URL
  const proc=spawn(process.env.KASI_PYTHON||'python3',['-B','-c',server],{cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],env})
  let browser
  try{
    const stream=require('node:readline').createInterface({input:proc.stdout})
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)})
    const origin='http://127.0.0.1:'+port
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
    const page=await browser.newPage({viewport:{width:1366,height:900}})
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    page.setDefaultTimeout(6000)
    const login=await page.request.post(origin+'/api/auth/login',{data:{username,password}})
    const {token}=await login.json()
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token)
    const shot=name=>process.env.KASI_SHOTS&&page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'})
    await page.goto(origin)
    const hub=page.locator('.home-actions')
    await hub.waitFor()
    await shot('home')
    await hub.getByRole('button',{name:'产品知识问答'}).click()
    const dialog=page.getByRole('dialog',{name:'产品知识问答'})
    const question=dialog.getByLabel('产品问题')
    const ask=async text=>{await question.fill(text);await question.press('Enter')}
    await dialog.getByText('全部已授权产品知识').waitFor()
    assert.ok((await dialog.boundingBox()).width>950)
    if(process.env.KASI_TEST_OCR){
      await question.evaluate(input=>{
        const canvas=document.createElement('canvas')
        canvas.width=800;canvas.height=150
        const ctx=canvas.getContext('2d')
        ctx.fillStyle='white';ctx.fillRect(0,0,800,150)
        ctx.font='50px Arial';ctx.fillStyle='black';ctx.fillText('Membership renewal',15,90)
        return new Promise(resolve=>canvas.toBlob(blob=>{
          const clipboardData=new DataTransfer()
          clipboardData.items.add(new File([blob],'screen.png',{type:'image/png'}))
          input.dispatchEvent(new ClipboardEvent('paste',{clipboardData,bubbles:true}))
          resolve()
        }))
      })
      await dialog.locator('.pq-files summary').click({timeout:25000})
      assert.match(await dialog.getByLabel('附件文字').inputValue(),/renewal/i)
      await dialog.getByText('移除',{exact:true}).click()
      console.log('PASS pasted screenshot OCR')
    }
    await question.fill('测试产品')
    await question.press('Shift+Enter')
    assert.match(await question.inputValue(),/\n/)
    await dialog.locator('input[type=file]').setInputFiles({name:'规则.txt',mimeType:'text/plain',buffer:Buffer.from('次卡退款条件')})
    await dialog.locator('.pq-files summary').click()
    assert.equal(await dialog.getByLabel('附件文字').inputValue(),'次卡退款条件')
    const sent=page.waitForRequest(r=>r.url().endsWith('/api/platform/product') && r.method()==='POST')
    await ask('测试产品退款')
    assert.equal((await sent).postDataJSON().attachment_text,'次卡退款条件')
    await dialog.getByText(/没有匹配/).first().waitFor()
    await dialog.locator('.pq-progress summary').click()
    await dialog.getByText('未找到匹配的授权资料').first().waitFor()
    await dialog.getByRole('button',{name:'新对话'}).click()
    await page.evaluate(()=>{
      const links=[{url:'https://example.chandao.net/story-view-42.html',title:'禅道研发需求 #42'},
        {url:'javascript:alert(1)'},{url:'https://example.chandao.net.evil.test/story-view-1.html'}]
      const sheet=['# 会员权益方案','<img src=x onerror=alert(1)> ![远程](https://example.test/tracker)','## Sheet1','','| | A | B | C | D | E | F | G | H | I | J |','|'+'---|'.repeat(11),
        '| 1 | 权益 | 普通卡 | 银卡 | 金卡 | 家庭卡 | 备注 | 实现方式 |  |  |  |',
        ...Array.from({length:22},(_,i)=>'| '+(i+2)+' | '+['会员积分','生日礼券','入场次数','优先选座'][i%4]+' | — | 1 次 | 2 次 | 4 次 | 仅本人可用 | 通过会员中心领取 |  |  |  |'),
        '| 24 | 赠票 | — | 1 次 | 2 次 | 4 次 | 1. 首次激活后发放','2. 领取后可在票夹查看','','仅限当季 | 自动派发 |  |  |  |',
        '| 25 | 延期 | — | — | 1 次 | 2 次 | 按自然月统计 | 人工核对 |  |  |  |',
        '', '## 补充说明','**示例数据**，具体权益以当季会员方案为准。'].join('\n')
      const original=window.workspaceFetch
      // 模拟私有图片接口。原文中的外部地址、跨修订地址和任意相对路径均不能直接加载。
      const docPath='/api/enterprise/product-citations/ek:6:1:9'
      const imagePath=docPath+'/images/'+'a'.repeat(32)
      const lines=['## 会员卡开通流程','核对购卡条件后，按下图确认会员状态。','```mermaid',
        'flowchart LR','A[提交申请] --> B{符合条件？}','B -->|是| C[开通会员卡]','B -->|否| D[补充资料]','```',
        '## 权益示例','![会员卡示例](./img/card.png)','| 项目 | 样式 |','|---|---|',
        '| 绑定确认 | <img src="./img/card.png" alt="卡片缩略图" onerror="alert(1)"> |',
        '![外链](https://example.test/tracker) ![越界](other.png) ![缺图](gone.png)',
        '~~~mermaid','stateDiagram-v2','[*] --> Active','Active --> Expired','~~~',
        '```mermaid','not a diagram','```',
        '```mermaid','flowchart TD','%% @kone-diagram {"nodes":[{"id":"A","type":"round","text":"激活"}],"edges":[]}','```']
      window.imageReads=0
      window.workspaceFetch=(url,opts)=>{
        if(url===docPath)return Promise.resolve(Response.json({title:'会员卡操作说明',storage:'本地 OSS',revision:1,
          line:5,location:'开通流程 · 第 5 行',body_text:lines.join('\n'),images:[
            {ref:'./img/card.png',url:imagePath},{ref:'other.png',url:imagePath.replace(':1:9',':2:9')},
            {ref:'https://example.test/tracker',url:'https://example.test/tracker'},
            {ref:'gone.png',url:docPath+'/images/'+'b'.repeat(32)}]}))
        if(url===imagePath){
          if(!opts.headers.Authorization || opts.cache!=='no-store')throw Error('图片未携带认证或允许缓存')
          window.imageReads++
          const canvas=document.createElement('canvas')
          canvas.width=1200;canvas.height=360
          const ctx=canvas.getContext('2d')
          ctx.fillStyle='#163467';ctx.fillRect(0,0,1200,360)
          ctx.fillStyle='#87c7ff';ctx.font='bold 28px Arial';ctx.fillText('KASI ONE    /    MEMBER',64,76)
          ctx.fillStyle='white';ctx.font='bold 54px Arial';ctx.fillText('年度会员卡',64,173)
          ctx.font='32px Arial';ctx.fillText('已激活   ·   可使用会员权益',64,265)
          return new Promise(resolve=>canvas.toBlob(b=>resolve(new Response(b))))
        }
        if(url.startsWith(docPath+'/images/'))return Promise.resolve(new Response('',{status:404}))
        if(url==='/api/enterprise/product-citations/ek:2:1:9'){
          if(!opts.headers.Authorization)throw Error('引用缺少认证')
          return Promise.resolve(Response.json({title:'退票规则',storage:'本地 OSS',revision:1,line:2,body_text:'会员卡\n核对转赠记录\n结束'}))
        }
        if(url==='/api/enterprise/product-citations/ek:4:1:9')
          return Promise.resolve(Response.json({title:'会员权益方案',storage:'本地 OSS',revision:1,line:31,
            location:'会员权益方案 / Sheet1 · 第 31 行',body_text:sheet,zentao_links:links}))
        if(url!=='/api/platform/product')return original(url,opts)
        assertStream(opts)
        return Promise.resolve(new Response(new ReadableStream({start(ctrl){
          const send=e=>{
            const data=new TextEncoder().encode('data: '+JSON.stringify(e)+'\n\n')
            ctrl.enqueue(data.slice(0,-4));ctrl.enqueue(data.slice(-4))
          }
          send({type:'step',stage:'retrieve',label:'检索已授权的产品知识',elapsed_ms:10})
          window.finishQA=fail=>{
            if(!fail)send({type:'done',result:{mode:'extract',answer:'请核对以下原文',sources:[
              {id:'ek:2:1:9',title:'退票规则',location:'第 2 行',text:'核对转赠记录',revision:1,
               local_url:'/api/enterprise/product-citations/ek:2:1:9',reference_url:'https://www.yuque.com/example/refund'},
              {id:'ek:3:1:9',title:'本地记录',text:'退款',revision:1,url:'https://www.yuque.com/archive/doc/1193'},
              {id:'ek:4:1:9',title:'会员权益方案',revision:1,text:sheet.split('\n').slice(4,8).join('\n'),
               local_url:'/api/enterprise/product-citations/ek:4:1:9',zentao_links:links},
              {id:'ek:5:1:9',title:'保密',revision:1,text:'核准摘要',summary_only:true,
               zentao_links:links,local_url:'/api/enterprise/product-citations/ek:4:1:9'},
              {id:'ek:6:1:9',title:'会员卡操作说明',revision:1,text:'会员卡开通流程',local_url:docPath}
            ]}})
            ctrl.close()
          }
        }}),{headers:{'Content-Type':'text/event-stream'}}))
        function assertStream(options){if(options.headers.Accept!=='text/event-stream')throw Error('没有请求实时进度')}
      }
    })
    await ask('次卡能否退款')
    const progress=dialog.locator('.pq-progress')
    await progress.getByText('检索已授权的产品知识',{exact:true}).first().waitFor()
    await shot('processing')
    assert.equal(await progress.evaluate(e=>e.open),true)
    await progress.locator('summary').click()
    assert.equal(await progress.evaluate(e=>e.open),false)
    await page.evaluate(()=>window.finishQA(false))
    await dialog.getByText(/查看本地原文/).first().click()
    const local=page.locator('.pq-local:visible')
    await local.locator('mark').getByText('核对转赠记录').waitFor()
    await shot('local')
    await page.keyboard.press('Escape')
    await local.waitFor({state:'hidden'})
    assert.equal(await dialog.locator('a[href*="yuque.com/archive/doc"]').count(),0)
    assert.equal(await dialog.getByRole('link',{name:/语雀/}).count(),1)
    const source=dialog.locator('.pq-source').filter({hasText:'会员权益方案'})
    await source.locator('summary').click()
    assert.equal(await source.locator('table').count(),1)
    assert.equal(await dialog.locator('.pq-source').filter({hasText:'保密'}).locator('a,button').count(),0)
    const zen='.pq-links a[href*="chandao"]'
    assert.equal(await source.locator(zen).count(),1)
    await source.getByRole('button',{name:/查看本地原文/}).click()
    const hit=local.locator('tbody tr.pq-hit')
    await hit.waitFor()
    assert.equal(await hit.locator('td,th').count(),11)
    assert.equal(await hit.locator('td,th').nth(6).textContent(),'1. 首次激活后发放\n2. 领取后可在票夹查看\n\n仅限当季')
    assert.equal(await local.locator('img,script,iframe').count(),0)
    const z=local.getByRole('link',{name:/禅道原链接/})
    assert.equal(await z.getAttribute('href'),'https://example.chandao.net/story-view-42.html')
    assert.equal(await z.getAttribute('rel'),'noopener noreferrer')
    assert.equal(await local.locator('a').count(),1)
    await local.getByRole('button',{name:'原文',exact:true}).click()
    assert.equal(await local.locator('mark').textContent(),'2. 领取后可在票夹查看')
    await local.getByRole('button',{name:'排版预览'}).click()
    await local.locator('.pq-text').evaluate(el=>{el.scrollTop=0})
    await local.getByRole('button',{name:'定位引用'}).click()
    await page.waitForFunction(()=>{const row=document.querySelector('.pq-local tr.pq-hit'),box=document.querySelector('.pq-local .pq-text')
      return row&&row.getBoundingClientRect().bottom<=box.getBoundingClientRect().bottom+1})
    await shot('sheet')
    await page.setViewportSize({width:390,height:844})
    await local.getByRole('button',{name:'定位引用'}).click()
    assert.ok(await local.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    assert.ok(await local.locator('.pq-text').evaluate(e=>e.scrollWidth>e.clientWidth))
    assert.ok(await hit.evaluate(row=>{
      const cell=row.cells[6].getBoundingClientRect(),frame=row.closest('.pq-text').getBoundingClientRect()
      return cell.left>=row.cells[0].getBoundingClientRect().right && cell.right<=frame.right+1
    }),'定位跨行引用时，窄屏应能直接看到引用单元格')
    await shot('sheet-small')
    await page.keyboard.press('Escape')
    await local.waitFor({state:'hidden'})
    await page.setViewportSize({width:1366,height:900})
    const wrong=[]
    page.on('request',req=>{if(/example\.test|other\.png|card\.png|ek:6:2:9/.test(req.url()))wrong.push(req.url())})
    const media=dialog.locator('.pq-source').filter({hasText:'会员卡操作说明'})
    await media.locator('summary').click()
    await media.getByRole('button',{name:/查看本地原文/}).click()
    const flow=local.locator('.pq-hit .pq-figure img')
    const thumbnail=local.locator('img[alt="会员卡示例"]')
    await flow.waitFor()
    await thumbnail.waitFor()
    await shot('illustrated')
    for(const picture of [flow,thumbnail]){
      assert.match(await picture.getAttribute('src'),/^blob:/)
      await picture.click()
      const viewer=page.locator('.el-image-viewer__wrapper:visible')
      await viewer.waitFor()
      const image=viewer.locator('img').first()
      await image.evaluate(img=>img.decode())
      await image.hover()
      const old=await image.evaluate(el=>el.style.transform)
      assert.ok((await image.boundingBox()).width>(await picture.boundingBox()).width)
      if(picture===flow)await shot('enlarged')
      await page.mouse.wheel(0,-130)
      await page.waitForFunction(before=>document.querySelector('.el-image-viewer__wrapper img').style.transform!==before,old)
      await page.keyboard.press('Escape')
      await viewer.waitFor({state:'hidden'})
      assert.ok(await local.isVisible())
    }
    await local.locator('td .pq-figure').scrollIntoViewIfNeeded()
    await local.locator('td img[alt="卡片缩略图"]').waitFor()
    assert.equal(await page.evaluate(()=>window.imageReads),1)
    await local.getByText(/外链图片未加载/).waitFor()
    await local.getByText(/缺图.*暂不可用/).waitFor()
    await local.locator('.pq-text').evaluate(el=>el.scrollTop=el.scrollHeight)
    await local.getByText('not a diagram').waitFor()
    await page.waitForFunction(()=>document.querySelectorAll('.pq-local .pq-diagram img').length===3)
    assert.deepEqual(wrong,[])
    const blob=await thumbnail.getAttribute('src')
    await local.getByRole('button',{name:'原文',exact:true}).click()
    assert.equal(await local.locator('mark').textContent(),'A[提交申请] --> B{符合条件？}')
    assert.equal(await local.locator('img').count(),0)
    await local.getByRole('button',{name:'排版预览'}).click()
    await page.setViewportSize({width:390,height:844})
    await flow.waitFor()
    await flow.click()
    await page.locator('.el-image-viewer__wrapper:visible').waitFor()
    await page.keyboard.press('Escape')
    await page.locator('.el-image-viewer__wrapper:visible').waitFor({state:'hidden'})
    assert.ok(await local.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    await page.keyboard.press('Escape')
    await local.waitFor({state:'hidden'})
    assert.equal(await page.evaluate(url=>fetch(url).then(()=>true,()=>false),blob),false)
    await page.setViewportSize({width:1366,height:900})
    await ask('网络异常时的追问')
    await dialog.locator('.pq-progress[open]').waitFor()
    await page.evaluate(()=>window.finishQA(true))
    await dialog.getByRole('alert').filter({hasText:'中断'}).waitFor()
    assert.equal(await question.inputValue(),'网络异常时的追问')
    await dialog.getByRole('button',{name:'新对话'}).click()
    await ask('中止本轮')
    await dialog.locator('.pq-progress[open]').waitFor()
    await dialog.getByRole('button',{name:'新对话'}).click()
    assert.equal(await progress.count(),0)
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    await page.reload()
    await hub.getByRole('button',{name:'产品知识问答'}).click()
    await dialog.getByRole('button',{name:'历史对话'}).click()
    const saved=dialog.locator('.ap-saved')
    assert.equal(await saved.locator('article').count(),2)
    await saved.getByText('请核对以下原文').waitFor()
    assert.doesNotMatch(await saved.innerText(),/核对转赠记录|网络异常|中止本轮/)
    await saved.getByRole('button',{name:'次卡能否退款'}).click()
    assert.equal(await question.inputValue(),'次卡能否退款')
    assert.equal(await progress.count(),0)
    await dialog.getByRole('button',{name:'历史对话'}).click()
    await saved.getByText('删除',{exact:true}).first().click()
    assert.equal(await saved.locator('article').count(),1)
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    await page.setViewportSize({width:390,height:844})
    assert.ok(await hub.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    await shot('small')
    // 非产品岗位使用真实学习接口，只能读取已公开的标准资料。
    const headers={Authorization:'Bearer '+token}
    const ingest=await page.request.post(origin+'/api/enterprise/read-yuque',{headers,data:{
      urls:['https://xxx.feishu.cn/docx/DocToken123S'],team_confirmed:true,
      allow_ai:true,allow_product:true,product:'会员卡',folder:'产品规则'}})
    assert.ok(ingest.ok(),await ingest.text())
    const doc=(await ingest.json()).items[0]
    const release=await page.request.put(origin+'/api/enterprise/access/document',{headers,data:{
      library_id:1,source_id:doc.id,revision:doc.revision,expected:0,level:'public',
      allow_cloud:false,allow_original:true,summary:''}})
    assert.ok(release.ok(),await release.text())
    await page.setViewportSize({width:1366,height:900})
    await page.reload()
    const composer=page.locator('.hc-composer textarea')
    await composer.fill('示例转赠时限')
    await composer.press('Enter')
    const homeAnswer=page.locator('.hc-turn.assistant').last()
    await homeAnswer.getByRole('button',{name:/查看本地原文/}).first().waitFor()
    await homeAnswer.locator('.pq-progress summary').click()
    await homeAnswer.getByText('复核引用版本和访问权限').waitFor()
    await shot('home-answer')
    await page.locator('.hc-turn.user').getByRole('button',{name:'关闭提问卡片'}).click()
    await homeAnswer.getByText('复核引用版本和访问权限').waitFor()
    await homeAnswer.getByRole('button',{name:'关闭回复卡片'}).click()
    assert.equal(await page.locator('.hc-turn').count(),0)
    const staff=await browser.newPage({viewport:{width:390,height:844}})
    staff.setDefaultTimeout(6000)
    staff.on('pageerror',e=>errors.push(e.message))
    const auth=await staff.request.post(origin+'/api/auth/login',{data:{username:'learner',password}})
    await staff.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},(await auth.json()).token)
    await staff.goto(origin)
    await staff.locator('.home-actions').getByRole('button',{name:'产品知识问答'}).click()
    const learn=staff.getByRole('dialog',{name:'产品知识问答'})
    await learn.getByText(/员工学习/).waitFor()
    assert.equal(await learn.getByRole('button',{name:'高级筛选'}).count(),0)
    const input=learn.getByLabel('产品问题')
    await input.fill('示例转赠时限')
    await input.press('Enter')
    await learn.getByRole('button',{name:/查看本地原文/}).first().click()
    await staff.locator('.pq-local:visible mark').getByText(/示例转赠时限为 3 天/).waitFor()
    assert.ok(await staff.locator('.pq-local:visible').evaluate(e=>e.scrollWidth<=e.clientWidth+1))
    assert.deepEqual(errors,[])
    console.log('PASS real product stream, authorized local citation, tables, image and diagram zoom, mobile location, Zentao links, failure and reset')
  }finally{
    await browser?.close()
    proc.kill()
    await once(proc,'exit').catch(()=>{})
    fs.rmSync(tmp,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e);process.exitCode=1})
