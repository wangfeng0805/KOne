// 以两个并发名额运行真实调度器，浏览器刷新后继续观察。禅道读取在本机受控释放。
const assert = require('node:assert/strict');
const fs=require('node:fs'), path=require('node:path'), os=require('node:os');
const {chromium}=require('playwright');
const {once}=require('node:events');
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'kasiqa-home-queue-'));
const boot=String.raw`
import socket, threading, uvicorn
from app.config import settings, require_test_database
from app.db import engine
require_test_database(str(engine.url))
from app.main import app
from app.services.zentao import ZentaoClient
settings.ZENTAO_BASE_URL='https://test.chandao.net/'
settings.ZENTAO_ACCOUNT=settings.ZENTAO_PASSWORD='fixture'
settings.AI_WORKER_CONCURRENCY = 2
gates={i:threading.Event() for i in range(4482,4486)}
@app.post('/fixture/release')
def release(sid: int):
    if sid:
        gates[sid].set()
    else:
        for gate in gates.values():
            gate.set()
def read(self,sid,eid):
    assert gates[sid].wait(50)
    # 让委派停在待补充资料，不调用模型。
    spec='展示可用场次' if sid!=4485 else '请核对 https://example.invalid/private-doc'
    return self._story_out(dict(id=sid,title='查看场次',spec=spec),'场次管理','',[])
ZentaoClient.login=lambda self:None
ZentaoClient.get_story=read
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`;
(async()=>{
  const user='qa_delegate', password='fixture_123';
  const proc=require('node:child_process').spawn(process.env.KASI_PYTHON||'python3',['-c',boot],{
    cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],
    env:{...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:user,KASIQA_TEST_PASSWORD:password}});
  let browser,page,origin;
  try{
    const stream=require('node:readline').createInterface({input:proc.stdout});
    const [port]=await once(stream,'line',{signal:AbortSignal.timeout(20000)});
    assert.ok(Number(port));
    origin='http://127.0.0.1:'+port;
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    page=await browser.newPage({viewport:{width:1440,height:950}});
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url());});
    page.setDefaultTimeout(10000);
    const login=await page.request.post(origin+'/api/auth/login',{data:{username:user,password}});
    assert.equal(login.status(),200);
    const token=(await login.json()).token, headers={Authorization:'Bearer '+token};
    await page.addInitScript(t=>{localStorage.setItem('tc_token',t);localStorage.setItem('kasi.uiStyle','ai');},token);
    const button=name=>page.getByRole('button',{name,exact:true});
    await page.goto(origin);
    const home=page.locator('.ai-native-home'), report=home.locator('.work-report');
    const entry=async (sid,goal)=>{
      const field=home.locator('textarea').first();
      await field.fill(goal || '用例编写 禅道号'+sid);
      await field.press('Enter');
      if(goal){
        const prompt=page.locator('.assign-story:visible');
        await prompt.getByLabel('禅道需求号或链接').fill(String(sid));
        await prompt.getByRole('button',{name:'下一步'}).click();
      }
      const req=page.waitForResponse(origin+'/api/zentao/story');
      await button('自己测试').click();
      const receipt=await req;
      if(goal)assert.equal(receipt.request().postDataJSON().note,goal);
      assert.equal(receipt.status(),202);
      const result=await receipt.json();
      if(result.status==='reading'){
        await page.locator('.ai-panel.embedded .employee-select').first().waitFor();
        await button('首页').click();
      }
      return result;
    };
    const goal='编写用例，重点验证退款';
    const a=await entry(4482), b=await entry(4483), c=await entry(4484,goal);
    assert.deepEqual([a.status,b.status,c.status],['reading','reading','queued']);
    const progress=report.locator('.nw-progress');
    await progress.getByText(/等待全局并发额度/).waitFor();
    await page.locator('.assign-story:visible').waitFor({state:'hidden'});
    await home.locator('textarea').first().fill('编写用例，覆盖退票');
    await home.locator('textarea').first().press('Enter');
    await page.locator('.assign-story:visible').getByLabel('禅道需求号或链接').fill('#4485');
    await page.locator('.assign-story:visible').getByRole('button',{name:'下一步'}).click();
    await button('交给数字员工').click();
    const req=page.waitForResponse(origin+'/api/zentao/delegate');
    await button('确认委派').click();
    const response=await req;
    assert.equal(response.request().postDataJSON().note,'编写用例，覆盖退票');
    const assigned=await response.json();
    assert.equal(assigned.status,'queued');
    await progress.getByText('排队中 2',{exact:true}).waitFor();
    await page.locator('.assign-story:visible').waitFor({state:'hidden'});
    await page.reload();
    await progress.getByText('排队中 2',{exact:true}).waitFor();
    if(process.env.KASI_SHOTS)await progress.screenshot({path:path.join(process.env.KASI_SHOTS,'isolated.png')});
    const turn=async sid=>{assert.equal((await page.request.post(origin+'/fixture/release?sid='+sid)).status(),200)};
    await turn(4483);
    await progress.getByText('排队中 1',{exact:true}).waitFor();
    const readJob=async receipt=>(await page.request.get(origin+'/api/jobs/'+receipt.job_id,{headers})).json();
    assert.equal((await readJob(c)).status,'reading');
    assert.equal((await readJob(b)).status,'tasks');
    await turn(4482);
    await progress.getByText(/小卡 0/).waitFor();
    assert.equal((await readJob(assigned)).status,'reading');
    await turn(4485);
    await turn(4484);
    await progress.waitFor({state:'hidden'});
    const more=report.getByRole('button',{name:/查看全部待办/});
    if(await more.count())await more.click();
    await report.locator('button').filter({hasText:'#4484 查看场次'}).click();
    await page.locator('.material-review textarea').waitFor();
    assert.equal(await page.locator('.material-review textarea').inputValue(),goal);
    assert.equal((await readJob(a)).status,'tasks');
    assert.deepEqual(errors,[]);
    console.log('PASS: isolated Chrome + actual HTTP/worker queue, refreshed while 2 active and 2 queued; personal and delegated auto-resume');
  } finally {
    if(page)await page.request.post(origin+'/fixture/release?sid=0',{timeout:1500}).catch(()=>{});
    if(browser)await browser.close();
    if(proc.exitCode===null){proc.kill();await once(proc,'exit');}
    fs.rmSync(tmp,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
