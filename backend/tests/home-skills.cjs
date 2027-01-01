'use strict';
// Real browser and API. KASIQA_TEST_MODE isolates the DB, model settings and credentials.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {launch} = require('../runner/transfer.cjs');

const boot = `
import socket, uvicorn
from app.main import app
from app.config import require_test_database
from app.db import Base, engine

require_test_database(str(engine.url))
Base.metadata.create_all(engine)
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning')).run(sockets=[sock])
`;

async function main(){
  const env={...process.env,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'qa_lead',KASIQA_TEST_PASSWORD:'qa_fixture_123'};
  delete env.DATABASE_URL;
  const proc=spawn(env.KASI_PYTHON||'python3',['-B','-c',boot],
    {cwd:path.resolve(__dirname,'..'),env,stdio:['ignore','pipe','inherit']});
  let browser;
  try {
    const [port]=await once(createInterface({input:proc.stdout}),'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    const origin='http://127.0.0.1:'+port;
    browser=await launch(true);
    const page=await browser.newPage({viewport:{width:1360,height:900}});
    page.setDefaultTimeout(8000);
    const errors=[], questions=[];
    page.on('pageerror',err=>errors.push(err.message));
    page.on('request',r=>{
      if(r.url()===origin+'/api/home/assistant')questions.push(r.postDataJSON());
      if(r.url().startsWith(origin+'/api/home/contexts')&&!r.headers().authorization)
        errors.push('退出后不应再请求任务列表');
    });
    const login=await page.request.post(origin+'/api/auth/login',{data:{
      username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD}});
    assert.ok(login.ok());
    const {token}=await login.json();
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},token);
    // Chromium may discard the SSE body once the app reads "done". Keep a copy
    // keyed by the server's request ID without replaying the assistant request.
    await page.addInitScript(()=>{
      const fetch=window.fetch.bind(window);
      window.homeStreams=new Map();
      window.fetch=async (...args)=>{
        const response=await fetch(...args);
        const id=response.headers.get('x-request-id');
        if(id && response.url.endsWith('/api/home/assistant')){
          response.clone().text().then(text=>window.homeStreams.set(id,text),()=>{});
        }
        return response;
      };
    });
    const capture=async name=>{
      if(env.KONE_UI_OUTPUT)await page.screenshot({animations:'disabled',path:path.join(env.KONE_UI_OUTPUT,'home-skills-'+name+'.png')});
    };
    const home=page.locator('.ai-native-home'), form=home.locator('.hc-composer');
    const panel=page.locator('.hc-panel:visible'), input=form.locator('textarea');
    const button=(name,scope=form)=>scope.getByRole('button',{name,exact:true});
    const open=async()=>{await button('技能').click();await panel.getByText('工作方法',{exact:true}).waitFor()};
    const done=async()=>{await button('完成',panel).click();await panel.waitFor({state:'hidden'})};
    const methods=panel.locator('.hc-method');
    const suggestion=form.locator('.hc-recommend');
    const tags=form.locator('.hc-method-tags button');
    const prompt='为次卡转赠功能设计两个方案';

    await page.goto(origin);
    await input.fill(prompt);
    await open();
    await methods.nth(11).waitFor();
    assert.equal(await methods.count(),12);
    assert.equal(await button('智能推荐',panel).getAttribute('aria-pressed'),'true');
    await panel.getByText('我的技能',{exact:true}).waitFor();
    await panel.getByText('需求文档（PRD）',{exact:true}).waitFor();
    const name='头脑风暴', first=methods.filter({hasText:name});
    const find=panel.getByLabel('搜索技能');
    await find.fill(name);
    await first.getByText('步骤',{exact:true}).click();
    await first.locator('ol li').first().waitFor();
    assert.ok((await first.locator('p').innerText()).trim());
    await capture('steps');
    await find.fill('查无此项0123');
    await panel.getByText('没有匹配的技能',{exact:true}).waitFor();
    await find.fill('方案');
    assert.ok(await methods.count());
    await done();
    assert.equal(await tags.count(),0);
    await suggestion.waitFor();
    await suggestion.getByText(name,{exact:true}).waitFor();
    await suggestion.getByText('采纳后沿用当前模型设置',{exact:true}).waitFor();
    await capture('recommendation');
    // 追加的历史参考不能盖过本次目标，也不能替用户采纳技能。
    await input.fill(prompt+'\n\n【任务参考 · 旧故障】\n排查报错、超时异常，定位故障根因');
    assert.equal(await suggestion.locator('b').innerText(),name);
    assert.equal(await tags.count(),0);
    await input.fill(prompt);
    await button('忽略',suggestion).click();
    await form.locator('textarea:focus').waitFor();
    await input.press('End');
    await input.press('Space');
    assert.equal(await suggestion.count(),0,'继续输入不应立即重复被忽略的推荐');
    await input.fill('');
    assert.equal(await suggestion.count(),0);
    await input.fill(prompt+'，包括失败场景');
    await button('采纳',suggestion).click();
    await tags.first().waitFor();
    await form.locator('textarea:focus').waitFor();
    assert.equal(await input.inputValue(),prompt+'，包括失败场景');
    assert.equal(questions.length,0);
    await tags.first().click();
    assert.equal(await tags.count(),0);

    await open();
    await button('手动指定',panel).click();
    const choose=name=>panel.getByRole('checkbox',{name,exact:true});
    for(const label of [name,'需求澄清','制定计划'])await choose(label).check();
    assert.ok(await choose('系统化排查').isDisabled());
    await page.setViewportSize({width:360,height:760});
    await capture('mobile');
    assert.ok(await panel.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
    assert.ok(await panel.locator('.el-dialog__body').evaluate(n=>n.scrollWidth<=n.clientWidth+1));
    await done();
    assert.equal(await tags.count(),3);
    assert.ok(await form.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
    await capture('selection');
    await button('移除需求澄清').click();
    assert.equal(await tags.count(),2);
    assert.equal(await suggestion.count(),0);
    const chosen=['brainstorm','plan'];
    const question='查研发进度';
    await input.fill(question);
    const answer=page.waitForResponse(origin+'/api/home/assistant');
    await input.press('Enter');
    const reply=await answer;
    assert.ok(reply.ok());
    assert.equal(questions[0].question,question);
    assert.equal(questions[0].skill_mode,'manual');
    assert.deepEqual(questions[0].skill_ids,chosen);
    await home.locator('.desk-result .skill-receipt').getByText(name,{exact:false}).first().waitFor();
    await page.setViewportSize({width:1360,height:900});
    await capture('result');

    const finalResult=async response=>{
      const id=response.headers()['x-request-id'];
      assert.ok(id && response.ok());
      await page.waitForFunction(id=>window.homeStreams.has(id),id);
      const text=await page.evaluate(id=>window.homeStreams.get(id),id);
      const frames=text.split('\n').filter(x=>x.startsWith('data: ')).map(x=>JSON.parse(x.slice(6)));
      assert.equal(frames.at(-1).type,'done');
      return frames.at(-1).result;
    };
    const {thread}=await finalResult(reply);
    const task=page.locator('.hcx-rail .hcx-task').filter({hasText:thread.title});
    const detail=page.locator('.hcx-dialog:visible');
    await page.reload();
    await task.click();
    assert.equal(await tags.count(),0);
    await button('继续原任务',detail).click();
    await button('移除制定计划').waitFor();
    assert.deepEqual(await tags.allTextContents(),['头脑风暴 ×','制定计划 ×']);
    await task.click();
    await button('以此新建',detail).click();
    await detail.getByLabel('新目标').fill(prompt);
    await button('创建新任务',detail).click();
    await suggestion.waitFor();
    assert.equal(await tags.count(),0);
    assert.equal(questions.length,1,'恢复或新建任务不应自动发送');
    await button('采纳',suggestion).click();

    await open();
    await button('直接处理',panel).click();
    await done();
    await input.fill(prompt);
    assert.equal(await tags.count(),0);
    assert.equal(await suggestion.count(),0);
    await input.fill(question);
    const direct=page.waitForResponse(origin+'/api/home/assistant');
    await input.press('Enter');
    assert.ok((await direct).ok());
    assert.equal(questions.at(-1).skill_mode,'direct');
    assert.deepEqual(questions.at(-1).skill_ids,[]);

    await button('新对话').click();
    const design='帮我设计一个会员次卡转赠功能';
    await input.fill(design);
    await button('采纳',suggestion).click();
    const selected='brainstorm';
    // Use a controlled SSE response in Chromium and abort before the final answer.
    await page.evaluate(()=>{
      const original=window.workspaceFetch;
      window.workspaceFetch=async function(url,init){
        if(String(url).endsWith('/api/home/assistant')){
          window.workspaceFetch=original;
          const stream=new ReadableStream({start(c){
            c.enqueue(new TextEncoder().encode('data: {"type":"delta","text":"测试流式片段"}\n\n'));
            init.signal.addEventListener('abort',()=>c.error(new DOMException('Stopped','AbortError')));
          }});
          return new Response(stream,{headers:{'Content-Type':'text/event-stream'}});
        }
        return original.apply(this,arguments);
      }
    });
    await input.press('Enter');
    await home.getByText('测试流式片段',{exact:true}).waitFor();
    await button('停止生成',home).click();
    await button('重新生成').waitFor();
    assert.equal(await input.inputValue(),design);
    assert.equal(await tags.count(),1);
    await page.route('**/api/home/assistant',r=>r.fulfill({contentType:'text/event-stream',
      body:'data: {"type":"error","status":504,"message":"等待超时"}\n\n'}),{times:1});
    await button('重新生成').click();
    await home.getByText('等待超时',{exact:true}).waitFor();
    const outline=page.waitForResponse(origin+'/api/home/assistant');
    await button('重新生成').click();
    assert.equal((await finalResult(await outline)).mode,'outline');
    assert.equal(questions.at(-1).question,design);
    assert.deepEqual(questions.at(-1).skill_ids,[selected]);
    await home.locator('.hc-turn.user').getByText(design,{exact:true}).waitFor();
    await home.locator('.desk-result .skill-receipt').waitFor();
    await capture('outline');
    await page.route('**/api/home/assistant',r=>r.fulfill({contentType:'text/event-stream',
      body:'data: {"type":"error","status":429,"message":"本账号今日云端交互额度不足"}\n\n'}),{times:1});
    await input.fill(design);
    await input.press('Enter');
    await button('修改问题').waitFor();
    assert.equal(await button('重新生成').count(),0);
    assert.equal(await input.inputValue(),design);
    await button('修改问题').click();
    const goal='编写用例，重点验证退款';
    await input.fill(goal);
    await input.press('Enter');
    const assign=page.locator('.assign-story:visible');
    await assign.getByLabel('禅道需求号或链接').fill('#4482');
    await button('下一步',assign).click();
    await assign.getByText(goal,{exact:true}).waitFor();
    await button('自己测试',assign).waitFor();
    await button('交给数字员工',assign).waitFor();
    await page.keyboard.press('Escape');
    await assign.waitFor({state:'hidden'});
    assert.equal(await input.inputValue(),goal);
    await button('移除头脑风暴').waitFor();
    await input.fill(prompt);
    // Chromium omits multipart postData from passive listeners. Continue the real upload unchanged.
    await page.route('**/api/home/documents/analyze',r=>r.continue(),{times:1});
    const fileAnswer=page.waitForResponse(origin+'/api/home/documents/analyze');
    await form.locator('input[type=file]').setInputFiles({name:'需求文档.txt',mimeType:'text/plain',
      buffer:Buffer.from('# 需求文档\n业务规则：用户发起转赠后，接收人确认前可以撤销。\n验收标准：确认后原用户不能撤销。')});
    const response=await fileAnswer;
    assert.ok(response.ok());
    const body=response.request().postDataBuffer().toString();
    assert.ok(body.includes('name="skill_ids"\r\n\r\n'+JSON.stringify([selected])+'\r\n'));
    assert.ok(body.includes('name="question"\r\n\r\n'+prompt+'\r\n'));
    const fileData=await response.json();
    assert.equal(fileData.mode,'local');
    assert.deepEqual(fileData.methods.items.map(m=>m.id),[selected]);
    await home.locator('.hc-result .skill-receipt').waitFor();
    await capture('document');
    await button('新对话').click();
    assert.equal(await tags.count(),0);

    // A developer has workspace actions, but lacks the personal and document tools.
    const dev={username:'methods_dev',password:'methods_dev_123'};
    const create=await page.request.post(origin+'/api/users',{headers:{Authorization:'Bearer '+token},
      data:{...dev,display_name:'研发演练',role:'member',jobs:['DEV']}});
    assert.ok(create.ok());
    await input.fill(prompt);
    await button('采纳',suggestion).click();
    await tags.first().waitFor();
    await button('个人设置',page).click();
    await page.getByRole('menuitem',{name:'退出登录'}).click();
    await page.getByPlaceholder('用户名').fill(dev.username);
    await page.getByPlaceholder('密码',{exact:true}).fill(dev.password);
    const reads=[];
    page.on('request',r=>{if(r.url().startsWith(origin+'/api/home/items'))reads.push(r.url())});
    await page.route('**/api/home/skills',r=>r.fulfill({status:503,json:{detail:'暂时不可用'}}),{times:1});
    const signin=page.waitForResponse(origin+'/api/auth/login');
    await button('登录',page).click();
    assert.ok((await signin).ok(),'退出后立即切换账号未成功');
    assert.equal(await input.inputValue(),'');
    assert.equal(await tags.count(),0);
    await input.fill(prompt);
    await open();
    await button('重试',panel).click();
    await methods.nth(11).waitFor();
    assert.equal(await button('新建 Skill',panel).count(),0);
    assert.equal(await panel.getByText('文档技能',{exact:true}).count(),0);
    assert.equal(await button('上传文件').count(),0);
    assert.deepEqual(reads,[]);
    await done();
    await button('采纳',suggestion).click();
    assert.equal(await input.inputValue(),prompt);
    assert.deepEqual(errors,[]);
    console.log('PASS work methods, search, steps, recommendations, selection limit, modes, assistant, resume/fork, attachment, reset, DEV access, retry, mobile');
  } finally {
    await browser?.close();
    if(proc.exitCode===null){proc.kill();await once(proc,'exit')}
  }
}
main().catch(err=>{console.error(err);process.exitCode=1});
