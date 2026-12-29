// Offline directory contract against the real delivery sidebar and portfolio.
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
const path=require('node:path')
const root=path.resolve(__dirname,'../../frontend')
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
  try{
    const page=await browser.newPage({viewport:{width:1240,height:760}})
    page.setDefaultTimeout(4500)
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.setContent('<div id="app"><delivery-hub ref="hub" :api="api" @asset="asset" @assistant-scope="scope"/></div>')
    for(const name of ['vendor/index','delivery','delivery-portfolio','delivery-work','delivery-reports'])
      await page.addStyleTag({path:path.join(root,name+'.css')})
    for(const name of ['vendor/vue.global.prod','vendor/index.full.min','delivery-overview','delivery-portfolio',
      'delivery-guide','delivery-work','delivery-reports','delivery'])
      await page.addScriptTag({path:path.join(root,name+'.js')})
    const entries=user=>page.evaluate(u=>window.deliveryEntries(u),user)
    const qa={agents:{kasiqa:{planned:false}}},admin={...qa,role:'admin'}
    const directory=await entries(admin)
    const names=directory.map(e=>e.label)
    assert.equal(new Set(names).size,names.length)
    assert.ok(directory.every(e=>e.group))
    assert.deepEqual(await entries(null),[])
    for(const user of [{agents:{}},{agents:{kasiqa:{planned:true}}},{jobs:['PM'],agents:{}},qa]){
      const visible=(await entries(user)).map(e=>e.label)
      assert.equal(visible.includes('产品知识库'),user===qa||!!user.jobs)
      assert.equal(visible.includes('测试用例库'),user===qa)
      for(const name of ['新建产品','新建交付项目','提交测试结果','新建迭代'])assert.ok(!visible.includes(name))
    }
    await page.evaluate(()=>{
      window.state={admin:true,can_qa:true,calls:[],assets:[],scopes:[],projects:[
        {id:18,kind:'product',product:'线上票务',stats:{}},
        {id:49,kind:'delivery',product:'线上票务',title:'订单改造',stats:{}}
      ]}
      const api=async(url,opts={})=>{
        const id=Number(new URL(url,'https://fixture.invalid').searchParams.get('project_id'))
        state.calls.push([id,opts.method||'GET'])
        if(state.calls.length===1)await new Promise(resolve=>{window.finishLoad=resolve})
        if(id&&state.denied)throw Object.assign(Error('没有项目权限'),{status:403})
        const p=state.projects.find(p=>p.id===id)
        return {me:1,admin:state.admin,can_qa:state.can_qa,projects:state.projects,
          project:p?{...p,roles:{1:['产品']},modules:['订单'],qa_map:{},member_info:{}}:null,
          users:[{id:1,name:'成员甲'}],product_groups:{},role_options:['产品'],plans:[],requests:[],tickets:[],
          stories:[],tasks:[],bugs:[],iterations:[],versions:[],events:[],logs:[]}
      }
      const shell=Vue.createApp({components:{DeliveryHub},setup:()=>({api,scope:s=>state.scopes.push(s.project_id),asset:(name,p)=>state.assets.push([name,p.id])})})
        .use(ElementPlus).mount('#app')
      window.hub=shell.$refs.hub
      window.pending=hub.openEntry('研发需求')
    })
    const open=label=>page.evaluate(label=>hub.openEntry(label),label)
    const dialog=page.getByRole('dialog')
    const choose=name=>dialog.getByRole('button',{name}).click()
    const close=async()=>{await choose('取消');await dialog.waitFor({state:'hidden'})}
    const heading=text=>page.locator('.rd-head h2').getByText(text,{exact:true}).waitFor()
    const menus=async()=>page.locator('.rd-nav button').allTextContents()
    await page.evaluate(()=>{finishLoad();return pending})
    await dialog.waitFor()
    assert.match(await dialog.innerText(),/研发需求/)
    assert.match(await dialog.innerText(),/线上票务/)
    assert.match(await dialog.innerText(),/订单改造/)
    await close()
    assert.deepEqual(await page.evaluate(()=>state.calls),[[0,'GET']])
    const tabs=await page.locator('.rdp-tabs button').allTextContents()
    assert.equal(tabs.length,6)
    for(const label of tabs){
      assert.equal(await open(label),true)
      assert.equal(await page.locator('.rdp-tabs [aria-current=page]').innerText(),label)
    }
    for(const name of ['新建产品','新建交付项目']){
      assert.equal(await open(name),true)
      await page.getByRole('dialog',{name}).waitFor()
      await close()
    }
    await open('研发需求')
    await choose(/订单改造/)
    await heading('研发需求')
    await dialog.waitFor({state:'hidden'})
    assert.deepEqual(await page.evaluate(()=>state.scopes),[49])
    const projectMenu=await menus()
    await open('项目设置')
    await heading('项目设置')
    assert.equal(await page.getByLabel('选择产品和项目').inputValue(),'49')
    await open('产品团队')
    assert.doesNotMatch(await dialog.innerText(),/订单改造/)
    await choose(/线上票务/)
    await heading('产品团队')
    await dialog.waitFor({state:'hidden'})
    const productMenu=await menus()
    assert.deepEqual(new Set(names),new Set([...tabs,...productMenu,...projectMenu,'新建产品','新建交付项目']))
    await open('测试用例库')
    assert.deepEqual(await page.evaluate(()=>state.assets),[['测试用例库',18]])
    await page.setViewportSize({width:360,height:714})
    await open('研发健康度')
    await dialog.waitFor()
    assert.equal(await dialog.getByRole('button',{name:/订单改造/}).count(),1)
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await page.keyboard.press('Escape')
    await dialog.waitFor({state:'hidden'})
    await heading('产品团队')
    await open('项目设置')
    await choose(/订单改造/)
    await heading('项目设置')
    await open('测试用例库')
    await page.evaluate(()=>{state.can_qa=false})
    await choose(/线上票务/)
    await page.getByRole('alert').filter({hasText:'权限'}).waitFor()
    assert.deepEqual(await page.evaluate(()=>state.assets),[['测试用例库',18]])
    await page.evaluate(()=>{state.admin=false;state.projects=[]})
    await open('我的产品')
    await page.getByText('暂未加入产品团队').waitFor()
    for(const name of ['新建产品','新建交付项目','产品知识库','测试用例库','不存在','__proto__'])
      assert.equal(await open(name),false,name)
    await open('协同看板')
    assert.match(await dialog.innerText(),/暂无/)
    await close()
    await open('流程与规范')
    await heading('流程与规范')
    await page.evaluate(async()=>{
      state.projects=[{id:9,kind:'delivery',product:'票务',title:'移动端',stats:{}}]
      await hub.load(0)
      state.denied=true
    })
    await open('研发需求')
    await choose(/移动端/)
    await page.getByRole('alert').filter({hasText:'没有项目权限'}).waitFor()
    assert.equal(await page.locator('.rd-nav').count(),0)
    assert.ok(await page.evaluate(()=>state.calls.every(([,method])=>method==='GET')))
    assert.deepEqual(errors,[])
    console.log('Delivery directory, scoped navigation, cancellation, empty states and revoked permissions passed')
  }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1})
