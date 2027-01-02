// Test assets can only originate from a verified run. Stored text is rendered as text.
window.ExecutionAssets = {
  name: 'ExecutionAssets',
  props: {api: Function, libraryId: Number, run: {type: Object, default: null}},
  emits: ['created', 'trace'],
  setup(props, {emit}) {
    const {ref, computed, reactive, watch, onBeforeUnmount} = Vue
    const root = '/api/execution'
    const kinds = {rule:'业务规则', script:'Playwright 脚本'}
    const states = {draft:'待审核', approved:'已通过', archived:'已归档'}
    const fields = {condition:'适用条件', boundary:'适用边界', assertions:'核验断言'}
    const scope = {product:'产品', customer:'客户', project:'完整项目', environment:'环境', version:'适用版本'}
    const actions = {new:'沉淀', edit:'编辑', approve:'审核', archive:'归档', reuse:'复用'}
    const fresh = () => ({q:'', status:'', kind:'', product:'', customer:'', project:'', environment:'', version:''})
    const filters = reactive(fresh())
    const rows = ref([]), used = ref(null), page = ref(1), total = ref(0)
    const busy = ref(''), error = ref(''), dialog = ref(false), mode = ref(''), item = ref(null)
    const form = ref({}), source = ref(''), suggestion = ref(null), plans = ref([])
    const planId = ref(null), version = ref(''), confirmed = ref(false)
    const plan = computed(() => plans.value.find(p => p.id === planId.value))
    const different = computed(() => !!plan.value && (version.value.trim() !== item.value.version ||
      (!!plan.value.version && plan.value.version !== version.value.trim())))
    const eligible = computed(() => props.run?.verified && !props.run.transfer_proof_missing && props.run.outcome === 'passed' && props.run.mode !== 'simulation')
    const ready = computed(() => !busy.value && Object.keys(fields).every(k => form.value[k]?.trim()))
    const has = kind => rows.value.some(row => row.kind === kind)
    const lookup = () => '/runs/' + props.run.id + '/assets'
    const endpoint = row => '/assets/' + row.id
    const get = path => props.api(root + path, {quiet:true, cache:'no-store'})
    const post = (path, json) => props.api(root + path, {method:'POST', json, quiet:true})
    const fmt = value => new Date(value).toLocaleString('zh-CN', {hour12:false})
    const center = location.origin
    // Keep cancelled rule edits only in this view. A different revision must never inherit them.
    const unsaved = new Map()
    const editKey = (action, asset) => action + ':' + asset.id + ':' + asset.revision
    let generation = 0

    async function work(operation, action) {
      if (busy.value) return
      const mark = generation
      busy.value = operation
      error.value = ''
      try { await action(() => mark === generation) }
      catch (e) { if (mark === generation) error.value = e.message || '请刷新后核对资产状态。' }
      finally { if (mark === generation) busy.value = '' }
    }
    async function fetchList(current, n) {
      const params = new URLSearchParams({library_id:props.libraryId, page:n})
      for (const [key, raw] of Object.entries(filters)) {
        const text = raw?.trim()
        if (!text) continue
        if (key === 'q' && /^#?[1-9]\d{0,9}$/.test(text)) params.set('case_id', text.replace('#',''))
        else params.set(key, text)
      }
      const data = await get(props.run ? lookup() : '/assets?' + params)
      if (!current()) return
      rows.value = data.items
      used.value = data.used
      page.value = n
      total.value = data.total || 0
    }
    function search(n = 1) {
      return work('list', current => fetchList(current, n))
    }
    function reset() {
      Object.assign(filters, fresh())
      return search()
    }
    watch([() => props.run?.id, () => props.run?.state, () => props.libraryId], () => {
      generation++
      unsaved.clear()
      dialog.value = false
      busy.value = error.value = ''
      rows.value = []
      used.value = null
      reset()
    }, {immediate:true})
    onBeforeUnmount(() => generation++)

    function open(action, asset) {
      item.value = asset
      mode.value = action
      source.value = error.value = ''
      suggestion.value = null
      const key = editKey(action, asset)
      form.value = unsaved.get(key) || {...asset.content}
      if (asset.kind === 'rule' && ['new','edit'].includes(action)) unsaved.set(key, form.value)
      confirmed.value = false
      dialog.value = true
    }
    function draft(kind) {
      return work(kind, async current => {
        const data = await post(lookup() + '/preview', {kind})
        if (!current()) return
        open('new', {...props.run, kind, ...data, run_id:props.run.id})
        source.value = data.source
      })
    }
    function advise() {
      return work('ai', async current => {
        const data = await post('/runs/' + item.value.run_id + '/assets/preview', {kind:'rule', use_ai:true})
        if (!current()) return
        source.value = data.source
        suggestion.value = data.source === 'ai' ? data.content : null
      })
    }
    function choose(id) {
      planId.value = id
      version.value = plan.value?.version || item.value.version
      confirmed.value = false
    }
    function prepareReuse(asset) {
      return work('plans', async current => {
        const result = await get(endpoint(asset) + '/targets')
        if (!current()) return
        open('reuse', asset)
        plans.value = result.items
        choose(result.items.length === 1 ? result.items[0].id : null)
      })
    }
    function reuse() {
      if (!plan.value || !version.value.trim() || (different.value && !confirmed.value)) return
      return work('reuse', async current => {
        const batch = await post(endpoint(item.value) + '/reuse', {
          plan_id:plan.value.id, plan_version:plan.value.version, version:version.value.trim(),
          revision:item.value.revision, confirm_version_change:confirmed.value
        })
        if (!current()) return
        dialog.value = false
        emit('created', batch)
      })
    }
    function save() {
      return work('save', async current => {
        const asset = item.value
        const creating = mode.value === 'new'
        const path = creating ? lookup() : endpoint(asset) + '/' + mode.value
        const data = creating ? {kind:asset.kind} : {revision:asset.revision}
        if (creating || mode.value === 'edit') {
          if (asset.kind === 'rule') data.content = form.value
        } else data.confirmed = true
        await post(path, data)
        if (!current()) return
        unsaved.delete(editKey(mode.value, asset))
        dialog.value = false
        await fetchList(current, page.value)
        if (current() && !rows.value.length && page.value > 1) await fetchList(current, page.value - 1)
      })
    }
    return {kinds, states, fields, scope, actions, page, total, rows, used, busy, error, filters,
      eligible, ready, has, item, mode, dialog, form, source, suggestion, plans, planId, plan, version,
      confirmed, different, search, reset, open, draft, advise, choose, prepareReuse, reuse, save, fmt, center}
  },
  template: `
    <section v-if="!run || eligible || used || error" class="ea" :class="{'ec-card':!run}" aria-label="测试资产" :aria-busy="!!busy">
      <div class="ec-line">
        <h3>{{run ? '测试资产' : '我的测试资产'}}</h3>
        <div class="ec-actions">
          <el-button v-if="eligible && !has('rule')" type="primary" plain :disabled="!!busy" :loading="busy==='rule'"
            @click="draft('rule')">沉淀业务规则</el-button>
          <el-button v-if="eligible && run.mode==='live' && run.pilot && !has('script')" type="primary" plain
            :disabled="!!busy" :loading="busy==='script'" @click="draft('script')">沉淀 Playwright 脚本</el-button>
          <el-button v-if="run" type="primary" link :disabled="!!busy" @click="search()">刷新资产</el-button>
        </div>
      </div>
      <p v-if="eligible">核对稳定场景后再保存草稿。{{run.mode==='manual'?'手工记录仅可整理业务规则。':''}}审核后仅本人可复用。</p>
      <template v-if="!run">
        <p>从证据中心里已确认通过的记录沉淀资产。复用会创建新的待执行批次，不会沿用上次结果。</p>
        <form class="ea-search" @submit.prevent="search()">
          <div class="ec-actions">
            <el-input class="ea-query" v-model="filters.q" aria-label="用例标题或编号" placeholder="用例标题或编号" maxlength="512" clearable/>
            <el-select v-model="filters.kind" placeholder="全部类型" aria-label="资产类型" clearable>
              <el-option v-for="(label,value) in kinds" :key="value" :value="value" :label="label"/>
            </el-select>
            <el-select v-model="filters.status" placeholder="全部状态" aria-label="资产状态" clearable>
              <el-option v-for="(label,value) in states" :key="value" :value="value" :label="label"/>
            </el-select>
            <el-button type="primary" native-type="submit" :loading="busy==='list'" :disabled="!!busy">查找</el-button>
            <el-button :disabled="!!busy" @click="reset">重置</el-button>
          </div>
          <details class="ea-scope">
            <summary>按范围查找</summary>
            <div class="ea-filters">
              <label v-for="(label,key) in scope" :key="key">{{label}}
                <el-input v-model="filters[key]" clearable maxlength="128" :aria-label="label" placeholder="精确匹配"/>
              </label>
            </div>
          </details>
        </form>
      </template>
      <div v-if="error && !dialog" class="ec-error" role="alert">{{error}}</div>
      <p v-if="!run && !rows.length && !error" class="ea-empty" role="status">{{busy ? '正在查找…' : '未找到匹配的资产。可重置筛选，或在证据中心查看本人已核验通过的记录。'}}</p>
      <article v-for="asset in (used ? [used,...rows] : rows)" :key="asset.id" class="ea-row">
        <div class="ec-line">
          <div class="ec-actions">
            <strong>{{asset === used ? '本批次已引用 · ' : ''}}{{kinds[asset.kind]}} #{{asset.id}} · r{{asset.revision}}</strong>
            <span v-if="asset!==used" class="ec-mode" :class="{live:asset.status==='approved',simulation:asset.status==='draft'}">{{states[asset.status]}}</span>
          </div>
          <div class="ec-actions" v-if="asset!==used && asset.status!=='archived'">
            <el-button v-if="!asset.stale && asset.kind==='rule'" type="primary" link :disabled="!!busy" @click="open('edit',asset)">编辑</el-button>
            <el-button v-if="!asset.stale && asset.status==='draft'" type="primary" plain :disabled="!!busy" @click="open('approve',asset)">审核通过</el-button>
            <el-button v-else-if="!asset.stale" type="primary" :disabled="!!busy" @click="prepareReuse(asset)">复用</el-button>
            <el-button link :disabled="!!busy" @click="open('archive',asset)">归档</el-button>
          </div>
        </div>
        <p v-if="asset.stale && asset.status!=='archived'" class="ec-note">原用例或预期已变化，当前资产已停用。请用当前修订重新核验并沉淀。</p>
        <p>用例 #{{asset.case_id}} r{{asset.case_revision}} · {{asset.case_title}}
          <el-button v-if="asset.run_id!==run?.id" type="primary" link @click="$emit('trace', asset.run_id)">来源证据 #{{asset.run_id}}（{{asset.evidence_count}} 项）</el-button>
        </p>
        <p>{{asset.product}} / {{asset.module_name}} · {{asset.customer || '未指定客户'}} · {{asset.project || '未指定项目'}} · {{asset.environment}} · 适用版本 {{asset.version}}</p>
        <p v-if="asset.reviewed_by">{{asset.reviewed_by}} 于 {{fmt(asset.reviewed_at)}} 审核通过</p>
        <details class="ea-scope" :open="asset===used">
          <summary>条件、边界与断言{{asset.runner ? ' · 受控转赠脚本' : ''}}</summary>
          <dl class="ea-values">
            <template v-for="(label, key) in fields" :key="key"><dt>{{label}}</dt><dd>{{asset.content[key]}}</dd></template>
          </dl>
          <template v-if="asset.runner">
            <p>{{asset.runner}} · 本机配置需匹配以下参数，其他字段见项目的 transfer.example.json。</p>
            <pre>{{JSON.stringify(asset.parameters)}}</pre>
            <details v-if="asset.script" class="ea-scope">
              <summary>查看 Playwright 启动脚本</summary>
              <p>复制下面的脚本，在 KOne 项目根目录另存为 transfer-{{asset.id}}.cjs。只在获准的测试站点使用。</p>
              <pre tabindex="0">{{asset.script}}</pre>
              <p>复用后在新批次选择「浏览器实测」，生成配对码。在项目根目录执行下方命令，按提示登录、核对后亲自保存一次。保持页面可见，核对成功提示与同卡回读。跨版本请使用新批次中的脚本和配置。</p>
              <pre tabindex="0">node transfer-{{asset.id}}.cjs "$HOME/transfer.json" {{center}}</pre>
            </details>
          </template>
        </details>
      </article>
      <el-pagination v-if="!run && total>20" :current-page="page" :page-size="20" :total="total"
        layout="prev,pager,next" :disabled="!!busy" @current-change="search"/>

      <el-dialog v-model="dialog" :title="item ? actions[mode]+kinds[item.kind] : ''" append-to-body
        width="min(650px,95vw)" class="ec-dialog ea-dialog" top="6vh" :close-on-click-modal="false"
        :close-on-press-escape="!busy" :show-close="!busy" @closed="error=''">
        <template v-if="item">
          <strong>用例 #{{item.case_id}} r{{item.case_revision}} · {{item.case_title}}</strong>
          <p>执行 #{{item.run_id}} · {{item.product}} · {{item.environment}} · 适用版本 {{item.version}}</p>
          <template v-if="['new','edit'].includes(mode) && item.kind==='rule'">
            <div class="ec-line ea-pad">
              <span>请移除敏感信息，补齐实际适用范围。</span>
              <el-button :disabled="!!busy" :loading="busy==='ai'" @click="advise">本地 AI 建议</el-button>
            </div>
            <p v-if="source==='fallback'" role="status" class="ec-note">本地建议暂不可用，已保留当前草稿。可按原步骤和核验结果继续编辑。</p>
            <div v-if="suggestion" class="ec-review">
              <strong>待核对的本地建议</strong>
              <p v-for="(label,k) in fields" :key="k">{{label}}　{{suggestion[k]}}</p>
              <div class="ec-actions">
                <el-button @click="suggestion=null">保留原文</el-button>
                <el-button type="primary" plain @click="Object.assign(form,suggestion);suggestion=null">采用建议替换草稿</el-button>
              </div>
            </div>
            <el-form label-position="top" class="ea-pad" :disabled="!!busy" @submit.prevent>
              <el-form-item v-for="(label,key) in fields" :key="key" :label="label" required>
                <el-input v-model="form[key]" type="textarea" :autosize="{minRows:key==='assertions'?4:2,maxRows:8}"
                  :maxlength="key==='assertions'?12000:2000"/>
              </el-form-item>
            </el-form>
            <p>本地建议只读取原用例的步骤、预期、前提和核验结果。保存后需人工审核，不会发布到企业知识库。</p>
          </template>
          <template v-else>
            <dl class="ea-values">
              <template v-for="(label,key) in fields" :key="key"><dt>{{label}}</dt><dd>{{item.content[key]}}</dd></template>
            </dl>
            <p v-if="item.runner">固定模板 · {{item.runner}}。请在本人电脑配置测试站点，重新配对、登录并确认保存。</p>
          </template>
          <p v-if="mode==='approve'" class="ec-note">请确认场景已稳定，以上条件、边界及断言与原证据一致。审核通过后仅本人可复用。</p>
          <p v-if="mode==='archive'" class="ec-note">归档后不能再编辑或复用，已有批次和证据仍可追溯。</p>
          <template v-if="mode==='reuse'">
            <p v-if="!plans.length" class="ec-note">没有匹配的计划。请先将此用例修订加入同库、产品、客户、项目和环境匹配的进行中计划。</p>
            <template v-else>
              <p>{{item.customer || '未指定客户'}} · {{item.project || '未指定项目'}} · 范围与用例预期已核对。新批次从待执行开始。</p>
              <div class="ea-filters ea-pad">
                <label>匹配的测试计划
                  <el-select v-model="planId" filterable placeholder="选择计划" @change="choose" :disabled="!!busy">
                    <el-option v-for="p in plans" :key="p.id" :value="p.id" :label="p.name+' #'+p.id+' · '+(p.version || '未指定版本')"/>
                  </el-select>
                </label>
                <label>目标版本<el-input v-model="version" maxlength="64" @input="confirmed=false" :disabled="!!busy || !plan"/></label>
              </div>
              <div v-if="different && version.trim()" class="ec-note">
                <p>适用版本 {{item.version}} → 目标版本 {{version.trim()}}，计划版本 {{plan.version || '未指定'}}。请对照新版本的变更复核以上条件和断言。</p>
                <label><input type="checkbox" v-model="confirmed" :disabled="!!busy"> 已核对版本差异，确认本次仍适用</label>
              </div>
              <p v-if="plan && plan.version!==version.trim()">目标版本与计划版本不一致，结果仅保存在新批次。</p>
            </template>
          </template>
          <div v-if="error" class="ec-error" role="alert">{{error}}</div>
        </template>
        <template #footer>
          <el-button :disabled="!!busy" @click="dialog=false">取消</el-button>
          <el-button v-if="mode==='reuse'" type="primary" :loading="busy==='reuse'" @click="reuse"
            :disabled="!!busy || !plan || !version.trim() || (different && !confirmed)">创建执行批次</el-button>
          <el-button v-else :type="mode==='archive'?'danger':'primary'" :loading="busy==='save'" :disabled="!ready" @click="save">
            {{mode==='approve'?'确认审核通过':mode==='archive'?'确认归档':'保存草稿'}}
          </el-button>
        </template>
      </el-dialog>
    </section>
  `
}
