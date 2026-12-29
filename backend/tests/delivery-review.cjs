// Exercise the real delivery components with isolated fixtures. Never calls a live model or Figma.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const root = path.resolve(__dirname,'../../frontend')

async function main() {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try {
    const page = await browser.newPage({viewport:{width:1366,height:870}})
    page.setDefaultTimeout(4000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.setContent('<main id="app"><delivery-hub ref="hub" :api="api" :library-id="4" :status-labels="{coverage:\'确认测试点\'}" @open-job="opened.push($event)"/></main>')
    for (const file of ['vendor/index','app','prd-precheck','delivery','delivery-work']) {
      await page.addStyleTag({path:path.join(root,file+'.css')})
    }
    for (const file of ['vendor/vue.global.prod','vendor/index.full.min','prd-precheck','feature-specs','delivery-review','delivery-work','delivery']) {
      const js = path.join(root,file+'.js')
      await page.addScriptTag({path:js})
    }
    await page.evaluate(() => {
      const project = {id:8,title:'示例项目',product:'订单管理',revision:1,roles:{1:['产品','研发负责人']},modules:['退款'],qa_map:{}}
      const story = {id:20,request_id:10,title:'退款金额',description:'显示退款金额',criteria:'精确到分',module:'退款',priority:1,status:'草稿',prd:'',prototype:''}
      const data = {me:1,admin:false,can_qa:true,users:[{id:1,name:'甲'}],projects:[project],project,stories:[story],
        requests:[{id:10,title:'查看退款',status:'已拆分'}],tickets:[],iterations:[],versions:[],tasks:[],bugs:[],logs:[],events:[],plans:[]}
      const doc = {feature_id:70,name:'订单退款',product:'订单管理',module_name:'退款',version:'1.0',updated_at:'2026-02-11T01:00:00',
        revisions:[{id:13,chars:20,actor:'甲'},{id:11,chars:30,actor:'乙'}]}
      const snapshot = {url:'/api/enterprise/features/70/images/'+'a'.repeat(32)+'?library_id=4',node_id:'5:3',
        title:'退款页',version:'v8',source_url:'https://www.figma.com/design/example?node-id=5-3'}
      const round = {round_id:90,submitted_at:'2026-02-11T12:00:00',submitted_by:1,design:'按分求和',
        documents:[{...doc,library_id:4,revision_id:11,updated:true,designs:[snapshot]}]}
      window.fixture = {data,doc,story,sent:[],checks:[],round,job:{},restricted:false,fail:false}
      async function api(url,options={}) {
        const {json} = options, request = new URL(url,'https://offline.invalid')
        const {pathname,searchParams:q} = request
        if(pathname==='/api/delivery'){
          if(!json)return structuredClone(data)
          fixture.sent.push(json)
          if(json.op==='story_review' && fixture.blockApproval)
            throw Object.assign(Error('已有更新的评审版本，请退回后重新选版'),{status:409})
          if(json.op==='story_submit' && fixture.expiredCheck)
            throw Object.assign(Error('预检依据已变化，请重新预检'),{status:409})
          return {record:story}
        }
        if(pathname==='/api/delivery/review-precheck' && options.method==='POST'){
          const index=fixture.checks.push(json)
          if(fixture.pause)await new Promise(resolve=>{fixture.resume=resolve})
          if(fixture.rejected)throw Error('当前模型暂不可用')
          if(fixture.local)return {mode:'local',warnings:['只检查了文字节选'],findings:[],rule_count:0,token:'local'}
          return {mode:'ai',warnings:['只检查了文字节选'],rule_count:2,token:'checked-'+index,findings:[
            {category:'规则冲突',level:'高',title:'退款条件不一致',detail:'待处理流水可能被重复计入',
              suggestion:'仅累计成功流水',document:'订单退款 · R11',quote:'显示全部退款<img src=x>',
              rule:{title:'退款规则',location:'第 3 节',revision:18,version:'v2',quote:'待处理流水不纳入金额'}},
            {category:'需求漏项',level:'中',title:'缺少小数位说明',detail:'未说明精度',suggestion:'明确保留两位小数',rule:null},
            {category:'异常边界',level:'低',title:'接口失败',detail:'未说明网络异常',suggestion:'增加重试入口',rule:null},
          ]}
        }
        if(url===snapshot.url)return new Response(Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='),c=>c.charCodeAt(0)),{headers:{'Content-Type':'image/png'}})
        if(url==='/api/enterprise/features/70/revisions/11?library_id=4')
          return {id:11,current_prd:'只统计退款成功的交易\n![退款页]('+snapshot.url+')',designs:[snapshot]}
        if(!json && q.get('project_id')!=='8')throw Error('工作区不一致')
        if(pathname==='/api/delivery/review-options' && q.get('library_id')==='4')
          return {library_id:4,items:[doc,{...doc,feature_id:71,name:'退款异常'}]}
        if(!json && q.get('story_id')!=='20')throw Error('需求不一致')
        if(pathname==='/api/delivery/reviews')
          return {items:[fixture.restricted?{round_id:90,status:story.status,restricted:true,documents:[]}:{...round,status:story.status==='待拆分'?'已通过':story.status},
            {round_id:80,status:'技术退回',design:'上轮设计按元计算',technical_review:{by:1,passed:false,note:'退款金额需支持角分'},
              documents:[{name:'订单退款',revision_id:7,publication_status:'archived'}]}]}
        if(pathname==='/api/delivery/delegate'){
          if(!json && fixture.expired)throw Error('请重新核对资料权限')
          if(json){
            fixture.sent.push(json)
            if(fixture.fail)throw Error('评审资料已变更')
            fixture.job={job_id:'j1',worker_id:'w1',worker_name:'小卡一号',status:'coverage'}
          }else if(q.get('round_id')!=='90')throw Error('评审轮次不一致')
          return {...fixture.job}
        }
        throw Error(url)
      }
      const empty = {template:'<div></div>'}
      Object.assign(DeliveryHub.components,{DeliveryPortfolio:empty,DeliveryReports:empty})
      window.vm=Vue.createApp({components:{DeliveryHub},data:()=>({api,opened:[]})}).provide('modelMode',Vue.ref('chatgpt')).use(ElementPlus).mount('#app')
    })
    await page.waitForFunction(()=>vm.$refs.hub.d)
    await page.evaluate(()=>vm.$refs.hub.selectProject(8,'研发需求'))
    const button = (name,scope=page) => scope.getByRole('button',{name,exact:true})
    const dialog = page.locator('.rdw-dialog')
    const drawer = page.locator('.rd-drawer:visible')
    const submit = dialog.locator('button[type=submit]')
    const latest = () => page.evaluate(()=>fixture.sent.at(-1))
    const close = async target => { await page.keyboard.press('Escape'); await target.waitFor({state:'hidden'}) }
    const change = async fields => page.evaluate(async fields => {
      Object.assign(fixture.story,fields)
      await vm.$refs.hub.load()
    }, fields)
    await button('提交产品评审').click()
    await dialog.waitFor()
    assert.ok(await button('关联 PRD 评审版本', dialog).isVisible(),'产品可关联已保存的 PRD 评审版本')
    assert.match(await dialog.innerText(),/产品评审通过.*AI 知识库/)
    const check=button('AI 预检',dialog)
    const skip=button('跳过预检',dialog)
    assert.ok(await check.isVisible(),'送审前可选择 AI 预检')
    assert.ok(await check.isDisabled() && await submit.isDisabled())
    assert.match(await dialog.innerText(),/当前模型.*ChatGPT.*脱敏.*现行规则/)
    await button('关联 PRD 评审版本', dialog).click()
    await dialog.getByLabel('PRD 文档',{exact:true}).selectOption('70')
    assert.ok(await submit.isDisabled())
    await dialog.getByLabel('评审版本',{exact:true}).selectOption('11')
    await button('添加版本', dialog).click()
    assert.equal(await dialog.locator('option[value="70"]:enabled').count(),0)
    assert.ok(!await dialog.getByLabel('产品需求文档').evaluate(e=>e.required))
    await button('查看正文',dialog).click()
    await dialog.getByText(/只统计退款成功的交易/).waitFor()
    assert.ok(!(await dialog.innerText()).includes('/api/enterprise/features/'))
    await button('查看快照',dialog).click()
    await dialog.getByRole('img',{name:'退款页'}).waitFor()
    await dialog.getByLabel('原型链接').fill('https://www.figma.com/design/example')
    assert.equal(await page.evaluate(()=>fixture.checks.length),0)
    assert.ok(await submit.isDisabled())
    await page.evaluate(()=>{fixture.pause=true})
    await check.evaluate(el=>{el.click(); el.click()})
    await page.waitForFunction(()=>fixture.resume)
    assert.equal(await page.evaluate(()=>fixture.checks.length),1)
    assert.ok(await submit.isDisabled())
    await dialog.getByLabel('产品需求文档').fill('新补充')
    await page.evaluate(()=>{fixture.pause=false;fixture.resume()})
    await dialog.getByText(/重新预检或跳过/).waitFor()
    assert.ok(await submit.isDisabled())
    assert.doesNotMatch(await dialog.innerText(),/退款条件不一致/)
    await check.click()
    await dialog.getByText('退款条件不一致').waitFor()
    assert.deepEqual(await page.evaluate(()=>fixture.checks.at(-1)),{
      op:'story_submit',project_id:8,revision:1,id:20,prd:'新补充',prototype:'https://www.figma.com/design/example',
      library_id:4,prd_revisions:[{feature_id:70,revision_id:11,expected_updated_at:'2026-02-11T01:00:00'}],confirmed:true
    })
    const report=dialog.getByRole('region',{name:'PRD 预检'})
    const findings=await report.innerText()
    for(const term of ['高风险','规则冲突','需求漏项','异常边界','待处理流水可能被重复计入','订单退款 · R11','显示全部退款<img src=x>',
      '退款规则','第 3 节','R18','v2','待处理流水不纳入金额','仅累计成功流水','只检查了文字节选'])assert.ok(findings.includes(term),term)
    assert.equal(await report.locator('img').count(),0)
    assert.equal(await page.evaluate(()=>fixture.sent.length),0)
    await dialog.getByLabel('原型链接').press('Enter')
    assert.equal(await page.evaluate(()=>fixture.sent.length),0,'在原型输入框按回车不能代替确认送审')
    await page.setViewportSize({width:360,height:760})
    assert.ok(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await page.setViewportSize({width:1366,height:870})
    await dialog.getByLabel('原型链接').fill('https://www.figma.com/design/example2')
    assert.ok(await submit.isDisabled())
    await dialog.getByLabel('原型链接').fill('https://www.figma.com/design/example')
    await check.click()
    assert.ok(await submit.isEnabled())
    await submit.click()
    await dialog.waitFor({state:'hidden'})
    assert.equal((await latest()).precheck_token,'checked-3')
    assert.equal((await latest()).confirmed,undefined)
    assert.deepEqual((await latest()).prd_revisions,[{feature_id:70,revision_id:11,expected_updated_at:'2026-02-11T01:00:00'}])
    assert.equal((await latest()).library_id,4)
    assert.equal((await latest()).prototype,'https://www.figma.com/design/example')
    await button('提交产品评审').click()
    await button('关联 PRD 评审版本',dialog).click()
    for(const [feature,revision] of [['70','11'],['71','13']]) {
      await dialog.getByLabel('PRD 文档',{exact:true}).selectOption(feature)
      assert.ok(await submit.isDisabled() && await check.isDisabled())
      await dialog.getByLabel('评审版本',{exact:true}).selectOption(revision)
      await button('添加版本',dialog).click()
      if(feature==='70')await check.click()
    }
    assert.ok(await submit.isDisabled())
    assert.doesNotMatch(await report.innerText(),/退款条件不一致/)
    await page.evaluate(()=>{fixture.doc.updated_at='2026-02-12T13:30:00'})
    await button('刷新版本',dialog).click()
    assert.ok(await submit.isDisabled())
    await dialog.getByText(/请移除后重新选择/).first().waitFor()
    for(let i=0;i<2;i++)await button('移除',dialog).first().click()
    await dialog.getByLabel('产品需求文档').fill('传统正文')
    await page.evaluate(()=>{fixture.rejected=true})
    await check.click()
    await report.getByRole('alert').filter({hasText:'当前模型暂不可用'}).waitFor()
    assert.ok(await submit.isDisabled())
    await page.evaluate(()=>{fixture.rejected=false;fixture.local=true})
    await button('重试',report).click()
    await report.getByText(/未匹配到可引用的现行规则/).waitFor()
    assert.match(await report.innerText(),/本地检查/)
    assert.ok(await submit.isEnabled())
    await dialog.getByLabel('产品需求文档').fill('传统正文更新')
    assert.ok(await submit.isDisabled())
    // The second click must not hit an AI action that moved into the skip button's place.
    await skip.scrollIntoViewIfNeeded()
    const box=await skip.boundingBox()
    for(let i=0;i<2;i++)await page.mouse.click(box.x+box.width/2,box.y+box.height/2)
    await report.getByText(/本次已跳过预检/).waitFor()
    assert.equal(await page.evaluate(()=>fixture.checks.length),6)
    await submit.click()
    await dialog.waitFor({state:'hidden'})
    assert.equal((await latest()).prd,'传统正文更新')
    assert.equal((await latest()).prd_revisions,undefined)
    assert.equal((await latest()).precheck_token,undefined)
    await button('提交产品评审').click()
    await dialog.getByLabel('产品需求文档').fill('传统正文')
    await check.click()
    await button('重新预检',report).waitFor()
    await change({criteria:'金额保留两位'})
    assert.ok(await submit.isDisabled() && await check.isDisabled())
    assert.doesNotMatch(await report.innerText(),/本地检查/)
    await close(dialog)
    await button('提交产品评审').click()
    await dialog.getByLabel('产品需求文档').fill('过期的预检')
    await check.click()
    await page.evaluate(()=>{fixture.expiredCheck=true})
    await submit.click()
    await dialog.getByRole('alert').filter({hasText:'预检依据已变化'}).waitFor()
    assert.equal((await latest()).precheck_token,'local')
    assert.ok(await submit.isDisabled())
    assert.doesNotMatch(await report.innerText(),/本地检查/)
    await check.click()
    await button('重新预检',report).waitFor()
    assert.equal(await dialog.getByRole('alert').count(),0,'新结果应替换上一轮过期信息')
    await close(dialog)
    await page.evaluate(()=>{fixture.expiredCheck=false;fixture.data.can_qa=false})
    await change({})
    await button('提交产品评审').click()
    await dialog.getByLabel('产品需求文档').fill('平台权限不足')
    assert.ok(await check.isDisabled())
    await skip.click()
    assert.ok(await submit.isEnabled())
    await close(dialog)
    await page.evaluate(()=>{fixture.data.can_qa=true})
    console.log('PASS precheck consent, evidence, stale inputs, retry, local fallback, expiry, permissions and explicit skip')
    await page.evaluate(()=>{fixture.doc.published_revision_id=13})
    await button('提交产品评审').click()
    await button('关联 PRD 评审版本',dialog).click()
    await dialog.getByLabel('PRD 文档',{exact:true}).selectOption('70')
    const versions=dialog.getByLabel('评审版本',{exact:true})
    assert.equal(await versions.locator('option[value="11"]:disabled').count(),1)
    assert.equal(await versions.locator('option[value="13"]:enabled').count(),1)
    assert.match(await dialog.innerText(),/已发布.*R13.*更早版本/)
    await close(dialog)
    await change({review_round_id:0,status:'待产品评审',prd:'传统正文'})
    await button('产品评审').click()
    assert.match(await dialog.innerText(),/未关联 PRD 版本.*不会同步/)
    await close(dialog)

    // Private supplements must never become the default contents of a public draft.
    await change({review_round_id:90,has_review_history:true,status:'产品退回',prd:'项目内受控资料',prototype:'https://example.invalid/private'})
    for(const action of ['变更需求','提交产品评审']){
      await button(action).click()
      assert.equal(await dialog.getByLabel('产品需求文档').inputValue(),'')
      assert.equal(await dialog.getByLabel('原型链接').inputValue(),'')
      await close(dialog)
    }
    await change({status:'待产品评审'})
    await page.evaluate(()=>{fixture.restricted=true})
    await button('产品评审').click()
    await dialog.getByText(/无权查看/).waitFor()
    assert.ok(await submit.isDisabled())
    await dialog.getByLabel('评审结论').selectOption({label:'退回修改'})
    assert.ok(await submit.isEnabled())
    await close(dialog)
    await page.evaluate(()=>{fixture.restricted=false})
    await button('产品评审').click()
    await dialog.getByText('与现行 PRD 不同').waitFor()
    assert.match(await dialog.innerText(),/确认通过.*锁定.*AI 知识库.*归档/)
    assert.match(await dialog.innerText(),/新来源默认允许小卡引用.*已有来源沿用原授权/)
    await page.evaluate(()=>{fixture.blockApproval=true})
    await dialog.getByLabel('评审意见').fill('核对审批版本')
    await submit.click()
    await dialog.getByRole('alert').filter({hasText:'已有更新的评审版本'}).waitFor()
    assert.equal(await dialog.getByLabel('评审意见').inputValue(),'核对审批版本')
    await dialog.getByLabel('评审结论').selectOption({label:'退回修改'})
    assert.match(await dialog.innerText(),/退回.*不会更新 AI 知识库/)
    assert.doesNotMatch(await dialog.innerText(),/确认通过.*锁定/)
    // A deployment without publication receipts must not claim the PRD was synchronized.
    await page.evaluate(()=>{fixture.blockApproval=false})
    await dialog.getByLabel('评审结论').selectOption({label:'通过'})
    await submit.click()
    await dialog.waitFor({state:'hidden'})
    await page.getByText(/评审已通过.*未能确认同步结果/).waitFor()
    await page.evaluate(()=>{fixture.round.documents[0].publication_status='current'})
    await change({status:'待技术评审',design:'按分求和'})
    await button('技术评审').click()
    await dialog.getByText(/退款页/).waitFor()
    assert.match(await dialog.innerText(),/按分求和/)
    assert.match(await dialog.innerText(),/AI 知识库生效中/)
    assert.doesNotMatch(await dialog.innerText(),/确认通过.*锁定/)
    await close(dialog)
    const label='委派小卡分析测试点并生成覆盖矩阵'
    assert.equal(await button(label).count(),0)
    await change({status:'待拆分'})
    await page.setViewportSize({width:390,height:844})
    await button('详情').click()
    await drawer.getByText(/历次评审/).click()
    assert.match(await drawer.innerText(),/上轮设计按元计算/)
    assert.match(await drawer.innerText(),/退款金额需支持角分/)
    assert.match(await drawer.innerText(),/与现行 PRD 不同/)
    assert.match(await drawer.innerText(),/AI 知识库生效中/)
    assert.match(await drawer.locator('details').innerText(),/AI 知识库已归档/)
    assert.equal(await drawer.getByRole('link',{name:'Figma 原稿'}).getAttribute('href'),'https://www.figma.com/design/example?node-id=5-3')
    assert.ok(await drawer.locator('.el-drawer__body').evaluate(e=>e.scrollWidth<=e.clientWidth+2))
    await page.evaluate(()=>{fixture.fail=true})
    await button(label,drawer).click()
    await drawer.getByText('评审资料已变更').waitFor()
    await page.evaluate(()=>{fixture.fail=false})
    await button(label,drawer).click()
    await page.waitForFunction(()=>vm.opened.length===1)
    assert.deepEqual(await latest(),{project_id:8,story_id:20,round_id:90})
    assert.deepEqual(await page.evaluate(()=>vm.opened[0]),{job_id:'j1',worker_id:'w1'})
    if(await drawer.isVisible())await close(drawer)
    await button('详情').click()
    await drawer.getByText(/确认测试点/).waitFor()
    await button('打开小卡任务',drawer).click()
    await page.waitForFunction(()=>vm.opened.length===2)
    assert.equal(await page.evaluate(()=>fixture.sent.filter(x=>x.round_id).length),2)
    if(await drawer.isVisible())await close(drawer)
    // A stale cached job cannot be reopened after the backend rejects access.
    await page.evaluate(()=>{fixture.expired=true})
    await button('详情').click()
    await drawer.getByText('请重新核对资料权限').waitFor()
    assert.equal(await button('打开小卡任务',drawer).count(),0)
    await close(drawer)
    await page.evaluate(()=>{fixture.data.can_qa=false})
    await change({})
    await button('详情').click()
    await drawer.getByText(/退款页/).waitFor()
    assert.equal(await button(label).count()+await button('打开小卡任务').count(),0)
    assert.deepEqual(errors,[])
    console.log('PASS delivery PRD revisions, Figma snapshot, legacy text, review history, permissions and QA job re-entry')
  } finally {await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
