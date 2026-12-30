// Real Vue layouts and pointer events, no account data or backend writes.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const root=path.resolve(__dirname,'../../frontend');

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:890},hasTouch:true});
    page.setDefaultTimeout(4000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    const agents={project:'项目',product:'产品',development:'研发',kasiqa:'测试',devops:'运维'};
    let user={id:8,username:'qa',display_name:'管理员',role:'admin',
      agents:Object.fromEntries(Object.entries(agents).map(([k,v])=>[k,{name:v+' Agent'}]))};
    const job={id:'a',title:'#20 图片上传改造',status:'tasks',updated_at:'2026-12-18T10:00:00',messages:[]};
    await page.route('**/*',route=>{
      const p=new URL(route.request().url()).pathname;
      if(p==='/' || p.startsWith('/static/'))return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      const data={
        '/api/auth/me':user,'/api/libraries':[{id:1}],'/api/platform':{spaces:[]},
        '/api/platform/metrics':{agents:{},feedback:{},recent:[]},'/api/platform/requirement-pool':{items:[],total:0},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':['会员卡','电子发票','门票票务系统','订单管理系统','营销优惠系统','报表管理系统'].map((name,i)=>({id:i+1,name,count:1,children:[]})),
        '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/cases':{items:[{id:1,title:'核对退款手续费及实付金额',priority:2,steps:[],projects:[],tags:[],status:'active'}],total:1},
        '/api/jobs':[job],'/api/jobs/a':job
      };
      return route.fulfill({json:data[p]||{}});
    });
    const size=width=>page.setViewportSize({width,height:890});
    const visible=name=>page.locator(name+':visible').first();
    const menu=visible('.ks-menu');
    const pick=name=>menu.getByRole('button',{name,exact:true}).click();
    const top=async name=>{
      await page.locator('.workspace-nav').getByText(name,{exact:true}).click();
      if(name==='企业知识中心'){
        const dialog=page.getByRole('dialog',{name:'产品知识问答'});
        await dialog.waitFor();
        await page.keyboard.press('Escape');
        await dialog.waitFor({state:'hidden'});
      }
    };
    const width=async el=>Math.round((await el.boundingBox()).width);
    const shot=async name=>{if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,'pane-'+name+'.png')});};
    const pane=key=>visible('[data-pane="'+key+'"]');
    const handle=key=>pane(key).getByRole('separator');
    const toggle=key=>pane(key).getByRole('button',{name:/^(收起|展开)(菜单|产品目录|对话列表|本次分析)$/});
    const reset=key=>pane(key).getByRole('button',{name:/恢复默认宽度/});
    async function drag(key,delta) {
      const b=await handle(key).boundingBox();
      const x=b.x+b.width/2,y=b.y+b.height/2;
      await page.mouse.move(x,y);await page.mouse.down();
      await page.mouse.move(x+delta,y+15,{steps:5});await page.mouse.up();
    }
    async function check(key,content,right=false) {
      await content.waitFor();
      const before=await width(content);
      assert.equal(await handle(key).count(),1,'missing divider for '+key);
      await drag(key,right?-56:56);
      assert.equal(await width(content),before+56,key+' drag');
      await toggle(key).click();
      assert.ok(!await content.isVisible(),key+' collapse');
      await toggle(key).click();
      assert.equal(await width(content),before+56,key+' restore prior width');
      await reset(key).click();
      assert.equal(await width(content),before,key+' restore default');
      await handle(key).press(right?'ArrowLeft':'ArrowRight');
      assert.ok(await width(content)>before);
      await handle(key).dblclick({position:{x:4,y:85}});
      assert.equal(await width(content),before,key+' double click');
    }
    await page.addInitScript(()=>localStorage.setItem('tc_token','fixture'));
    await page.goto('http://fixture.test/');
    await check('home',menu);
    for(const [name,key] of [['需求中心','requirements'],['平台管理','management'],['企业知识中心','knowledge']]){
      await top(name);await check(key,menu);
    }
    await top('首页');
    for(const [key,title] of Object.entries(agents)){
      await pick(title+' Agent');await check(key,menu);await pick('返回首页');
    }
    await pick('测试 Agent');await pick('用例管理');
    const catalog=visible('.aside:not(.job-list)'), jobs=visible('.job-list'), overview=visible('.overview');
    await check('qa',menu);await check('catalog',catalog);
    await catalog.getByPlaceholder(/筛选产品/).fill('会员');
    await drag('catalog',74);const custom=await width(catalog);
    await shot('catalog');
    await toggle('catalog').click();await toggle('qa').click();await shot('collapsed');
    assert.match(await toggle('catalog').innerText(),/产品目录/);
    await page.reload();await pick('测试 Agent');await pick('用例管理');
    assert.ok(!await menu.isVisible() && !await catalog.isVisible());
    await toggle('qa').click();await toggle('catalog').click();
    await catalog.getByPlaceholder(/筛选产品/).fill('会员');
    await toggle('catalog').click();await toggle('qa').click();
    await size(390);
    assert.equal(await page.locator('.split-handle:visible').count(),0);
    assert.ok(await menu.isVisible());
    await page.getByRole('button',{name:'目录',exact:true}).click();
    await catalog.getByRole('button',{name:'收起',exact:true}).click();
    await size(1440);await toggle('qa').click();await toggle('catalog').click();
    assert.equal(await width(catalog),custom);
    assert.equal(await catalog.getByPlaceholder(/筛选产品/).inputValue(),'会员');
    await size(901);await drag('qa',400);
    assert.ok(await visible('.body').evaluate(el=>el.scrollWidth<=el.clientWidth));
    await handle('qa').press('Home');
    assert.equal(await width(menu),182);
    await size(1440);
    await pick('AI对话');await jobs.locator('.job-row').first().click();
    await overview.waitFor();
    await check('jobs',jobs);await check('overview',overview,true);
    await drag('qa',470);await drag('jobs',720);await drag('overview',-420);
    await size(1200);
    await shot('analysis');
    assert.ok(await width(visible('.ai-panel'))>=420);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await size(1100);assert.ok(!await overview.isVisible());
    assert.equal(await pane('overview').count(),0);
    await size(1440);await pick('测试点覆盖矩阵');
    await visible('.cm-board').waitFor();await reset('jobs').click();await check('jobs',jobs);
    await pick('用例管理');assert.equal(await width(catalog),custom);
    await page.reload();await pick('测试 Agent');await pick('用例管理');
    assert.equal(await width(catalog),custom,'remember width across reload');
    await top('首页');await drag('home',90);await shot('home');
    user={...user,id:20,agents:{product:{name:'产品 Agent'}}};
    await page.reload();await top('首页');await menu.waitFor();
    assert.equal(await width(menu),218,'layout isolated by user');
    await top('企业知识中心');await check('knowledge',menu);
    assert.deepEqual(errors,[]);
    console.log('PASS width, collapse, reset, layout limits, mobile drawers, account isolation and all navigation branches');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
