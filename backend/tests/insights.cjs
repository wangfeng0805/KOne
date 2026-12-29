// Real UI and API, synthetic project and decision matrix in an isolated temporary database.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const assert=require('node:assert/strict');
const path=require('node:path');

(async()=>{
  const cwd=path.resolve(__dirname,'..');
  const env={...process.env,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'admin',KASIQA_TEST_PASSWORD:'insights-fixture'};
  delete env.DATABASE_URL;
  const proc=spawn(process.env.KASI_PYTHON||path.join(cwd,'../.venv/bin/python'),['-B','-c',`
import sys,uvicorn
sys.path.insert(0,'tests')
from test_delivery import Project
from test_group_decisions import groups_task
from fastapi.testclient import TestClient
from app.main import app
from app.config import require_test_database
from app.db import engine
require_test_database(str(engine.url))
with TestClient(app,client=('127.0.0.1',50000)) as c:
    token=c.post('/api/auth/login',json=dict(username='admin',password='insights-fixture')).json()['token']
    c.headers['Authorization']='Bearer '+token
    Project(c,'refund').ready()
    Project(c,'ticket')
    groups_task()
uvicorn.run(app,host='127.0.0.1',port=0)
`],{cwd,env});
  let page,browser;
  try{
    const origin=await new Promise((resolve,reject)=>{
      proc.on('exit',code=>reject(Error('Fixture exited '+code)));
      proc.stderr.on('data',chunk=>{
        const started=chunk.toString().match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
        if(started)resolve(started[1]);else process.stderr.write(chunk);
      });
    });
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
    page=await browser.newPage({viewport:{width:1440,height:960}});
    page.setDefaultTimeout(6000);
    const errors=[];
    page.on('console',m=>{if(m.type()==='error'){console.error(m.text().slice(0,340));errors.push(m.text().slice(0,125))}});
    page.on('pageerror',e=>{console.error(e.stack);errors.push(e.message)});
    page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())});
    await page.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
    const nav=name=>page.locator('.workspace-nav').getByText(name,{exact:true}).click();
    const button=(name,area=page)=>area.getByRole('button',{name,exact:true});
    const visible=async (selector,txt)=>page.locator(selector).getByText(txt,{exact:false}).first().waitFor();
    const shots=async name=>{if(process.env.KASI_SHOTS)await page.screenshot({path:path.join(process.env.KASI_SHOTS,name+'.png')})};
    await page.goto(origin);
    await page.getByPlaceholder('用户名').fill('admin');
    await page.getByPlaceholder('密码',{exact:true}).fill('insights-fixture');
    await page.getByPlaceholder('密码',{exact:true}).press('Enter');
    const requirements=page.getByRole('navigation',{name:'需求中心菜单'});
    const management=page.getByRole('navigation',{name:'平台管理菜单'});
    const cockpit=async()=>{
      await nav('需求中心');
      await button('研发决策驾驶舱',requirements).click();
      await visible('.ki','V1.0');
    };
    await cockpit();
    await shots('cockpit');
    const filter=page.getByLabel('团队筛选');
    await filter.selectOption({index:2});
    await visible('.ki','暂无匹配');
    await filter.selectOption({index:1});
    await page.locator('.ki .ki-item summary').first().click();
    await page.locator('.ki-reason button').first().click();
    await visible('.sp-body','有效依据');
    await button('关闭需求全景').click();
    await button('发布风险评估 →').click();
    await visible('.rd-panel h3','V1.0');
    await cockpit();
    await page.locator('.ki-split section').last().getByRole('button').first().click();
    await button('归并澄清').click();
    await visible('.ki-answer','只勾选');
    await page.locator('.ki-members input').nth(0).check();
    await page.locator('.ki-members input').nth(1).check();
    await page.getByLabel('共同澄清结果及依据').fill('同车牌只允许单账号发起，见确认单 A9');
    await shots('clarification');
    await button('应用并重新匹配').click();
    await visible('.ki-group','已归并 1 次');
    await nav('需求中心');
    await button('AI 效能评估',requirements).click();
    assert.equal(await button('AI 效能评估',requirements).getAttribute('aria-current'),'page');
    await visible('.ki','实际业务记录');
    await page.getByLabel('统计周期').selectOption('7');
    await visible('.ki','1 次 · 2 项');
    await shots('efficiency');
    const sample=page.locator('.ki-sample');
    await sample.getByLabel('评测名称').fill('退款规则 V2');
    for(const [name,kind] of [['标注规则','rules'],['当前矩阵','after'],['基线矩阵','before']]){
      await sample.getByLabel(name).setInputFiles(path.join(cwd,'../docs/qa/examples/refund-'+kind+'.json'));
    }
    await button('开始评测').click();
    await visible('.ki','未发现回退');
    await nav('平台管理');
    await button('AI 效能评估',management).click();
    assert.equal(await button('AI 效能评估',management).getAttribute('aria-current'),'page');
    await page.locator('.ki-sample summary').filter({hasText:'最近评测'}).click();
    await visible('.ki-sample','退款规则 V2');
    assert.deepEqual(errors,[]);
    console.log('PASS: cockpit, evidence, risk, delegated job, group clarification, period comparison, evaluation and persisted history');
  }catch(e){
    if(page)console.error((await page.locator('body').innerText()).slice(0,900));
    throw e;
  }finally{
    await browser?.close();
    proc.kill();
  }
})().catch(e=>{console.error(e);process.exitCode=1});
