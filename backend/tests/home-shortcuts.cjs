'use strict';
// Exercise the home shortcuts with isolated users, the real router and the local assistant API.
const assert = require('node:assert/strict');
const path = require('node:path');
const {runHomeTest} = require('./home-context.cjs');

const primary=['产品知识问答','写用例','写 PRD','查版本状态'];
const direct=['继续对话','需求池','用例库','知识库','更多操作'];
const pages=['研发决策驾驶舱'];
const prompts=['查研发进度','近一周发版风险','评估上线条件','我的 Bug','今日待办','组织用例评审'];
const button=(name,scope)=>scope.getByRole('button',{name,exact:true});
const texts=locator=>locator.evaluateAll(els=>els.map(el=>el.innerText.trim()));
const activePage=(page,label)=>page.getByRole('navigation',{name:'需求中心菜单'})
  .locator('[aria-current="page"]').filter({hasText:label}).waitFor();

async function checkLayout(home,mobile=false){
  const actions=home.locator('.home-actions button');
  const shortcuts=home.locator('.ai-native-shortcuts button');
  assert.deepEqual(await texts(actions),primary);
  assert.deepEqual(await texts(shortcuts),direct);
  assert.equal(await button('查研发进度',home).count(),0);
  assert.equal(await button('更多提问',home).count(),0);
  const rows=buttons=>buttons.evaluateAll(els=>els.map(el=>{
    const {top,height}=el.getBoundingClientRect();
    return Math.round(top+height/2);
  }));
  const [a,b,c,d]=await rows(actions);
  assert.ok(a===b && c===d && (mobile?a<c:a===c),'主功能在桌面排成一行，在手机排成两行两列');
  assert.ok(await actions.evaluateAll(els=>els.every(el=>el.title && el.querySelector('svg') && el.scrollWidth<=el.clientWidth+1)));
  const centers=await rows(shortcuts);
  assert.ok(Math.max(...centers)-Math.min(...centers)<=2,'继续对话、需求池、用例库、知识库和更多操作应同排');
  assert.ok(await shortcuts.evaluateAll(els=>els.every((el,i)=>{
    const {left,right}=el.getBoundingClientRect();
    return el.clientWidth>0 && el.scrollWidth<=el.clientWidth+1 && left>=0 && right<=window.innerWidth
      && (!i || left>=els[i-1].getBoundingClientRect().right);
  })),'直达入口应依次排列，文字完整且无重叠');
  assert.ok(await home.evaluate(el=>[el,el.querySelector('.ai-native-shortcuts'),document.documentElement]
    .every(node=>node.scrollWidth<=node.clientWidth+1)),'首页不应出现横向滚动');
}

async function openMenu(page,allowedPages,allowedPrompts){
  await button('更多操作',page.locator('.ai-native-shortcuts')).click();
  const menu=page.locator('.home-more-menu:visible');
  await menu.getByText('常用页面',{exact:true}).waitFor();
  // Wait for a stable menu even when screenshots do not finish the opening animation.
  await menu.hover({trial:true});
  assert.equal(await menu.getByText('快捷提问',{exact:true}).count(),allowedPrompts.length?1:0);
  const group=name=>menu.getByRole('group',{name,exact:true}).getByRole('menuitem');
  assert.deepEqual(await texts(group('快捷提问')),allowedPrompts);
  assert.deepEqual(await texts(group('常用页面')),allowedPages);
  assert.equal(await menu.getByText(/^(需求池|用例库|知识库)$/).count(),0,'更多操作不重复展示直达入口');
}

async function checkMember(page,origin,token,role,actions,allowedPages){
  const credentials={username:'shortcuts_'+role.toLowerCase(),password:'test_shortcuts_123'};
  const added=await page.request.post(origin+'/api/users',{headers:{Authorization:'Bearer '+token},
    data:{...credentials,display_name:role+'演练',role:'member',jobs:[role]}});
  assert.ok(added.ok());
  const member=await page.context().browser().newPage();
  member.setDefaultTimeout(8000);
  const errors=[];
  member.on('pageerror',e=>errors.push(e.message));
  try{
    const login=await member.request.post(origin+'/api/auth/login',{data:credentials});
    assert.ok(login.ok());
    await member.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai')},(await login.json()).token);
    await member.goto(origin);
    await member.locator('.home-actions').waitFor();
    assert.deepEqual(await texts(member.locator('.home-actions button')),actions);
    const directLinks=member.locator('.ai-native-shortcuts');
    assert.deepEqual(await texts(directLinks.locator('button')),role==='PM'?['需求池','知识库','更多操作']:['更多操作']);
    await openMenu(member,allowedPages,prompts.filter(p=>p!=='组织用例评审'));
    if(role==='PM'){
      await member.keyboard.press('Escape');
      await member.locator('.home-more-menu:visible').waitFor({state:'hidden'});
      await button('需求池',directLinks).click();
      await activePage(member,'需求池');
      await member.locator('.rp-example-note').waitFor();
      assert.equal(await button('返回真实数据',member.locator('.rp')).count(),0);
      await button('首页',member.locator('.workspace-nav')).click();
      await button('知识库',directLinks).click();
      await member.getByRole('heading',{name:'企业知识中心',exact:true}).waitFor();
    }
    assert.deepEqual(errors,[]);
  } finally {
    await member.close();
  }
}

async function main({page,origin,token,errors,questions}) {
  const home=page.locator('.ai-native-home');
  const shortcuts=home.locator('.ai-native-shortcuts');
  const input=home.locator('.hc-composer textarea');
  const more=button('更多操作',shortcuts);
  const menu=page.locator('.home-more-menu:visible');
  const draft='整理转赠失败时的退款方案，暂不发送。';
  const capture=async name=>{
    if(process.env.KONE_UI_OUTPUT)await page.screenshot({animations:'disabled',
      path:path.join(process.env.KONE_UI_OUTPUT,'shortcuts-'+name+'.png')});
  };
  const closeMenu=async()=>{
    await page.keyboard.press('Escape');
    await menu.waitFor({state:'hidden'});
  };
  const back=async()=>{
    await button('首页',page.locator('.workspace-nav')).click();
    await input.waitFor();
    assert.equal(await input.inputValue(),draft);
  };
  const pagesOnly=async()=>{
    assert.deepEqual(await texts(shortcuts.locator('button')),direct);
    for(const name of ['需求池','用例库','知识库'])assert.ok(await button(name,shortcuts).isEnabled());
    await openMenu(page,pages,[]);
    await closeMenu();
  };

  await page.setViewportSize({width:1505,height:769});
  await page.goto(origin);
  await button('展开工作概览',home).waitFor();
  await button('收起侧栏',page).click();
  await capture('desktop');
  await checkLayout(home);
  await openMenu(page,pages,prompts);
  await capture('menu');
  await closeMenu();
  await page.setViewportSize({width:360,height:800});
  await checkLayout(home,true);
  await capture('mobile');
  await openMenu(page,pages,prompts);
  await capture('mobile-menu');
  const rect=await menu.boundingBox();
  assert.ok(rect.x>=0 && rect.y>=0 && rect.x+rect.width<=360 && rect.y+rect.height<=800);
  await page.mouse.click(2,2); // Outside both the menu and the trigger, even if it opens upward.
  await menu.waitFor({state:'hidden'});
  await page.setViewportSize({width:1505,height:769});

  await input.fill(draft);
  await more.press('Enter');
  await menu.locator('[role=menu]:focus-within').waitFor();
  await closeMenu();
  assert.equal(await input.inputValue(),draft);
  await button('写用例',home.locator('.home-actions')).click();
  await page.locator('.home-picker:visible #quick-story').waitFor();
  await page.keyboard.press('Escape');
  await page.locator('.home-picker:visible').waitFor({state:'hidden'});
  assert.equal(await input.inputValue(),draft);
  await button('继续对话',shortcuts).click();
  await page.locator('.ai-input textarea').waitFor();
  await back();
  await button('需求池',shortcuts).click();
  await activePage(page,'需求池');
  await button('查看演示数据',page.locator('.rp')).waitFor();
  assert.equal(await page.locator('.rp-example-note').count(),0);
  await back();
  await button('用例库',shortcuts).click();
  await page.getByRole('heading',{name:'全部用例',exact:true}).waitFor();
  await back();
  await button('知识库',shortcuts).click();
  await page.locator('.knowledge-inner:visible').waitFor();
  await back();
  for(const label of pages){
    await openMenu(page,pages,prompts);
    await menu.getByText(label,{exact:true}).click();
    await activePage(page,label);
    await back();
  }
  assert.equal(questions.length,0,'切换页面或关闭选择器不应提交草稿');

  await openMenu(page,pages,prompts);
  await menu.getByText('近一周发版风险',{exact:true}).click();
  await menu.waitFor({state:'hidden'});
  await home.locator('.hc-turn.user').getByText('近一周发版风险',{exact:true}).waitFor();
  assert.deepEqual(questions.map(q=>[q.question,q.choice]),[['近一周发版风险','release']]);
  assert.equal(await input.inputValue(),draft,'快捷提问不能覆盖用户未发送的内容');
  await pagesOnly();
  await input.clear();
  await button('新对话',home.locator('.hc-composer')).click();
  await home.locator('.hc-composer input[type=file]').setInputFiles({
    name:'退款规则.txt',mimeType:'text/plain',buffer:Buffer.from('字段 A 和字段 B')});
  await home.locator('.hc-result').waitFor();
  await pagesOnly();
  await home.getByTitle('移除附件').click();
  await input.fill(draft);
  await openMenu(page,pages,prompts);
  await menu.getByText('查研发进度',{exact:true}).click();
  await home.locator('.hc-turn.user').getByText('查研发进度',{exact:true}).waitFor();
  assert.deepEqual(questions.map(q=>q.choice),['release','progress']);
  assert.equal(await input.inputValue(),draft);
  await checkMember(page,origin,token,'PM',['产品知识问答','写 PRD','查版本状态'],pages);
  await checkMember(page,origin,token,'DEV',['产品知识问答','查版本状态'],pages);
  assert.deepEqual(errors,[]);
  console.log('PASS home shortcuts, desktop/mobile layout, menu dismissal, navigation, drafts, file and role visibility');
}
runHomeTest('',main).catch(e=>{console.error(e);process.exitCode=1});
