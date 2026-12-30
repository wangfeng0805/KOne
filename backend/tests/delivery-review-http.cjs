// End-to-end delivery review and QA handoff. All data is generated in a test-only DB.
// KASI_PYTHON="$PWD/.venv/bin/python" node backend/tests/delivery-review-http.cjs
const assert = require('node:assert/strict')
const {spawn} = require('node:child_process')
const {once} = require('node:events')
const {createInterface} = require('node:readline')
const {mkdtempSync,rmSync} = require('node:fs')
const path = require('node:path')
const {chromium} = require('playwright')

async function main() {
  const tmp = mkdtempSync(path.join(require('node:os').tmpdir(),'kone-review-'))
  const env={...process.env,TMPDIR:tmp,KASIQA_TEST_MODE:'1',KASIQA_TEST_USER:'review_fixture',KASIQA_TEST_PASSWORD:'fixture_only_123'}
  delete env.DATABASE_URL
  const server=spawn(process.env.KASI_PYTHON || 'python3',['-B','-c',`
import base64, json, socket, sys, uvicorn
from contextlib import nullcontext
from types import SimpleNamespace
def isolated(event, args):
    if event == 'socket.connect' and isinstance(args[1], tuple):
        raise AssertionError('unexpected outbound request')
sys.addaudithook(isolated)
from app.config import require_test_database
from app.db import engine
require_test_database(str(engine.url))
from app.main import app
from app.services import external_docs, prd_precheck_engine

# Only replace the model boundary. Exercise actual evidence retrieval, revision checks and rendering.
def complete(client, key, *, messages, **kwargs):
    assert key == 'product.review'
    inputs=json.loads(messages[1]['content'])
    if not inputs['rules']:
        raise RuntimeError('offline fixture')
    assert '退款期限改为14天' in inputs['documents'][0]['text']
    assert '退款期限为7天' in inputs['rules'][0]['text']
    finding=dict(category='规则冲突', level='高', title='退款期限不同', detail='新稿延长了退款期限。',
                 suggestion='确认新期限和生效日期。', document=1, quote='退款期限改为14天',
                 rule=1, rule_quote='退款期限为7天')
    message=SimpleNamespace(content=json.dumps(dict(findings=[finding])))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])
prd_precheck_engine.llm=SimpleNamespace(chat_client=object)
prd_precheck_engine.gateway=SimpleNamespace(track=nullcontext, complete=complete)

def figma(url):
    return dict(title='退款确认画框', file_key='RefundExample', node_id='7:3',
                version='V2', source_url=url, fetched_at='2026-01-02T14:00:00+00:00',
                image=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='))
external_docs.fetch_figma=figma
external_docs.ocr_image_bytes=lambda data: '退款确认按钮显示累计金额。'
sock=socket.socket()
sock.bind(('127.0.0.1',0))
print(sock.getsockname()[1],flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning')).run(sockets=[sock])
`],{cwd:path.join(__dirname,'..'),env,stdio:['ignore','pipe','inherit']})
  let browser
  try {
    const [port]=await once(createInterface({input:server.stdout}),'line',{signal:AbortSignal.timeout(20000)})
    assert.ok(Number(port))
    const origin='http://127.0.0.1:'+port
    browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE})
    const page=await browser.newPage({viewport:{width:1440,height:920}})
    const errors=[]
    page.setDefaultTimeout(7000)
    page.on('pageerror',e=>errors.push(e.message))
    page.on('response',r=>{ if(r.status()>=400)errors.push(r.status()+' '+new URL(r.url()).pathname) })
    await page.route('**/*',route=>new URL(route.request().url()).origin===origin ? route.continue() : route.abort())
    const headers={}
    async function api(url,data,method=data?'POST':'GET') {
      const response=await page.request.fetch(origin+'/api/'+url,{headers,method,data})
      const output=await response.json()
      assert.ok(response.ok(),url+' '+(output.detail || response.status()))
      return output
    }
    const {token,user}=await api('auth/login',{username:env.KASIQA_TEST_USER,password:env.KASIQA_TEST_PASSWORD})
    headers.Authorization='Bearer '+token
    const product='示例退款产品'
    const {record:project}=await api('delivery',{op:'product_create',product,pm:user.id,lead:user.id,library_id:1})
    const module=project.modules[0]
    const create=async (op,fields)=>{
      const {project:{revision}}=await api('delivery?project_id='+project.id)
      return (await api('delivery',{op,project_id:project.id,revision,...fields})).record
    }
    const request=await create('request_create',{title:'退款',description:'退款入口',customer:'客户',expected:'退还订单款项',priority:2})
    const story=await create('story_create',{request_id:request.id,title:'查看退款记录',description:'查询已退金额和交易状态',criteria:'金额精确到分',module})
    const base='enterprise/features'
    const feature=await api(base,{product,module_name:module,name:'退款明细说明',library_id:1})
    const featurePath=base+'/'+feature.id
    const image=await api(featurePath+'/figma',{url:'https://www.figma.com/design/RefundExample?node-id=7-3'})
    const body='退款详情只计入成功流水，每笔流水仅统计一次。\n![退款确认画框]('+image.url+')'
    const revision=await api(featurePath,{current_prd:body,expected_updated_at:feature.updated_at},'PUT')
    const saved=(await api(featurePath+'/revisions')).items[0]
    await api(featurePath,{current_prd:'后续版本，不应纳入本轮。退款期限为7天。',expected_updated_at:revision.updated_at},'PUT')
    await page.addInitScript(token=>localStorage.setItem('tc_token',token),token)
    await page.goto(origin)
    const button=(name,locator=page)=>locator.getByRole('button',{name,exact:true})
    const dialog=page.locator('.rdw-dialog:visible')
    async function enter(){
      await button('研发管理').first().click()
      await button('进入产品').click()
      await button('研发需求',page.locator('.rd-nav')).click()
    }
    async function send() {
      const posted=page.waitForResponse(r=>r.request().method()==='POST' && r.url()===origin+'/api/delivery')
      await dialog.locator('button[type=submit]').click()
      const response=await posted
      const result=await response.json()
      assert.equal(response.status(),200,result.detail)
      await dialog.waitFor({state:'hidden'})
      return result.record
    }
    await enter()
    await button('提交产品评审').click()
    await button('关联 PRD 评审版本',dialog).click()
    await dialog.getByLabel('PRD 文档',{exact:true}).selectOption(String(feature.id))
    await dialog.getByLabel('评审版本',{exact:true}).selectOption(String(saved.id))
    await button('添加版本',dialog).click()
    await button('查看正文',dialog).click()
    await dialog.getByText(/退款详情只计入成功流水/).waitFor()
    await button('查看快照',dialog).click()
    await dialog.getByRole('img',{name:'退款确认画框'}).waitFor()
    const checked=page.waitForResponse(r=>r.url()===origin+'/api/delivery/review-precheck')
    await button('AI 预检',dialog).click()
    const precheck=await checked
    const report=await precheck.json()
    assert.ok(precheck.ok(),report.detail)
    assert.ok(report.token)
    assert.equal(report.mode,'local')
    assert.equal(report.rule_count,0)
    assert.equal(precheck.request().postDataJSON().prd_revisions[0].revision_id,saved.id)
    await button('重新预检',dialog).waitFor()
    assert.equal((await api('delivery?project_id='+project.id)).stories[0].status,'草稿')
    const submitRequest=page.waitForRequest(r=>r.method()==='POST' && r.url()===origin+'/api/delivery')
    const submitted=await send()
    assert.equal((await submitRequest).postDataJSON().precheck_token,report.token)
    assert.equal(submitted.review_round_id,1)
    for(const [action,label,note] of [['产品评审','评审意见','按指定版本验证'],['技术设计','技术设计方案','金额使用分，按交易号去重'],['技术评审','评审意见','已核对金额精度']]) {
      await button(action).click()
      await dialog.getByText('与现行 PRD 不同').waitFor()
      if(action==='技术评审'){
        await button('对比生效版',dialog).click()
        await dialog.getByText('正文一致',{exact:true}).waitFor()
      }
      if(action==='产品评审')assert.match(await dialog.innerText(),/确认通过.*锁定.*AI 知识库/)
      else await dialog.getByText('AI 知识库生效中').waitFor()
      await dialog.getByLabel(label).fill(note)
      await send()
      if(action==='产品评审'){
        await page.getByText('产品评审已通过，PRD 已同步到 AI 知识库').waitFor()
        const approved=await api(featurePath)
        assert.equal(approved.review_publication.revision_id,saved.id)
        assert.equal(approved.review_publication.status,'current')
        assert.match(approved.current_prd,/后续版本/)
      }
    }
    const query='?project_id='+project.id+'&story_id='+story.id
    const round=(await api('delivery/reviews'+query)).items[0]
    assert.equal(round.status,'已通过')
    assert.equal(round.documents[0].revision_id,saved.id)
    assert.equal(round.documents[0].designs[0].node_id,'7:3')
    assert.equal(round.design,'金额使用分，按交易号去重')
    console.log('PASS isolated HTTP review, historical PRD and Figma snapshot')
    const delegate=page.waitForResponse(r=>r.url()===origin+'/api/delivery/delegate' && r.request().method()==='POST')
    await button('委派小卡分析测试点并生成覆盖矩阵').click()
    const response=await delegate
    const delegated=await response.json()
    assert.ok(response.ok(),delegated.detail)
    assert.ok(delegated.job_id)
    const card=page.locator('.ai-panel .cr-review:visible')
    await card.getByText(/生成前测试范围审核 · [1-9]\d* 项/).waitFor({timeout:20000})
    const job=await api('jobs/'+delegated.job_id)
    assert.equal(job.status,'coverage')
    const matrix=job.messages.flatMap(m=>m.cards || []).find(c=>c.type==='coverage')
    assert.ok(matrix?.items.length)
    for (const evidence of ['研发需求','只计入成功流水','退款确认按钮','按交易号去重']) {
      assert.ok(JSON.stringify(matrix.items).includes(evidence),evidence)
    }
    assert.ok(!JSON.stringify(job).includes('后续版本，不应纳入本轮'))
    const table = card.getByRole('table',{name:'本轮测试覆盖矩阵'})
    await table.waitFor({timeout:3000})
    const visual = matrix.items.find(p=>p.source.startsWith('Figma'))
    assert.equal(visual.action,'待确认')
    const row = table.getByRole('row').filter({hasText:visual.id})
    assert.match(await row.innerText(),/待确认/)
    await row.getByRole('button',{name:'定位测试点 '+visual.id}).click()
    await card.locator('.cr-row[data-point="'+visual.id+'"]:focus').waitFor({timeout:3000})
    await page.setViewportSize({width:390,height:844})
    assert.ok(await table.evaluate(t=>t.parentElement.getBoundingClientRect().width<=390))
    await page.setViewportSize({width:1440,height:950})
    await enter()
    await button('详情').click()
    const drawer=page.locator('.rd-drawer:visible')
    await button('打开小卡任务',drawer).click()
    await card.waitFor()
    assert.equal((await api('delivery/delegate'+query+'&round_id=1')).job_id,delegated.job_id)
    assert.deepEqual(errors,[])
    console.log('PASS one-click delegation, matrix navigation and re-opening the same coverage review')
    const preview=await api('jobs/'+delegated.job_id+'/deletion')
    await api('jobs/'+delegated.job_id,{version:preview.version},'DELETE')
    assert.equal((await api('delivery/delegate'+query+'&round_id=1')).job_id,null)
    const next=await api('delivery/delegate',{project_id:project.id,story_id:story.id,round_id:1})
    assert.ok(next.job_id && next.job_id!==delegated.job_id)
    console.log('PASS renewed delegation after removing a fixture conversation')

    const newer=(await api(featurePath+'/revisions')).items[0]
    await create('story_edit',{id:story.id,module,title:story.title,description:story.description,criteria:story.criteria,note:'补充规则'})
    await page.goto(origin)
    await enter()
    await button('提交产品评审').click()
    await button('关联 PRD 评审版本',dialog).click()
    await dialog.getByLabel('PRD 文档',{exact:true}).selectOption(String(feature.id))
    await dialog.getByLabel('评审版本',{exact:true}).selectOption(String(newer.id))
    await button('添加版本',dialog).click()
    async function compareVersion(round) {
      const [response]=await Promise.all([
        page.waitForResponse(r=>r.url().includes('/api/delivery/review-diff?')),
        button('对比生效版',dialog).click()
      ])
      assert.ok(response.ok())
      const params=new URL(response.url()).searchParams
      assert.equal(params.get('round_id'),round)
      assert.equal(params.get('story_id'),round ? String(story.id) : null)
      const diff=dialog.locator('.rdr-diff')
      await diff.getByText(/退款期限为7天/).waitFor()
      assert.match(await diff.innerText(),/退款详情只计入成功流水/)
      assert.match(await diff.locator('.rdr-change').first().textContent(),/移除 Figma\s*退款确认画框/)
      assert.equal(await diff.locator('img, a').count(),0)
      await button('收起对比',dialog).click()
      assert.equal(await diff.count(),0)
    }
    await compareVersion(null)
    await button('跳过预检',dialog).click()
    const submission=await send()
    await button('产品评审').click()
    await page.setViewportSize({width:390,height:844})
    await compareVersion(String(submission.review_round_id))
    await page.setViewportSize({width:1440,height:950})
    console.log('PASS comparing selected and pinned PRD changes and Figma references to the published revision')
    await dialog.getByLabel('评审意见').fill('新版本核对通过')
    await send()
    await button('详情').click()
    await drawer.getByText(/历次评审/).click()
    await drawer.getByText('AI 知识库生效中').waitFor()
    await drawer.getByText('AI 知识库已归档').waitFor()
    const oldRound=drawer.locator('.rdr-round').filter({hasText:'AI 知识库已归档'})
    await button('对比生效版',oldRound).click()
    await oldRound.getByText('所选版本早于当前生效版。').waitFor()
    assert.match(await oldRound.locator('.rdr-diff .after').first().innerText(),/新增 Figma/)
    await page.keyboard.press('Escape')
    const {promoted_source:source,updated_at}=await api(featurePath)
    const draft='尚未送审的草稿，退款期限改为14天。'
    await api(featurePath,{current_prd:draft,expected_updated_at:updated_at},'PUT')
    await api('enterprise/sources/'+source.id+'/revoke',{library_id:1,revision:source.revision})
    const lookup=async ()=>(await api('enterprise/search',{library_id:1,product,module,query:'后续版本'})).items
    assert.deepEqual(await lookup(),[])
    await page.locator('.workspace-nav').getByText('企业知识中心',{exact:true}).click()
    if(await page.getByRole('dialog',{name:'产品知识问答'}).isVisible()) await page.keyboard.press('Escape');
    await page.getByLabel('筛选产品或模块').fill(product)
    await page.locator('.ft-mod-btn').getByText(module,{exact:true}).click()
    await button('查看 / 编辑现行 PRD').click()
    await page.locator('.fw-title-row').getByText('AI 知识库已撤回 · R'+newer.id).waitFor()
    await button('恢复评审版授权').click()
    const auth=page.getByRole('dialog',{name:'恢复评审版授权'})
    await auth.getByText('确认恢复团队共享并允许小卡引用该评审版').click()
    await button('确认恢复授权',auth).click()
    await page.locator('.fw-title-row').getByText('AI 知识库生效中 · R'+newer.id).waitFor()
    const restored=await api(featurePath)
    assert.equal(restored.current_prd,draft)
    assert.ok(restored.promoted_source.allow_ai && !restored.promoted_source.allow_product)
    const evidence=(await lookup()).map(hit=>hit.text).join('\n')
    assert.match(evidence,/后续版本/)
    assert.doesNotMatch(evidence,/尚未送审|只计入成功流水/)
    await button('AI 预检').click()
    const checkDialog=page.getByRole('dialog',{name:'PRD 预检'})
    const editorCheck=page.waitForResponse(r=>r.url()===origin+'/api/'+featurePath+'/precheck')
    await button('开始预检',checkDialog).click()
    const checkedDraft=await editorCheck
    assert.ok(checkedDraft.ok(),await checkedDraft.text())
    await button('重新预检',checkDialog).waitFor()
    assert.equal((await checkedDraft.json()).mode,'ai')
    for(const phrase of ['规则冲突','退款期限改为14天','退款期限为7天','确认新期限和生效日期','R'+restored.promoted_source.revision]){
      assert.ok((await checkDialog.innerText()).includes(phrase),phrase)
    }
    assert.equal((await api(featurePath)).updated_at,restored.updated_at)
    assert.equal((await lookup()).map(hit=>hit.text).join('\n'),evidence)
    await button('返回编辑',checkDialog).click()
    console.log('PASS explicit precheck of a pinned revision and read-only editor check')
    await button('版本历史').click()
    const history=page.locator('.pd-history')
    await history.getByRole('button',{name:new RegExp('R'+newer.id+'.*AI 知识库生效中')}).waitFor()
    await history.getByRole('button',{name:new RegExp('R'+saved.id+'.*AI 知识库已归档')}).click()
    await history.locator('.pd-hist-preview').getByText(/退款详情只计入成功流水/).waitFor()
    assert.deepEqual(errors,[])
    console.log('PASS reviewed PRD publication, replacement, archive preview and authorization recovery')
  } finally {
    if(browser)await browser.close()
    server.kill('SIGTERM')
    if(server.exitCode===null)await Promise.race([once(server,'exit'),new Promise(r=>setTimeout(r,1800))])
    rmSync(tmp,{recursive:true,force:true})
  }
}
main().catch(e=>{console.error(e);process.exitCode=1})
