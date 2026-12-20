// Actual workbench and pointer events, with local fixtures for the session and catalog.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../../frontend');

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:840},hasTouch:true});
    page.setDefaultTimeout(3500);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    let user = {id:1,username:'qa',display_name:'测试员',agents:{kasiqa:{name:'测试 Agent'}}};
    const rows = Array.from({length:20}, (_,i)=>({
      id:100-i, priority:2, title:'核对退款手续费及实付金额', status:'active', projects:[], tags:[], steps:[]
    }));
    await page.route('**/*',route=>{
      const p = new URL(route.request().url()).pathname;
      if(p==='/' || p.startsWith('/static/'))
        return route.fulfill({path:path.join(root,p==='/'?'index.html':p.slice(8))});
      const data = {
        '/api/auth/me':user, '/api/libraries':[{id:1}],
        '/api/meta':{case_types:[],stages:[],statuses:{active:'正常'},sources:{}},
        '/api/libraries/1/modules':[], '/api/libraries/1/scope':{projects:[],customers:[],tags:[]},
        '/api/cases':{items:rows,total:574}, '/api/jobs':[]
      };
      return route.fulfill({json:data[p]||{}});
    });
    const launch = page.getByRole('button',{name:'打开小卡助手',exact:true});
    const panel = page.locator('.ai-panel.embedded');
    const cases = page.locator('.ks-menu:visible').getByText('用例管理',{exact:true});
    const capture = async name => {
      if (process.env.KASI_SHOTS) await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png')});
    };
    await page.goto('http://fixture.test/');
    await page.locator('.login-wrap').waitFor();
    assert.equal(await launch.count(),0);
    await page.evaluate(()=>localStorage.setItem('tc_token','fixture'));
    await page.reload();
    await page.locator('.case-grid').waitFor();
    await launch.waitFor();
    const start = await launch.boundingBox();
    assert.ok(start.x>1260 && start.y>680 && start.width>=44);
    assert.ok(start.y+start.height <= (await page.locator('.pager').boundingBox()).y);
    await capture('cases');
    await launch.hover();
    await page.mouse.down();
    await page.mouse.move(280,210,{steps:8});
    await page.mouse.up();
    const moved = await launch.boundingBox();
    assert.ok(Math.abs(moved.x+moved.width/2-280)<2 && Math.abs(moved.y+moved.height/2-210)<2);
    assert.ok(!await panel.isVisible(),'drag must not open chat');
    await page.reload();
    await launch.waitFor();
    assert.ok(Math.abs((await launch.boundingBox()).x-moved.x)<2);
    await launch.press('ArrowRight');
    assert.ok(Math.abs((await launch.boundingBox()).x-moved.x-16)<2);
    await launch.press('Home');
    assert.deepEqual(await launch.boundingBox(),start);
    await launch.click();
    await panel.waitFor();
    assert.ok(!await launch.isVisible());
    await panel.locator('.ai-input textarea').fill('检查草稿是否保留');
    await cases.click();
    await page.getByRole('button',{name:'企业知识中心',exact:true}).click();
    await launch.press('Enter');
    await panel.waitFor();
    assert.equal(await panel.locator('.ai-input textarea').inputValue(),'检查草稿是否保留');
    await cases.click();
    await page.setViewportSize({width:390,height:820});
    const touch = await page.context().newCDPSession(page);
    const finger = (type,x,y)=>touch.send('Input.dispatchTouchEvent',{
      type,touchPoints: type==='touchEnd'?[]:[{x,y}]
    });
    const small = await launch.boundingBox();
    await finger('touchStart',small.x+20,small.y+20);
    await finger('touchMove',100,200);
    await touch.send('Input.dispatchTouchEvent',{type:'touchCancel',touchPoints:[]});
    assert.deepEqual(await launch.boundingBox(),small);
    await finger('touchStart',small.x+20,small.y+20);
    await finger('touchMove',389,819);
    await finger('touchEnd');
    const edge = await launch.boundingBox();
    assert.ok(edge.x>315 && edge.y>740 && edge.x+edge.width<390 && edge.y+edge.height<820);
    await page.setViewportSize({width:340,height:640});
    const fitted = await launch.boundingBox();
    assert.ok(fitted.x+fitted.width<=340 && fitted.y+fitted.height<=640);
    await launch.tap();
    await panel.waitFor();
    user = {...user,id:2,username:'other'};
    await page.reload();
    await launch.waitFor();
    assert.ok((await launch.boundingBox()).y < fitted.y-30,'position is private to the account');
    await capture('mobile');
    user = {...user,agents:{development:{name:'研发 Agent'}}};
    await page.reload();
    await page.locator('.kw-body').waitFor();
    assert.equal(await launch.count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS: QA access, pager clearance, mouse and touch drag, resize, saved position, click, keyboard and conversation continuity');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
