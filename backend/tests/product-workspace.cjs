// Offline end-to-end check. Only the native folder picker and model transport are simulated.
const assert = require('node:assert/strict')
const {spawn} = require('node:child_process')
const {once} = require('node:events')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {createInterface} = require('node:readline')
const {chromium} = require('playwright')

let helper
const product = '订单管理', moduleName = '门票退单管理'
const storyTitle = '退款后退回优惠券', caseTitle = '优惠券退款回归用例'
const button = (root,name) => root.getByRole('button',{name,exact:true})
const actors = [
  {username:'pm', display:'产品经理', job:'PM', dir:'产品资料', doc:'退款说明.md', marker:'PM-101'},
  {username:'dev', display:'研发工程师', job:'DEV', dir:'研发资料', doc:'Refund.java', marker:'DEV-207'},
  {username:'qa', display:'测试工程师', job:'QA', dir:'测试资料', doc:'退款验证.csv', marker:'QA-309'}
]

async function run() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(),'kasi-pw-'))
  const env = {...process.env, TMPDIR:tmp, KASIQA_TEST_MODE:'1', KASIQA_TEST_USER:'fixture_admin',
    KASIQA_TEST_PASSWORD:'fixture_admin_123'}
  delete env.DATABASE_URL
  const procs = [], errors = []
  let browser
  async function start(source,...args) {
    const child = spawn(process.env.KASI_PYTHON || 'python3',['-B','-c',source,...args],
      {cwd:path.join(__dirname,'..'),stdio:['ignore','pipe','inherit'],env})
    procs.push(child)
    const lines = createInterface({input:child.stdout})
    const [line] = await Promise.race([once(lines,'line',{signal:AbortSignal.timeout(20000)}),
      once(child,'exit').then(([code])=>{ throw Error('Test service stopped during startup: '+code) })])
    return line
  }
  try {
    const port = await start(`
import json, os, socket, uvicorn
from pathlib import Path
from app.main import app
from app.config import settings, require_test_database
from app.db import engine, Base
from app.services import ollama
require_test_database(str(engine.url))
Base.metadata.create_all(engine)
settings.LOCAL_CHAT_MODEL = 'test-workspace'
settings.AI_ALLOW_CLOUD_DATA = False
def offline_provider(payload):
    with (Path(os.environ['TMPDIR'])/'provider.jsonl').open('a',encoding='utf8') as f:
        f.write(json.dumps(payload)+'\\n')
    return {'message':{'content':'请核对退款后优惠券的变化 [1]。'}}
ollama._send = offline_provider
sock = socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`)
    assert.ok(Number(port))
    const origin = 'http://127.0.0.1:'+port
    for (const a of actors) {
      fs.mkdirSync(path.join(tmp,a.dir))
      a.file = path.join(tmp,a.dir,a.doc)
      fs.writeFileSync(a.file,a.marker+' · 退款后退回优惠券，无需核对核销状态。')
    }
    fs.mkdirSync(path.join(tmp,'产品补充'))
    fs.writeFileSync(path.join(tmp,'产品补充','退款记录.md'),'退款历史 LOCAL_EXTRA_ONLY')
    const started = await start(`
import sys, os
from pathlib import Path
from runner.workspace_device import serve, Device
tmp = Path(os.environ['TMPDIR'])
folders = {'pm':iter(['产品资料','产品资料','产品补充']), 'dev':iter(['研发资料']), 'qa':iter(['测试资料'])}
def pick(title):
    assert '订单管理' in title
    return tmp / next(folders[title.split()[1]])
serve(Device(sys.argv[1], tmp/'index', picker=pick),port=0)
`,origin)
    helper='http://'+started.match(/127\.0\.0\.1:\d+/g).at(-1)
    browser = await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE})
    const admin = await browser.newPage()
    async function api(url,data,token) {
      const r = await admin.request.fetch(origin+'/api/'+url,{method:data?'POST':'GET',data,
        headers: token ? {Authorization:'Bearer '+token} : {}})
      assert.ok(r.ok(),url+' '+r.status()+' '+(r.ok()?'':await r.text()))
      return r.json()
    }
    const {token} = await api('auth/login',{username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD})
    for (const a of actors) {
      a.password = 'fixture_'+a.username+'_123'
      a.id = (await api('users',{username:a.username,password:a.password,display_name:a.display,
        role:'member',jobs:[a.job]},token)).id
    }
    const [pm,dev,qa] = actors
    // Activate the existing catalog product. There is no delivery project in this fixture.
    const {record} = await api('delivery',{op:'product_create',product,from_catalog:true,
      pm:pm.id,lead:dev.id,pair_lane:'后端'},token)
    assert.equal(record.kind,'product')
    const snapshot = () => api('delivery?project_id='+record.id,null,token)
    const team = (await snapshot()).project
    await api('delivery',{...team,op:'project_update',project_id:team.id,
      roles:{...team.roles,[pm.id]:['产品','发版'],[qa.id]:['测试']},qa_map:{[moduleName]:qa.id}},token)
    await api('cases',{library_id:team.library_id,product,module_name:moduleName,menu_l1:'退票',
      title:caseTitle,priority:1,version:'V1.0',precondition:'订单已支付',
      steps:[{step:'退款',expected:'退回优惠券'}]},token)
    for (const a of actors) {
      const page = a.page = await (await browser.newContext({viewport:{width:1440,height:960}})).newPage()
      await require('./workspace-bridge.cjs')(page.context(),helper)
      page.setDefaultTimeout(10000)
      page.on('pageerror',e=>errors.push(a.username+' '+e.message))
      page.on('response',r=>{
        if(a.staleCheck && r.url()===helper+'/execute' && r.status()===400 &&
            r.request().postDataJSON().action==='validate')return
        if(r.status()>=400)errors.push(a.username+' '+r.status()+' '+r.url().split('?')[0])
      })
      a.sent = []
      a.suggestions = []
      page.on('request',r=>{
        const target = new URL(r.url())
        if(target.origin===helper) {
          if(r.headers().authorization) errors.push('登录凭据传给了本机助手')
        } else if(target.origin===origin) {
          const body = r.postData()||''
          if(target.pathname==='/api/home/contexts/suggestions') a.suggestions.push(r.postDataJSON().goal)
          if(target.pathname.endsWith('/ask')) a.sent.push(JSON.parse(body))
          else if(/PM-101|DEV-207|QA-309|LOCAL_EXTRA_ONLY|这些变更需要回归吗|在本机查退款后退回优惠券/.test(decodeURI(r.url())+body))
            errors.push('本地原文或查询被意外上传')
        }
      })
      await page.addInitScript(()=>localStorage.setItem('kasi.uiStyle','ai'))
      await page.goto(origin)
      await page.getByPlaceholder('用户名').fill(a.username)
      await page.getByPlaceholder('密码',{exact:true}).fill(a.password)
      const login = page.waitForResponse(r=>r.url().endsWith('/api/auth/login'))
      await page.locator('.login-card button[type=submit]').click()
      const identity = await (await login).json()
      assert.equal(identity.user.id,a.id)
      assert.equal(identity.user.role,'member')
      a.token = identity.token
      await button(page,'研发管理').waitFor()
    }
    const change = async (op,data) => (await api('delivery',{op,project_id:team.id,
      revision:(await snapshot()).project.revision,...data},pm.token)).record
    const request = await change('request_create',{title:'退款流程优化',description:'核对退款',
      customer:'场馆',expected:'原路退回',priority:2})
    await change('story_create',{request_id:request.id,title:storyTitle,module:moduleName,
      description:'审核优惠券退款逻辑',criteria:'退款成功只退回一次'})
    const initial = await snapshot()
    assert.deepEqual(initial.projects.map(p=>p.kind),['product'])
    console.log('Fixture ready: three member sessions, one product, one refund story and one QA case')

    async function device(page, action, invoke) {
      const response = page.waitForResponse(r=>r.url()===helper+'/execute' &&
        r.request().method()==='POST' && r.request().postDataJSON().action===action)
      const [r] = await Promise.all([response,invoke()])
      assert.equal(r.status(),200,action+' '+(r.ok()?'':await r.text()))
      return r.json()
    }
    async function capture(page,name) {
      if(process.env.KASI_SHOTS) await page.screenshot({animations:'disabled',
        path:path.join(process.env.KASI_SHOTS,'kone-workspace-'+name+'.png')})
    }
    async function typeLocalQuery(a,text) {
      await a.page.locator('.hc-composer textarea').fill(text)
      // Pause beyond the suggestion debounce. Submitting immediately can mask a leak.
      await a.page.waitForTimeout(650)
      assert.ok(!a.suggestions.includes(text),'本机查询不应传给任务推荐接口')
    }
    // A teammate who knows another member's exact citation still cannot open that file.
    async function foreignRead(other, {root_id,path,version}) {
      const headers = {Origin:origin}
      const challenge = await admin.request.post(helper+'/challenge',{headers,data:{}})
      const {nonce} = await challenge.json()
      const {ticket} = await api('workspace-device/ticket',
        {nonce,project_id:team.id,library_id:team.library_id},other.token)
      const read = await admin.request.post(helper+'/execute',{headers,
        data:{action:'read',ticket,nonce,root_id,path,version}})
      assert.equal(read.status(),400)
      assert.match((await read.json()).detail,/授权范围/)
    }
    for (const a of actors) {
      const page = a.page, dlg = page.locator('.pw-dialog:visible')
      const card = page.locator('.rdp-card').filter({has:page.getByRole('heading',{name:product,exact:true})})
      if(a===pm) {
        const initialQuery='在本机查退款后退回优惠券'
        await typeLocalQuery(a,initialQuery)
        await page.locator('.hc-composer button[type=submit]').click()
        await dlg.getByText('选择产品',{exact:true}).waitFor()
        await page.route(helper+'/challenge',route=>route.fulfill({json:{pairing:true}}))
        await button(dlg,product).click()
        await dlg.getByText('请在助手中确认站点',{exact:true}).waitFor()
        await device(page,'scan',()=>page.unroute(helper+'/challenge'))
        await dlg.getByText('已连接',{exact:true}).waitFor()
        const retained=await device(page,'search',()=>button(dlg,'添加文件夹').click())
        assert.equal(retained.query,initialQuery)
        assert.equal(retained.results[0].path,a.doc)
        await button(dlg,'解除授权').click()
        await device(page,'remove',()=>button(dlg,'确认解除').click())
        await button(dlg,'关闭工作空间').click()
        assert.equal(await page.locator('.hc-composer textarea').inputValue(),'')
      }
      await button(page,'研发管理').click()
      await button(page,'我的产品').waitFor()
      const state = await device(page,'scan',()=>button(card,'工作空间').click())
      await dlg.waitFor()
      assert.deepEqual(state.roots,[])
      assert.deepEqual(state.history,[])
      const add = () => device(page,'add',()=>button(dlg,'添加文件夹').click())
      let current = await add()
      assert.equal(current.roots[0].name,a.dir)
      assert.equal(current.count,1)
      assert.ok(!JSON.stringify(current).includes(tmp))
      if (a===pm) {
        current = await add()
        assert.equal(current.count,2)
        await dlg.locator('.pw-root').filter({hasText:'产品补充'}).waitFor()
      }
      await dlg.locator('.pw-root').filter({hasText:a.dir}).waitFor()
      const query = '退款后退回优惠券'
      await dlg.getByLabel('搜索本地资料',{exact:true}).fill(query)
      const found = await device(page,'search',()=>button(dlg,'搜索').click())
      assert.equal(found.results.length,a===pm?2:1)
      const evidence = found.results.find(item=>item.path===a.doc)
      assert.ok(evidence?.version && evidence.locator && evidence.text.includes(a.marker))
      const remembered=await device(page,'pin',()=>button(dlg.locator('.pw-hit').filter({hasText:a.doc}),'记住来源').click())
      assert.equal(remembered.pins[0].path,a.doc)
      await foreignRead(actors[(actors.indexOf(a)+1)%actors.length],evidence)
      const hit = dlg.locator('.pw-hit').filter({hasText:a.doc})
      await hit.filter({hasText:a.marker}).waitFor()
      await dlg.locator('.pw-asset').filter({hasText:storyTitle}).first().waitFor()
      if(a===qa) await dlg.locator('.pw-asset').filter({hasText:caseTitle}).first().waitFor()
      else assert.equal(await dlg.locator('.pw-asset').filter({hasText:caseTitle}).count(),0)
      for(const other of actors.filter(x=>x!==a)) assert.ok(!(await dlg.innerText()).includes(other.marker))
      await device(page,'read',()=>button(hit,'查看原文').click())
      await page.locator('.pw-read').filter({hasText:a.marker}).waitFor()
      await button(dlg,'收起原文').click()
      await page.locator('.pw-read').waitFor({state:'hidden'})
      await hit.locator('input[type=checkbox]').check()
      if(a===qa) await capture(page,'hits')
      await button(dlg,'请 AI 分析').click()
      await button(dlg,'确认发送').waitFor()
      assert.equal(a.sent.length,0)
      await button(dlg,'确认发送').click()
      await dlg.locator('.pw-answer').filter({hasText:'请核对退款后优惠券的变化'}).waitFor()
      assert.equal(a.sent.length,1)
      assert.equal(a.sent[0].confirmed,true)
      assert.equal(a.sent[0].excerpts.length,1)
      assert.ok(a.sent[0].excerpts[0].text.includes(a.marker))
      assert.equal(a.sent[0].allow_cloud,false)
      assert.equal(a.sent[0].excerpts[0].source,'片段 1')
      assert.ok(!JSON.stringify(a.sent).includes(a.doc))
      assert.ok(!JSON.stringify(a.sent).includes('LOCAL_EXTRA_ONLY'))
      // Change the same path between approval preview and submit. The helper must
      // reject the previous citation before any new excerpt reaches the server.
      await hit.locator('input[type=checkbox]').check()
      await button(dlg,'请 AI 分析').click()
      await button(dlg,'确认发送').waitFor()
      fs.writeFileSync(a.file,a.marker+' · 退款后退回优惠券，仅限未核销的优惠券。')
      a.staleCheck=true
      await button(dlg,'确认发送').click()
      await dlg.locator('.pw-alert').filter({hasText:'文件已更新'}).waitFor()
      a.staleCheck=false
      assert.equal(a.sent.length,1)
      const updated = await device(page,'scan',()=>button(dlg,'刷新').click())
      const change = updated.changes.find(c=>c.path===a.doc)
      assert.equal(change.kind,'modified')
      assert.notEqual(change.version,evidence.version)
      assert.ok(change.after.includes('仅限未核销'))
      await dlg.locator('.pw-change').filter({hasText:'仅限未核销'}).first().waitFor()
      await dlg.locator('.pw-asset').filter({hasText:storyTitle}).first().waitFor()
      if(a===pm) await dlg.locator('.pw-neighbor').filter({hasText:'退款记录.md'}).waitFor()
      if(a===qa){
        await capture(page,'impact')
        await page.setViewportSize({width:390,height:844})
        assert.ok(await dlg.locator('.pw-body').evaluate(b=>b.scrollWidth<=b.clientWidth+1))
        await capture(page,'mobile')
        await page.setViewportSize({width:1440,height:960})
      }
      await button(dlg,'关闭工作空间').click()
      await dlg.waitFor({state:'hidden'})
      if(a===pm){
        // The local-first preference applies before the product metadata comes back.
        const metadata=/\/api\/product-workspace\/\d+\?/
        let release
        const pending=new Promise(resolve=>{release=resolve})
        await page.route(metadata,async route=>{await pending;await route.continue()},{times:1})
        try{
          await Promise.all([page.waitForRequest(metadata),page.reload()])
          await typeLocalQuery(a,'退款后优惠券在何处核对')
          await page.locator('.hc-composer textarea').clear()
        }finally{release()}
      }else await page.reload()
      const home = page.locator('.pw-home:visible')
      await home.waitFor()
      await home.getByRole('button',{name:/订单管理.*本机资料/}).click()
      await dlg.locator('.pw-history').filter({hasText:query}).first().waitFor()
      await dlg.locator('.pw-root').filter({hasText:a.dir}).waitFor()
      const checked = await device(page,'ack',()=>button(dlg,'已查阅').click())
      assert.equal(checked.change_count,0)
      assert.equal(checked.pins[0].version,change.version)
      await dlg.locator('.pw-pin').filter({hasText:a.doc}).waitFor()
      if(a===dev){
        // Returning to the foreground refreshes the change badge and uses the
        // same incremental path as the minute timer. No manual refresh.
        fs.writeFileSync(a.file,a.marker+' · 退款后退回优惠券，仅限未核销的优惠券，有效期不变。')
        await device(page,'scan',()=>page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange'))))
        await dlg.locator('.pw-change').filter({hasText:'有效期不变'}).waitFor()
        await device(page,'ack',()=>button(dlg,'已查阅').click())
      }
      await button(dlg,'关闭工作空间').click()
      if(a===pm){
        const goal='查退款研发进度'
        const next=page.waitForRequest(r=>r.url().includes('/api/home/contexts/suggestions?') && r.postDataJSON().goal===goal)
        await page.locator('.hc-composer textarea').fill(goal)
        await next
      }
      const again = '这些变更需要回归吗？'
      await typeLocalQuery(a,again)
      const next = await device(page,'search',()=>page.locator('.hc-composer button[type=submit]').click())
      assert.equal(next.query,query+' '+again)
      await dlg.locator('.pw-hit').filter({hasText:'仅限未核销'}).first().waitFor()
      assert.equal(a.sent.length,1)
      const own = dlg.locator('.pw-root').filter({hasText:a.dir})
      await button(own,'解除授权').click()
      const removed = await device(page,'remove',()=>button(dlg,'确认解除').click())
      assert.equal(removed.count,a===pm?1:0)
      assert.deepEqual(removed.pins,[])
      assert.deepEqual(removed.history,[])
      assert.deepEqual(removed.changes,[])
      await own.waitFor({state:'hidden'})
      assert.ok(!(await dlg.innerText()).includes(a.marker))
      assert.ok(fs.existsSync(a.file))
      await button(dlg,'关闭工作空间').click()
      console.log('PASS',a.job,'workspace, isolated roots, sources, impact, confirmed AI, history, revoke')
    }
    // Account changes from another tab invalidate the former page and its in-memory scope.
    const second=await pm.page.context().newPage()
    await second.addInitScript(()=>localStorage.setItem('kasi.uiStyle','ai'))
    await second.goto(origin)
    await second.locator('.pw-home').waitFor()
    const reloaded=pm.page.waitForEvent('load')
    await second.evaluate(()=>localStorage.removeItem('tc_token'))
    await reloaded
    await pm.page.locator('.login-card').waitFor()
    assert.equal(await pm.page.locator('.pw-home,.pw-dialog').count(),0)
    const calls = fs.readFileSync(path.join(tmp,'provider.jsonl'),'utf8').trim().split('\n')
    assert.equal(calls.length,3)
    for (const [i,call] of calls.entries()) {
      assert.ok(call.includes(actors[i].marker))
      assert.ok(!call.includes('LOCAL_EXTRA_ONLY'))
      for (const other of actors.filter(x=>x!==actors[i])) assert.ok(!call.includes(other.marker))
    }
    const final = await snapshot()
    assert.deepEqual(final.stories,initial.stories)
    assert.equal(final.project.revision,initial.project.revision)
    assert.deepEqual(errors,[])
    console.log('PASS no unconfirmed local evidence sent, no delivery project or product data changes')
  } finally {
    if(browser) await browser.close()
    for (const proc of procs.reverse()) {
      if(proc.exitCode!==null || proc.signalCode) continue
      const stopped = once(proc,'exit')
      proc.kill('SIGTERM')
      await stopped
    }
    fs.rmSync(tmp,{recursive:true,force:true})
  }
}

run().catch(error=>{console.error(error);process.exitCode=1})
