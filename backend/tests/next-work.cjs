// Component-level browser exercise. All replies are in-memory fixtures, never a live service.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const root=path.join(__dirname,'../../frontend');
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE});
  try {
    const page=await browser.newPage({viewport:{width:1280,height:800}});
    const errors=[];
    page.on('pageerror',err=>errors.push(err.message));
    page.setDefaultTimeout(3500);
    await page.setContent('<div id="app"></div>');
    for(const file of ['vendor/index','workbench','archive-knowledge','next-work'])
      await page.addStyleTag({path:path.join(root,file+'.css')});
    for(const file of ['vendor/vue.global.prod','vendor/index.full.min','assist-memory','workbench','work-report','archive-knowledge'])
      await page.addScriptTag({path:path.join(root,file+'.js')});
    await page.evaluate(()=>{
      const job={id:'one',title:'检查优惠券抵扣',status:'decision',clarifications:2};
      const delivery={key:'version:1',title:'发布范围核对',project_name:'商城',reason:'逾期 1 天'};
      const report={
        kasiqa:{tasks:[job,{...job,id:'two',title:'支付超时'}]},
        delegated:{tasks:[
          {...job,id:'worker',worker_id:'w1',title:'测试退款流程'},
          {...job,id:'err',retry_read:true,title:'读取票务需求'},
        ],workers:[]}, patrol:[delivery,{...delivery,key:'version:2',title:'演示版本'+('long'.repeat(30))}]
      };
      window.AssistMemory.scope({id:8},1);
      window.demo=Vue.createApp({
        components:{WorkReport, ArchiveKnowledge},
        data:()=>({archive:false,admin:false,busy:false,selected:null,active:'one',report,
          scope:{product:'商城',module:'订单'}, fail:false, calls:[], saved:[]}),
        methods:{
          async api(url, opts){
            if(url==='/api/platform/work-report')return structuredClone(Vue.toRaw(this.report));
            if(url.includes('/stats'))return {products:['商城','票务'],product_modules:{商城:['订单'],票务:['次卡']}};
            if(url.endsWith('/search')){
              this.calls.push(opts.json);
              if(this.fail)throw new Error('加载失败');
              if(opts.json.product || opts.json.only_suspect)return {total:0,items:[]};
              return {total:1,items:[{id:11,status:'unverified',title:'支付规则',product:'商城'}]};
            }
            if(url.endsWith('/import-links')){
              this.saved.push(opts.json);return {ok_count:1,items:[{status:'ok',title:'次卡',doc_id:9}]};
            }
            throw new Error('Unexpected '+url);
          },
        },
        template:`<work-report v-if="!archive" simple ref="work" :api="api" :busy="busy" :active-job-id="active"
                     @resume="(id,worker)=>selected=['resume',id,worker]" @retry-read="id=>selected=['retry',id]"
                     :patrol-only="admin" @inbox-open="row=>selected=[row.kind,row.target_id]"
                     @patrol="row=>selected=['patrol',row.key]"/>
          <archive-knowledge v-else ref="docs" :api="api" :product="scope.product" :module-name="scope.module"
            :can-manage="admin" @scope-change="scope=$event"/>`
      }).use(ElementPlus).mount('#app');
    });
    const btn=(name,ctx=page)=>ctx.getByRole('button',{name,exact:typeof name==='string'});
    await btn('展开工作概览').waitFor();
    assert.equal(await page.locator('.wr-grid:visible').count(),0);
    const list=page.getByRole('list',{name:'优先待办'});
    assert.equal(await list.getByRole('listitem').count(),3);
    assert.equal(await page.getByText('检查优惠券抵扣').count(),1);
    await btn(/检查优惠券抵扣/).click();
    assert.deepEqual(await page.evaluate(()=>demo.selected.slice(0,2)),['resume','one']);
    await btn(/发布范围核对/).click();
    assert.deepEqual(await page.evaluate(()=>demo.selected),['patrol','version:1']);
    await btn(/查看全部/).click();
    assert.equal(await list.getByRole('listitem').count(),5);
    await btn(/读取票务需求/).click();
    assert.deepEqual(await page.evaluate(()=>demo.selected),['retry','err']);
    await btn(/测试退款流程/).click();
    assert.deepEqual(await page.evaluate(()=>demo.selected),['resume','worker','w1']);
    await page.evaluate(()=>demo.busy=true);
    assert.ok(await btn(/支付超时/).isDisabled());
    await page.setViewportSize({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
    await page.evaluate(()=>{demo.busy=false;demo.active='unknown'});
    assert.equal(await page.getByText('继续上次').count(),0);
    await page.evaluate(()=>{demo.active=''; AssistMemory.set('lastWorkJob','worker')});
    assert.match(await page.locator('.nw-continue').innerText(),/测试退款流程/);
    assert.equal(await page.getByText('测试退款流程').count(),1);
    await page.evaluate(()=>AssistMemory.clear());
    assert.equal(await page.locator('.nw-continue').count(),0);
    await page.evaluate(()=>AssistMemory.set('lastWorkJob','missing'));
    assert.equal(await page.locator('.nw-continue').count(),0);
    await btn('展开工作概览').click();
    await btn('数字人管理').click();
    await page.locator('.wr-task-row').first().waitFor();
    assert.equal(await list.count(),0);
    await btn('收起工作概览').click();
    await page.evaluate(async()=>{demo.report={product:{},patrol:[]};await demo.$refs.work.refresh()});
    assert.doesNotMatch(await page.locator('.work-report').innerText(),/支付超时|测试退款流程/);
    await page.evaluate(async()=>{
      demo.report.inbox=['plan','execution','recheck','delivery'].map((kind,i)=>({
        kind,key:kind+':3',target_id:i,title:'事项'+i,summary:'责任人待处理',action:'查看'
      }));
      await demo.$refs.work.refresh();
    });
    await btn('查看全部待办（4）').click();
    await btn(/测试执行 1/).click();
    assert.equal(await list.getByRole('listitem').count(),1);
    await btn(/事项1/).click();
    assert.deepEqual(await page.evaluate(()=>demo.selected),['execution',1]);
    await page.evaluate(async()=>{
      demo.admin=true;
      demo.report={inbox:Vue.toRaw(demo.report.inbox).slice(-1)};
      await demo.$refs.work.refresh();
    });
    await btn(/事项3/).click();
    assert.deepEqual(await page.evaluate(()=>demo.selected),['delivery',3]);
    assert.ok(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
    await page.evaluate(()=>demo.admin=false);
    await page.setViewportSize({width:1280,height:800});
    await page.evaluate(()=>demo.archive=true);
    await btn('扩大到所有产品').click();
    await page.getByText('支付规则',{exact:true}).waitFor();
    assert.deepEqual(await page.evaluate(()=>demo.scope),{product:'',module:''});
    assert.equal(await page.locator('.ak-card-ops').getByRole('button').count(),2);
    await btn('更多',page.locator('.ak-card-ops')).click();
    await page.getByRole('menuitem',{name:'标为现行'}).waitFor();
    assert.equal(await page.getByRole('menuitem',{name:'进入AI知识库'}).count(),0);
    await page.keyboard.press('Escape');
    await page.evaluate(()=>demo.$refs.docs.applyQuickFilter('suspect'));
    await btn('清除筛选').click();
    await btn('去核验').waitFor();
    await page.evaluate(async()=>{demo.fail=true; await demo.$refs.docs.search(2)});
    await btn('重试').waitFor();
    assert.equal(await page.locator('.ak-card').count(),0);
    await page.evaluate(()=>demo.fail=false);
    await btn('重试').click();
    await btn('去核验').waitFor();
    assert.equal(await page.evaluate(()=>demo.calls.at(-1).page),2);
    await page.evaluate(()=>demo.scope={product:'商城',module:'订单'});
    await btn(/上传文档/).click();
    assert.deepEqual(await page.evaluate(()=>demo.$refs.docs.linkForm.module_names),['订单']);
    await page.evaluate(()=>{
      demo.$refs.docs.linkForm.product='票务';
      demo.$refs.docs.linkForm.module_names=['次卡'];
      demo.$refs.docs.linkForm.urlsText='#6004';
    });
    await page.evaluate(()=>demo.$refs.docs.submitImportLinks());
    await page.keyboard.press('Escape');
    assert.deepEqual(await page.evaluate(()=>AssistMemory.get('archiveUpload')),{product:'票务',modules:['次卡']});
    await btn(/上传文档/).click();
    assert.equal(await btn(/上次.*票务/).count(),0);
    assert.deepEqual(await page.evaluate(()=>demo.$refs.docs.linkForm.module_names),['订单']);
    await page.keyboard.press('Escape');
    await page.evaluate(()=>demo.scope={product:'',module:''});
    await btn(/上传文档/).click();
    await btn(/上次.*票务.*次卡/).waitFor();
    await page.evaluate(()=>AssistMemory.set('archiveUpload',{product:'票务',modules:['已撤销']}));
    assert.equal(await btn(/上次.*票务/).count(),0);
    await page.evaluate(()=>AssistMemory.set('archiveUpload',{product:'票务',modules:['次卡']}));
    await btn(/上次.*票务.*次卡/).click();
    assert.deepEqual(await page.evaluate(()=>demo.$refs.docs.linkForm.module_names),['次卡']);
    await page.evaluate(()=>{demo.$refs.docs.createTab='manual'});
    await btn(/上次.*票务.*次卡/).waitFor();
    await page.evaluate(()=>AssistMemory.toggle(false));
    assert.equal(await btn(/上次.*票务/).count(),0);
    assert.equal(await page.evaluate(()=>demo.saved.length),1);
    assert.deepEqual(errors,[]);
    console.log('PASS compact task queue, scoped resume, archive actions, search recovery and upload destination');
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
