// A report renders its saved scope even when the live board has moved on.
window.ExecutionReports = {
  name: 'ExecutionReports',
  components: {ReportArchive: window.ReportArchive},
  props: {api:Function, libraryId:Number, mode:String, batchId:Number},
  emits:['trace','mode'],
  setup(props, {emit}) {
    const {ref, computed, watch, onBeforeUnmount} = Vue
    const base = '/api/execution'
    const states = {ready:'待执行', pairing:'等待配对', running:'执行中', paused:'待接管', review:'待复核', done:'已确认'}
    const modes = {manual:'手工',live:'实测',simulation:'模拟'}
    const choices = {hold:'暂缓发布',conditional:'有条件发布',release:'建议发布'}
    const results = {failed:'失败',blocked:'阻塞',skipped:'跳过',unexecuted:'未执行',review:'待复核',
      simulation:'仅模拟',passed:'通过',excluded:'范围外'}
    const scopes = ref([]), reports = ref([]), scopeId = ref(props.batchId), reportId = ref(null)
    const live = ref(null), report = ref(null), busy = ref(''), error = ref('')
    const risk = ref(''), confirm = ref(false), decision = ref('')
    const filter = ref(''), query = ref(''), page = ref(1)
    const preview = computed(() => props.mode==='reports')
    const data = computed(() => preview.value ? report.value?.snapshot : live.value)
    const m = computed(() => data.value?.metrics || {})
    const matching = computed(() => (data.value?.rows || []).filter(r =>
      (!filter.value || r.result === filter.value) &&
      [r.case_id,r.case_title,r.product,r.module_name].join(' ').toLowerCase().includes(query.value.trim().toLowerCase())))
    const rows = computed(() => matching.value.slice((page.value-1)*30,page.value*30))
    const date = s => new Date(s).toLocaleString('zh-CN',{hour12:false})
    const label = o => '#' + o.id + '  ' + o.name + ' · ' + o.version +
      (o.environment?' / '+o.environment:' · R'+o.revision+' · '+(o.status==='signed'?'已签核':'待签核'))
    const get = path => props.api(base+path,{quiet:true,cache:'no-store'})
    const post = (path,json) => props.api(base+path,{method:'POST',json,quiet:true})
    const scopeLabel = computed(() => [data.value?.customer,data.value?.project,data.value?.environment].filter(Boolean).join(' / '))
    // Return to the same draft after inspecting a different report.
    const edits = new Map()
    let epoch=0
    function remember() {
      if (report.value?.status==='draft') edits.set(report.value.id,{decision:decision.value,risk:risk.value})
    }
    function showReport(value) {
      remember()
      report.value=value
      reportId.value=value?.id
      confirm.value=false
      const edit=edits.get(value?.id)
      risk.value=edit?.risk || ''
      decision.value=edit?.decision || ''
      if (value) scopeId.value=value.batch_id
    }
    async function work(name, fn) {
      const key=++epoch
      error.value=''
      busy.value=name
      try { await fn(()=>epoch===key) }
      catch(e) { if(key===epoch) error.value=e.message||'请求未完成，请刷新核对。' }
      finally { if(key===epoch) busy.value='' }
    }
    function load(id) {
      filter.value=query.value=''
      page.value=1
      const saved=preview.value
      return work('加载',async current=>{
        const list=await get((saved?'/reports':'/scopes')+'?library_id='+props.libraryId)
        if(!current()) return
        if(saved) reports.value=list.items
        else scopes.value=list.items
        const selected=id || (saved?reportId.value:scopeId.value)
        const key=list.items.find(r=>r.id===selected)?.id || list.items[0]?.id
        if(saved) showReport(null)
        else { live.value=null; scopeId.value=key }
        if(!key) return
        const value=await get(saved?'/reports/'+key:'/batches/'+key+'/board')
        if(!current()) return
        if(saved) showReport(value)
        else live.value=value
      })
    }
    function generate() {
      return work('生成',async current=>{
        const value=await post('/reports',{batch_id:scopeId.value,fingerprint:live.value.fingerprint})
        if (!current()) return
        reportId.value=value.id
        emit('mode','reports')
      })
    }
    function sign() {
      const r=report.value
      return work('签核',async current=>{
        const value=await post('/reports/'+r.id+'/sign',{revision:r.revision,confirmed:confirm.value,
          decision:decision.value,residual_risk:risk.value})
        if (!current()) return
        showReport(value)
        edits.delete(value.id)
        const item=reports.value.find(x=>x.id===value.id)
        if(item) item.status=value.status
      })
    }
    function download() {
      return work('下载',async current=>{
        const r=report.value, response=await get('/reports/'+r.id+'/package')
        const blob=await response.blob()
        if(!current()) return
        const a=document.createElement('a')
        a.href=URL.createObjectURL(blob)
        a.download='KOne-report-'+r.id+'-r'+r.revision+'.zip'
        a.click()
        setTimeout(()=>URL.revokeObjectURL(a.href),30000)
      })
    }
    watch(()=>props.mode,()=>load(),{immediate:true})
    watch([query,filter],()=>{page.value=1})
    onBeforeUnmount(()=>{epoch++})
    return {states,modes,choices,results,scopes,reports,scopeId,reportId,report,busy,error,risk,confirm,decision,preview,data,
      filter,query,page,m,matching,rows,date,label,scopeLabel,load,generate,sign,download}
  },
  template: `
  <section class="er-view" :aria-busy="!!busy">
    <div class="ec-line er-top">
      <el-select v-if="preview" aria-label="报告历史版本" :model-value="reportId" filterable :disabled="!!busy"
        placeholder="选择已生成的报告" @change="load">
        <el-option v-for="r in reports" :key="r.id" :value="r.id" :label="label(r)"/>
      </el-select>
      <el-select v-else aria-label="按批次选择范围" filterable :model-value="scopeId" :disabled="!!busy"
        placeholder="选择计划内的执行批次" @change="load">
        <el-option v-for="s in scopes" :key="s.id" :value="s.id" :label="label(s)"/>
      </el-select>
      <div class="ec-actions">
        <el-button link type="primary" @click="load()" :disabled="!!busy">刷新</el-button>
        <el-button v-if="!preview" type="primary" @click="generate" :disabled="!!busy||!m.total" :loading="busy==='生成'">生成测试报告</el-button>
        <el-button v-else @click="$emit('mode','board')" :disabled="!!busy">查看最新看板</el-button>
      </div>
    </div>
    <div class="ec-error" role="alert" v-if="error">{{error}}</div>
    <div class="ec-empty" v-if="!data && !error">
      <b>{{busy?'正在加载…':preview?'暂无测试报告':'暂无计划内执行批次'}}</b>
      <p v-if="!busy">{{preview?'从测试看板核对范围并生成报告，历史版本会保留在这里。':'请先从进行中的测试计划创建执行批次。独立演练不参与上线风险评估。'}}</p>
    </div>
    <template v-if="data">
      <article class="er-card er-head">
        <div class="ec-line">
          <h3>{{data.plan_name}} · {{data.version}}</h3>
          <span class="er-badge" :class="data.decision">风险建议 · {{choices[data.decision]}}</span>
        </div>
        <p>计划 #{{data.plan_id}} · {{scopeLabel}} · {{data.batches.length}} 个批次
          <span v-if="preview"> · 报告 #{{report.id}} R{{report.revision}} · {{date(report.created_at)}} 生成</span>
        </p>
        <div class="er-bars">
          <div v-for="bar in [{name:'执行进度',field:'progress',n:m.done},{name:'实际验证覆盖率',field:'coverage',n:m.verified}]" :key="bar.field">
            <div class="ec-line"><b>{{bar.name}} <small>{{bar.n}} / {{m.total}}</small></b><strong>{{m[bar.field]}}%</strong></div>
            <el-progress :show-text="false" :stroke-width="7" :percentage="m[bar.field]" :color="bar.field==='coverage'?'#098575':'#345ddd'"/>
          </div>
        </div>
        <p>按本人在同一计划、版本、客户、项目和环境下的记录合并。每条适用用例只计一次，旧修订和模拟均不计实际验证。</p>
        <div class="er-risks" v-if="data.risks.length">
          <div v-for="text in data.risks" :key="text">{{text}}</div>
        </div>
        <p v-else>本次范围内的用例均已实际验证通过，请结合上线环境和未纳入计划的场景评估剩余风险。</p>
        <p v-if="data.summary"><b>AI 补测建议　</b>{{data.summary}}</p>
      </article>

      <article class="er-card">
        <div class="ec-line">
          <b>用例与证据</b>
          <el-input v-model="query" clearable style="max-width:260px" placeholder="按用例编号、标题或模块查找"/>
        </div>
        <nav class="er-pills" aria-label="筛选执行结论">
          <button type="button" :aria-pressed="!filter" @click="filter=''">全部 {{data.rows.length}}</button>
          <button type="button" v-for="(title,k) in results" :key="k" :class="'er-'+k"
            :aria-pressed="filter===k" @click="filter=filter===k?'':k">{{title}} {{m[k==='simulation'?'simulated':k]}}</button>
        </nav>
        <div class="er-scroll">
          <p v-if="!rows.length">没有符合条件的用例，请切换筛选条件。</p>
          <details v-for="r in rows" :key="r.case_id+'-'+data.fingerprint" class="er-case">
            <summary>
              <div class="er-case-title">
                <div>
                  <span>P{{r.priority}} · #{{r.case_id}} · r{{r.case_revision}}</span>
                  <b>{{r.case_title}}</b>
                  <small v-if="r.note">{{r.note}}</small>
                </div>
                <span :class="'er-'+r.result">{{results[r.result]}}</span>
                <span>{{r.attempts.length}} 次记录</span>
              </div>
            </summary>
            <p>{{r.product}} / {{r.module_name}}</p>
            <article v-for="a in r.attempts" :key="a.id" class="er-attempt">
              <div class="ec-line">
                <b>批次 #{{a.batch_id}} · r{{a.case_revision}} · {{modes[a.mode]}} · {{states[a.state]}} {{results[a.outcome]}}</b>
                <el-button link type="primary" @click="$emit('trace',a.id)">执行 #{{a.id}} · 查看证据 ({{a.evidence.length}})</el-button>
              </div>
              <p v-if="a.actual">{{a.actual}}</p>
              <p v-if="a.defect?.bug_id">禅道 Bug #{{a.defect.bug_id}} · {{({active:'激活',resolved:'已解决',closed:'已关闭'})[a.defect.bug_status]}}
                <span v-if="a.defect.fix_version"> · 修复版本 {{a.defect.fix_version}}</span></p>
              <el-button v-for="t in a.retests" :key="t.id" link type="primary" @click="$emit('trace',t.id)">
                复测 #{{t.id}} · {{t.version}} · {{modes[t.mode]}} · {{states[t.state]}} {{results[t.outcome]}}
              </el-button>
            </article>
          </details>
        </div>
        <el-pagination v-if="matching.length>30" small layout="prev,pager,next" :page-size="30"
           :total="matching.length" v-model:current-page="page"/>
      </article>
      <article class="er-card" v-if="preview && report.status==='draft'">
        <h3>人工签核</h3>
        <p>签核仅记录发布建议，不会触发发版。报告快照签核后无法修改。</p>
        <label class="er-field">剩余风险
          <el-input type="textarea" v-model="risk" placeholder="填写剩余风险、影响范围和跟进安排" :rows="3" maxlength="2000" :disabled="!!busy"/>
        </label>
        <div class="ec-actions">
          <b>发布建议</b>
          <label v-for="(title,k) in choices" :key="k">
            <input type="radio" v-model="decision" :value="k" :disabled="!!busy || (k==='release' && data.decision!=='release')"> {{title}}
          </label>
        </div>
        <p v-if="data.decision!=='release'">存在未处理风险，暂不能选择「建议发布」。补测后请从最新看板重新生成报告。</p>
        <div class="ec-line er-footer">
          <el-checkbox v-model="confirm" :disabled="!!busy">我已核对执行证据和剩余风险</el-checkbox>
          <el-button type="primary" :loading="busy==='签核'" :disabled="!!busy||!confirm||!decision||!risk.trim()" @click="sign">确认签核</el-button>
        </div>
        <div class="ec-error" role="alert" v-if="error">{{error}}</div>
      </article>
      <article v-else-if="preview" class="er-card">
        <div class="ec-line">
          <h3>已签核 · {{choices[report.decision]}}</h3>
          <el-button type="primary" :loading="busy==='下载'" @click="download" :disabled="!!busy">下载报告和证据</el-button>
        </div>
        <p>{{report.signed_by}} · {{date(report.signed_at)}} · 剩余风险</p>
        <div class="er-text">{{report.residual_risk}}</div>
        <p>证据包包含离线报告、结构化数据和截图。分享前请核对脱敏情况和接收范围。</p>
        <report-archive :key="report.id" :api="api" :report="report"/>
      </article>
    </template>
  </section>
  `
}
