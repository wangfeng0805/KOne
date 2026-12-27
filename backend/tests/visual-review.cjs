// Playwright exercises the bundled editor and real review dialog against local fixtures.
const {chromium} = require('playwright')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = path.resolve(__dirname, '../../frontend')
const origin = 'http://fixture.test', base = '/api/enterprise/features'
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')
const img = base+'/501/images/'+'a'.repeat(32)+'?library_id=1'
const doc = { id:501, name:'次卡转赠', product:'会员卡', module_name:'次卡', status:'draft',
  current_prd:'## 转赠规则\n\n![流程]('+img+')', docs:[], suggested_docs:[], cases:[], stories:[] }
const graph = {text:'待校对', width:100,height:100, ocr:[{text:'拒绝',box:[10,40,40,40]}],warnings:[],
    nodes:[{id:'N1',label:'提交'},{id:'N2',label:'拒绝'}],edges:[{source:'N1',target:'N2',condition:'超过3分钟'}]}
const image = {key:'k1',url:img,status:'ready',label:'流程',revision:2,graph}
const design = {frames:[{id:'1',name:'转赠',page:'会员卡',module:'会员'}],summary:'原型影响候选',
    changes:['新增跳转'],edges:[],warnings:[],candidates:[{module:'退款',reason:'共享组件',point:'核对弹窗',source:'快照'}]}
const posts = []
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1440,height:960}})
    page.setDefaultTimeout(6000)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.route('**/*',route=>{
      const req=route.request(), url=new URL(req.url()), p=url.pathname
      const ok=json=>route.fulfill({json})
      if(url.origin!==origin){errors.push(url.origin);return route.abort()}
      if(p==='/'||p.startsWith('/static/'))return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))})
      if(p==='/api/auth/me')return ok({id:1,username:'admin',role:'admin',agents:{kasiqa:{name:'测试 Agent'}}})
      if(p==='/api/libraries')return ok([{id:1,name:'样例库'}])
      if(p==='/api/platform')return ok({agents:{},spaces:[]})
      if(p==='/api/meta')return ok({case_types:[],stages:[],statuses:{active:'正常'},sources:{}})
      if(p+url.search===img){
        if(req.headers().authorization!=='Bearer fixture')errors.push('unprotected image')
        return route.fulfill({contentType:'image/png',body:png})
      }
      if(p===base+'/501/reading'){
        if(req.method()==='POST'){
          const v=req.postDataJSON()
          posts.push(v)
          if(v.action==='approve')image.approved={...v,actor:'admin'}
          if(v.action==='withdraw')image.approved=null
          if(v.action==='bind')design.frames[0].module=v.module
          image.revision++
        }
        return ok({images:[image],selected:image.key,native:{...graph,text:'转赠 → 禁止二次转赠'},design})
      }
      if(p===base+'/tree')return ok({products:[{product:doc.product,category:'标准产品',modules:[]}]})
      if(p===base)return ok({items:[doc]})
      if(p===base+'/501'||p===base+'/ensure-scope')return ok(doc)
      if(p.endsWith('/archive/stats'))return ok({products:[],by_status:{},repos:[],doc_types:[]})
      if(p.endsWith('/scope'))return ok({projects:[],customers:[],tags:[]})
      return ok(['/api/jobs','/api/libraries/1/modules'].includes(p)?[]:{items:[],total:0,options:{}})
    })
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'))
    await page.goto(origin)
    await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click()
    await page.locator('.ft-label').first().click()
    await page.getByRole('button',{name:'查看 / 编辑现行 PRD'}).first().click()
    await page.locator('.prd-editor .vr-open').click()
    const modal=page.locator('.vr-modal')
    await modal.locator('.vr-canvas img').waitFor()
    await modal.locator('summary').filter({hasText:'识别文字'}).click()
    await modal.getByRole('button',{name:'拒绝',exact:true}).click()
    assert.equal(await modal.locator('.vr-canvas i').count(),1)
    await modal.getByLabel('图片说明与业务规则').fill('超时后不可转赠')
    await modal.getByLabel('分支条件').fill('超过30分钟')
    await modal.getByText('超过30分钟',{exact:false}).filter({hasText:'flowchart'}).first().waitFor()
    await modal.locator('img[alt="还原流程"]').waitFor()
    await modal.getByText('确认并保存').click()
    await modal.getByText('已确认 · admin').waitFor()
    assert.equal(posts[0].revision,2)
    assert.equal(posts[0].edges[0].condition,'超过30分钟')
    await modal.getByText('正文流程').click()
    await modal.getByText('转赠 → 禁止二次转赠').waitFor()
    await modal.getByText('Figma 影响').click()
    await modal.getByText('退款 · 核对弹窗').waitFor()
    await modal.getByLabel('业务模块').fill('会员中心')
    await modal.getByText('绑定模块').click()
    await page.getByText('已更新模块关联').waitFor()
    assert.equal(posts[1].module,'会员中心')
    await page.setViewportSize({width:390,height:844})
    await modal.getByText('原图核对').click()
    assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+2))
    await modal.getByText('撤回确认').click()
    await page.locator('.el-message-box').getByRole('button').last().click()
    await modal.getByText('待核对',{exact:true}).waitFor()
    assert.equal(posts[2].action,'withdraw')
    assert.deepEqual(errors,[])
    console.log('OK authenticated preview, OCR location, flow edit, approval, native flow, Figma, mobile and withdrawal')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
