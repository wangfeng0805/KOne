// Offline shell regression with isolated identity, never navigate to live data.
const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const path = require('node:path')
const root = path.resolve(__dirname,'../../frontend')
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE,headless:true})
  try {
    const page=await browser.newPage({viewport:{width:1380,height:860}})
    page.setDefaultTimeout(3500)
    const errors=[]
    page.on('pageerror',e=>console.error(e.message) || errors.push(String(e)))
    await page.setContent('<div id="app"><delivery-hub :api="api"/></div>')
    for(const f of ['vendor/index','app','platform','workbench','delivery','delivery-execution','delivery-trace','delivery-overview','delivery-portfolio','delivery-guide','delivery-members','delivery-dispatch','delivery-release','delivery-work','delivery-bugs','delivery-reports'])
      await page.addStyleTag({path:path.join(root,f+'.css')})
    for(const f of ['vendor/vue.global.prod','vendor/index.full.min','delivery-guide','delivery-members','delivery-dispatch','delivery-release','delivery-work','delivery-reports','delivery-bugs','delivery-execution','delivery-trace','delivery-overview','delivery-portfolio','delivery'])
      await page.addScriptTag({path:path.join(root,f+'.js')})
    await page.evaluate(()=>{
      const d={product_groups:{标准产品:['会员卡'],定制:['示例产品'],其他:[]},users:[{id:1,name:'成员甲',username:'user1'},{id:2,name:'成员乙',username:'user2'}],projects:[],project:null,me:1,admin:true,
        role_options:['产品','发版','研发负责人','测试','UI','后端','项目管理员'],can_qa:true,
        requests:[],tickets:[],stories:[],versions:[],iterations:[],tasks:[],bugs:[],plans:[],events:[],logs:[]}
      const api=async(url,{json}={})=>{
        if(!json)return JSON.parse(JSON.stringify(d))
        if(json.op==='project_create'){
          d.project={...json,id:1,revision:1,member_info:{1:{zentao:'not-in-configuration'}}}
          d.projects=[d.project]
          d.requests=[{id:10,title:'在线退票',customer:'示例',description:'退款',expected:'原路退回',status:'待评估',priority:1,assignee:1,reporter:1,creator:1,created:'2026-12-01T09:30:00',updated:'2026-12-01T09:30:00'}]
          return {record:d.project}
        }
        if(json.op==='project_update'){
          window.configuration=json
          return {record:d.project}
        }
        if(json.op==='comment'){
          d.events=[{id:11,target_id:10,title:'评论',note:json.note,creator:1,created:'2026-12-01T10:00:00'}]
          return {record:d.requests[0]}
        }
        throw Error(json.op)
      }
      Vue.createApp({components:{DeliveryHub},setup:()=>({api})}).use(ElementPlus).mount('#app')
    })
    const click=async text=>page.getByRole('button',{name:text,exact:true}).first().click()
    await page.getByRole('button',{name:'新建产品',exact:true}).waitFor()
    assert.equal(await page.getByRole('button',{name:'新建项目',exact:true}).count(),0)
    await click('项目交付')
    await click('新建交付项目')
    const productChoice=page.getByRole('combobox',{name:'所属产品',exact:true})
    assert.equal(await productChoice.evaluate(x=>x.tagName),'SELECT')
    assert.equal(await productChoice.inputValue(),'')
    assert.equal(await productChoice.locator('optgroup').count(),2)
    await productChoice.selectOption('示例产品')
    await page.getByPlaceholder('例如，检票体验升级').fill('示例项目')
    await click('创建交付项目')
    await page.locator('.rd-nav').waitFor()
    for (let label of ['研发健康度','每日进度','协同看板','成员负载','分流总览','需求与工单','研发需求','任务与测试','迭代与版本','产品计划总览','待发版','Bug 管理','报表','待指派','维护人员','流程与规范','项目设置']){
      await page.locator('.rd-nav').getByText(label,{exact:true}).click()
      await page.locator('.rd-head h2').getByText(label,{exact:true}).waitFor()
      assert.equal(await page.locator('.rd-hub').evaluate(el=>el.scrollWidth<=el.clientWidth+2),true,label)
    }
    await click('编辑项目')
    assert.equal(await productChoice.inputValue(),'示例产品')
    await page.getByLabel('选择成员').selectOption('2')
    await click('添加成员')
    await page.getByText('成员乙 · user2',{exact:true}).last().waitFor()
    await click('取消')
    await click('编辑项目')
    await click('保存项目')
    assert.equal(await page.evaluate(()=>Object.hasOwn(configuration,'member_info')),false)
    await page.locator('.rd-nav').getByText('分流总览').click()
    await page.getByText('在线退票',{exact:false}).first().click()
    await page.getByPlaceholder('在原单补充进展或意见').fill('确认客户范围')
    await click('发表评论')
    await page.getByText('确认客户范围',{exact:true}).waitFor()
    assert.deepEqual(errors,[])
    console.log('Delivery shell, navigation and record history passed')
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
