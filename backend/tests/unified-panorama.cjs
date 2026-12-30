// Vue + Element in a browser. Deterministic API fixtures isolate permissions and late responses.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')
const frontend = file => path.resolve(__dirname,'../../frontend',file)

;(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
  const errors=[]
  try {
    const page=await browser.newPage({viewport:{width:1280,height:850}})
    page.setDefaultTimeout(4000)
    page.on('pageerror',e=>errors.push(e.message))
    await page.setContent('<main id="app"></main>')
    for(const file of ['vendor/index.css','app.css','story-desk.css'])await page.addStyleTag({path:frontend(file)})
    for(const file of ['vendor/vue.global.prod.js','vendor/index.full.min.js','story-desk.js'])await page.addScriptTag({path:frontend(file)})
    await page.evaluate(()=>{
      const user=Vue.ref({workspace_actions:[{intent:'panorama'}]}),libraryId=Vue.ref(7)
      const local={key:'requests:11:97',project:'退票迭代',product:'门票系统',project_id:11,id:97,title:'自助原路退款',
        kind:'UR',source:'local',mine:true,status:'已拆分',updated:'2026-05-31',release:'V3.2 · 计划中',doc_count:1}
      const external={key:'req:97',project_id:0,id:0,external:'97',title:'退款到账时间',source:'zentao',
        product:'门票系统',kind:'UR',status:'active',release:'任务 0/1',job_count:1,doc_count:2,case_count:1,updated:'2026-05-30'}
      const f=window.fixture={calls:[],opened:[],writes:[],libraryId,linked:false,qa:true,writable:true}
      async function api(url,opt={}){
        const u=new URL(url,'https://fixture.invalid'),p=Object.fromEntries(u.searchParams)
        f.calls.push({path:u.pathname,...p})
        const item=f.linked?{...local,source:'linked',external:'97',external_status:'已验收',job_count:1,case_count:1}:local
        const list={can_qa:f.qa,teams:[{id:11,name:'退票迭代'}],items:f.linked?[item]:[local,external],total:f.linked?1:2}
        if(u.pathname==='/api/home/panorama'){
          if(p.q==='无匹配')return {...list,items:[],total:0}
          if(p.q==='分页')return {...list,total:31,items:p.offset==='30'?[external]:[local]}
          if(p.q==='延迟')return new Promise(resolve=>{f.finish=()=>resolve({...list,items:[{...local,title:'过期资料'}]})})
          return list
        }
        if(u.pathname.endsWith('/candidates'))return {items:[external],total:1}
        if(u.pathname.endsWith('/link')){
          f.writes.push(opt.json)
          if(f.denied)throw Object.assign(new Error('关联权限已变更'),{status:403})
          f.linked=opt.json.action==='link'
          return {ok:true}
        }
        if(u.pathname.endsWith('/detail')){
          const own=p.key===local.key
          return {item:own?item:external,can_qa:f.qa,can_link:f.writable&&own,link_key:f.linked?external.key:'',
            stale_link:f.stale,external_title:own&&!f.linked?'':external.title,description:'<i>核对退款金额</i>',acceptance:'退款成功',
            story_url:own&&!f.linked?'':'https://example.test/req/97',children:[],
            tasks:[{id:22,status:'已完成',name:'对接支付',url:'javascript:alert(1)'}],
            documents:[{kind:'PRD',title:'退款产品方案',url:'https://example.test/docs/1'},{kind:'设计',title:'支付设计',url:'data:text/html,bad'}],
            cases:[{id:5,title:'金额校验',revision:2}],jobs:[{id:88,status:'completed',updated_at:'2026-05-30'}],
            releases:[{title:'售后 V3.2',status:'计划中',date:'2026-06-01'}]}
        }
        throw new Error('Unexpected '+url)
      }
      Vue.createApp({
        setup(){
          const ctrl=f.ctrl=StoryDesk.useStoryDesk({user,api,libraryId,openItem:item=>f.opened.push(item)})
          return {ctrl,job:x=>f.opened.push(x.job_id),test:x=>f.opened.push(x)}
        },
        template:'<story-center :ctrl="ctrl" @open-case="test" @open-job="job"/>'
      }).use(ElementPlus).component('story-center',StoryDesk.Center).mount('#app')
      return f.ctrl.show()
    })
    const panel=page.locator('.sp-dialog:visible')
    const btn=name=>panel.getByRole('button',{name,exact:true})
    const text=value=>panel.getByText(value,{exact:true})
    const q=panel.getByPlaceholder('需求标题、禅道或本地编号')
    const grab=async name=>{if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png'),animations:'disabled'})}
    const last=()=>page.evaluate(()=>fixture.calls.at(-1))
    const fit=()=>panel.evaluate(el=>[el,...el.querySelectorAll('.sp-scroll')].every(x=>x.scrollWidth<=x.clientWidth+2))
    await text('自助原路退款').waitFor()
    await text('退款到账时间').waitFor()
    assert.deepEqual(await last(),{path:'/api/home/panorama',library_id:'7',quick:'all',source:'all',kind:'all',q:'',offset:'0',project_id:'0'})
    assert.equal(await page.evaluate(()=>fixture.calls.length),1,'list must not prefetch private resources')
    assert.match(await panel.innerText(),/激活/)
    assert.doesNotMatch(await panel.innerText(),/发版 · 任务/)
    await grab('unified-list')
    for(const [name,value] of [['我的','mine'],['进行中','active'],['已发布','released'],['待处理','pending']]){
      await btn(name).click()
      assert.equal((await last()).quick,value)
    }
    await panel.getByLabel('需求来源').selectOption('ai')
    assert.equal((await last()).source,'ai')
    await panel.getByLabel('需求来源').selectOption('local')
    await panel.getByLabel('需求类型').selectOption('UR')
    await panel.getByLabel('团队',{exact:true}).selectOption('11')
    await q.fill(' #97 ')
    await btn('查询').click()
    assert.deepEqual(await last(),{path:'/api/home/panorama',library_id:'7',quick:'pending',source:'local',kind:'UR',q:'#97',offset:'0',project_id:'11'})
    await text('自助原路退款').click()
    await btn('关联禅道').click()
    await panel.getByPlaceholder('禅道需求标题或编号').fill('退款')
    await btn('搜索').click()
    assert.equal((await last()).key,'requests:11:97')
    assert.equal((await last()).q,'退款')
    await text('退款到账时间').click()
    assert.ok(await btn('返回列表').isDisabled())
    await btn('取消').click()
    assert.equal(await page.evaluate(()=>fixture.writes.length),0)
    await text('退款到账时间').click()
    await btn('确认关联').click()
    await btn('解除关联').waitFor()
    await grab('unified-detail')
    assert.match(await panel.innerText(),/已验收/)
    assert.deepEqual(await page.evaluate(()=>fixture.writes),[{library_id:7,key:'requests:11:97',external_key:'req:97',action:'link'}])
    assert.equal(await panel.locator('a[href^="javascript:"],a[href^="data:"]').count(),0)
    assert.ok(await panel.locator('a[href="https://example.test/docs/1"]').count())
    assert.match(await panel.innerText(),/<i>核对退款金额<\/i>/)
    for(const label of ['退款产品方案','支付设计','对接支付','售后 V3.2','金额校验'])assert.ok((await panel.innerText()).includes(label))
    await btn('返回列表').click()
    assert.equal(await q.inputValue(),' #97 ')
    assert.equal(await btn('待处理').getAttribute('aria-pressed'),'true')
    assert.equal(await panel.getByLabel('需求来源').inputValue(),'local')
    assert.equal(await panel.getByLabel('需求类型').inputValue(),'UR')
    assert.equal(await panel.getByLabel('团队',{exact:true}).inputValue(),'11')
    assert.equal(await text('退款到账时间').count(),0)
    await text('自助原路退款').click()
    await btn('解除关联').click()
    await btn('确认解除').click()
    await btn('关联禅道').waitFor()
    assert.deepEqual(await page.evaluate(()=>fixture.writes.at(-1)),{library_id:7,key:'requests:11:97',external_key:'req:97',action:'unlink'})
    await btn('返回列表').click()
    await q.fill('无匹配')
    await q.press('Enter')
    await btn('清空筛选').click()
    assert.equal((await last()).quick,'all')
    await page.setViewportSize({width:375,height:812})
    await grab('unified-mobile')
    assert.ok(await fit())
    await q.fill('分页')
    await q.press('Enter')
    await btn('下一页').click()
    await text('退款到账时间').click()
    assert.equal((await last()).key,'req:97')
    assert.ok(await fit())
    await grab('unified-mobile-detail')
    assert.equal(await btn('关联禅道').count(),0)
    await btn('返回列表').click()
    assert.equal((await last()).offset,'30')
    await text('退款到账时间').click()
    await panel.getByRole('button',{name:/金额校验/}).click()
    await page.evaluate(()=>fixture.ctrl.show())
    await text('退款到账时间').click()
    await panel.getByRole('button',{name:/分析.*88/}).click()
    assert.deepEqual(await page.evaluate(()=>fixture.opened),[5,88])
    await page.evaluate(()=>fixture.ctrl.show(null,'overview','',11,{q:'退款',kind:'UR',quick:'pending',source:'linked'}))
    assert.deepEqual(await last(),{path:'/api/home/panorama',library_id:'7',quick:'pending',source:'linked',kind:'UR',q:'退款',offset:'0',project_id:'11'})
    await page.evaluate(()=>{fixture.stale=fixture.linked=true;return fixture.ctrl.show()})
    await text('自助原路退款').click()
    await btn('解除失效关联').click()
    await btn('确认解除').waitFor()
    assert.doesNotMatch(await panel.innerText(),/退款到账时间/)
    await btn('确认解除').click()
    await btn('关联禅道').waitFor()
    await page.evaluate(()=>{fixture.stale=fixture.qa=fixture.writable=false;return fixture.ctrl.show()})
    await text('自助原路退款').click()
    await btn('查看用户需求').waitFor()
    assert.doesNotMatch(await panel.innerText(),/关联禅道|金额校验|#88/)
    await btn('查看用户需求').click()
    assert.equal(await page.evaluate(()=>fixture.opened.at(-1).kind),'requests')
    await page.evaluate(()=>{fixture.qa=fixture.writable=fixture.denied=true;return fixture.ctrl.show()})
    await text('自助原路退款').click()
    await btn('关联禅道').click()
    await btn('搜索').click()
    await text('退款到账时间').click()
    await btn('确认关联').click()
    await text('关联权限已变更').waitFor()
    assert.doesNotMatch(await panel.innerText(),/自助原路退款|金额校验|#88/)
    await btn('返回列表').click()
    await q.fill('延迟')
    await q.press('Enter')
    await page.waitForFunction(()=>!!fixture.finish)
    await page.evaluate(async()=>{fixture.libraryId.value=8;await fixture.ctrl.show();fixture.finish()})
    await text('自助原路退款').waitFor()
    assert.equal(await text('过期资料').count(),0)
    assert.equal((await last()).library_id,'8')
    assert.deepEqual(errors,[])
    console.log('PASS unified panorama filters, details, linking, safe links, permissions, scope races and mobile')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
