// Chromium-only fixture, with no network access or production data.
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
const path=require('node:path')
const root=path.resolve(__dirname,'../../frontend')
;(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1400,height:960}})
    page.setDefaultTimeout(2500)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.setContent('<div id="app" class="rd-hub"><main class="rd-main"><delivery-portfolio :d="d" :tab="tab" :busy="busy" :catalog="{}" @tab="tab=$event" @enter="enter" @inspect="inspections++"/></main></div>')
    await page.addStyleTag({content:'body{margin:0}.rd-hub{height:100vh}'})
    for(const f of ['delivery','delivery-overview','delivery-portfolio'])
      await page.addStyleTag({path:path.join(root,f+'.css')})
    for(const f of ['vendor/vue.global.prod','delivery-overview','delivery-portfolio'])
      await page.addScriptTag({path:path.join(root,f+'.js')})
    await page.evaluate(()=>{
      const projects=[
        {id:1,kind:'product',title:'日常研发',product:'订单管理',products:['订单管理']},
        {id:2,kind:'delivery',title:'场馆自助检票升级',customer:'示例剧院',product:'电子票',products:['订单管理','电子票'],overdue_days:3},
        {id:3,kind:'product',title:'日常研发',product:'会员权益',products:['会员权益']},
        {id:4,kind:'delivery',title:'停车优惠二期',customer:'示例中心',product:'停车管理',products:['停车管理']},
      ]
      const metrics={stories:10,accepted:8,tasks:25,done:18,estimate:120,spent:100.5,remaining:25,late_tasks:0,iterations:2,late_iterations:0,bugs:2,critical:0,testing:3}
      const version={title:'V2.0',id:8,date:'2026-12-29',days:3,level:'关注',issues:[]}
      const decision={key:'plan:11',title:'版本已过目标发布日',reason:'V2.0 还有 1 个阻塞项，待确认交付日期',advice:'请协调排期',owner:7,kind:'versions',target_id:11}
      const patrol={checked_at:'2026-12-26T11:30:00',last_auto_at:'2026-12-26T11:15:40',projects:[
        {id:1,metrics,versions:[version],decisions:[]},
        {id:2,metrics:{...metrics,late_tasks:3,late_iterations:1,critical:1,done:19},
          versions:[{...version,id:12,title:'V3.0',level:'就绪'},{...version,id:11,level:'受阻',days:-2,date:'2026-12-24'}],
          decisions:[{...decision,key:'other:12',owner:8,title:'无权限的他人决策'},decision,{...decision,key:'it:14',title:'迭代延期，需确认调整范围',reason:'检票联调已延期 3 天，仍有 3 项任务逾期'}]},
        {id:3,metrics:{...metrics,done:25,accepted:10,bugs:0,testing:0,remaining:0},versions:[{...version,id:19,title:'V1.2',level:'就绪'}],decisions:[]},
        {id:4,metrics:{...metrics,bugs:0,late_tasks:1},versions:[],decisions:[]},
        {id:999,metrics,versions:[{...version,title:'无权限团队'}],decisions:[{...decision,title:'无权限待办'}]}
      ]}
      for(const p of projects)p.stats={pending:1,testing:1,bugs:0}
      window.vm=Vue.createApp({components:{DeliveryPortfolio},data:()=>({
        d:{projects,me:7,patrol},busy:false,tab:'我的产品',inspections:0,last:[]
      }),methods:{enter(...args){this.last=args}}}).mount('#app')
    })
    const button=name=>page.getByRole('button',{name,exact:true})
    const count=async n=>assert.equal(await page.locator('.rdov-teams tbody tr').count(),n)
    const shot=async name=>{
      if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png')})
    }
    const route=async (element,...expected)=>{
      await element.click()
      assert.deepEqual(await page.evaluate(()=>vm.last),expected)
    }
    assert.equal(await button('我的产品').getAttribute('aria-current'),'page')
    await page.evaluate(()=>vm.d.projects[0].stats.planned_versions=[{id:8,title:'V2.0',date:'2026-12-29'}])
    await button('版本发布').click()
    await route(button('风险评估'),1,'发布风险评估',8)
    await button('跨项目研发大盘').click()
    await count(4)
    assert.match(await button('待我决策').getAttribute('title'),/1 个团队/)
    assert.equal(await button('去决策').count(),2)
    assert.match(await page.locator('.rdov').innerText(),/上次自动巡检 2026-12-26 11:15:40/)
    const metrics=page.locator('.rdov-stats')
    const text=async()=> (await metrics.innerText()).replace(/\s+/g,'')
    assert.match(await text(),/34\/40/)
    assert.match(await text(),/80\/100/)
    assert.match(await text(),/402/)
    assert.match(await page.locator('.rdov').innerText(),/11:30/)
    assert.doesNotMatch(await page.locator('.rdov').innerText(),/无权限/)
    await shot('跨项目研发大盘')
    await route(button('去决策').first(),2,'数字员工巡检','plan:11')
    await route(button('场馆自助检票升级'),2,'执行总览',0)
    const row=page.locator('.rdov-teams tbody tr').filter({hasText:'场馆自助检票升级'})
    await route(row.getByRole('button',{name:/V2.0/}),2,'发布风险评估',11)
    await route(row.getByRole('button',{name:/测试/}),2,'测试总览',0)
    await button('有逾期').click()
    await count(2)
    await button('待我决策').click()
    await count(1)
    await button('严重缺陷').click()
    await count(1)
    await button('发布受阻').click()
    await count(1)
    await page.getByLabel('筛选团队类型').selectOption('product')
    await count(0)
    await button('重置筛选').click()
    await count(4)
    const search=page.getByLabel('搜索研发团队')
    await search.fill('订单管理')
    await count(2)
    assert.match(await text(),/37\/50/)
    await search.fill('示例剧院')
    await count(1)
    await search.fill('v1.2')
    await count(1)
    assert.equal(await button('去决策').count(),0)
    await button('立即巡检').click()
    assert.equal(await page.evaluate(()=>vm.inspections),1)
    await page.evaluate(()=>{vm.busy=true})
    assert.ok(await button('立即巡检').isDisabled())
    await page.evaluate(()=>{vm.busy=false})
    await button('重置筛选').click()
    await page.evaluate(()=>{vm.d.projects[1].title='Example'.repeat(15);vm.d.patrol.projects[1].decisions[0].reason='Issue'.repeat(20)})
    for(const width of [980,740,390,320]){
      await page.setViewportSize({width,height:930})
      assert.ok(await page.locator('.rd-main').evaluate(el=>el.scrollWidth<=el.clientWidth+1),'width '+width)
      if(width===390){
        await page.evaluate(()=>{vm.d.projects[1].title='场馆自助检票升级';vm.d.patrol.projects[1].decisions[0].reason='V2.0 还有 1 个阻塞项，待确认交付日期'})
        await shot('跨项目研发大盘-移动端')
      }
    }
    await page.evaluate(()=>{vm.d.patrol.projects[1].decisions=[]})
    assert.equal(await button('去决策').count(),0)
    await page.evaluate(()=>{
      vm.d.patrol.last_auto_at=''
      vm.d.projects.push({id:5,title:'非巡检团队',kind:'delivery'})
      vm.d.patrol.projects[0].versions.push({id:28,title:'V3.0',level:'就绪',date:'2027-01-10',days:15},
        {id:29,title:'V4.0',level:'就绪',date:'2027-01-15',days:20})
    })
    assert.doesNotMatch(await page.locator('.rdov').innerText(),/上次自动巡检/)
    assert.match(await page.locator('.rdov').innerText(),/1 个团队暂无巡检数据/)
    await route(button('查看全部 3 个版本'),1,'发布风险评估',0)
    await search.fill('v4.0')
    await count(1)
    await route(page.locator('.rdov-teams').getByRole('button',{name:/V4.0/}),1,'发布风险评估',29)
    await button('重置筛选').click()
    await page.evaluate(()=>{
      for(let id=10;id<40;id++){
        vm.d.projects.push({...vm.d.projects[0],id,product:'业务产品'+id})
        vm.d.patrol.projects.push({...vm.d.patrol.projects[0],id,versions:[],decisions:[]})
      }
    })
    await count(30)
    assert.match(await text(),/274\/340/)
    await button('加载更多团队').click()
    await count(34)
    await page.evaluate(()=>{vm.d.patrol.projects=[]})
    assert.match(await page.locator('.rdov').innerText(),/巡检数据/)
    assert.equal(await metrics.count(),0)
    await page.evaluate(()=>{delete vm.d.patrol})
    assert.equal(await metrics.count(),0)
    await page.evaluate(()=>{vm.d.projects=[]})
    assert.match(await page.locator('.rdov').innerText(),/暂无可见/)
    assert.deepEqual(errors,[])
    console.log('PASS cross-team summary totals, access scope, pending decisions, risk and test links, filters, mobile and empty states')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
