// Full disposable server. No host DB, existing users, real model or shared test DB.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {setTimeout: delay} = require('node:timers/promises');

async function rehearsal(run) {
  const env={...process.env};
  for (const name of ['KASIQA_TEST_MODE','PYTEST_CURRENT_TEST','DATABASE_URL','DATA_DIR']) delete env[name];
  const proc=spawn(env.KASI_PYTHON||path.resolve(__dirname,'../../.venv/bin/python'),
    ['-Bu','demo_server.py','--port','0'],{env,cwd:path.dirname(__dirname),stdio:['ignore','pipe','inherit']});
  const exited=once(proc,'exit');
  const lines=createInterface({input:proc.stdout});
  try {
    let session;
    for await(const line of lines) {
      if(line.startsWith('{"port":')) {session=JSON.parse(line);break;}
    }
    assert(session,'demo did not start');
    const base='http://127.0.0.1:'+session.port;
    const file=session.guide;
    const passwords=Object.fromEntries(Array.from(fs.readFileSync(file,'utf8')
      .matchAll(/<td>([a-z]+)<\/td><td><code>([A-Za-z0-9_-]+)<\/code>/g), m=>[m[1],m[2]]));
    assert.equal(fs.statSync(file).mode & 0o077,0);
    let html;
    for(let i=0;i<100&&!html;i++) {
      try {html=await (await fetch(base)).text();} catch {await delay(150);}
    }
    const instance=html.match(/data-instance="([a-f0-9]+)"/)[1];
    async function request(url, token, body, status=200){
      const headers=token?{Authorization:'Bearer '+token}:{};
      const options={headers};
      if(body){
        options.method='POST';
        if(body instanceof URLSearchParams)options.body=body;
        else {headers['Content-Type']='application/json'; options.body=JSON.stringify(body);}
      }
      const response=await fetch(base+url,options);
      assert.equal(response.status,status,url+' returned '+response.status);
      return response.json();
    }
    const login=async username=>(await request('/api/auth/login',null,{username,password:passwords[username]})).token;
    await run({base,instance,request,login,passwords,stop:()=>proc.kill('SIGTERM')});
    assert.equal((await Promise.race([exited,delay(10000,[null],{ref:false})]))[0],0);
    assert(!fs.existsSync(path.dirname(file)),'database, uploads and account sheet must be gone');
  } finally {
    lines.close();
    if(proc.exitCode===null)proc.kill('SIGTERM');
    await exited;
  }
}

(async()=>{
  const marker='独立演示现场补充的意见';
  let oldToken, oldPassword;
  await rehearsal(async({base,instance,login,request,passwords})=>{
    const clear='/api/demo/cleanup';
    const confirm={confirmed:true,instance};
    await request(clear,null,confirm,401);
    for(const name of ['pm','qa','pmo','dev','admin']){
      const token=await login(name);
      const cockpit=await request('/api/insights/cockpit',token);
      const versions=cockpit.projects.flatMap(p=>p.versions);
      assert.deepEqual(new Set(versions.map(v=>v.level)),new Set(['就绪','关注','受阻']));
      if(name==='qa'||name==='admin'){
        const work=await request('/api/platform/work-report',token);
        assert(work.delegated.tasks.some(task=>task.reviews===1&&task.title.includes('8601')));
      }
      for(const question of ['查研发进度','近一周发版风险','我的 Bug']){
        const result=await request('/api/home/assistant',token,{question});
        assert.equal(result.mode,'data');
        assert(result.items.length>0,name+question);
        if(question==='近一周发版风险') assert.equal(result.total,versions.length);
      }
      if(name!=='admin')await request(clear,token,confirm,403);
      else {
        oldToken=token;
        oldPassword=passwords.admin;
        const slow=await request('/api/platform/runtime-logs?kind=slow&q=DEMO-SEAT',token);
        assert.equal(slow.slow,2);
        // Never open the host browser or save a cloud key from a rehearsal.
        await request('/api/integrations/yuque/login',null,{},403);
        const models=await fetch(base+'/api/platform/models',{method:'PUT',headers:{Authorization:'Bearer '+token}});
        assert.equal(models.status,403);
      }
    }
    await request(clear,oldToken,{...confirm,confirmed:false},409);
    await request(clear,oldToken,{...confirm,instance:'old'},409);
    await request('/api/support',oldToken,new URLSearchParams({content:marker}));
    const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE});
    try {
      for(const username of ['pmo','admin']){
        const page=await browser.newPage({viewport:{width:1480,height:960}});
        page.setDefaultTimeout(8000);
        const errors=[];
        page.on('pageerror',e=>errors.push(e.message));
        await page.route('**/*',route=>route.request().url().startsWith(base+'/')?route.continue():route.abort());
        await page.goto(base);
        const button=name=>page.getByRole('button',{name,exact:true});
        await page.getByPlaceholder('用户名').fill(username);
        await page.getByPlaceholder('密码').fill(passwords[username]);
        await button('登录').click();
        await button('演示').click();
        await page.getByText('独立演示站',{exact:true}).waitFor();
        const remove=button('一键删除演示数据');
        if(username==='pmo'){
          assert.equal(await remove.count(),0);
          await button('继续演示').click();
          const shortcuts=page.locator('.ai-native-shortcuts');
          const more=shortcuts.getByRole('button',{name:'更多操作',exact:true});
          const menu=page.locator('.home-more-menu:visible');
          const item=name=>menu.getByRole('menuitem',{name,exact:true});
          await shortcuts.getByRole('button',{name:'查研发进度',exact:true}).click();
          await page.getByText('与我相关的需求共',{exact:false}).first().waitFor();
          await page.reload();
          await more.click();
          await item('近一周发版风险').click();
          await page.getByText('计划中版本 5 个',{exact:false}).first().waitFor();
          await menu.waitFor({state:'hidden'});
          await more.click();
          await item('研发决策驾驶舱').waitFor();
          assert.equal(await item('近一周发版风险').count(),0);
          await item('研发决策驾驶舱').click();
          await page.getByRole('heading',{name:'研发决策驾驶舱'}).waitFor();
          await page.locator('.ki-panel').getByText(/星港票务/).first().waitFor();
        }else{
          await remove.click();
          await button('取消').click();
          assert((await request('/api/support',oldToken)).items.some(i=>i.content===marker));
          await remove.click();
          await button('确认删除').click();
          await page.getByText('本场演示已结束',{exact:false}).waitFor();
        }
        assert.deepEqual(errors,[]);
        await page.close();
      }
    } finally {await browser.close();}
  });
  await rehearsal(async({request,login,stop})=>{
    const token=await login('admin');
    await request('/api/auth/login',null,{username:'admin',password:oldPassword},401);
    await request('/api/support',oldToken,null,401);
    assert(!(await request('/api/support',token)).items.some(i=>i.content===marker));
    // A presenter may also stop the service outside the UI.
    stop();
  });
  console.log('PASS five demo roles, homepage and cockpit, cleanup, restart and credential isolation');
})().catch(e=>{console.error(e);process.exitCode=1;});
