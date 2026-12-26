// Standalone browser checks using fictitious scoped summaries. No server or business data.
const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const path = require('node:path')
const root = path.resolve(__dirname,'../../frontend')
;(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE,headless:true})
  try {
    const page = await browser.newPage({viewport:{width:1320,height:810}})
    page.setDefaultTimeout(3000)
    const errors = []
    page.on('pageerror', e=>errors.push(e.message))
    await page.setContent(`<div id="app" class="rd-hub" style="height:100vh"><div class="rd-main">
      <delivery-portfolio v-if="page==='home'" :d="d" tab="项目交付" :catalog="{}" @enter="open"></delivery-portfolio>
      <section v-if="page==='linked'" class="rd-panel rdp-context">
        <div class="rd-bar"><strong class="rdp-name">订单管理</strong><span class="rd-muted">关联交付项目</span></div>
        <delivery-linked-projects :projects="d.projects.filter(x=>x.products.includes('订单管理') && x.kind==='delivery')" @enter="open"></delivery-linked-projects>
      </section>
      <form v-if="page==='edit'" class="rd-fields rd-dialog"><delivery-project-fields :draft="draft"></delivery-project-fields></form>
    </div></div>`)
    await page.addStyleTag({content:'body{margin:0}'})
    for(const f of ['delivery','delivery-overview','delivery-portfolio'])
      await page.addStyleTag({path:path.join(root,f+'.css')})
    for(const f of ['vendor/vue.global.prod','delivery-overview','delivery-portfolio'])
      await page.addScriptTag({path:path.join(root,f+'.js')})
    page.on('console',message=>{if(message.type()==="error")errors.push(message.text())})
    await page.evaluate(()=>{
      const rows = [
        ['自助退票改造','示例票务','进行中','2027-02-01','2027-03-28',true,0],
        ['团体订单验收','示例票务','已挂起','2027-01-01','2027-02-10',false,5],
        ['会员权益升级','示例中心','未开始','','2027-03-12',true,0],
        ['发票流程升级','示例中心','已关闭','2026-10-01','2026-12-31',true,0],
        ['历史数据迁移','示例票务','','','',false,0]
      ]
      const projects=rows.map(([title,customer,project_status,plan_start,plan_end,participating,overdue_days],i)=>({
        id:i+1, kind:'delivery', title, customer, project_status, plan_start, plan_end, participating, overdue_days,
        product:i===2?'会员卡':'订单管理', products:i===2?['会员卡']:i===0?['订单管理','停车管理']:['订单管理'],
        stats:{members:i+2,pending:i===0?2:0,testing:i===0?1:0,bugs:i===1?4:0},can_manage:true
      }))
      projects.push({kind:'product',product:'订单管理',products:['订单管理'],title:'日常研发',id:6,stats:{}})
      window.vm=Vue.createApp({
        components:{DeliveryPortfolio,DeliveryLinkedProjects,DeliveryProjectFields},
        data:()=>({d:{projects,admin:true},page:'home',draft:{},chosen:0}),
        methods:{open(id){this.chosen=id}}
      }).mount('#app')
    })
    const button=name=>page.getByRole('button',{name,exact:true})
    const cards=page.locator('.rdp-card')
    const rows=page.locator('tbody tr')
    const shot=async name=>{
      if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png')})
    }
    assert.equal(await cards.count(),5)
    await shot('项目交付')
    await button('未完成').click()
    assert.equal(await cards.count(),3)
    await page.getByLabel('我参与的').check()
    assert.equal(await cards.count(),2)
    await page.getByLabel('搜索当前列表').fill('停车管理')
    assert.equal(await cards.count(),1)
    await cards.getByRole('button',{name:'进入项目'}).click()
    assert.equal(await page.evaluate(()=>vm.chosen),1)
    await button('逾期').click()
    assert.equal(await cards.count(),0)
    await button('重置筛选').click()
    assert.equal(await cards.count(),5)
    await button('未设置').click()
    assert.match(await cards.textContent(),/历史数据迁移/)
    await page.evaluate(()=>vm.page='linked')
    assert.equal(await rows.count(),4)
    await shot('关联交付项目')
    await button('逾期').click()
    assert.equal(await rows.count(),1)
    assert.match(await rows.textContent(),/逾期 5 天/)
    await button('团体订单验收').click()
    assert.equal(await page.evaluate(()=>vm.chosen),2)
    await button('已关闭').click()
    assert.equal(await rows.count(),1)
    await button('全部').click()
    await page.getByLabel('搜索关联项目').fill('示例票务')
    assert.equal(await rows.count(),3)
    await page.getByLabel('我参与的').check()
    assert.equal(await rows.count(),1)
    await button('重置筛选').click()
    assert.equal(await rows.count(),4)
    await page.setViewportSize({width:375,height:812})
    for (const mode of ['linked','home']) {
      await page.evaluate(mode=>vm.page=mode,mode)
      assert.ok(await page.locator('.rd-main').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    }
    await page.evaluate(()=>vm.page='edit')
    const status=page.getByLabel('项目状态')
    assert.equal(await status.inputValue(),'')
    await status.selectOption('进行中')
    await page.getByLabel('计划开始').fill('2027-02-01')
    await page.getByLabel('计划结束').fill('2027-01-31')
    assert.equal(await page.locator('form').evaluate(el=>el.checkValidity()),false)
    await page.getByLabel('计划结束').fill('2027-02-01')
    assert.equal(await page.locator('form').evaluate(el=>el.checkValidity()),true)
    assert.deepEqual(await page.evaluate(()=>vm.draft),{
      project_status:'进行中',plan_start:'2027-02-01',plan_end:'2027-02-01'
    })
    assert.deepEqual(errors,[])
    console.log('Project tracking: scoped filters, navigation, compact layouts and schedule validation passed')
  } finally { await browser.close() }
})().catch(e=>{console.error(e);process.exitCode=1})
