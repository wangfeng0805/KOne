// Exercise the review card with local assets and simulated progress updates.
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '../../frontend');

(async()=>{
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page = await browser.newPage({viewport:{width:390,height:840}});
    const errors = [];
    page.on('pageerror', error=>errors.push(error.message));
    page.setDefaultTimeout(2500);
    await page.setContent('<!doctype html><div id="app" style="height:100vh;overflow:auto"></div>');
    for (const file of ['vendor/index.css','app.css','job-process.css','matrix.css'])
      await page.addStyleTag({path:path.join(root,file)});
    for (const file of ['vendor/vue.global.prod.js','vendor/index.full.min.js','job-process.js','matrix.js'])
      await page.addScriptTag({path:path.join(root,file)});
    await page.evaluate(()=>{
      window.actions = [];
      const card = {items:[{id:'T1',point:'上传文件',selected:true,action:'新增'}],
        cursor:1,total_parts:4,parts:[{title:'示例片段',status:'待分析'}]};
      window.view = Vue.createApp({
        components:{CoverageReview},
        data:()=>({card,busy:false}),
        methods:{
          refresh(target, more){ actions.push([target === this.card,more]); },
          pause(target){ actions.push([target === this.card,'pause']); }
        },
        template:'<coverage-review :card="card" :busy="busy" :label="r=>r.action" @refresh="refresh" @pause="pause" />'
      }).use(ElementPlus).mount('#app');
    });
    const button = name=>page.getByRole('button',{name,exact:true});
    const update = patch=>page.evaluate(patch=>Object.assign(view.card,patch),patch);
    const panel = page.locator('.cr-analysis');
    const progress = panel.getByRole('progressbar',{name:'分析进度'});
    const stats = {calls:4,input_tokens:2350,output_tokens:253,unknown_usage:1,partial_history:true,batches:2};

    // Old cards may have partial results without a usage record.
    assert.equal(await button('自动分批分析').count(),1);
    assert.doesNotMatch(await panel.innerText(),/模型调用\s*0/);
    await update({analysis:{status:'idle',calls:1,batches:1,unknown_usage:1,input_tokens:0,output_tokens:0}});
    assert.match(await panel.innerText(),/Token\s*—/);
    assert.doesNotMatch(await panel.innerText(),/输入\s*0/);
    await button('自动分批分析').click();
    await update({cursor:2,point_count:182,analysis:{...stats,status:'running'}});
    await update({batch_current:[{id:'active',kind:'model',status:'running',label:'测试点提取'}]});
    const timeline = panel.locator('.jp-timeline');
    assert.match(await timeline.innerText(),/测试点提取/);
    await timeline.getByRole('button').click();
    await update({batch_current:[{id:'active',kind:'model',status:'ok',label:'测试点提取'}]});
    assert.equal(await timeline.getByRole('button').getAttribute('aria-expanded'),'false');
    assert.equal(await progress.evaluate(el=>el.position),0.5);
    assert.match(await panel.innerText(),/50%/);
    assert.match(await panel.innerText(),/模型调用\s*4\s*次/);
    assert.match(await panel.innerText(),/Token\s*2,603/);
    assert.match(await panel.innerText(),/输入\s*2,350.*输出\s*253/);
    assert.match(await panel.innerText(),/部分历史批次缺少记录/);
    assert.doesNotMatch(await panel.innerText(),/2 批/);
    assert.match(await panel.innerText(),/182 个测试点/);
    assert.match(await panel.innerText(),/1 次调用未返回/);
    assert.equal(await page.locator('.cr-row, .cr-submit, .cr-pending, .cr-source, input:enabled').count(),0);
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await button('暂停分析').click();
    await update({analysis:{...stats,status:'pausing'}});
    assert.ok(await button('正在暂停').isDisabled());
    assert.equal(await page.locator('.cr-submit').count(),0);

    const required=page.getByRole('region',{name:'必测要求'});
    const unread='请先完成该段资料分析';
    await update({cursor:3,analysis:{...stats,status:'paused',error:'模拟服务重启，已保存进度'},
      required_coverage:{total:3,covered:2,missing:[{id:'unread',text:'未读条款',part_index:3,blocked:unread}]}});
    assert.ok((await required.innerText()).includes(unread));
    assert.equal(await button('补录此条').count(),0);
    assert.ok(await button('继续分析').isEnabled());
    await update({batch_process:[{id:'saved',kind:'result',status:'ok',label:'本批提取完成'}]});
    await timeline.getByRole('button').click();
    assert.match(await timeline.innerText(),/本批提取完成/);
    await timeline.getByRole('button').click();
    assert.equal(await progress.evaluate(el=>el.position),0.75);
    assert.match(await panel.innerText(),/模拟服务重启/);
    assert.ok(await page.locator('.cr-pending input').isEnabled());
    await page.evaluate(()=>{ view.busy=true; });
    assert.ok(await button('继续分析').isDisabled());
    await page.evaluate(()=>{ view.busy=false; });
    await button('继续分析').click();
    await update({required_coverage:null,analysis:{...stats,status:'failed',error:'模拟接口超时'}});
    assert.match(await panel.innerText(),/模拟接口超时/);
    await button('重试分析').click();
    await update({cursor:4,analysis:{...stats,status:'completed'}});
    assert.equal(await progress.evaluate(el=>el.position),1);
    assert.equal(await panel.getByRole('button').count(),1);
    assert.equal(await timeline.getByRole('button').getAttribute('aria-expanded'),'false');
    assert.ok(await page.locator('.cr-submit button').isEnabled());
    await button('保存并重新匹配').click();
    assert.deepEqual(await page.evaluate(()=>actions),
      [[true,true],[true,'pause'],[true,true],[true,true],[true,false]]);
    // A changed source invalidates even an apparently complete previous verdict.
    await update({required_coverage:{stale:true,missing:[]}});
    assert.equal(await page.locator('.cr-submit button:enabled').count(),0);
    assert.match(await required.innerText(),/验收资料已变化，请重新读取资料并核对范围/);
    assert.equal(await button('补录此条').count(),0);
    assert.equal(await button('补录测试点').count(),0);
    const blocked='单条验收要求超过 2000 字，请拆成独立条款后重新读取资料';
    await update({required_coverage:{total:1,covered:0,missing:[{id:'long',text:'长条款',part_index:0,blocked}]}});
    assert.ok((await required.innerText()).includes(blocked));
    assert.ok((await page.locator('.cr-reason').innerText()).includes(blocked));
    assert.equal(await button('补录此条').count(),0);
    assert.ok(await page.locator('.cr-submit button').isDisabled());
    await update({required_coverage:null});
    assert.ok(await page.locator('.cr-submit button').isEnabled());
    await update({_submitted:true,cursor:3,analysis:{...stats,status:'paused'}});
    assert.equal(await panel.getByRole('button').count(),1);
    assert.equal(await timeline.getByRole('button').getAttribute('aria-expanded'),'false');
    assert.equal(await page.locator('input:enabled,textarea:enabled,.cr-submit').count(),0);
    await update({_submitted:false,example:true});
    assert.equal(await panel.count(),0);
    assert.equal(await page.locator('input:enabled,textarea:enabled,.cr-submit').count(),0);

    // Pagination bounds rendering, not review scope. Two groups span multiple pages.
    const items = Array.from({length:1001},(_,i)=>({
      id:'T'+(i+1),point:'文件校验'+(i+1),selected:true,action:i<81?'新增':'补充'
    }));
    await update({example:false,items,cursor:4,analysis:{...stats,status:'completed'}});
    const rows = page.locator('.cr-row');
    const pager = page.locator('.cr-pages').first();
    const next = ()=>pager.locator('.btn-next').click();
    const first = ()=>rows.first().getAttribute('data-point');
    const last = ()=>rows.last().getAttribute('data-point');
    assert.equal(await rows.count(),40);
    assert.ok(await pager.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await next();
    assert.equal(await first(),'T41');
    await button('新增 81').click();
    assert.equal(await first(),'T1');
    await button('批量操作').click();
    await page.getByLabel('全选本组').check();
    assert.match(await page.locator('.cr-end').innerText(),/全部页.*81\/81/);
    await next();
    assert.ok(await page.getByLabel('批量选择 T41',{exact:true}).isChecked());
    await button('取消勾选').click();
    assert.equal(await page.evaluate(()=>view.card.items.filter(r=>!r.selected).length),81);
    assert.equal(await page.locator('.cr-submit button').innerText(),'确认测试范围并生成用例（920）');
    await next();
    assert.equal(await first(),'T81');
    await rows.first().locator('.el-select').first().click();
    await page.getByRole('option',{name:'补充',exact:true}).click();
    assert.equal(await first(),'T41','clamp after filtering away the last row on a page');
    await button('补录测试点').click();
    assert.match(await first(),/^new-/);
    await rows.first().locator('summary').last().click();
    await button('取消补录').click();
    assert.equal(await last(),'T40');
    await rows.last().locator('summary').last().click();
    await button('拆分出一项').click();
    assert.match(await first(),/^new-/,'split across page boundary');
    await rows.first().locator('summary').last().click();
    await button('取消补录').click();
    await rows.first().locator('summary').last().click();
    await rows.first().getByText('合并至其他测试点',{exact:true}).click();
    const merge = rows.first().getByRole('combobox',{name:'合并至其他测试点'});
    await merge.fill('T999');
    await page.getByText('T999 文件校验999',{exact:true}).click();
    assert.equal(await first(),'T961');
    assert.equal(await page.locator('[data-point="T999"] textarea').inputValue(),'文件校验999，文件校验41');
    await button('新增 79').click();
    await page.locator('.cr-submit button').hover({force:true});
    await page.locator('.cr-explanation:visible').getByRole('button',{name:/T999/}).click();
    assert.equal(await first(),'T961');
    assert.equal(await page.evaluate(()=>document.activeElement.dataset.point),'T999');
    await update({cursor:3,analysis:{...stats,status:'paused'}});
    assert.equal(await first(),'T1');
    assert.deepEqual(errors,[]);
    console.log('PASS matrix progress, partial usage, pause, resume, retry, read-only and 1,001-point pagination');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
