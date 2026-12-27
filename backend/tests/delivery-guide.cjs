// Render the local workbench with isolated fixtures. No external requests.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const root = path.resolve(__dirname,'../../frontend')
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try {
    const page=await browser.newPage({viewport:{width:1300,height:876}})
    page.setDefaultTimeout(3200)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.setContent('<div id="app"><delivery-hub :api="api"/></div>')
    for (const f of ['vendor/index','app','delivery','delivery-portfolio','delivery-execution','delivery-trace','delivery-guide','delivery-release','delivery-dispatch','delivery-members'])
      await page.addStyleTag({path:path.join(root,f+'.css')})
    for(const f of ['vendor/vue.global.prod','vendor/index.full.min','delivery-guide','delivery-release','delivery-dispatch','delivery-members','delivery-portfolio','delivery-execution','delivery-trace','delivery'])
      await page.addScriptTag({path:path.join(root,f+'.js')})
    await page.evaluate(()=>{
      const empty={template:'<p>模块</p>'}
      Object.assign(DeliveryHub.components,{DeliveryWork:empty,DeliveryBugs:empty,DeliveryReports:empty})
      window.data={me:1,admin:true,users:[{name:'成员甲',id:1,username:'one'},{name:'成员乙',id:2,username:'two'}],project:null,projects:[],
        requests:[{id:3,title:'退票',status:'已拆分'}],tickets:[],versions:[{id:7,title:'V1',status:'计划中'}],iterations:[{id:8,version_id:7,title:'第一轮',status:'进行中'}],tasks:[],events:[],logs:[],bugs:[],plans:[],
        stories:[{id:6,iteration_id:8,request_id:2,linked_request_ids:[3],status:'已验收',title:'退票到账'}]}
      window.writes=[]
      const api=async(url,{json}={})=>{
        if(!json)return structuredClone(data)
        writes.push(json)
        if(json.op!=='member_update')throw Error('unexpected write')
        data.project.member_info[json.id]=json
        return {record:data.project}
      }
      Vue.createApp({components:{DeliveryHub},setup:()=>({api})}).use(ElementPlus).mount('#app')
    })
    const click=t=>page.getByRole('button',{name:t,exact:true}).first().click()
    const nav=t=>page.locator('.rd-nav').getByText(t,{exact:true}).click()
    const guide=page.locator('.rd-guide')
    await click('流程与规范')
    await guide.waitFor()
    assert.equal(await guide.locator('.rg-node').count(),11)
    const roles=guide.locator('.rg-role')
    assert.equal(await roles.count(),6)
    let topics=0
    for(let i=0;i<6;i++){
      await roles.nth(i).click()
      const items=guide.locator('.rg-topic')
      const n=await items.count()
      topics+=n
      for(let j=0;j<n;j++){
        await items.nth(j).click()
        assert.ok(await guide.locator('dl dt').count()>=2)
        if(i===0&&j===0)assert.match(await guide.locator('dl').innerText(),/我参与的[\s\S]+逾期/)
        if(i===1&&j===0)assert.match(await guide.locator('dl').innerText(),/需求跟踪矩阵/)
        if(i===1&&j===2)assert.match(await guide.locator('dl').innerText(),/AI 预检.*跳过预检.*确认提交产品评审/)
        if(i===1&&j===2)assert.match(await guide.locator('dl').innerText(),/产品评审通过[\s\S]+AI 知识库[\s\S]+归档[\s\S]+历次评审/)
        if(i===0&&j===0)assert.match(await guide.locator('dl').innerText(),/跨项目研发大盘/)
        if(i===2&&j===2)assert.match(await guide.locator('dl').innerText(),/执行总览[\s\S]+数字员工巡检[\s\S]+我的待办/)
        if(i===1&&j===4)assert.match(await guide.locator('dl').innerText(),/发布风险评估/)
        if(i===5&&j===0)assert.match(await guide.locator('dl').innerText(),/测试总览[\s\S]+跟踪计划/)
        if(i===1&&j===1)assert.match(await guide.locator('dl').innerText(),/两人协作[\s\S]+暂不关联版本/)
        if(i===1&&j===4)assert.match(await guide.locator('dl').innerText(),/当前指定的发版人/)
        if(await guide.locator('.rg-flow [aria-pressed=true]').innerText()==='Bug 生命周期')await click('需求生命周期')
      }
    }
    assert.equal(topics,23)
    await click('Bug 生命周期')
    for(const label of ['线上生产','非生产','迭代 Bug']){
      await click(label)
      const buttons=guide.locator('.rg-node')
      for(let j=0;j<await buttons.count();j++){
        await buttons.nth(j).click()
        assert.equal(await buttons.nth(j).getAttribute('aria-pressed'),'true')
        assert.ok((await guide.locator('dl').innerText()).length>25)
      }
    }
    await click('线上生产')
    await guide.getByText('业务验证',{exact:true}).first().click()
    assert.match(await guide.locator('dl').innerText(),/待产品验证/)
    assert.match(await guide.locator('dl').innerText(),/待项目验证/)
    await click('收起流程图')
    assert.equal(await guide.locator('.rg-node').count(),0)
    await click('展开流程图')
    await page.evaluate(()=>{
      data.project={id:1,revision:1,title:'示例项目',kind:'delivery',product:'产品',products:['产品'],roles:{1:['产品'],2:['后端']},modules:['通用'],qa_map:{},member_info:{}}
      data.projects=[data.project]
    })
    await click('返回研发管理')
    await click('刷新')
    await click('项目交付')
    await click('进入项目')
    await nav('维护人员')
    await page.getByRole('checkbox',{name:'只看有问题的'}).check()
    assert.equal(await page.locator('.rm-table tbody tr').count(),2)
    await click('核对禅道名单')
    await page.getByLabel('账号和姓名').fill('test.a\t成员甲\ntest.b\t成员乙')
    await click('开始核对')
    await page.locator('.rm-table tbody tr').first().getByRole('button',{name:'编辑',exact:true}).click()
    await click('采用建议值')
    await page.getByLabel('所属团队').fill('票务')
    await page.getByLabel('所在区域').fill('上海')
    await click('保存资料')
    await page.getByRole('checkbox',{name:'只看有问题的'}).uncheck()
    await page.locator('.rm-table').getByText('上海',{exact:true}).waitFor()
    const writes=await page.evaluate(()=>window.writes)
    assert.equal(writes.length,1)
    assert.equal(writes[0].zentao,'test.a')
    assert.ok(!JSON.stringify(writes).includes('test.b'))
    await nav('产品计划总览')
    await page.getByText(/1 待发版/).waitFor()
    await click('#3 退票')
    await page.getByText('研发需求 #6 退票到账',{exact:true}).waitFor()
    await page.keyboard.press('Escape')
    await nav('流程与规范')
    await page.setViewportSize({width:390,height:840})
    for(const item of ['流程与规范','维护人员']){
      await nav(item)
      assert.ok(await page.locator('.rd-main').evaluate(x=>x.scrollWidth-x.clientWidth<2))
    }
    assert.deepEqual(errors,[])
    console.log('PASS role topics, workflows, linked progress, directory, mobile and read-only checks')
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
