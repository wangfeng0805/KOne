// Isolated reproduction of the #1225 screen. No real service, credentials or writes.
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const root = path.resolve(__dirname, '../../frontend')
const job={id:'story-job',title:'#1225 停车场对接',status:'tasks'}
const other={id:'mail-job',title:'#4482 邮件对接',status:'decision',messages:[{role:'bot',text:'邮件已就绪',cards:[]}]}
const second={id:'second-job',title:'#5930 表单',status:'tasks'}
const ids=Array.from({length:12},(_,i)=>4443-i)
const card={
  type:'zentao_story',job_id:job.id,base_url:'https://fixture.test',
  story:{id:1225,title:'停车场对接',url:'https://fixture.test/story-view-1225.html'},
  tasks:ids.map(id=>({id,name:'任务 '+id,type:'开发',status:'未开始',url:'https://fixture.test/task-view-'+id+'.html'})),
  sources:[{title:job.title,source_type:'zentao_story',status:'ok',chars:170,
    files:[{key:'word',status:'pending',name:'对接文档.docx',size:'10.1 MB',bytes:10100000}]}],
  taskSources:[],attachment_ids:[13],meta:{requirement_ids:'#1225'}
}
const snapshot=(run_id,status,ok,running=[],failed=[],reason='禅道返回格式异常')=>{
  const items=ids.map((id,i)=>{
    if(i<ok)return {id,status:'ok',detail:'已保存'}
    if(running.includes(id))return {id,status:'running',detail:'正在读取'}
    if(status==='running')return {id,status:'pending'}
    if(status==='partial' || failed.includes(id))return {id,status:'error',detail:reason}
    return {id,status:'stopped',detail:'已停止'}
  })
  const process=items.filter(i=>i.status!=='pending').map(i=>({...i,id:'task-'+i.id,label:'读取研发任务 #'+i.id,kind:'step'}))
  return {run_id,status,total:12,completed:items.filter(i=>['ok','error'].includes(i.status)).length,items,process}
}
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1440,height:920}})
    page.setDefaultTimeout(6500)
    const errors=[], posts=[], cancellations=[]
    page.on('pageerror',e=>errors.push(e.message))
    let blockStory=false, releaseStory, loadedSecond=false
    let state=null, polls=0, fail=false, legacy=false, launchError=0
    const review=()=>({...card,task_read:state,_phase:state?.status==='running'?'reading':'done',_taskChecked:ids,
      taskSources:state.items.filter(i=>['ok','error'].includes(i.status)).map(i=>({
        source_type:'zentao_task',task_id:i.id,title:'任务 #'+i.id,
        status:i.status==='error'?'failed':'ok',message:i.status==='error'?i.detail:'',
        url:'https://fixture.test/task-view-'+i.id+'.html',chars:120})),
      attachment_ids:[13,...state.items.filter(i=>i.status==='ok').map(i=>i.id)]})
    const data=()=>({task_read:state,...(state.status==='running'?{}:{review:review()})})
    await page.route('**/*', route=>{
      const req=route.request(), p=new URL(req.url()).pathname
      if(p==='/'||p.startsWith('/static/'))return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))})
      if(p==='/api/zentao/story' && blockStory)return new Promise(resolve=>{
        releaseStory=(success=false)=>{
          loadedSecond=success
          resolve(route.fulfill(success?{json:{...card,job_id:second.id,story:{id:5930,title:'表单'},
            tasks:[],sources:[],meta:{requirement_ids:'#5930'}}}:{status:504,json:{detail:'禅道连接超时'}}))
        }
      })
      if(p==='/api/zentao/story')return route.fulfill({json:card})
      if(p==='/api/zentao/tasks'){
        posts.push(req.postDataJSON())
        if(launchError===429)return route.fulfill({status:429,json:{detail:'关联任务读取繁忙，请稍后重试'}})
        if(launchError===503){
          state=snapshot('A','running',2,[4441])
          return route.fulfill({status:503,json:{detail:'提交响应丢失'}})
        }
        if(legacy)return route.fulfill({json:{sources:[],attachment_ids:[46],meta:{}}})
        state=posts.length===1?{...snapshot('A','running',0),detail:'正在连接禅道并验证登录状态'}:
          posts.length===2?snapshot('B','running',2,[4441]):snapshot('C','running',11,[4432])
        return route.fulfill({status:202,json:{task_read:state}})
      }
      if(p==='/api/zentao/tasks/story-job'){
        polls++
        if(!state)return route.fulfill({status:404,json:{detail:'尚未读取关联任务'}})
        if(fail){fail=false;return route.fulfill({status:503,json:{detail:'网络暂时不可用'}})}
        return route.fulfill({json:data()})
      }
      if(p==='/api/zentao/tasks/story-job/cancel'){
        cancellations.push(req.postDataJSON())
        state=snapshot('A','cancelled',2)
        return route.fulfill({json:data()})
      }
      if(p==='/api/platform/runtime-logs/browser'){
        const report=req.postDataJSON()
        if(!['http','slow'].includes(report.kind))errors.push(report.kind)
        return route.fulfill({json:{ok:true}})
      }
      if(req.method()!=='GET')errors.push('Unexpected request: '+p)
      const fixtures={
        '/api/auth/me':{id:1,username:'qa',agents:{product:{},kasiqa:{}}},
        '/api/home/contexts':{items:[],total:0,folders:[],projects:[],policy:null},
        '/api/platform':{agents:{product:{},kasiqa:{}},spaces:[]},'/api/enterprise/sources':{items:[],options:{}},
        '/api/enterprise/features/tree':{products:[]},'/api/libraries':[{id:1}],'/api/libraries/1/modules':[],
        '/api/integrations/status':{zentao:true},'/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/cases':{items:[],total:0},'/api/jobs':loadedSecond?[job,other,second]:[job,other],
        '/api/jobs/mail-job':other,
        '/api/jobs/story-job/process':{running_process:state?.process},
        '/api/jobs/story-job':job.status==='reading'?{...job,running_process:state.process,messages:[]}:{...job,
          messages:[{role:'bot',text:'已读取需求',cards:[state?review():card]}]},
        '/api/platform/work-report':{date:'2026-12-20'},'/api/platform/my-activity':{running:[],finishing:[],items:[]}
      }
      return route.fulfill({json:fixtures[p]||{}})
    })
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture')
      localStorage.setItem('kasi.uiStyle','ai')
    })
    await page.goto('http://fixture.test/')
    const button=name=>page.getByRole('button',{name,exact:true})
    const read=page.locator('.task-materials .task-read')
    const files=page.locator('.file-review')
    const material=page.locator('.material-review')
    async function start(){
      await page.locator('.ai-native-home textarea').fill('为禅道需求 #1225 编写用例')
      await page.locator('.ai-native-home textarea').press('Enter')
      await button('自己测试').click()
      await button('确认读取关联任务（12）').click()
      const launch=page.waitForResponse('**/api/zentao/tasks')
      await page.locator('.write-confirm:visible').getByText('确认执行',{exact:true}).click()
      await launch
      await page.waitForFunction(()=>!document.querySelector('.write-confirm')?.offsetHeight)
    }
    await start()
    assert.equal(posts.length,1)
    assert.equal(posts[0].background,true)
    assert.deepEqual(posts[0].task_ids,ids)
    await read.getByText('正在连接禅道并验证登录状态').waitFor()
    state=snapshot('A','running',0,[4443,4442])
    await read.getByText(/正在读取.*#4443.*#4442/).first().waitFor()
    assert.ok(await button('新对话').isEnabled())
    assert.ok(await files.locator('input[type=checkbox]').isDisabled())
    assert.equal(await material.count(),0)
    assert.match(await page.locator('.case-now').innerText(),/读取中/)
    await button('AI 处理过程').click()
    const drawer=page.locator('.aia-drawer')
    await drawer.getByText(/读取研发任务 #4443/).waitFor()
    state=snapshot('A','running',2,[4441])
    await drawer.getByText(/读取研发任务 #4441/).waitFor()
    await page.keyboard.press('Escape')
    await drawer.waitFor({state:'hidden'})
    const toggle=read.locator('.jp-toggle')
    await toggle.click()
    assert.equal(await toggle.getAttribute('aria-expanded'),'false')
    fail=true
    await read.getByText(/重连|自动重试/).waitFor()
    await read.getByText(/重连|自动重试/).waitFor({state:'hidden'})
    assert.equal(await toggle.getAttribute('aria-expanded'),'false')
    assert.ok(polls>=3)
    await button('＋ 添加助手').click()
    await page.locator('.zt-row input').fill('5930')
    assert.equal(await read.count(),0)
    await page.locator('.employee-select').first().click()
    await read.getByText(/已完成\s*2\s*\/\s*12/).first().waitFor()
    await button('取消读取').click()
    await button('继续读取').waitFor()
    assert.deepEqual(cancellations,[{run_id:'A'}])
    assert.equal(await material.count(),1)
    await files.locator('input[type=checkbox]').check()
    await material.locator('textarea').fill('只检查退款')
    await button('继续读取').evaluate(el=>{el.click();el.click()})
    await button('取消读取').waitFor()
    assert.deepEqual(posts[1].task_ids,ids.slice(2))
    assert.equal(posts[1].run_id,'A')
    assert.equal(posts[1].retry,true)
    // The previous idle assistant owns a draft in the Story field. Opening a
    // different job must leave both the running assistant and that draft intact.
    await page.locator('.job-row').filter({hasText:'#4482'}).click()
    await page.locator('.ai-msgs').getByText('邮件已就绪').waitFor()
    assert.equal(await page.locator('.employee-select').count(),3)
    await page.locator('.employee-select').nth(1).click()
    assert.equal(await page.locator('.zt-row input').inputValue(),'5930')
    state=snapshot('B','partial',11)
    await page.locator('.job-row').filter({hasText:'#1225'}).click()
    await read.getByText(/禅道返回格式异常/).first().waitFor()
    assert.equal(await read.getByRole('button',{name:'重试',exact:true}).count(),1)
    assert.ok(await files.locator('input[type=checkbox]').isChecked())
    assert.equal(await material.locator('textarea').inputValue(),'只检查退款')
    assert.ok(await button('使用现有资料，分析测试范围').isDisabled())
    await page.setViewportSize({width:390,height:844})
    await read.scrollIntoViewIfNeeded()
    assert.ok(await read.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=innerWidth))
    if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,'task-mobile.png')})
    await page.setViewportSize({width:1440,height:920})
    await read.getByRole('button',{name:'重试',exact:true}).click()
    await button('取消读取').waitFor()
    assert.deepEqual(posts[2].task_ids,[4432])
    assert.equal(posts[2].run_id,'B')
    await button('新对话').click()
    await page.locator('.job-row').filter({hasText:'#1225'}).click()
    await read.getByText(/正在读取.*#4432/).first().waitFor()
    state=snapshot('C','done',12)
    await read.getByText(/已完成\s*12\s*\/\s*12/).first().waitFor()
    await material.waitFor()
    assert.equal(await page.locator('.task-materials .src-row').count(),12)
    assert.equal(await button('取消读取').count(),0)
    assert.equal(await toggle.getAttribute('aria-expanded'),'false')
    await toggle.click()
    await read.getByText('读取研发任务 #4432',{exact:true}).waitFor()
    await page.setViewportSize({width:390,height:844})
    assert.ok(await read.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await page.setViewportSize({width:1440,height:920})
    state=snapshot('delegated','running',2,[4441])
    job.status='reading'
    await page.locator('.job-row').filter({hasText:'#1225'}).click()
    await button('AI 处理过程').click()
    await drawer.getByText('当前委派进度').waitFor()
    await drawer.getByText('读取研发任务 #4441').waitFor()
    await page.keyboard.press('Escape')
    await drawer.waitFor({state:'hidden'})
    state=snapshot('C','partial',11)
    job.status='decision'
    await page.locator('.job-row').filter({hasText:'#1225'}).click()
    const step2=page.locator('[data-case-step="2"]')
    if(!(await step2.evaluate(el=>el.open))) await step2.locator(':scope > summary').click()
    await read.getByText(/禅道返回格式异常/).first().waitFor()
    assert.equal(await read.getByRole('button',{name:'重试'}).count(),0)
    assert.equal(posts.length,3)
    // A common site failure should be legible once. Mixed failures and stops
    // have independent batch actions and neither should repeat successful reads.
    state=snapshot('E','partial',0,[],[],'禅道站点正在加载，请稍后重试')
    job.status='tasks'
    await page.locator('.job-row').filter({hasText:'#1225'}).click()
    const bulk=button('重试失败项')
    await bulk.waitFor()
    assert.equal((await page.locator('.ai-msgs').innerText()).match(/禅道站点正在加载，请稍后重试/g).length,1)
    assert.equal(await page.locator('.task-materials .src-row').count(),0)
    assert.match(await material.innerText(),/12 项关联任务未读取/)
    const more=read.getByText(/查看未读取的 12 项/)
    await more.click()
    assert.equal(await read.getByRole('button',{name:'重试',exact:true}).count(),12)
    await more.click()
    if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,'task-bulk.png')})
    await bulk.click()
    await button('取消读取').waitFor()
    assert.deepEqual(posts.at(-1).task_ids,ids)
    assert.equal(posts.at(-1).run_id,'E')
    state={...snapshot('F','running',9,[4434]),detail:'禅道站点正在加载，请稍后'}
    await read.getByText('禅道站点正在加载，请稍后').waitFor()
    assert.match(await read.innerText(),/正在读取 #4434/)
    state=snapshot('F','cancelled',9,[],[4434,4433])
    await button('继续读取').waitFor()
    await bulk.click()
    await button('取消读取').waitFor()
    assert.deepEqual(posts.at(-1).task_ids,[4434,4433])
    assert.equal(posts.at(-1).run_id,'F')
    state=snapshot('G','cancelled',11)
    await button('继续读取').click()
    await button('取消读取').waitFor()
    assert.deepEqual(posts.at(-1).task_ids,[4432])
    assert.equal(posts.at(-1).run_id,'G')
    state=null;job.status='tasks';launchError=429
    await page.reload()
    await start()
    await page.locator('.task-materials').getByText(/关联任务读取繁忙/).waitFor()
    assert.ok(await button('确认读取关联任务（12）').isEnabled())
    launchError=503
    await button('确认读取关联任务（12）').click()
    await page.locator('.write-confirm:visible').getByText('确认执行',{exact:true}).click()
    await read.getByText(/正在读取.*#4441/).first().waitFor()
    await button('取消读取').click()
    await button('继续读取').waitFor()
    assert.equal(posts.length,8)
    assert.equal(cancellations.length,2)
    legacy=true;state=null;launchError=0
    await page.reload()
    await start()
    await material.waitFor()
    assert.ok(await button('新对话').isEnabled())
    blockStory=true
    const top=page.locator('.zt-row input')
    await top.fill('5930')
    await top.press('Enter')
    await page.locator('.write-confirm:visible').getByText('确认执行',{exact:true}).click()
    await page.locator('.zt-bar').getByText(/正在读取需求 #5930/).waitFor()
    assert.equal(await page.locator('.employee-select').count(),2)
    assert.equal(await material.count(),0)
    releaseStory()
    await page.locator('.ai-msgs').getByText(/禅道连接超时/).waitFor()
    assert.equal(await top.inputValue(),'5930')
    // Retrying the failed read reuses the new assistant tab and keeps #1225 untouched in assistant 1.
    releaseStory=null
    await page.locator('.zt-row button').click()
    await page.locator('.write-confirm:visible').getByText('确认执行',{exact:true}).click()
    await page.locator('.zt-reading').waitFor()
    assert.equal(await page.locator('.employee-select').count(),2)
    await page.locator('.job-row').filter({hasText:'#4482'}).click()
    await page.locator('.ai-msgs').getByText('邮件已就绪').waitFor()
    assert.ok(releaseStory)
    const result=page.waitForResponse('**/api/zentao/story')
    releaseStory(true)
    await result
    await page.waitForFunction(()=>!document.querySelectorAll('.employee-select')[1]?.innerText.includes('工作中'))
    assert.match(await page.locator('.ai-msgs').innerText(),/邮件已就绪/)
    await page.locator('.employee-select').nth(1).click()
    await material.getByText(/Story #5930/).waitFor()
    assert.equal(await top.inputValue(),'')
    await page.locator('.employee-select').first().click()
    await material.getByText(/Story #1225/).waitFor()
    assert.deepEqual(errors,[])
    console.log('PASS #1225 isolated task progress, cancel/resume, single and batch retries, history, narrow viewport, legacy response')
  }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1})
