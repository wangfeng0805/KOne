// Exercise real navigation and permission changes on a disposable, local-only server.
const assert = require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), os=require('node:os');
const {chromium}=require('playwright');
const {once}=require('node:events');

(async()=>{
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kone-nav-'));
  const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'nav_admin',KASIQA_TEST_PASSWORD:'demo_nav_123'};
  delete env.DATABASE_URL;
  const server=require('node:child_process').spawn(process.env.KASI_PYTHON||'python3',['-c',[
    'import socket, uvicorn',
    'from app.main import app',
    'from app.config import require_test_database',
    'from app.db import engine',
    'require_test_database(str(engine.url))',
    "sock=socket.socket();sock.bind(('127.0.0.1',0))",
    'print(sock.getsockname()[1],flush=True)',
    "uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])"
  ].join('\n')],{cwd:path.join(__dirname,'..'),env,stdio:['ignore','pipe','inherit']});
  let browser,page;
  try {
    const stream=require('node:readline').createInterface({input:server.stdout});
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)});
    const origin='http://127.0.0.1:'+Number(port);
    browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE});
    page=await browser.newPage();
    page.setDefaultTimeout(6000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())});
    const button=(name,parent=page)=>parent.getByRole('button',{name,exact:true});
    const nav=page.locator('.workspace-nav'), top=page.locator('.topbar');
    const menu=page.locator('.personal-menu:visible'), list=page.locator('#sc-list');
    const input=page.locator('#sc-query');
    const dialog=name=>page.getByRole('dialog',{name,exact:true});
    const shot=async(name,scope=page)=>{
      if(!process.env.KASI_SHOTS)return;
      await scope.screenshot({path:path.join(process.env.KASI_SHOTS,'nav-'+name+'.png'),animations:'disabled'});
    };
    async function personal(label){
      await button('个人设置').click();
      await menu.getByRole('menuitem',{name:label,exact:true}).click();
      await menu.waitFor({state:'hidden'});
    }
    async function command(text,expected=text){
      await button('全部功能').click();
      await input.fill(text);
      assert.equal(await list.locator('[aria-selected=true] span').innerText(),expected);
      await input.press('Enter');
      await list.waitFor({state:'hidden'});
    }
    async function checkDialog(name){
      await dialog(name).waitFor();
      await page.keyboard.press('Escape');
      await dialog(name).waitFor({state:'hidden'});
    }
    async function login(username){
      await page.getByPlaceholder('用户名').fill(username);
      await page.getByPlaceholder('密码',{exact:true}).fill('demo_nav_123');
      const pending=page.waitForResponse(r=>r.url().endsWith('/api/auth/login'));
      await button('登录').click();
      const {user,token}=await (await pending).json();
      await button('全部功能').waitFor();
      return {user,token};
    }
    async function audit(user){
      await button('全部功能').click();
      await list.waitFor();
      const labels=await list.locator('[role=option] span').allTextContents();
      assert.ok(!labels.includes('历史对话'),'首页旧历史弹窗不应出现在全部功能');
      const expected=await page.evaluate(user=>[
        ...window.deliveryEntries(user),...window.platformEntries(user)
      ].map(item=>item.label),user);
      for(const label of expected)assert.ok(labels.includes(label),'missing '+label);
      assert.equal(labels.length,new Set(labels).size);
      for(const label of ['系统操作指引','提意见','设备管理','工具下载','本地记忆','我的记忆','我的意见','传统风格','AI Native 风格','AI 处理过程','产品知识问答'])
        assert.ok(labels.includes(label),'missing '+label);
      for(const label of ['数据备份','Agent 启停','自动化测试','退出登录'])assert.ok(!labels.includes(label));
      console.log(user.username,labels.length,'commands including',expected.length,'platform/delivery destinations');
      await button('平台管理',page.locator('.sc-categories')).click();
      assert.deepEqual(await list.locator('[role=option] span').allTextContents(),
        await page.evaluate(u=>window.platformEntries(u).map(x=>x.label),user));
      await input.press('Escape');
      await list.waitFor({state:'hidden'});
      return labels;
    }
    await page.goto(origin);
    const {user,token}=await login('nav_admin');
    await page.locator('.kw-card').first().waitFor();
    assert.deepEqual(await nav.locator('button').allTextContents(),['首页','需求中心','研发管理','企业知识中心','平台管理']);
    for(const width of [1440,1100,1024,901,800,620,390,320]){
      await page.setViewportSize({width,height:820});
      const layout=await top.evaluate(el=>({
        width:el.clientWidth,content:el.scrollWidth,height:el.offsetHeight,
        clipped:[...el.querySelectorAll('button')].filter(b=>b.scrollWidth>b.clientWidth+2).map(b=>b.textContent)
      }));
      await shot('header-'+width,top);
      assert.ok(layout.content<=layout.width+1 && layout.height<100,JSON.stringify({width,layout}));
      assert.deepEqual(layout.clipped,[],String(width));
    }
    await button('全部功能').click();
    await list.waitFor();
    await shot('compact');
    await input.press('Escape');
    await list.waitFor({state:'hidden'});
    await page.setViewportSize({width:1440,height:900});
    await button('个人设置').click();
    await menu.getByRole('menuitem').first().waitFor();
    assert.deepEqual(await menu.getByRole('menuitem').allInnerTexts().then(rows=>rows.map(s=>s.replace('✓','').trim())),
      ['设备管理','工具下载','本地记忆','我的记忆','我的意见','传统风格','AI Native 风格','退出登录']);
    await button('个人设置').click();
    await menu.waitFor({state:'hidden'});
    await personal('工具下载');
    const tools=dialog('工具下载');
    await tools.getByText('暂未发布',{exact:true}).first().waitFor();
    assert.equal(await tools.getByRole('link').count(),1);
    await tools.getByRole('link',{name:/语雀助手/}).waitFor();
    const inventory='**/api/workspace-device/installers';
    await page.route(inventory,route=>route.abort(),{times:1});
    await button('重新检查',tools).click();
    await tools.getByText('获取安装包列表失败').waitFor();
    await page.route(inventory,route=>route.fulfill({json:['windows','mac-arm64']}),{times:1});
    await button('重新检查',tools).click();
    await tools.getByRole('link',{name:/Windows/}).waitFor();
    assert.equal(await tools.getByRole('link').count(),3);
    await checkDialog('工具下载');
    const admin=await audit(user);
    for(const label of ['导入用例','新建用例','写用例','写 PRD','查版本状态','新建 PRD','管理语雀与飞书文档','发起在线评审','任务协作','需求全景','验收依据','协同复核'])
      assert.ok(admin.includes(label),'missing '+label);
    await command('工作台','首页');
    await command('Token 消耗');
    await page.locator('.ap-usage-tabs [aria-pressed=true]').filter({hasText:'Token 消耗'}).waitFor();
    await command('AI 使用分析','AI 调用与反馈');
    await page.locator('.ap-usage-tabs [aria-pressed=true]').filter({hasText:'调用统计'}).waitFor();
    for(const name of ['用户管理','角色管理']){
      await command(name,'用户与角色');
      await page.locator('.kw-staff').first().waitFor();
    }
    await command('新建用户');
    await page.locator('.kw-account').waitFor();
    await button('返回用户与角色').click();
    await button('系统参数配置').click();
    await checkDialog('系统参数配置');
    await command('PRD 模板管理');
    await checkDialog('PRD 模板管理');
    await command('我的记忆');
    await checkDialog('我的长期记忆');
    await command('AI 处理过程');
    await checkDialog('我的 AI 调用');
    await command('写用例');
    await checkDialog('写用例');
    await command('Bug 管理');
    await checkDialog('选择产品或项目');
    await command('版本发布');
    await page.locator('.rdp-tabs [aria-current=page]').filter({hasText:'版本发布'}).waitFor();
    await command('管理语雀与飞书文档');
    await checkDialog('AI知识库 · 文档管理');
    for(const [label,title] of [
      ['上传文档（含 Figma）','上传文档至知识库'],['导入链接','AI知识库 · 文档管理'],
      ['知识访问策略','知识访问策略'],['客户模板','客户模板导出'],
      ['新建测试计划','新建测试计划'],['发起在线评审','发起用例在线评审']
    ]){
      await command(label);
      await checkDialog(title);
    }
    await command('长期未使用自动复核');
    await page.locator('.tg-tabs .active').filter({hasText:'长期未使用自动复核'}).waitFor();
    await command('多维统计报告');
    await page.locator('.tg-tabs .active').filter({hasText:'多维统计报告'}).waitFor();
    await command('证据中心','测试执行中心');
    await button('新建执行批次').waitFor();
    await command('测试计划');
    await page.locator('.tg-tabs .active').filter({hasText:'测试计划与执行'}).waitFor();
    await personal('AI Native 风格');
    const home=page.locator('.ai-native-home');
    await home.waitFor();
    await button('需求中心',nav).click();
    await button('返回首页').click();
    await home.waitFor();
    await command('测试 Agent');
    await button('返回首页').click();
    await home.waitFor();
    await command('写 PRD');
    await checkDialog('写 PRD · 选择用户需求');
    await command('查版本状态');
    await checkDialog('查版本状态');
    await command('产品知识问答');
    await checkDialog('产品知识问答');
    await button('全部功能').click();
    await input.fill('平台管理');
    await shot('commands');
    await input.press('Escape');
    await list.waitFor({state:'hidden'});
    const create=await page.request.post(origin+'/api/users',{headers:{Authorization:'Bearer '+token},
      data:{username:'nav_pm',display_name:'产品演练',role:'member',jobs:['PM'],password:'demo_nav_123'}});
    assert.ok(create.ok());
    await personal('退出登录');
    const pm=await login('nav_pm');
    await home.waitFor();
    const prompt=home.locator('.hc-composer textarea');
    assert.match(await prompt.getAttribute('placeholder'),/^写 PRD、/);
    await command('工具下载');
    await checkDialog('工具下载');
    const member=await audit(pm.user);
    for(const label of ['用户与角色','新建用户','系统参数配置','意见管理','操作日志','导入用例','写用例','测试用例库','测试执行中心','模型配置'])
      assert.ok(!member.includes(label),'unexpected '+label);
    await command('调用统计');
    await page.locator('.ap-usage-tabs [aria-pressed=true]').filter({hasText:'调用统计'}).waitFor();
    for(const [username,job] of [['nav_qa','QA'],['nav_dev','DEV']]){
      const result=await page.request.post(origin+'/api/users',{headers:{Authorization:'Bearer '+token},
        data:{username,display_name:job,role:'member',jobs:[job],password:'demo_nav_123'}});
      assert.ok(result.ok());
      await personal('退出登录');
      const current=await login(username);
      await home.waitFor();
      assert.match(await prompt.getAttribute('placeholder'),job==='QA' ? /^生成测试用例、/ : /^我的 Bug、/);
      assert.equal(await prompt.inputValue(),'');
      const labels=await audit(current.user);
      const qa=job==='QA';
      assert.ok(labels.includes('技能'),username+' 可选择工作方法');
      for(const title of ['上传文件','常用提问','操作日志','新建测试计划','测试执行中心','长期未使用自动复核','多维统计报告','业务规则','上传文档（含 Figma）'])
        assert.equal(labels.includes(title),qa,username+' '+title);
      for(const title of ['AI 安全事件','文件与导出授权','新建用户','导入链接','知识访问策略','意见管理','模型配置','管理员'])
        assert.ok(!labels.includes(title),'unexpected '+title);
      assert.equal(labels.includes('客户模板'),!!current.user.transfer?.export);
      if(qa){
        const selected=page.waitForEvent('filechooser');
        await command('上传文件');
        await (await selected).setFiles([]);
        await command('常用提问');
        await checkDialog('常用提问');
        await command('智能导入','导入用例');
        await page.locator('.smart-import:visible').waitFor();
        await page.keyboard.press('Escape');
        await page.locator('.smart-import:visible').waitFor({state:'hidden'});
      }else{
        await button('需求中心',nav).click();
        await page.getByLabel('团队筛选').waitFor();
        assert.equal(await button('需求池').count(),0);
        await button('全部功能').click();
        for(const term of ['新建用户','角色管理','上传文件','安全事件','导入用例','数据备份','需求池']){
          await input.fill(term);
          assert.equal(await list.getByText(term,{exact:true}).count(),0);
        }
        await input.press('Escape');
      }
    }
    assert.deepEqual(errors,[]);
    console.log('PASS navigation, legacy search, deep links, preferences, responsive header and re-login');
  } catch(error) {
    if(page&&process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,'nav-failure.png')}).catch(()=>{});
    throw error;
  } finally {
    await browser?.close();
    server.kill();
    if(server.exitCode===null && !server.signalCode)await once(server,'exit');
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(error=>{console.error(error);process.exitCode=1});
