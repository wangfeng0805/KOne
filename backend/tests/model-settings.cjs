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
    const openai={id:'openai:gpt-5.4',label:'GPT-5.4',provider:'openai'};
    const mini={id:'openai:gpt-5.4-mini',label:'GPT-5.4 mini',provider:'openai'};
    const family=['GPT-6 Luna','GPT-6.1 Terra','GPT-6.2 Sol','GPT-6.3 Astra'].map(label=>({
      label,provider:'openai',id:'openai:'+label.toLowerCase().replace(' ','-')}));
    const [luna,terra,sol,astra]=family;
    const vision={id:'vision:gpt-4o-mini',label:'GPT-4o mini',provider:'vision'};
    const keys=[
      {id:'chat',label:'DeepSeek',host:'api.deepseek.com',source:'env',configured:true},
      {id:'vision',label:'图片理解',host:'api.openai.com',source:'none',configured:false},
      {id:'embed',label:'向量检索',host:'api.openai.com',source:'none',configured:false},
      {id:'openai',label:'OpenAI',host:'api.openai.com',source:'none',configured:false}
    ];
    const scenes={'kasiqa.coverage':'测试点提取','kasiqa.analyze':'需求分析','kasiqa.generate':'用例生成',
      'kasiqa.chat':'小卡对话','kasiqa.resolve':'规则澄清','kasiqa.review':'用例自检','kasiqa.repair':'草稿修复',
      'kasiqa.vision':'附件图片识别','product.answer':'产品问答','workspace.intent':'首页意图识别','workspace.methods':'首页工作方法',
      'product.review':'PRD 智能评审','guide.answer':'操作指引问答','guide.image':'操作指引截图'};
    let revision=0, mode='hybrid', online=true, reads=0, status=200, release, legacy=false;
    const policy={};
    const evaluations=[];
    let hold, evalStatus;
    const defaults=Object.fromEntries(Object.keys(scenes).map(key=>[key,
      ['kasiqa.coverage','kasiqa.analyze','kasiqa.review','kasiqa.resolve','product.review'].includes(key)?sol.id:
      ['kasiqa.generate','kasiqa.vision','guide.image'].includes(key)?terra.id:luna.id]));
    let recommended=defaults;
    const choices={hybrid:{},local:{},cloud:{},chatgpt:{}};
    function snapshot(){
      return {revision,mode,credentials:keys,ollama:{online,models:online?['qwen3.8:27b-q4_K_M','qwen3:8b','bge-m3:latest']:[]},
        ...policy,chatgpt_default:policy.chatgpt_defaults?undefined:openai.id,recommended,embedding:{provider:'local',model:'BAAI/bge-small-zh-v1.5'},
        usd_cny_rate:7,openai_rates:[{model:'gpt-6-luna',input:0.1,cached_input:0.01,output:0.5,cache_write_input:0.125,
          long_after:272000,long_input:0.2,long_cached_input:0.02,long_output:0.75,long_cache_write_input:0.25,configured:false},
          {model:'gpt-5.4-mini',input:0.75,cached_input:0.075,output:4.5,long_after:null,configured:true}],
        eval_samples:[{id:'4482',title:'邮件对接',text:'邮件环境需要隔离',checks:['隔离','异常']},
          {id:'5949',title:'选座优化',text:'票价不能错',checks:['票价']}],
        scenes:Object.entries(scenes).map(([key,label])=>{
          const visual=['kasiqa.vision','guide.image'].includes(key);
          const options=(visual?[local,vision,openai,mini,...family]:[local,small,cloud,openai,mini,...family])
            .filter(opt=>mode!=='hybrid'||key!=='guide.image'||opt.provider==='local')
            .filter(opt=>mode==='hybrid'||(mode==='local')===(opt.provider==='local'))
            .map(opt=>{
              const isLocal=opt.provider==='local';
              const available=isLocal?online:keys[opt.provider==='vision'?1:opt.provider==='openai'?3:0].configured;
              return {...opt,available,reason:available?'':isLocal?'Ollama 未连接':'未配置 API Key'};
            });
          if(mode==='hybrid'&&['kasiqa.coverage','product.answer','kasiqa.vision','product.review','guide.answer','workspace.intent','workspace.methods'].includes(key))
            options.unshift({...options[0],id:'auto',label:'自动 · Qwen3.8 27B 优先',
              available:online || keys[key==='kasiqa.vision'?1:0].configured});
          const gptDefault=policy.chatgpt_defaults?.[key]||openai.id;
          const model=choices[mode][key] || (mode==='chatgpt'?gptDefault:mode==='hybrid'&&!visual&&options[0].id!=='auto'?cloud.id:options[0].id);
          return {key,label,options,model,resolved:model==='auto'?'qwen3.8:27b-q4_K_M':model.slice(model.indexOf(':')+1)};
        })};
    }
    await page.route('**/*',async route=>{
      const req=route.request(), p=new URL(req.url()).pathname;
      if(p==='/'||p.startsWith('/static/')) return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      if(p==='/api/platform/models/evaluate'){
        const body=req.postDataJSON();
        evaluations.push(body);
        if(hold===true)await new Promise(resolve=>hold=resolve);
        if(evalStatus||body.model===terra.id)return route.fulfill({status:evalStatus||502,json:{detail:'模型暂不可用'}});
        return route.fulfill({json:{model:body.model,answer:'<img src=x onerror=alert(1)>\n用例结果',elapsed_ms:1240,
          input_tokens:1234,output_tokens:52,cached_tokens:100,cost:body.model===luna.id?0.0021:null,
          pricing:'openai_standard',checks:body.sample_id?[{label:'隔离',hit:true},{label:'异常',hit:false}]:[],
          truncated:body.model===sol.id}});
      }
      if(p==='/api/platform/models'){
        if(req.method()==='PUT'){
          const body=req.postDataJSON();
          puts.push(body);
          if(release===true) await new Promise(resolve=>release=resolve);
          if(status===403)return route.fulfill({status,json:{detail:'仅允许在本机或通过 HTTPS 修改密钥'}});
          if(status!==200) return route.fulfill({status,json:{detail:body.key||'失败'}});
          if(body.mode) mode=body.mode;
          if(body.reset_chatgpt) choices.chatgpt={};
          if(body.apply_recommended) choices.chatgpt={...recommended};
          if(body.scene) choices[mode][body.scene]=body.model;
          if(body.credential) Object.assign(keys.find(item=>item.id===body.credential),
            {source:body.key?'saved':'none',configured:!!body.key});
          revision++;
        }else reads++;
        if(status===403)return route.fulfill({status,json:{detail:'denied'}});
        const config=snapshot();
        if(legacy){
          // The still-running backend only knows the three original credential slots.
          config.credentials=config.credentials.filter(c=>c.id!=='openai');
          for(const field of ['chatgpt_default','recommended','openai_rates','eval_samples'])delete config[field];
          for(const scene of config.scenes)scene.options=scene.options.filter(m=>m.provider!=='openai');
        }
        return route.fulfill({json:config});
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
      await page.getByRole('navigation',{name:'平台管理菜单'}).getByRole('button',{name:'AI 调用与反馈'}).waitFor();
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
    assert.equal(await entry.getAttribute('aria-current'),'page');
    const panel=page.locator('.model-settings');
    const coverage=panel.getByLabel('测试点提取模型',{exact:true});
    const chat=panel.getByLabel('小卡对话模型',{exact:true});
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
    assert.equal(await panel.getByRole('combobox').count(),14);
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
    const compare=panel.locator('.ms-eval');
    const run=button('开始评测');
    await compare.locator('summary').click();
    await compare.getByText(/当前使用本地模式/).waitFor();
    assert.ok(await run.isDisabled());
    await compare.locator('summary').click();
    assert.equal(await button('应用推荐搭配').count(),0);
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
    const wrongKey=panel.getByRole('alert').filter({hasText:/OpenAI 格式.*云端密钥.*OpenAI/});
    const projectKey='sk-proj-'+secret;
    for(const candidate of [projectKey,'sk-svcacct-'+secret]){
      await password.fill('  '+candidate+' ');
      await wrongKey.waitFor();
      assert.ok(await button('保存密钥').isDisabled());
      await password.press('Enter');
      await password.evaluate(el=>el.form.requestSubmit());
      assert.equal(await dialog.isVisible(),false);
      assert.equal(puts.length,5);
      assert.ok(!(await page.locator('body').innerText()).includes(candidate));
      assert.ok(!await page.evaluate(key=>JSON.stringify({...localStorage,...sessionStorage}).includes(key),candidate));
    }
    await password.fill(secret);
    assert.equal(await wrongKey.count(),0);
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
    const gpt=panel.getByRole('button',{name:'ChatGPT 模式',exact:true});
    const reset=panel.getByRole('button',{name:'全部切回 ChatGPT',exact:true});
    const before=puts.length;
    await gpt.click();
    await panel.getByText(/请先.*OpenAI.*密钥/).first().waitFor();
    assert.equal(await panel.locator('input[type="password"]').count(),0);
    assert.equal(await panel.locator('a[href="https://platform.openai.com/api-keys"]').count(),1);
    await compare.locator('summary').click();
    assert.ok(await compare.getByLabel(/GPT-6 Luna/).isDisabled());
    assert.ok(await compare.getByLabel('DeepSeek Flash').isChecked());
    await active('混合模式');
    await page.setViewportSize({width:1366,height:860});
    // A server can still be running the previous release while serving the new JS.
    legacy=true;
    mode='cloud';
    Object.assign(keys[1],{label:'云端视觉',configured:true,source:'saved'});
    await open();
    await entry.click();
    await active('云端模式');
    assert.equal(await button('添加 OpenAI 密钥').count(),0);
    await gpt.click();
    const upgrade=panel.getByRole('alert').filter({hasText:/当前服务版本不支持 ChatGPT 模式/});
    await upgrade.waitFor();
    assert.ok(await upgrade.evaluate(el=>el.getBoundingClientRect().bottom<=window.innerHeight));
    assert.match(await upgrade.innerText(),/更新并重启.*刷新配置/);
    assert.match(await upgrade.innerText(),/云端视觉.*不会自动用于 ChatGPT 模式/);
    assert.equal(await panel.locator('input[type="password"]').count(),0);
    assert.equal(puts.length,before);
    assert.equal(await dialog.isVisible(),false);
    await active('云端模式');
    legacy=false;
    policy.cloud_images_allowed=false;
    policy.cloud_data_allowed=true;
    await button('刷新配置').click();
    await button('添加 OpenAI 密钥').waitFor();
    await active('云端模式');
    assert.equal(await upgrade.count(),0);
    await gpt.click();
    const gptKey=panel.getByLabel('OpenAI API Key',{exact:true});
    await gptKey.waitFor();
    await panel.getByRole('alert').filter({hasText:/云端视觉.*不会自动用于 ChatGPT 模式/}).waitFor();
    assert.ok(await gptKey.evaluate(el=>el===document.activeElement));
    assert.equal(puts.length,before);
    await gptKey.fill(projectKey);
    await button('保存密钥').click();
    await dialog.waitFor();
    assert.ok(!(await dialog.innerText()).includes(projectKey));
    await respond('确认保存');
    assert.equal(puts.at(-1).credential,'openai');
    await page.waitForFunction(()=>document.activeElement.id==='ms-chatgpt');
    await active('云端模式');
    await gpt.click();
    await respond('取消');
    await active('云端模式');
    assert.equal(puts.length,before+1);
    await gpt.click();
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/OpenAI.*费用/);
    assert.match(await dialog.innerText(),/关闭附件图片云端传输.*截图.*逐次授权/);
    assert.doesNotMatch(await dialog.innerText(),/Ollama/);
    await respond('确认切换');
    await active('ChatGPT 模式');
    assert.match(await top.innerText(),/ChatGPT 模式/);
    assert.match(await panel.innerText(),/关闭附件图片云端传输/);
    const allChatGPT=async()=>assert.ok(await panel.locator('.ms-route select').evaluateAll((list,id)=>list.length===14&&list.every(s=>s.value===id),openai.id));
    await allChatGPT();
    const routes=panel.locator('.ms-routes');
    const assertRoutes=async expected=>{
      assert.equal(await routes.locator('select').count(),14);
      for(const [key,label] of Object.entries(scenes))
        assert.equal(await panel.getByLabel(label+'模型',{exact:true}).inputValue(),expected[key],key);
    };
    assert.match(await routes.innerText(),/默认使用 GPT-5\.4/);
    assert.equal(await chat.locator('option[value^="local:"]').count(),0);
    assert.equal(await reset.count(),0);
    await coverage.selectOption(cloud.id);
    await respond('确认切换');
    assert.equal(await coverage.inputValue(),cloud.id);
    const img=panel.getByLabel('附件图片识别模型',{exact:true});
    await img.selectOption(mini.id);
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/关闭附件图片云端传输/);
    await respond('确认切换');
    assert.equal(await img.inputValue(),mini.id);
    assert.equal(await chat.inputValue(),openai.id);
    await panel.getByRole('button',{name:'云端模式',exact:true}).click();
    await respond('确认切换');
    await active('云端模式');
    assert.equal(await reset.count(),0);
    await gpt.click();
    await respond('确认切换');
    await active('ChatGPT 模式');
    assert.equal(await coverage.inputValue(),cloud.id);
    assert.equal(await img.inputValue(),mini.id);
    await panel.locator('h1').scrollIntoViewIfNeeded();
    if(process.env.KASI_SHOTS)await page.locator('.el-message').first().waitFor({state:'detached'});
    await shot('chatgpt');
    await page.setViewportSize({width:390,height:860});
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await reset.click();
    assert.match(await dialog.innerText(),/GPT-5\.4/);
    await respond('取消');
    assert.equal(await coverage.inputValue(),cloud.id);
    const priorRevision=revision;
    await reset.click();
    await respond('确认重置');
    assert.deepEqual(puts.at(-1),{revision:priorRevision,confirmed:true,reset_chatgpt:true});
    await allChatGPT();
    assert.equal(await reset.count(),0);
    assert.match(await panel.locator('.ms-index').innerText(),/bge-small-zh/);
    await page.setViewportSize({width:1366,height:925});
    const recommend=button('应用推荐搭配');
    // The previous release only knows the all-OpenAI preset and the short PUT body.
    await recommend.click();
    assert.match(await dialog.innerText(),/Luna.*|Terra/);
    assert.doesNotMatch(await dialog.innerText(),/DeepSeek/);
    await respond('取消');
    await allChatGPT();
    const rev=revision;
    await recommend.click();
    await respond('确认应用');
    assert.deepEqual(puts.at(-1),{revision:rev,confirmed:true,apply_recommended:true});
    await assertRoutes(recommended);
    // A server upgrade must not silently apply the new two-provider preset.
    recommended={...recommended,'kasiqa.chat':cloud.id,'workspace.intent':cloud.id};
    const checkBlocked=async message=>{
      policy.recommendation_error=message;
      await button('刷新配置').click();
      await panel.getByRole('alert').filter({hasText:message}).waitFor();
      assert.ok(await recommend.isDisabled());
    };
    keys[3].readable=false;
    await checkBlocked('模型密钥不可用，请联系管理员检查密钥文件');
    await panel.getByText('已配置 · 解密失败',{exact:true}).waitFor();
    keys[3].readable=true;
    const beforeUpgrade=puts.length;
    keys[3].configured=false;
    await checkBlocked('请先在「云端密钥」添加 OpenAI 密钥');
    assert.ok(await reset.isDisabled());
    keys[3].configured=true;
    await checkBlocked('请在 OpenAI 栏配置 OpenAI 密钥，DeepSeek 需要单独的密钥');
    await checkBlocked('推荐搭配需要 DeepSeek 官方接口。当前使用自定义对话服务，可逐项选择模型。');
    keys[0].configured=false;
    await checkBlocked('请先在「云端密钥」添加 DeepSeek 密钥，或单独选择各场景的模型。');
    assert.equal(puts.length,beforeUpgrade);
    assert.equal(await chat.inputValue(),luna.id);
    assert.ok(await reset.isEnabled());
    await reset.click();
    await respond('确认重置');
    await allChatGPT();
    assert.ok(await recommend.isDisabled());
    await panel.getByRole('button',{name:'云端模式',exact:true}).click();
    await respond('确认切换');
    await active('云端模式');
    await gpt.click();
    await respond('确认切换');
    await active('ChatGPT 模式');
    await allChatGPT();
    assert.ok(await recommend.isDisabled());
    keys[0].configured=true;
    policy.recommendation_error='';
    await button('刷新配置').click();
    const currentRevision=revision, beforeMixed=puts.length;
    await recommend.click();
    const preview=await dialog.innerText();
    assert.match(preview,/DeepSeek Flash · 小卡对话、首页意图识别/);
    assert.match(preview,/GPT-6 Luna · 草稿修复、产品问答、首页工作方法、操作指引问答/);
    assert.match(preview,/小卡对话、首页意图识别.*发送到 DeepSeek.*其余.*OpenAI.*费用/);
    await respond('取消');
    await allChatGPT();
    assert.equal(puts.length,beforeMixed);
    status=409;
    await recommend.click();
    await respond('确认应用');
    await panel.getByRole('alert').filter({hasText:/推荐搭配.*刷新.*核对.*服务商/}).waitFor();
    await allChatGPT();
    assert.ok(await recommend.isDisabled());
    status=200;
    await button('刷新配置').click();
    await recommend.click();
    await respond('确认应用');
    assert.deepEqual(puts.at(-1),{revision:currentRevision,confirmed:true,apply_recommended:true,recommended});
    await button('已应用推荐搭配').waitFor();
    await assertRoutes(recommended);

    // On the newer server only the two Flash routes differ from the per-scene defaults.
    policy.chatgpt_defaults=defaults;
    await button('刷新配置').click();
    const summary=/GPT-6\.2 Sol（5 个场景）.*GPT-6\.1 Terra（3 个场景）.*GPT-6 Luna（6 个场景）/;
    await routes.getByText(summary).waitFor();
    assert.match(await routes.innerText(),/2 个场景与默认设置不同/);
    await assertRoutes(recommended);
    await page.setViewportSize({width:390,height:860});
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await reset.click();
    const restore=await dialog.innerText();
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth&&el.offsetHeight<=window.innerHeight));
    assert.match(restore,/2 个场景/);
    assert.match(restore,/GPT-6 Luna · 小卡对话、草稿修复、产品问答、首页意图识别、首页工作方法、操作指引问答/);
    assert.match(restore,/GPT-6\.1 Terra · 用例生成、附件图片识别、操作指引截图/);
    assert.match(restore,/GPT-6\.2 Sol · 测试点提取、需求分析、规则澄清、用例自检、PRD 智能评审/);
    assert.doesNotMatch(restore,/GPT-5\.4/);
    await respond('取消');
    await assertRoutes(recommended);
    await reset.click();
    await respond('确认重置');
    await assertRoutes(defaults);
    assert.equal(await reset.count(),0);
    assert.ok(await recommend.isEnabled());
    await page.setViewportSize({width:1366,height:925});
    // Local mode has no OpenAI options to provide friendly model names.
    await panel.getByRole('button',{name:'本地模式',exact:true}).click();
    await respond('确认切换');
    await active('本地模式');
    assert.equal(await chat.locator('option[value^="openai:"]').count(),0);
    await gpt.click();
    assert.match(await dialog.innerText(),summary);
    await respond('确认切换');
    await active('ChatGPT 模式');
    await assertRoutes(defaults);
    assert.equal(await reset.count(),0);
    // GPT-5.4 remains an explicit manual override of just one scene.
    await coverage.selectOption(openai.id);
    await respond('确认切换');
    await assertRoutes({...defaults,'kasiqa.coverage':openai.id});
    assert.match(await routes.innerText(),/1 个场景与默认设置不同/);
    await coverage.selectOption(sol.id);
    await respond('确认切换');
    await assertRoutes(defaults);
    assert.equal(await reset.count(),0);
    await recommend.click();
    await respond('确认应用');
    await assertRoutes(recommended);
    assert.match(await routes.innerText(),/2 个场景与默认设置不同/);
    await reset.click();
    await respond('确认重置');
    await assertRoutes(defaults);
    await chat.selectOption(astra.id);
    await respond('确认切换');
    assert.equal(await chat.inputValue(),astra.id);
    const configured=puts.length;
    await compare.locator('summary').first().click();
    await compare.getByText('邮件环境需要隔离').waitFor();
    assert.equal(await compare.getByRole('checkbox').count(),7);
    await compare.getByLabel('评测样本').selectOption('5949');
    await compare.getByText('票价不能错').waitFor();
    await compare.getByLabel('评测样本').selectOption('4482');
    await run.click();
    assert.match(await dialog.innerText(),/OpenAI.*费用/s);
    await respond('取消');
    assert.equal(evaluations.length,0);
    hold=true;
    await run.click();
    await respond('确认评测');
    await button('停止后续评测').waitFor();
    assert.equal(evaluations.length,1);
    assert.ok(await recommend.isDisabled());
    hold();
    await compare.getByText(/已完成 3.*3/).first().waitFor();
    assert.deepEqual(evaluations,[luna,terra,sol].map(m=>({model:m.id,revision,confirmed:true,sample_id:'4482'})));
    assert.equal(await compare.locator('img').count(),0);
    for(const mark of ['<img src=x','¥0.0021','未计价','1,234','已截断','未命中','模型暂不可用'])
      assert.ok((await compare.innerText()).includes(mark),mark);
    await compare.scrollIntoViewIfNeeded();
    await shot('comparison');
    await compare.getByLabel('评测样本').selectOption('custom');
    const content=compare.getByLabel('脱敏需求',{exact:true});
    assert.equal(await compare.locator('.ms-answer').count(),0);
    assert.ok(await run.isDisabled());
    await content.fill('仅测试虚构样例');
    await compare.getByLabel(cloud.label,{exact:true}).check();
    hold=true;
    await run.click();
    assert.match(await dialog.innerText(),/DeepSeek/);
    await respond('确认评测');
    await button('停止后续评测').click();
    hold();
    await run.waitFor();
    assert.equal(evaluations.length,4);
    assert.deepEqual(evaluations.at(-1),{revision,confirmed:true,text:'仅测试虚构样例',model:luna.id});
    assert.equal(puts.length,configured);
    await panel.locator('.ms-rates summary').click();
    assert.match(await panel.locator('.ms-rates').innerText(),/272,000/);
    await page.setViewportSize({width:390,height:860});
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await page.setViewportSize({width:1366,height:925});
    evalStatus=409;
    await run.click();
    await respond('确认评测');
    await compare.getByText(/刷新配置/).first().waitFor();
    assert.equal(evaluations.length,5);
    assert.ok(await run.isDisabled());
    evalStatus=0;
    policy.cloud_data_allowed=false;
    await button('刷新配置').click();
    await compare.getByText(/关闭云端数据传输/).waitFor();
    assert.ok(await run.isDisabled());
    await chat.selectOption(cloud.id);
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/关闭云端数据传输/);
    await respond('取消');
    // A compatible endpoint may legitimately use an OpenAI-formatted key.
    keys[0].host='api.deepseek.com.example.invalid';
    await button('刷新配置').click();
    await panel.getByText(keys[0].host,{exact:true}).waitFor();
    await button('修改 DeepSeek 密钥').click();
    await password.fill(projectKey);
    assert.equal(await wrongKey.count(),0);
    await button('保存密钥').click();
    await dialog.waitFor();
    assert.ok(!(await dialog.innerText()).includes(projectKey));
    await respond('取消');
    assert.deepEqual(errors,[]);
    console.log('Model settings browser regression passed');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
