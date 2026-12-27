// Exercise the real Vue desk and collaboration components. All traffic stays inside this test page.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const frontend = path.resolve(__dirname,'../../frontend')

;(async()=>{
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_EXECUTABLE})
  try {
    const page = await browser.newPage({viewport:{width:1340,height:840}})
    page.setDefaultTimeout(3500)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.setContent('<div id="app" class="ai-native-home"><home-desk :desk="desk" :api="api" :state="desk.home" :capabilities="[]" :jobs="[]"></home-desk><collaboration-center :ctrl="desk.collab"></collaboration-center></div>')
    for (const file of ['vendor/index.css','app.css','home-desk.css','workspace-assistant.css','workspace-collaboration.css']) await page.addStyleTag({path:path.join(frontend,file)})
    for (const file of ['vendor/vue.global.prod.js','vendor/index.full.min.js','workspace-collaboration.js','workspace-assistant.js','home-desk.js']) await page.addScriptTag({path:path.join(frontend,file)})
    await page.evaluate(()=>{
      const item={kind:'stories',id:45,project:'票务平台',project_id:2,title:'待退款金额核算'}
      const step={key:'task:8',kind:'tasks',id:8,title:'计算退款金额',role:'后端',owner_id:3,owner:'徐工',due:'2026-04-01',ops:['task_log','task_finish']}
      const flow={id:0,version:0,revision:8,kind:item.kind,project_id:item.project_id,project:item.project,
        target_id:item.id,title:item.title,owner_id:3,owner:'徐工',status:'preview',can_start:true,
        can_manage:false,mine:true,issues:['暂缺下一阶段的验收负责人'],steps:[step],history:[]}
      const notice={id:17,flow_id:5,text:'请跟进任务',created_at:'2026-03-30T12:00:00',read:false}
      const clone=o=>JSON.parse(JSON.stringify(o))
      window.writes=[]
      window.detail=flow
      async function api(uri,{method='GET',json}={}){
        if(uri==='/api/home/assistant')return {mode:'data',action:'collaboration',intent:'collaboration',items:[],context:{intent:'collaboration'},answer:'查看任务协作'}
        if(!uri.startsWith('/api/home/collaboration'))throw Error(uri)
        const url=uri.slice('/api/home/collaboration'.length)
        if(method==='GET'){
          if(!url||url==='?brief=true') return clone({flows:flow.id?[flow]:[],notices:flow.id?[notice]:[],unread:flow.id&&!notice.read?1:0})
          if(url.startsWith('/preview?'))return clone(flow)
          throw Error(url)
        }
        writes.push([url,clone(json)])
        if(url==='/read'){notice.read=true; return {ok:true}}
        if(url==='/start'){
          Object.assign(flow,{id:5,status:'active',can_start:false,can_manage:true,version:1})
          flow.history.push({text:'发起协作',created_at:'2026-03-30T12:00:00'})
        }else if(url==='/5/act'){
          if(window.conflict){
            window.conflict=false
            flow.can_manage=false
            throw Object.assign(new Error('数据已变化，请刷新'),{status:409})
          }
          if(json.op==='stop'){flow.status='stopped';flow.steps=[];flow.mine=false}
          if(json.op==='task_finish'){
            flow.steps=[{...step,key:'task:9',id:9,role:'测试',owner_id:4,owner:'王工',ops:[],title:'退款回归'}]
            flow.mine=false
          }
          flow.version++
        }else throw Error(url)
        return clone(flow)
      }
      const app=Vue.createApp({
        components:{HomeDesk,CollaborationCenter:WorkspaceCollaboration.Center},
        setup(){
          const user=Vue.ref({id:3,workspace_actions:[{intent:'collaboration'}]})
          const result={items:[item,{...item,kind:'bugs',id:46}],intent:'progress',mode:'data'}
          const home=Vue.reactive({turns:[{role:'assistant',text:'测试结果',result}],busy:false,input:''})
          const desk=WorkspaceAssistant.useAssistant({user,home,api,page:Vue.ref('home'),libraryId:Vue.ref(1),parse:()=>null,
            openView:async item=>{window.jumped=item;return true}})
          window.desk=desk
          window.user=user
          return {api,desk}
        }
      })
      app.use(ElementPlus);app.mount('#app')
    })
    const dialog=page.locator('.wc-dialog:visible')
    const btn=name=>dialog.getByRole('button',{name,exact:true})
    const writes=()=>page.evaluate(()=>writes)
    const shot=async name=>{if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,'wc-'+name+'.png'),animations:'disabled'})}
    assert.equal(await page.locator('.wc-trigger').count(),1)
    await page.locator('.wc-trigger').click()
    await btn('确认启动').waitFor()
    await shot('preview')
    assert.deepEqual(await writes(),[])
    await btn('确认启动').click()
    await btn('登记工时').click()
    await dialog.getByLabel('工时（小时）',{exact:true}).fill('2.25')
    await dialog.getByLabel('剩余工时（小时）').fill('0')
    await dialog.getByLabel('进展说明').fill('已验证')
    await btn('确认登记').click()
    await btn('提交结果').click()
    await dialog.getByLabel('任务结果').fill('已提交')
    await shot('finish')
    await btn('确认提交').click()
    await dialog.getByText('退款回归',{exact:false}).first().waitFor()
    assert.equal(await btn('登记工时').count(),0)
    assert.deepEqual(await writes(),[
      ['/start',{project_id:2,kind:'stories',target_id:45,revision:8}],
      ['/5/act',{op:'task_log',revision:8,version:1,key:'task:8',hours:2.25,remaining:0,note:'已验证'}],
      ['/5/act',{op:'task_finish',revision:8,version:2,key:'task:8',result:'已提交'}]])
    // Product sign-off must say what a submit would do. Closing the form never signs off.
    await page.evaluate(()=>{detail.steps=[{...detail.steps[0],role:'产品',task_type:'产品验收',owner_id:3,ops:['task_finish']}]})
    await btn('刷新').click()
    await btn('提交结果').click()
    await dialog.getByText(/代表产品验收通过/).waitFor({timeout:1000})
    await btn('取消').click()
    await btn('催办').click()
    await btn('取消').click()
    assert.equal((await writes()).length,3)
    await btn('催办').click()
    await btn('确认催办').click()
    await btn('返回列表').click()
    await dialog.locator('[data-tab="notices"]').click()
    await dialog.locator('.wc-read').click()
    await dialog.locator('.wc-read').waitFor({state:'hidden'})
    await btn('关闭任务协作').click()
    await dialog.waitFor({state:'hidden'})
    await page.evaluate(()=>desk.ask('我的协作'))
    await dialog.locator('[data-tab="owned"]').click()
    await shot('list')
    await dialog.locator('.wc-flow[data-id="5"]').click()
    await page.setViewportSize({width:390,height:844})
    await btn('停止协作').waitFor()
    await shot('mobile')
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await btn('停止协作').click()
    await page.evaluate(()=>{window.conflict=true})
    await btn('确认停止').click()
    await dialog.getByText(/数据已变化/).waitFor()
    assert.equal(await btn('停止协作').count(),0)
    await dialog.locator('.wc-step .wc-open').click()
    await page.waitForFunction(()=>window.jumped?.id===9)
    await page.evaluate(()=>{detail.can_manage=true})
    await page.locator('.wc-entry').click()
    await dialog.waitFor()
    await dialog.locator('[data-tab="all"]').click()
    await dialog.locator('.wc-flow[data-id="5"]').click()
    await btn('停止协作').click()
    await btn('确认停止').click()
    await dialog.getByText('已停止',{exact:true}).waitFor()
    assert.equal(await btn('催办').count(),0)
    await page.evaluate(()=>{user.value=null})
    await dialog.waitFor({state:'hidden'})
    assert.equal(await page.locator('.wc-entry').count(),0)
    assert.deepEqual(errors,[])
    console.log('PASS collaboration preview, task writes, handoff, consent, reminders, inbox, stale refresh, navigation, account reset, narrow layout')
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
