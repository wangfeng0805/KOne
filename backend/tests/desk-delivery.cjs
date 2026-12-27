// Exercise home answers against the real delivery screens. All data is in this tab.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const root = path.resolve(__dirname, '../../frontend')

;(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE})
  try {
    const page = await browser.newPage({viewport:{width:1280,height:760}})
    page.setDefaultTimeout(3500)
    const errors = []
    page.on('pageerror',e=>errors.push(e.message))
    await page.setContent('<div id="app"><delivery-hub ref="hub" :api="api" @assistant-scope="scope"/></div>')
    for (const f of ['vendor/index','delivery','delivery-work','delivery-bugs','delivery-patrol','delivery-portfolio']) {
      await page.addStyleTag({path:path.join(root,f+'.css')})
    }
    for (const f of ['vendor/vue.global.prod','vendor/index.full.min','delivery-overview','delivery-portfolio','delivery-work','delivery-bugs','delivery-patrol','delivery-reports','delivery']) {
      await page.addScriptTag({path:path.join(root,f+'.js')})
    }
    await page.evaluate(()=>{
      window.requests = []
      window.events = []
      const projects = [3,4].map(id=>({id,title:'工作区 '+id,roles:{2:['后端']},modules:['退款'],products:[],kind:'delivery'}))
      const versions = [31,32,33].map(id=>({id,title:'V'+id,status:id===33?'已发布':'计划中',date:'2027-03-01'}))
      const bugs = [51,52].map(id=>({id,title:'缺陷 '+id,assignee:2,priority:2,status:'待修复',category:'非生产'}))
      const api = async (url,opts={})=>{
        const id = Number(new URL(url,'https://fixture.test').searchParams.get('project_id'))
        requests.push({id,method:opts.method||'GET'})
        if(id===9) throw Object.assign(Error('无权查看'),{status:403})
        const project = projects.find(p=>p.id===id)
        return {
          project,projects,versions,me:2,users:[{id:2,name:'小明'}],events:[],logs:[],plans:[],tickets:[{id:12,title:'核对支付',status:'待处理'}],
          requests:[{id:11,title:'用户退款',status:'待评估'}],
          stories:[{id:21,title:'部分退款',request_id:11,status:'开发中'},{id:22,title:'其他需求',status:'开发中'}],
          tasks:[{id:41,title:'实现退款',type:'后端',story_id:21,status:'进行中',assignee:2}],
          iterations:[{id:61,title:'迭代甲',status:'进行中',version_id:32}],bugs,product_groups:{},patrol:{projects:projects.map(p=>({
            id:p.id,decisions:[],findings:[],versions:versions.slice(0,window.releaseDone?1:2).map(v=>({...v,level:'关注',issues:[]}))
          }))}
        }
      }
      window.shell=Vue.createApp({components:{DeliveryHub},setup:()=>({api,scope:s=>events.push(s)})}).use(ElementPlus).mount('#app')
    })
    const jump = (kind,id,project_id=3) => page.evaluate(item=>shell.$refs.hub.openAssistantItem(item),{kind,id,project_id})
    const head=page.locator('.rd-head h2'), rows=page.locator('.rd-table tbody tr')
    for (const [kind,id,label,title] of [['requests',11,'需求与工单','用户退款'],['tickets',12,'需求与工单','核对支付'],['stories',21,'研发需求','部分退款'],['tasks',41,'任务与测试','实现退款'],['bugs',51,'Bug 管理','缺陷 51']]) {
      assert.equal(await jump(kind,id),true)
      assert.equal(await head.innerText(),label)
      assert.equal(await rows.count(),1)
      assert.ok((await rows.first().innerText()).includes(title))
      assert.equal(await page.locator('.rd-dialog:visible,.rd-drawer:visible').count(),0)
    }
    assert.deepEqual(await page.evaluate(()=>events),[])
    await page.getByRole('button',{name:'重置',exact:true}).click()
    assert.equal(await rows.count(),2)
    assert.deepEqual(await page.evaluate(()=>events.at(-1)),{project_id:3,kind:'',id:0})
    assert.equal(await jump('bugs',51),true)
    assert.equal(await rows.count(),1)
    assert.equal(await jump('iterations',61),true)
    assert.match(await page.locator('.rdw-target').innerText(),/迭代甲/)
    assert.equal(await jump('versions',32),true)
    assert.equal(await head.innerText(),'发布风险评估')
    const versions=page.getByLabel('评估版本')
    assert.equal(await versions.inputValue(),'32')
    assert.equal(await page.evaluate(()=>events.length),1)
    await versions.selectOption('31')
    assert.deepEqual(await page.evaluate(()=>events.at(-1)),{project_id:3,kind:'versions',id:31})
    assert.equal(await jump('versions',32),true)
    assert.equal(await versions.inputValue(),'32')
    await page.evaluate(async()=>{window.releaseDone=true;await shell.$refs.hub.load()})
    assert.equal(await page.locator('.rd-risk section').count(),0)
    assert.match(await page.locator('.rd-risk').innerText(),/所选版本/)
    assert.deepEqual(await page.evaluate(()=>events.at(-1)),{project_id:3,kind:'',id:0})
    assert.equal(await jump('versions',33),true)
    assert.equal(await head.innerText(),'迭代与版本')
    assert.match(await page.locator('.rdw-target').innerText(),/V33/)
    assert.equal(await jump('bugs',-21),false)
    assert.equal(await jump('__proto__',1),false)
    assert.equal(await jump(['bugs'],51),false)
    assert.equal(await jump('tasks',41,0),false)
    assert.equal(await jump('stories',51,4),false)
    assert.equal(await page.getByLabel('选择产品和项目').inputValue(),'3')
    await page.getByLabel('选择产品和项目').selectOption('4')
    await page.waitForFunction(()=>events.at(-1)?.project_id===4)
    assert.deepEqual(await page.evaluate(()=>events.at(-1)),{project_id:4,kind:'',id:0})
    assert.equal(await jump('stories',21,9),false)
    assert.equal(await page.locator('.rd-nav').count(),0)
    assert.deepEqual(await page.evaluate(()=>events.at(-1)),{project_id:0,kind:'',id:0})
    assert.ok(await page.evaluate(()=>requests.every(r=>r.method==='GET')))
    assert.deepEqual(errors,[])
    console.log('PASS desk delivery navigation, exact targets, context changes, stale items, revoked access, GET only')
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
