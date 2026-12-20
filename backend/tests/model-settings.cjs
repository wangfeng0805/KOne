// Load the production UI, replacing every network request with a fixture.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1440,height:1000}});
    page.setDefaultTimeout(4500);
    const errors=[], puts=[];
    page.on('pageerror',e=>errors.push(e.message));
    const user={id:7,default_ai_mode:'hybrid',username:'demo',display_name:'管理员',role:'member',agents:{kasiqa:{name:'测试 Agent'}}};
    const local={id:'local:qwen3.8:27b-q4_K_M',label:'Qwen3.8 27B',provider:'local'};
    const small={id:'local:qwen3:8b',label:'Qwen3 8B',provider:'local'};
    const cloud={id:'deepseek:deepseek-flash',label:'DeepSeek Flash',provider:'deepseek'};
    const vision={id:'vision:gpt-4o-mini',label:'GPT-4o mini',provider:'vision'};
    const keys=[
      {id:'chat',label:'DeepSeek',host:'api.deepseek.com',source:'env',configured:true},
      {id:'vision',label:'图片理解',host:'api.openai.com',source:'none',configured:false},
      {id:'embed',label:'向量检索',host:'api.openai.com',source:'none',configured:false}
    ];
    const scenes={'kasiqa.coverage':'测试点提取','kasiqa.chat':'对话与用例生成','kasiqa.resolve':'规则澄清',
      'kasiqa.review':'用例自检','kasiqa.repair':'用例修复','product.answer':'产品知识问答','kasiqa.vision':'图片识别'};
    let revision=0, mode='hybrid', online=true, reads=0, status=200, release;
    const choices={hybrid:{},local:{},cloud:{}};
    function snapshot(){
      return {revision,mode,credentials:keys,ollama:{online,models:online?['qwen3.8:27b-q4_K_M','qwen3:8b','bge-m3:latest']:[]},
        embedding:{provider:'local',model:'BAAI/bge-small-zh-v1.5'},
        scenes:Object.entries(scenes).map(([key,label])=>{
          const options=(key==='kasiqa.vision'?[local,vision]:[local,small,cloud])
            .filter(opt=>mode==='hybrid'||(mode==='local')===(opt.provider==='local'))
            .map(opt=>{
              const isLocal=opt.provider==='local';
              const available=isLocal?online:keys[opt.provider==='vision'?1:0].configured;
              return {...opt,available,reason:available?'':isLocal?'Ollama 未连接':'未配置 API Key'};
            });
          if(mode==='hybrid'&&['kasiqa.coverage','product.answer','kasiqa.vision'].includes(key))
            options.unshift({...options[0],id:'auto',label:'自动 · Qwen3.8 27B 优先',
              available:online || keys[key==='kasiqa.vision'?1:0].configured});
          const model=choices[mode][key] || (mode==='hybrid'&&options[0].id!=='auto'?cloud.id:options[0].id);
          return {key,label,options,model,resolved:model==='auto'?'qwen3.8:27b-q4_K_M':model.slice(model.indexOf(':')+1)};
        })};
    }
    await page.route('**/*',async route=>{
      const req=route.request(), p=new URL(req.url()).pathname;
      if(p==='/'||p.startsWith('/static/')) return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/platform/models'){
        if(req.method()==='PUT'){
          const body=req.postDataJSON();
          puts.push(body);
          if(release===true) await new Promise(resolve=>release=resolve);
          if(status===403)return route.fulfill({status,json:{detail:'仅允许在本机或通过 HTTPS 修改密钥'}});
          if(status!==200) return route.fulfill({status,json:{detail:body.key||'失败'}});
          if(body.mode) mode=body.mode;
          if(body.scene) choices[mode][body.scene]=body.model;
          if(body.credential) Object.assign(keys.find(item=>item.id===body.credential),
            {source:body.key?'saved':'none',configured:!!body.key});
          revision++;
        }else reads++;
        if(status===403)return route.fulfill({status,json:{detail:'denied'}});
        return route.fulfill({json:snapshot()});
      }
      const responses={
        '/api/auth/me':user,'/api/libraries':[{id:1}],'/api/platform':{spaces:[]},
        '/api/platform/metrics':{agents:{},feedback:{},recent:[]},
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[],'/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/cases':{items:[],total:0},'/api/jobs':[]
      };
      return route.fulfill({json:responses[p]||{}});
    });
    const shot=async name=>{
      if(!process.env.KASI_SHOTS)return;
      if(name==='confirm')await page.waitForFunction(()=>getComputedStyle(document.querySelector('.models-confirm').closest('.el-overlay')).opacity==='1'&&getComputedStyle(document.querySelector('.models-confirm')).opacity==='1');
      await page.screenshot({path:path.join(process.env.KASI_SHOTS,'models-'+name+'.png')});
    };
    const button=name=>page.getByRole('button',{name,exact:true});
    const open=async(origin='http://127.0.0.1:17403')=>{
      await page.goto(origin+'/');
      await page.locator('.workspace-nav').getByText('平台管理',{exact:true}).click();
      await button('调用统计').waitFor();
    };
    await page.addInitScript(()=>{
      localStorage.setItem('tc_token','fixture');
      localStorage.setItem('kasi.modelMode.7','cloud');
    });
    await open();
    const entry=button('模型配置');
    assert.equal(await entry.count(),0);
    assert.equal(reads,0);
    user.role='admin';
    await open();
    assert.ok(!(await entry.textContent()).includes('规划中'));
    await entry.click();
    const panel=page.locator('.model-settings');
    const coverage=panel.getByLabel('测试点提取模型',{exact:true});
    const chat=panel.getByLabel('对话与用例生成模型',{exact:true});
    const dialog=page.locator('.models-confirm');
    async function respond(action){
      await dialog.getByRole('button',{name:action,exact:true}).click();
      await dialog.waitFor({state:'hidden'});
    }
    const active=async name=>page.locator('.model-settings [aria-pressed=true]').getByText(name,{exact:true}).waitFor();
    const top=page.locator('.model-mode-options .mode-source');
    await active('混合模式');
    assert.match(await top.innerText(),/云端模式/);
    assert.equal(await coverage.inputValue(),'auto');
    assert.equal(await chat.inputValue(),cloud.id);
    assert.equal(await panel.getByRole('combobox').count(),7);
    assert.ok((await panel.innerText()).includes('bge-m3:latest'));
    assert.equal(reads,1);
    await shot('desktop');
    await panel.getByRole('button',{name:'本地模式',exact:true}).click();
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/混合模式.*本地模式/);
    assert.match(await dialog.innerText(),/所有用户/);
    assert.match(await dialog.innerText(),/不会.*云端/);
    assert.equal(puts.length,0);
    await shot('confirm');
    await respond('取消');
    assert.equal(puts.length,0);
    await active('混合模式');
    await coverage.selectOption(small.id);
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/Qwen3.8 27B.*Qwen3 8B/);
    assert.equal(await coverage.inputValue(),'auto');
    await respond('取消');
    assert.equal(puts.length,0);
    assert.equal(await coverage.inputValue(),'auto');
    await coverage.selectOption(small.id);
    release=true;
    await respond('确认切换');
    assert.equal(puts.length,1);
    assert.deepEqual(puts[0],{revision:0,confirmed:true,scene:'kasiqa.coverage',model:small.id});
    assert.ok(await panel.getByRole('button',{name:'本地模式',exact:true}).isDisabled());
    assert.ok(await coverage.isDisabled());
    release();
    await page.waitForFunction(()=>document.querySelector('[aria-label="测试点提取模型"]').value==='local:qwen3:8b');
    assert.match(await top.innerText(),/云端模式/);
    await panel.getByRole('button',{name:'本地模式',exact:true}).click();
    await respond('确认切换');
    await active('本地模式');
    assert.match(await top.innerText(),/本地模式/);
    assert.equal(await page.evaluate(()=>localStorage.getItem('kasi.modelMode.7')),null);
    assert.deepEqual(puts[1],{revision:1,confirmed:true,mode:'local'});
    assert.equal(await chat.inputValue(),local.id);
    assert.equal(await coverage.locator('option[value="auto"]').count(),0);
    assert.equal(await coverage.inputValue(),local.id);
    assert.equal(await chat.locator('option[value^="deepseek:"]').count(),0);
    await panel.getByRole('button',{name:'云端模式',exact:true}).click();
    await respond('确认切换');
    await active('云端模式');
    assert.equal(await chat.inputValue(),cloud.id);
    assert.equal(await chat.locator('option[value^="local:"]').count(),0);
    await panel.getByText('未配置 API Key',{exact:true}).first().waitFor();
    await panel.getByRole('button',{name:'混合模式',exact:true}).click();
    await respond('确认切换');
    await active('混合模式');
    assert.equal(await coverage.inputValue(),small.id);
    assert.equal(await coverage.locator('option[value="auto"]').count(),1);
    await coverage.selectOption('auto');
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/转到云端/);
    await respond('确认切换');
    assert.deepEqual(puts[4],{revision:4,confirmed:true,scene:'kasiqa.coverage',model:'auto'});
    assert.equal(await coverage.inputValue(),'auto');
    assert.equal(await coverage.getAttribute('title'),'首选模型 · qwen3.8:27b-q4_K_M');
    const secret='fixture-key-dont-display', password=page.getByLabel('DeepSeek API Key',{exact:true});
    await button('修改 DeepSeek 密钥').click();
    await password.fill(secret);
    assert.equal(await password.getAttribute('type'),'password');
    await button('保存密钥').click();
    await dialog.waitFor();
    assert.ok(!(await dialog.innerText()).includes(secret));
    await respond('确认保存');
    assert.deepEqual(puts[5],{revision:5,confirmed:true,credential:'chat',key:secret});
    assert.equal(await password.count(),0);
    await button('清除 DeepSeek 密钥').click();
    await respond('取消');
    assert.equal(puts.length,6);
    await button('清除 DeepSeek 密钥').click();
    await respond('确认清除');
    assert.deepEqual(puts[6],{revision:6,confirmed:true,credential:'chat',key:null});
    await button('添加 DeepSeek 密钥').click();
    await password.fill(secret);
    await button('保存密钥').click();
    status=422;
    await respond('确认保存');
    await panel.getByRole('alert').first().waitFor();
    assert.ok(!(await page.locator('body').innerText()).includes(secret));
    assert.ok(!await page.evaluate(key=>JSON.stringify({...localStorage,...sessionStorage}).includes(key),secret));
    assert.equal(await password.count(),0);
    status=403;
    await button('添加 DeepSeek 密钥').click();
    await password.fill(secret);
    await button('保存密钥').click();
    await respond('确认保存');
    await panel.getByRole('alert').filter({hasText:/HTTPS/}).waitFor();
    assert.equal(await password.count(),0);
    status=409;
    await panel.getByRole('button',{name:'本地模式',exact:true}).click();
    await respond('确认切换');
    await panel.getByRole('alert').filter({hasText:/刷新/}).waitFor();
    await active('混合模式');
    assert.ok(await panel.getByRole('button',{name:'本地模式',exact:true}).isDisabled());
    status=200;
    online=false; keys[0].configured=true; keys[0].source='saved';
    await button('刷新配置').click();
    await panel.getByText('Ollama 未连接',{exact:true}).first().waitFor();
    assert.equal(reads,2);
    await panel.getByText('首选本地模型不可用，请求可能转到云端。',{exact:true}).first().waitFor();
    await page.setViewportSize({width:390,height:860});
    await panel.locator('h1').scrollIntoViewIfNeeded();
    if(process.env.KASI_SHOTS)await page.locator('.el-message').first().waitFor({state:'detached'});
    await shot('mobile');
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
    status=403;
    await button('刷新配置').click();
    await panel.getByRole('alert').filter({hasText:/权限/}).waitFor();
    assert.equal(await chat.count(),0);
    status=200;
    await open('http://fixture.test');
    await entry.click();
    await panel.getByText(/仅允许在本机或通过 HTTPS 修改密钥/).waitFor();
    assert.ok(await button('修改 DeepSeek 密钥').isDisabled());
    assert.ok(await button('清除 DeepSeek 密钥').isDisabled());
    assert.ok(await button('添加 图片理解 密钥').isDisabled());
    assert.ok(await panel.getByRole('button',{name:'本地模式',exact:true}).isEnabled());
    assert.equal(await panel.locator('input[type="password"]').count(),0);
    assert.deepEqual(errors,[]);
    console.log('Model settings browser regression passed');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
