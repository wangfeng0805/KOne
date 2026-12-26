// Offline hand-offs in the hub drawer and health dashboard with two project members.
const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const path = require('node:path')
const root = path.resolve(__dirname, '../../frontend')

;(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE,headless:true})
  try {
    const page = await browser.newPage()
    page.setDefaultTimeout(3500)
    const errors = []
    page.on('pageerror', e=>errors.push(e.message))
    await page.setContent('<div id="app"><delivery-hub ref="hub" :api="api"/></div>')
    for(const f of ['vendor/index','delivery','delivery-execution','delivery-trace','delivery-portfolio','delivery-reports'])
      await page.addStyleTag({path:path.join(root,f+'.css')})
    for(const f of ['vendor/vue.global.prod','vendor/index.full.min','delivery-guide','delivery-members','delivery-dispatch','delivery-release','delivery-work','delivery-reports','delivery-bugs','delivery-execution','delivery-trace','delivery-portfolio','delivery'])
      await page.addScriptTag({path:path.join(root,f+'.js')})
    await page.evaluate(()=>{
      const project={id:1,product:'会员卡',title:'演练',pm:1,lead:2,release:1,shared:3,
        roles:{1:['产品','测试','发版'],2:['研发负责人','后端'],3:['公共账号'],4:['UI']}}
      const d={project,projects:[project],me:1,admin:false,can_qa:false,
        users:['产品','开发','公共账号','设计'].map((name,i)=>({id:i+1,name})),
        requests:[],tickets:[],plans:[],events:[],logs:[],bugs:[],
        versions:[{id:10,status:'计划中',assignee:1,title:'V1'}],
        iterations:[{id:11,version_id:10,status:'进行中',assignee:2,title:'首期'}],
        stories:[{id:12,iteration_id:11,status:'开发中',assignee:2,title:'查询余额'}],
        tasks:['后端','测试','产品验收'].map((type,i)=>({id:20+i,story_id:12,type,title:'【'+type+'】余额',
          status:'未开始',assignee:i===0?2:1,estimate:2,remaining:2,spent:0}))}
      const api=async(url,args)=>{if(args?.method)throw Error('待办不得写入项目');return d}
      const vm=Vue.createApp({components:{DeliveryHub},setup:()=>({api})}).use(ElementPlus).mount('#app')
      window.hub=vm.$refs.hub
    })
    await page.getByRole('button',{name:'项目交付',exact:true}).click()
    await page.getByRole('button',{name:'进入项目',exact:true}).click()
    const overview=page.locator('.rd-panel').filter({has:page.getByRole('heading',{name:'我的待办'})})
    const count=page.getByRole('button',{name:/^我的待办 · /})
    await count.waitFor()
    const verify=async(me,ids,title)=>{
      const current=await page.evaluate(async me=>{
        hub.d.me=me
        await Vue.nextTick()
        return hub.todos.map(t=>t.id)
      },me)
      assert.deepEqual(current,ids,'账号 '+me+' · '+(title||'暂无待办'))
      assert.equal(await count.innerText(),'我的待办 · '+ids.length)
      assert.equal(await overview.locator('.rr-line').count(),ids.length)
      if(title)assert.ok((await overview.innerText()).includes(title),title)
    }
    await verify(1,[])
    await verify(2,[20],'【后端】余额')
    await page.evaluate(()=>{hub.d.iterations[0].status='未开始'})
    await verify(1,[])
    await verify(2,[11],'待启动迭代')
    await page.evaluate(()=>{
      hub.d.iterations[0].status='进行中'
      hub.d.tasks[0].status='已完成'
      Object.assign(hub.d.stories[0],{status:'测试可启动',assignee:1})
    })
    await verify(1,[21],'【测试】余额')
    await verify(2,[])
    await page.evaluate(()=>{
      hub.d.tasks[1].status='进行中'
      hub.d.stories[0].status='测试中'
    })
    await verify(1,[21],'【测试】余额')
    await page.evaluate(()=>{
      hub.d.tasks[1].status='已完成'
      hub.d.stories[0].status='测试完毕'
      hub.d.bugs.push({id:30,title:'未解决问题',story_id:12,category:'迭代',status:'待修复',assignee:2})
    })
    await verify(1,[])
    await page.evaluate(()=>{hub.d.bugs[0].status='已关闭'})
    await verify(1,[22],'【产品验收】余额')
    await page.evaluate(()=>{
      hub.d.tasks[2].status='已完成'
      hub.d.stories[0].status='已验收'
    })
    await verify(1,[])
    await verify(2,[11],'待完成迭代')
    await page.evaluate(()=>{
      hub.d.can_qa=true
      hub.d.stories[0].plan_id=99
      hub.d.plans.push({id:99,total:3,passed:2})
    })
    await verify(2,[])
    await page.evaluate(()=>{hub.d.plans[0].passed=3})
    await verify(2,[11],'待完成迭代')
    await page.evaluate(()=>{
      hub.d.iterations[0].status='已完成'
      hub.d.iterations.push({id:15,version_id:10,status:'未开始',title:'二期',assignee:2})
    })
    await verify(1,[])
    await page.evaluate(()=>{
      hub.d.iterations.pop()
      // The designated release owner may change after version creation.
      hub.d.versions[0].assignee=2
      hub.d.project.roles[2].push('发版')
    })
    await verify(2,[])
    await page.evaluate(()=>{hub.d.project.roles[1].pop()})
    await verify(1,[])
    await page.evaluate(()=>{
      hub.d.project.roles[1].push('发版')
      hub.d.plans[0].passed=2
    })
    await verify(1,[])
    await page.evaluate(()=>{hub.d.plans[0].passed=3})
    await verify(1,[10],'待发版')
    await count.click()
    const drawer=page.locator('.rd-drawer').filter({hasText:'我的待办'})
    await drawer.getByText(/版本 · 待发版 · 产品/).waitFor()
    await drawer.getByRole('button',{name:'#10 V1'}).click()
    await page.getByRole('button',{name:'前往迭代与版本 →'}).click()
    await page.getByRole('button',{name:'发布版本',exact:true}).waitFor()
    await page.locator('.rd-nav').getByText('研发健康度').click()
    await page.evaluate(()=>{
      hub.d.versions[0].status='已发布'
      hub.d.stories[0].status='已发布'
    })
    await verify(1,[])
    await page.evaluate(()=>{
      hub.d.versions.push({id:50,status:'计划中',assignee:1,title:'V2'})
      hub.d.stories.push({id:16,iteration_id:0,status:'待拆分',title:'改版',assignee:2})
    })
    await verify(1,[16],'待安排迭代')
    await verify(2,[])
    await page.evaluate(()=>{
      hub.d.iterations.push({id:15,version_id:50,status:'进行中',title:'设计',assignee:2})
      Object.assign(hub.d.stories.at(-1),{iteration_id:15,status:'开发中'})
      hub.d.tasks.push({id:23,story_id:16,type:'UI',status:'待设计确认',assignee:4,title:'核对设计稿'})
    })
    await verify(4,[])
    await verify(1,[23],'核对设计稿')
    await page.evaluate(()=>{
      hub.d.tasks.at(-1).status='已完成'
      hub.d.requests.push({id:31,status:'待认领',assignee:3,title:'待认领事项'})
      hub.d.bugs.push({id:32,reporter:2,assignee:3,category:'线上生产',status:'待项目验证',title:'线上验证'})
    })
    await verify(1,[31],'待认领事项')
    await verify(3,[32],'线上验证')
    await verify(2,[16,32],'线上验证')
    assert.deepEqual(errors,[])
    console.log('PASS role-based inbox, dashboard agreement, task gates, version handoff and release navigation')
  } finally { await browser.close() }
})().catch(e=>{console.error(e);process.exitCode=1})
