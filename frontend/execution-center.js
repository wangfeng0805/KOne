// A paired browser stays on the tester's computer. Only the opaque pairing code
// is shown here, and only until the first claim or a change of execution.
window.ExecutionCenter = {
  components: {ExecutionDefect:window.ExecutionDefect, ExecutionReports:window.ExecutionReports,
    ExecutionAssets:window.ExecutionAssets},
  props: { api: Function, libraryId: Number, initialRun: Object },
  emits: ['plans'],
  setup(props) {
    const {ref, computed, reactive, onMounted, onBeforeUnmount} = Vue
    const root = '/api/execution'
    const modes = {manual:'手工', live:'实测', simulation:'模拟'}
    const states = {ready:'待执行', pairing:'等待配对', running:'执行中', paused:'等待接管', review:'待复核', done:'已确认'}
    const results = {passed:'通过', failed:'失败', blocked:'阻塞', skipped:'跳过'}
    const page = ref(1), total = ref(0), batches = ref([]), batch = ref(null)
    const tab = ref(props.initialRun?.assets ? 'assets' : 'runs'), filter = ref(''), busy = ref(''), error = ref('')
    const creating = ref(false), plans = ref([]), scope = ref(null)
    const form = reactive({plan_id:null, name:'', version:'', environment:'', case_ids:[]})
    const run = ref(null), choice = ref('manual'), code = ref(''), drawer = ref(false)
    const manual = reactive({outcome:'passed', actual:'', reference:'', png:''})
    const sync = ref(false), note = ref(''), fix = ref(''), images = ref({})
    const origin = location.origin
    const fmt = value => new Date(value).toLocaleString('zh-CN', {hour12:false})
    const metrics = computed(() => batch.value?.metrics || {})
    const rows = computed(() => (batch.value?.runs || []).filter(row =>
      (tab.value !== 'proof' || !!row.outcome) &&
      [row.case_id, row.case_title, row.product, row.module_name].join(' ').toLowerCase().includes(filter.value.trim().toLowerCase())))
    const active = r => r && r.mode !== 'manual' && ['pairing','running','paused'].includes(r.state)
    const imgList = computed(() => (run.value?.evidence || []).map(e => images.value[e.image]).filter(Boolean))
    const post = (path,json) => props.api(root + path, {method:'POST', json, quiet:true})
    const get = path => props.api(root + path, {quiet:true, cache:'no-store'})
    const runPath = () => '/runs/' + run.value.id
    let alive = true, epoch = 0, timer, polling = false
    const act = async (name, fn) => {
      if (busy.value) return
      busy.value = name
      error.value = ''
      epoch++
      try { await fn() }
      catch (e) { error.value = e.message || '未能完成，请刷新核对' }
      finally { busy.value = '' }
    }
    function clearImages() {
      Object.values(images.value).filter(Boolean).forEach(URL.revokeObjectURL)
      images.value = {}
    }
    function loadImages(data) {
      const cache = images.value
      for (const e of data.evidence) {
        if (!e.image || !e.image.startsWith(root + '/runs/' + data.id + '/images/') || e.image in cache) continue
        cache[e.image] = ''
        props.api(e.image, {quiet:true, cache:'no-store'}).then(r => r.blob()).then(blob => {
          if (alive && cache === images.value) cache[e.image] = URL.createObjectURL(blob)
        }).catch(() => { cache[e.image] = null })
      }
    }
    function show(data) {
      if (run.value?.id !== data.id) {
        clearImages()
        Object.assign(manual, {outcome:'passed', actual:data.actual, reference:'', png:''})
        note.value = fix.value = code.value = ''
        sync.value = false
        choice.value = data.mode
      }
      if (data.state !== 'pairing') code.value = ''
      run.value = data
      loadImages(data)
    }
    function close() {
      drawer.value = false
      code.value = ''
      run.value = null
      manual.png = ''
      clearImages()
      epoch++
    }
    function assign(data) {
      batch.value = data
      const current = batches.value.find(b => b.id === data?.id)
      if (current) current.metrics = data.metrics
    }
    async function select(id) {
      const data = await get('/batches/' + id)
      close()
      filter.value = ''
      assign(data)
    }
    async function refresh(n = page.value, selected = batch.value?.id, target = null) {
      const data = await get('/batches?library_id=' + props.libraryId + '&page=' + n)
      page.value = n
      batches.value = data.items
      total.value = data.total
      if (target) {
        await select(target.batch_id)
        if (!batch.value.runs.some(r => r.id === target.target_id)) throw Error('执行记录已变更，请刷新待办。')
        if (!batches.value.some(b => b.id === batch.value.id)) batches.value.push(batch.value)
        await inspect(target.target_id)
        return
      }
      const id = data.items.find(b => b.id === selected)?.id || data.items[0]?.id
      if (id) await select(id)
      else assign(null)
    }
    async function created(data, target) {
      creating.value = false
      close()
      tab.value = target
      filter.value = ''
      assign(data)
      await refresh(1, data.id)
    }
    function reuse(data) {
      return act('复用', () => created(data, 'runs'))
    }
    function demo(fail) {
      return act(fail ? '异常演练' : '演练', async () => {
        await created(await post('/demo', {library_id:props.libraryId, fail}), 'proof')
        await inspect(batch.value.runs[0].id, false)
      })
    }
    async function loadPlan(id, n = 1, reset = true) {
      scope.value = null
      const p = await props.api('/api/test-plans/' + id + '?size=50&page=' + n, {quiet:true})
      if (reset) Object.assign(form, {plan_id:id, name:(p.name + ' · 回归').slice(0,256),
        version:p.version, environment:p.environment, case_ids:[]})
      scope.value = p
    }
    async function start() {
      scope.value = null
      form.plan_id = null
      plans.value = (await props.api('/api/test-plans?status=active&library_id=' + props.libraryId, {quiet:true})).items
      creating.value = true
      if (plans.value.length) await loadPlan(plans.value[0].id)
    }
    const allowed = c => c.applicable && c.case_status !== 'deprecated'
    function choosePage(pilot) {
      const ids = scope.value.items.filter(c => allowed(c) && (!pilot ||
        ((c.module_path + c.module_name + c.title).includes('次卡') && c.title.includes('赠')))).map(c => c.case_id)
      form.case_ids = [...new Set([...form.case_ids, ...ids])]
    }
    function create() {
      return act('创建', async () => created(await post('/batches', form), 'runs'))
    }
    async function inspect(id, popup = true) {
      const data = await get('/runs/' + id)
      show(data)
      drawer.value = popup
    }
    function trace(id) {
      return act('追溯', async () => {
        const data = await get('/runs/' + id)
        const parent = await get('/batches/' + data.batch_id)
        if (!batches.value.some(b => b.id === parent.id)) batches.value.push(parent)
        close()
        filter.value = ''
        tab.value = 'proof'
        assign(parent)
        show(data)
      })
    }
    async function reject() {
      try {
        const {value} = await ElementPlus.ElMessageBox.prompt('将保留原始结果和证据，此次记录不计入实际验证覆盖率。', '证据不足，改判阻塞',
          {inputPlaceholder:'请写明还缺哪些证据', inputPattern:/^.{1,300}$/, inputValidator:v=>!!v?.trim(),
           inputErrorMessage:'请输入 1 到 300 字的原因', confirmButtonText:'确认阻塞', cancelButtonText:'取消'})
        await change('block', {message:value})
      } catch { /* User cancelled. */ }
    }
    async function reload() {
      const data = await get(runPath())
      show(data)
      if (batch.value?.id === data.batch_id) assign(await get('/batches/' + data.batch_id))
    }
    function change(action, payload = {}) {
      return act(action, async () => {
        const data = await post(runPath() + '/' + action, payload)
        if (action === 'retest') return created(data, 'runs')
        if (action === 'pair') {
          code.value = data.code
          await reload()
        } else {
          show(data)
          assign(await get('/batches/' + batch.value.id))
        }
        if (action === 'confirm' || action === 'block') {
          close()
          tab.value = 'proof'
          await inspect(data.id, false)
        }
      })
    }
    async function retest(version) {
      try {
        await ElementPlus.ElMessageBox.confirm('将新建 ' + version + ' 复测批次，保留原执行记录和证据。', '复测原用例',
          {confirmButtonText:'创建复测批次', cancelButtonText:'取消'})
      } catch { return }
      return change('retest', {version})
    }
    function upload(event) {
      const file = event.target.files[0]
      manual.png = ''
      if (!file) return
      if (file.type !== 'image/png' || file.size > 2097152) {
        error.value = '请上传不超过 2 MB 的脱敏 PNG 截图'
        event.target.value = ''
        return
      }
      act('读取截图', () => new Promise((resolve,reject) => {
        const reader = new FileReader()
        reader.onload = () => { manual.png = reader.result.split(',')[1]; resolve() }
        reader.onerror = () => reject(new Error('截图读取失败'))
        reader.readAsDataURL(file)
      }))
    }
    function switchTab(key) {
      return act('切换', async () => {
        tab.value = key
        if (key === 'proof' && rows.value.length) await inspect(rows.value[0].id, false)
        else close()
      })
    }
    async function poll() {
      if (busy.value || polling || document.hidden || !batch.value || !batch.value.runs.some(active)) return
      const mark = epoch
      polling = true
      try {
        const latest = await get('/batches/' + batch.value.id)
        const current = active(run.value) ? await get(runPath()) : null
        if (!alive || mark !== epoch) return
        if (current) show(current)
        assign(latest)
      } catch { if (alive && mark === epoch) error.value = '暂时无法更新执行状态，请刷新核对。' }
      finally { polling = false }
    }
    onMounted(() => { act('加载', () => refresh(1, null, props.initialRun?.assets ? null : props.initialRun)); timer = setInterval(poll, 2500) })
    onBeforeUnmount(() => { alive = false; clearInterval(timer); close() })
    return {modes,states,results,fmt,page,total,batches,batch,tab,busy,error,filter,creating,plans,scope,form,
      run,choice,code,drawer,manual,sync,note,fix,images,imgList,metrics,rows,origin,act,active,close,select,
      refresh,demo,loadPlan,start,allowed,choosePage,create,inspect,reload,change,retest,upload,switchTab,trace,reject,reuse}
  },
  template: `
<el-main class="ec-main">
  <div class="ec-shell">
    <header class="ec-line">
      <div><h2>测试执行中心</h2><p>按批次验证用例，核对证据后再确认结果。</p></div>
      <div class="ec-actions">
        <el-button @click="$emit('plans')">查看计划</el-button>
        <el-button type="primary" :disabled="!!busy" @click="act('计划',start)">新建执行批次</el-button>
      </div>
    </header>
    <div v-if="tab==='runs'||tab==='proof'" class="ec-pilot ec-line">
      <div><strong>会员卡 · 次卡转赠</strong><p>用隔离数据核对接口、保存成功提示和同卡回读。演练不会操作真实次卡。</p></div>
      <div class="ec-actions">
        <el-button type="primary" plain :loading="busy==='演练'" :disabled="!!busy" @click="demo(false)">演练次卡转赠</el-button>
        <el-button plain :loading="busy==='异常演练'" :disabled="!!busy" @click="demo(true)">模拟接口异常</el-button>
      </div>
    </div>
    <nav class="ec-line ec-tabs">
      <div class="ec-actions">
        <button v-for="(label,k) in {runs:'执行批次',proof:'证据中心',board:'测试看板',reports:'测试报告',assets:'测试资产'}" :key="k" type="button" :class="{on:tab===k}"
          :aria-pressed="tab===k" :disabled="!!busy" @click="switchTab(k)">{{label}}</button>
      </div>
      <el-button v-if="tab==='runs'||tab==='proof'" link type="primary" :loading="busy==='刷新'" @click="act('刷新',()=>refresh())">刷新</el-button>
    </nav>
    <div v-if="error && !creating && !drawer" class="ec-error" role="alert">{{error}}</div>
    <execution-reports v-if="tab==='board'||tab==='reports'" :api="api" :library-id="libraryId"
       :mode="tab" :batch-id="batch?.id" @mode="tab=$event" @trace="trace"/>
    <execution-assets v-else-if="tab==='assets'" :api="api" :library-id="libraryId" @created="reuse" @trace="trace"/>
    <div v-else-if="!batch" class="ec-empty">
      <h3>{{busy ? '正在加载…' : '暂无执行批次'}}</h3>
      <p>可以从进行中的测试计划挑选用例，或先演练一次次卡转赠。</p>
    </div>
    <template v-else>
      <div class="ec-line ec-filter">
        <el-select :model-value="batch.id" filterable :disabled="!!busy" aria-label="选择执行批次"
          @change="v=>act('切换批次',()=>select(v))">
          <el-option v-for="b in batches" :key="b.id" :value="b.id"
            :label="'#'+b.id+'  '+b.name+' · '+b.version+' / '+b.environment" />
        </el-select>
        <el-pagination v-if="total>30" small layout="prev,pager,next" :page-size="30" :total="total"
          :current-page="page" @current-change="n=>act('翻页',()=>refresh(n))"/>
        <span>{{[batch.customer,batch.project].filter(Boolean).join(' / ')}} {{fmt(batch.created_at)}}</span>
      </div>
      <div class="ec-summary">
        <article v-for="m in [{key:'progress',name:'执行进度',count:metrics.done,hint:'已确认，含阻塞、跳过和模拟'},
          {key:'coverage',name:'实际验证覆盖率',count:metrics.verified,hint:'有证据的实测和手工通过、失败'}]" :key="m.key">
          <div class="ec-line"><b>{{m.name}}</b><strong>{{metrics[m.key]}}%</strong></div>
          <el-progress :key="batch.id" :show-text="false" :stroke-width="7" :percentage="metrics[m.key]" :color="m.key==='progress'?'#345ddd':'#118475'"/>
          <p>{{m.count}} / {{metrics.total}} 条 · {{m.hint}}</p>
        </article>
      </div>
      <div class="ec-card">
        <div class="ec-line">
          <b>{{tab==='runs'?'批次用例':'按用例核对证据'}} · {{rows.length}} 条</b>
          <el-input clearable v-model="filter" style="width:240px;max-width:100%" placeholder="搜索用例编号、标题或模块"/>
        </div>
        <div class="ec-table">
          <div v-if="!rows.length" class="ec-empty">{{tab==='proof'?'没有符合条件的核验记录，请切换批次或先提交结果。':'未找到符合条件的用例'}}</div>
          <div v-for="r in rows" :key="r.id" class="ec-item" :class="{chosen:run?.id===r.id}">
            <div><strong>{{r.case_title}}</strong>
              <p>{{r.case_id ? '#'+r.case_id+' · r'+r.case_revision : '演练样例'}} · P{{r.priority}} · {{r.product}} / {{r.module_name}}
                <span v-if="r.parent_id"> · 复测自执行 #{{r.parent_id}}</span></p>
            </div>
            <span class="ec-mode" :class="r.mode">{{modes[r.mode]}}</span>
            <span>{{states[r.state]}} <b v-if="r.outcome" :class="'ec-'+r.outcome">· {{results[r.outcome]}}</b></span>
            <span>{{r.evidence_count}} 项证据</span>
            <el-button type="primary" link :disabled="!!busy" @click="act('查看',()=>inspect(r.id,tab==='runs'))">
              {{tab==='proof'||r.state==='done'?'查看证据':r.state==='ready'?'开始核验':r.state==='review'?'复核结果':'查看进度'}}
            </el-button>
          </div>
        </div>
      </div>
    </template>

    <el-dialog v-model="creating" title="新建执行批次" width="min(760px,95vw)" top="6vh" append-to-body
        class="ec-dialog" :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy">
      <div v-if="error" class="ec-error" role="alert">{{error}}</div>
      <div v-if="!plans.length" class="ec-empty">当前用例库没有进行中的计划。<el-button link type="primary" @click="$emit('plans')">去测试计划</el-button></div>
      <template v-else>
        <label>测试计划
          <el-select v-model="form.plan_id" filterable :disabled="!!busy" @change="id=>act('切换',()=>loadPlan(id))">
            <el-option v-for="p in plans" :key="p.id" :label="p.name+' · #'+p.id" :value="p.id"/>
          </el-select>
        </label>
        <div class="ec-fields">
          <label>批次名称<el-input v-model="form.name" maxlength="256" placeholder="例如 高风险首轮"/></label>
          <label>版本<el-input v-model="form.version" maxlength="64" placeholder="填写测试版本"/></label>
          <label>环境<el-input v-model="form.environment" maxlength="96" placeholder="填写测试环境"/></label>
        </div>
        <template v-if="scope">
          <p v-if="form.version!==scope.version || form.environment!==scope.environment" class="ec-note">与计划版本或环境不一致，仅保存在本批次。创建时将按填写的环境重新核对用例适用范围。</p>
          <div class="ec-line">
            <b>按风险选择用例 · 已选 {{form.case_ids.length}}</b>
            <div class="ec-actions">
              <el-button link type="primary" @click="choosePage(false)">全选本页</el-button>
              <el-button link type="primary" @click="choosePage(true)">本页次卡转赠</el-button>
              <el-button link @click="form.case_ids=[]">清空</el-button>
            </div>
          </div>
          <div class="ec-checks">
            <label v-for="c in scope.items" :key="c.case_id">
              <input type="checkbox" v-model="form.case_ids" :value="c.case_id" :disabled="!allowed(c)">
              <span>P{{c.priority}}</span> #{{c.case_id}} {{c.title}} <small>{{allowed(c)?c.exec_status_label:'不适用或已废弃'}}</small>
            </label>
            <p v-if="!scope.items.length">请先在计划中添加用例。</p>
          </div>
          <el-pagination v-if="scope.filtered_total>50" :current-page="scope.page" :page-size="50"
            :total="scope.filtered_total" layout="prev,pager,next" @current-change="n=>act('翻页',()=>loadPlan(form.plan_id,n,false))"/>
        </template>
      </template>
      <template #footer>
        <el-button :disabled="!!busy" @click="creating=false">取消</el-button>
        <el-button type="primary" :loading="busy==='创建'" @click="create"
          :disabled="!!busy||!scope||!form.name.trim()||!form.version.trim()||!form.environment.trim()||!form.case_ids.length">创建批次</el-button>
      </template>
    </el-dialog>
    <component v-if="run" :is="drawer?'el-drawer':'section'" :model-value="drawer"
      :title="drawer?'执行与证据':''" size="min(730px,98vw)" class="ec-detail" :append-to-body="drawer"
      :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @close="close">
      <div v-if="error && drawer" class="ec-error" role="alert">{{error}}</div>
      <div class="ec-line">
        <h3>{{run.case_title}}</h3>
        <div class="ec-actions"><span class="ec-mode" :class="run.mode">{{modes[run.mode]}}</span>
          <strong>{{states[run.state]}}</strong>
          <el-button link type="primary" @click="act('刷新记录',reload)">刷新记录</el-button>
        </div>
      </div>
      <p>执行 #{{run.id}} · {{run.case_id?'用例 #'+run.case_id+' · r'+run.case_revision:'离线样例'}} · {{run.version}} / {{run.environment}}
        <span v-if="run.requirement_ids"> · 需求 {{run.requirement_ids}}</span>
        <el-button v-if="run.parent_id" link type="primary" @click="trace(run.parent_id)">原执行 #{{run.parent_id}}</el-button>
      </p>
      <div v-if="run.retests.length" class="ec-actions">
        <el-button v-for="child in run.retests" :key="child.id" type="primary" link @click="trace(child.id)">
          复测 #{{child.id}} · {{child.version}} · {{states[child.state]}} {{results[child.outcome]}}
        </el-button>
      </div>
      <details class="ec-steps" :open="run.state==='ready'">
        <summary>前置条件与预期 · {{run.steps.length}} 步</summary>
        <p>{{run.precondition || '未指定前置条件'}}</p>
        <ol><li v-for="(s,i) in run.steps" :key="i">{{s.step}}<p>预期　{{s.expected || '请核对原用例'}}</p></li></ol>
      </details>
      <template v-if="run.state==='ready'">
        <div class="ec-actions">
          <el-radio-group v-if="run.pilot" v-model="choice">
            <el-radio-button value="manual" label="manual">手工记录</el-radio-button>
            <el-radio-button value="live" label="live">浏览器实测</el-radio-button>
            <el-radio-button value="simulation" label="simulation">本机模拟</el-radio-button>
          </el-radio-group>
          <b v-else>手工记录</b>
        </div>
        <template v-if="choice==='manual'">
          <div class="ec-actions ec-pad">
            <label v-for="(label,k) in results" :key="k"><input type="radio" :value="k" v-model="manual.outcome"> {{label}}</label>
          </div>
          <el-input type="textarea" v-model="manual.actual" :rows="3" maxlength="2000"
            :placeholder="['blocked','skipped'].includes(manual.outcome)?'请说明阻塞或跳过的原因':'填写实际结果'"/>
          <p>通过或失败至少提供一项佐证。请遮挡姓名、账号、二维码等敏感内容。</p>
          <el-input v-model="manual.reference" maxlength="500" placeholder="填写脱敏记录编号或链接"/>
          <div class="ec-pad"><label>脱敏截图 · PNG ≤ 2 MB <input type="file" accept="image/png" @change="upload"></label></div>
          <div class="ec-actions">
            <el-button type="primary" :disabled="!!busy || !manual.actual.trim() || (['passed','failed'].includes(manual.outcome) && !manual.reference.trim() && !manual.png)"
              @click="change('manual',manual)">提交复核</el-button>
          </div>
          <div class="ec-actions ec-pad">
            <el-input style="flex:1;min-width:170px" v-model="note" placeholder="暂停原因，保留已填写的实际结果" maxlength="300"/>
            <el-button :disabled="!note.trim()||!!busy" @click="change('pause',{message:note,actual:manual.actual})">暂停核验</el-button>
          </div>
        </template>
        <template v-else>
          <p v-if="choice==='live'" class="ec-note">仅适用于获准的测试站点和整卡转赠成功场景。请在本机配置各语言的成功提示，亲自登录并保存一次。保持页面可见，核对本次保存的成功提示，再重新打开同卡核对归属受赠人、剩余次数不变。缺证时先核查记录，勿重复保存。</p>
          <p v-else class="ec-note">使用隔离样例和模拟接口。确认后计入进度，不计入实际验证覆盖率，不同步计划，不提缺陷。</p>
          <div class="ec-actions">
            <el-button type="primary" :disabled="!!busy" @click="change('pair',{mode:choice})">生成配对码</el-button>
            <el-button v-if="choice==='simulation'" :loading="busy==='simulate'" @click="change('simulate',{fail:false})">直接运行演练</el-button>
          </div>
        </template>
      </template>
      <template v-else-if="run.state==='paused' && run.mode==='manual'">
        <p>{{run.timeline.at(-1).message}}</p>
        <p v-if="run.actual">暂存结果　{{run.actual}}</p>
        <el-button type="primary" @click="change('resume')">恢复核验</el-button>
      </template>
      <template v-else-if="active(run)">
        <div v-if="run.state==='pairing'" class="ec-pair">
          <b>{{modes[run.mode]}}配对 · 有效期 10 分钟</b>
          <p>在本机项目根目录运行命令，再到终端输入下方配对码。配对码只显示一次，请勿转发。</p>
          <code>node backend/runner/transfer.cjs {{run.mode==='live'?'--config "$HOME/transfer.json"':'--demo'}} --center {{origin}}</code>
          <p>首次实测请按项目内 backend/runner/transfer.example.json 配置个人文件。默认使用 HTTPS 或本机地址，隔离内网 HTTP 见 docs/transfer-runner.md。</p>
          <code v-if="code" class="ec-code">{{code}}</code>
          <el-button link type="primary" :disabled="!!busy" @click="change('pair',{mode:run.mode})">重新生成配对码</el-button>
        </div>
        <p v-else class="ec-note" role="status">{{run.timeline.at(-1).message}}。{{run.state==='paused'?'请在执行器所在电脑完成操作，在原终端按回车继续。':'接管提示与核验结果会自动更新。'}}</p>
        <p>有效至 {{fmt(run.expires_at)}}。停止将撤销会话并标为阻塞，已发出的转赠不会撤回。请先核对业务结果再复测。</p>
        <div class="ec-actions">
          <el-input v-model="note" style="flex:1;min-width:170px" placeholder="如需停止，请填写原因" maxlength="300"/>
          <el-button type="danger" plain :disabled="!note.trim()||!!busy" @click="change('stop',{message:note})">停止执行</el-button>
        </div>
      </template>
      <template v-if="run.outcome">
        <div class="ec-line">
          <strong :class="'ec-'+run.outcome">{{modes[run.mode]}} · {{results[run.outcome]}}</strong>
          <span>{{run.verified?'已计入实际验证覆盖率':'未计入实际验证覆盖率'}} · {{run.synced?'已同步原计划':'未同步计划'}}</span>
        </div>
        <p class="ec-actual">{{run.actual}}</p>
        <p v-if="run.transfer_proof_missing" class="ec-note">旧记录缺少本次成功提示或同卡回读证据。{{run.state==='review'?'请点「证据不足，改判阻塞」。':'保留历史结果，不能沉淀或复用资产。'}}请先核查转赠记录，勿重复保存。</p>
        <div class="ec-proof">
          <article v-for="(e,i) in run.evidence" :key="i">
            <div class="ec-line"><b>{{e.title}}</b><span v-if="e.notice===null && e.readback">提示缺证</span><span v-else-if="e.kind!=='manual'" :class="e.ok?'ec-passed':'ec-failed'">{{e.ok?'符合':'不符合'}}</span></div>
            <p>{{e.detail}}</p>
            <el-image v-if="images[e.image]" :src="images[e.image]" fit="contain" :alt="e.title"
              :preview-src-list="imgList" :initial-index="imgList.indexOf(images[e.image])" preview-teleported/>
            <span v-else-if="e.image">{{images[e.image]===null?'截图暂不可用，请重新打开记录':'正在加载脱敏截图…'}}</span>
          </article>
        </div>
        <div v-if="run.state==='review'" class="ec-review">
          <p v-if="!run.transfer_proof_missing">{{run.mode==='simulation'?'演练仅计入执行进度。':'请对照预期和证据确认实际结果。'}}确认后保留本次记录。</p>
          <div class="ec-actions">
            <el-checkbox v-if="run.can_sync" v-model="sync">同步原计划</el-checkbox>
            <el-button v-if="['passed','failed'].includes(run.outcome)" :disabled="!!busy" @click="reject">证据不足，改判阻塞</el-button>
            <el-button v-if="!run.transfer_proof_missing" type="primary" :disabled="!!busy" @click="change('confirm',{confirmed:true,sync_plan:sync})">确认结果</el-button>
          </div>
        </div>
        <execution-defect v-if="run.verified && run.outcome==='failed'" :api="api" :run="run"
          @changed="act('更新缺陷',reload)" @retest="retest"/>
        <div class="ec-actions ec-pad" v-if="run.state==='done' && run.outcome!=='passed' && run.mode!=='simulation' && !run.defect?.bug_id">
          <el-input v-model="fix" style="width:240px" maxlength="64" placeholder="填写修复或复测版本"/>
          <el-button type="primary" plain :disabled="!!busy||!fix.trim()" @click="retest(fix.trim())">复测原用例</el-button>
        </div>
      </template>
      <execution-assets :api="api" :library-id="libraryId" :key="run.id" :run="run" @created="reuse" @trace="trace"/>
      <details class="ec-steps">
        <summary>执行记录 · {{run.timeline.length}} 条</summary>
        <p v-for="(e,i) in run.timeline" :key="i">{{fmt(e.at)}} · {{e.actor}} · {{e.message}}</p>
      </details>
    </component>
  </div>
</el-main>
  `
}
