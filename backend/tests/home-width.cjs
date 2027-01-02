'use strict';
// Measure the rendered AI homepage against a real, isolated task and conversation.
const assert = require('node:assert/strict');
const path = require('node:path');
const {runHomeTest} = require('./home-context.cjs');

const seed = `
    db.add(HomeTask(owner_id=owner, library_id=1,
        title='会员次卡转赠回归与退款边界核对',
        progress='已整理转赠前、受赠人确认后与撤回转赠时的卡包状态。',
        turns=[
            dict(role='user', text='请整理会员次卡整卡转赠的验收步骤，覆盖跨端确认、重复操作、退款和核销。'),
            dict(role='assistant', label='小卡', text=(
                '转赠前记录持卡人、卡号和剩余次数。使用两个测试账号分别登录手机和网页，'
                '发起转赠后，在受赠人确认前检查原持卡人是否可以撤回，并核对受赠人的通知和卡包状态是否同步更新。\\n'
                '确认转赠后，刷新两个账号的卡包，核对当前持卡人与剩余次数。'
                '重复点击确认并重新登录，核对同一张次卡有没有被重复领取。\\n'
                '退款和核销分别使用独立的测试订单。记录操作前后的剩余次数、退款金额和订单状态，'
                '核对两个终端显示的结果是否一致。\\n'
                '测试订单编号 MEMBERTRANSFERQA202701021035006835231319008359134986'))
        ]))
`;

async function main({page,origin,errors,questions}) {
  const home=page.locator('.ai-native-home');
  const rail=page.locator('.hcx-rail');
  const input=home.locator('.hc-composer textarea');
  const draft='再补充受赠人拒绝接收和超时未确认的场景。';
  const problems=[];
  const settle=()=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const toggle=async open=>{
    const button=name=>rail.getByRole('button',{name,exact:true});
    const action=button(open?'展开侧栏':'收起侧栏');
    if(await action.isVisible())await action.click();
    await button(open?'收起侧栏':'展开侧栏').waitFor();
  };

  async function measure(width,open,restored){
    const label=[restored?'conversation':'home',width,open?'open':'closed'].join('-');
    await toggle(open);
    await settle();
    assert.equal(await input.inputValue(),restored?draft:'',label+' 开合侧栏应保留输入');
    const layout=await home.evaluate((root,restored)=>{
      root.scrollTop=0;
      const selectors=['.hc-composer','.home-actions','.work-report'];
      if(restored)selectors.push('.hc-current','.ai-native-conversation');
      const blocks=selectors.map(selector=>{
        const el=root.querySelector(selector);
        const rect=el.getBoundingClientRect();
        return {selector,left:rect.left,width:rect.width};
      });
      const checks=[root,document.documentElement,...root.querySelectorAll(selectors.concat('.hc-turn','.hc-turn p').join(','))];
      const gap=restored ? root.querySelector('.hc-current').getBoundingClientRect().top-
        root.querySelector('.ai-native-identity').getBoundingClientRect().bottom : null;
      return {main:root.clientWidth,blocks,gap,overflow:checks.filter(el=>el.scrollWidth>el.clientWidth+1).map(el=>el.className||el.tagName)};
    },restored);
    const [composer,...peers]=layout.blocks;
    const ratio=composer.width/layout.main;
    console.log(label,Math.round(composer.width)+' / '+layout.main+' px',Math.round(ratio*100)+'%',
      restored?'task gap '+layout.gap+'px':'');
    if(layout.overflow.length)problems.push(label+' 横向溢出 '+layout.overflow.join(', '));
    if(restored && layout.gap<8)problems.push(label+' 当前任务与欢迎区间距不足 8px，实际 '+layout.gap+'px');
    for(const el of peers){
      if(Math.abs(el.left-composer.left)>1 || Math.abs(el.width-composer.width)>1){
        problems.push(label+' 未对齐 '+el.selector+' '+el.width+'px');
      }
    }
    if(width>=1505){
      if(ratio<.84)problems.push(label+' 聊天框不足主区宽度的 84%');
      // A fixed launcher must clear the controls even after the conversation scrolls.
      const launcher=await page.locator('.xiaoka-launcher').boundingBox();
      if(!launcher || layout.blocks.some(el=>el.left+el.width>launcher.x)){
        problems.push(label+' 小卡悬浮按钮应位于主区控件右侧');
      }
    }
    if(width===1505 && !open && composer.width<=1240)problems.push(label+' 收起后应宽于 1240px');
    if(process.env.KONE_UI_OUTPUT && (width>=1505 || width===390)){
      await page.screenshot({animations:'disabled',path:path.join(process.env.KONE_UI_OUTPUT,label+'.png')});
    }
    return composer.width;
  }

  await page.goto(origin);
  await input.waitFor();
  await home.getByRole('button',{name:'展开工作概览'}).waitFor();
  for(const restored of [false,true]){
    if(restored){
      await toggle(true);
      await rail.locator('.hcx-task').filter({hasText:'会员次卡转赠'}).click();
      await page.locator('.hcx-dialog:visible').getByRole('button',{name:'继续原任务'}).click();
      await home.locator('.hc-turn.assistant').getByText(/测试订单编号/).waitFor();
      await input.fill(draft);
    }
    for(const [width,height] of [[1505,769],[1920,1080],[1024,768],[768,960],[390,844],[360,800]]){
      await page.setViewportSize({width,height});
      await settle();
      let expandedWidth;
      if(width>=1024)expandedWidth=await measure(width,true,restored);
      else await toggle(true);
      const collapsedWidth=await measure(width,false,restored);
      if(width>=1505 && collapsedWidth<=expandedWidth)problems.push(width+'px 收起侧栏后聊天框应变宽');
    }
  }
  assert.deepEqual(questions,[],'恢复对话和切换布局不应提交草稿');
  assert.deepEqual(errors,[]);
  assert.deepEqual(problems,[]);
  console.log('PASS home width, sidebar, controls, report, restored long conversation and mobile overflow');
}

runHomeTest(seed,main).catch(e=>{console.error(e);process.exitCode=1});
