// Project bug lifecycle. The server owns routing and all status transitions.
window.DeliveryBugs = {
  name: 'DeliveryBugs',
  props: ['d','act','open','go','page','busy','focusId'],
  setup(p) {
    const {computed, ref, reactive, watch} = Vue
    const notifyScope = Vue.inject('deliveryScope',()=>{})
    const assistantRecord = Vue.inject('deliveryAssistantRecord',null)
    const categories = ['线上生产','非生产','迭代']
    const kinds = ['其他','代码错误','设计缺陷','界面优化','性能问题','配置问题','兼容性问题']
    const developer = ['前端B','前端C','后端']
    const verifying = ['待测试','待项目验证','待产品验证','待线上验证','待验收']
    const testStage = ['测试可启动','测试中','测试完毕']
    const project = computed(() => p.d.project)
    const roles = id => project.value.roles[id] || []
    const shared = computed(() => p.d.me === project.value.shared || roles(p.d.me).includes('公共账号'))
    const members = computed(() => p.d.users.filter(u => roles(u.id).length))
    const people = computed(() => new Map(members.value.map(u => [u.id, u.name || u.username])))
    const name = id => people.value.get(id) || (id ? '#' + id : '—')
    const reporters = computed(() => members.value.filter(u =>
      u.id !== project.value.shared && !roles(u.id).includes('公共账号')))
    const displayStatus = b => b.status === '待分流' && b.fixer ? '待指派测试' : b.status
    const severityOptions = ['致命','严重','一般','轻微']
    const tab = ref('Bug 清单'), selection = ref('')
    const today = new Date(Date.now() + 8 * 3600000).toISOString().slice(0,10)
    const periodEnd = ref(today)
    const shift = (days,base=periodEnd.value) => new Date(Date.parse(base) + days * 86400000).toISOString().slice(0,10)
    const periodStart = computed(() => shift(-13))
    const dated = computed(() => ['Bug 清单','数据核对'].includes(tab.value))
    const day = v => (v || '').slice(0,10)
    const defaults = {scope:'全部',category:'',status:'',module:'',text:'',focus:0,
      severity:'',priority:'',assignee:'',reporter:'',start:'',end:''}
    const filters = reactive({...defaults})
    function reset() {
      Object.assign(filters,defaults)
      selection.value = ''
      periodEnd.value = today
    }
    function recent(days) {
      filters.start = days ? shift(1-days,today) : ''
      filters.end = days ? today : ''
    }
    const invalidDates = computed(() => dated.value && filters.start && filters.end && filters.start > filters.end)
    const memberIds = field => [...new Set([...members.value.map(u => u.id),...p.d.bugs.map(b => b[field])].filter(Boolean))]
    const assignees = computed(() => memberIds('assignee'))
    const reportersInScope = computed(() => memberIds('reporter'))
    const mine = b => b.assignee === p.d.me
    const scopes = {
      '全部': () => true,
      '待我处理': mine,
      '我提出的': b => b.reporter === p.d.me || b.creator === p.d.me,
      '未关闭': b => b.status !== '已关闭',
      '重新激活': b => b.reopens > 0 && b.status !== '已关闭'
    }
    // Reports count events during the period, including closures of older issues.
    // Creation dates and the personal quick filters apply only where shown.
    const reportItems = computed(() => {
      const q = filters.text.trim().toLowerCase()
      return p.d.bugs.filter(b => {
        if (['category','module','severity','priority','assignee','reporter'].some(k =>
          filters[k] !== '' && filters[k] !== b[k])) return false
        if (dated.value && ((filters.start && day(b.created) < filters.start) ||
            (filters.end && day(b.created) > filters.end))) return false
        if (tab.value !== 'Bug 清单') return true
        if (filters.focus && ![b.id,b.story_id,b.task_id].includes(filters.focus)) return false
        return !q || ['#'+b.id,b.title,b.company,b.version,name(b.reporter),name(b.assignee),name(b.fixer)]
          .some(v => v && v.toLowerCase().includes(q))
      })
    })
    const counts = computed(() => Object.entries(scopes).map(([label, predicate]) =>
      ({label,count:reportItems.value.filter(predicate).length})))
    const scoped = computed(() => reportItems.value.filter(scopes[filters.scope]))
    const statusCounts = computed(() => {
      const values = new Map()
      for (const b of scoped.value) {
        const key = displayStatus(b)
        values.set(key,(values.get(key) || 0)+1)
      }
      // Preserve the selected filter if the last matching item has just advanced.
      if (filters.status && !values.has(filters.status)) values.set(filters.status,0)
      return [...values].map(([label,count]) => ({label,count}))
    })
    const listing = computed(() => scoped.value.filter(b => !filters.status || filters.status === displayStatus(b))
      .sort((a,b) => Number(a.status === '已关闭') - Number(b.status === '已关闭') ||
        a.priority - b.priority || b.id - a.id))

    const firstFixes = computed(() => {
      const fixes = new Map()
      for (const e of p.d.events || []) {
        if (e.title.startsWith('已修复，') && e.created &&
          (!fixes.has(e.target_id) || e.created < fixes.get(e.target_id))) fixes.set(e.target_id,e.created)
      }
      return fixes
    })
    // Service timestamps are local to Shanghai and contain no zone.
    const fixHours = b => (Date.parse(firstFixes.value.get(b.id)+'+08:00')-Date.parse(b.created+'+08:00')) / 3600000
    function span(end) {
      const start = shift(-13,end)
      const inside = v => day(v) >= start && day(v) <= end
      const reopens = new Map()
      for (const e of p.d.events || []) {
        if (inside(e.created) && e.title.includes('未通过，重新激活')) {
          reopens.set(e.target_id,(reopens.get(e.target_id)||0)+1)
        }
      }
      return {start,end,inside,reopens}
    }
    const period = computed(() => span(periodEnd.value))
    const metric = (label,items,value=items.length,group='') => ({label,items,value,key:group+'|'+label})
    function summary(items, label='', field='', window=period.value) {
      const key = label ? label + ' · ' : ''
      const {inside,end,reopens} = window
      const added = items.filter(b => inside(b.created))
      const closed = items.filter(b => inside(b.done_at))
      const pending = items.filter(b => b.created && day(b.created) <= end && (!b.done_at || day(b.done_at) > end))
      const reopened = items.filter(b => reopens.has(b.id))
      const times = reopened.reduce((n,b) => n + reopens.get(b.id),0)
      const cell = (title,rows,value) => metric(key+title,rows,value,field)
      return {label,cells:[
        cell('新增',added),
        cell('关闭',closed),
        cell('净增',items.filter(b => inside(b.created) !== inside(b.done_at)),added.length-closed.length),
        cell('重开次数',reopened,times),
        cell('期末未关闭',pending)
      ]}
    }
    const metrics = computed(() => summary(reportItems.value).cells)
    function groupSummary(field,labels=[]) {
      const groups = new Map(labels.map(k => [k,[]]))
      for (const b of reportItems.value) {
        const value = b[field] || '未填写'
        if (!groups.has(value)) groups.set(value,[])
        groups.get(value).push(b)
      }
      return [...groups].map(([k,items]) => summary(items,k,field))
    }
    const trend = computed(() => Array.from({length:6},(_,i) => {
      const window = span(shift((i-5)*14))
      return summary(reportItems.value,window.start+' 至 '+window.end,'trend',window)
    }))
    const tables = computed(() => tab.value === '双周报'
      ? [{name:'分类',groups:groupSummary('category',filters.category ? [] : categories)}]
      : [{name:'六期趋势',groups:trend.value},
         {name:'严重程度',groups:groupSummary('severity',severityOptions)},
         {name:'Bug 类型',groups:groupSummary('type')},
         {name:'所属模块',groups:groupSummary('module').sort((a,b) => b.cells[0].value-a.cells[0].value)}])
    const quality = computed(() => {
      if (tab.value !== '质量分析') return []
      const severe = b => ['致命','严重'].includes(b.severity)
      const fixed = reportItems.value.filter(b => period.value.inside(firstFixes.value.get(b.id)) && fixHours(b) >= 0)
      const mean = fixed.length ? +(fixed.reduce((total,b) => total + fixHours(b),0)/fixed.length).toFixed(2)+' 小时' : '—'
      return [
        metric('本期新增致命或严重',metrics.value[0].items.filter(severe)),
        metric('期末致命或严重未关闭',metrics.value[4].items.filter(severe)),
        metric('平均首次修复耗时',fixed,mean),
        metric('24 小时内',fixed.filter(b => fixHours(b) <= 24)),
        metric('超过 24 至 72 小时',fixed.filter(b => fixHours(b)>24 && fixHours(b)<=72)),
        metric('超过 72 小时',fixed.filter(b => fixHours(b)>72))
      ]
    })
    const checks = computed(() => {
      const fields = ['module','severity','source','environment','impact','version','company','terminal',
        'probability','occurred_at','steps','actual','expected','priority','type']
      const stories = new Set(p.d.stories.map(s => s.id))
      const tasks = new Map(p.d.tasks.map(t => [t.id,t]))
      const check = (label,predicate) => metric(label,reportItems.value.filter(predicate))
      return [
        check('未确认',b => !b.fixer && ['待分流','待产品澄清'].includes(b.status)),
        check('超期未关闭',b => b.status !== '已关闭' && b.end && b.end < today),
        check('缺少基本信息',b => fields.some(field => !b[field])),
        check('提出人或经办人无效',b => !people.value.has(b.reporter) || b.status !== '已关闭' && !people.value.has(b.assignee)),
        check('迭代需求或任务不匹配',b => b.category === '迭代' &&
          (!stories.has(b.story_id) || tasks.get(b.task_id)?.story_id !== b.story_id)),
        check('重开原因或证据缺失',b => b.reopens > 0 && (!b.failure_note || !b.failure_evidence)),
        check('未关闭且无模块测试分工',b => b.status !== '已关闭' && b.category !== '迭代' && !project.value.qa_map[b.module]),
        check('未设置截止日期（选填）',b => b.status !== '已关闭' && !b.end),
        check('缺少脱敏截图（选填）',b => !b.screenshot)
      ]
    })
    const details = computed(() => {
      if (!selection.value || tab.value === 'Bug 清单') return null
      const cells = tab.value === '数据核对' ? checks.value : [
        ...metrics.value,...quality.value,...tables.value.flatMap(t => t.groups.flatMap(g => g.cells))]
      return cells.find(c => c.key === selection.value)
    })
    const drill = m => {selection.value = m.key}
    const rows = computed(() => tab.value === 'Bug 清单' ? listing.value : details.value?.items || [])
    watch([tab,filters,periodEnd], () => {selection.value = ''})

    function exportCSV() {
      if (invalidDates.value) return
      const data = []
      if (!dated.value && !details.value) {
        data.push(['分类','统计开始','统计结束','维度','分组','指标','值'])
        const entry = (dimension,label,m) => data.push([filters.category || '全部',periodStart.value,
          periodEnd.value,dimension,label,m.label,m.value])
        for (const m of [...metrics.value,...quality.value]) entry('汇总','',m)
        for (const t of tables.value) for (const g of t.groups) for (const m of g.cells) entry(t.name,g.label,m)
      } else {
        const audit = tab.value === '数据核对'
        const hits = new Map()
        if (audit) for (const check of checks.value) for (const b of check.items) {
          if (!hits.has(b.id)) hits.set(b.id,[])
          hits.get(b.id).push(check.label)
        }
        const items = audit && !details.value ? reportItems.value : rows.value
        data.push(['编号','标题','分类','所属模块','Bug 类型','严重程度','优先级','当前状态','当前指派',
          '实际提出人','创建时间','截止日期','首次修复时间','首次修复耗时（小时）','关闭时间','统计项','核对结果'])
        for (const b of items) data.push([b.id,b.title,b.category,b.module,b.type,b.severity,'P'+b.priority,
          displayStatus(b),name(b.assignee),name(b.reporter),b.created,b.end,firstFixes.value.get(b.id),
          fixHours(b) >= 0 ? +fixHours(b).toFixed(2) : '',b.done_at,details.value?.label,hits.get(b.id)?.join('、')])
      }
      const cell = v => {
        let value = String(v ?? '')
        if (typeof v === 'string' && /^\s*[=+@-]/.test(value)) value = "'"+value
        return '"'+value.replaceAll('"','""')+'"'
      }
      const link = document.createElement('a')
      const text = '\uFEFF' + data.map(row => row.map(cell).join(',')).join('\r\n')
      link.href = URL.createObjectURL(new Blob([text],{type:'text/csv;charset=utf-8'}))
      const {kind, product, title} = project.value
      const prefix = kind === 'product' ? product.replace(/[\\/:*?"<>|\x00-\x1f]+/g,'_') : title
      link.download = [prefix,filters.category || '全部',tab.value,details.value ? '明细' : ''].filter(Boolean).join('-')+'.csv'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href),2000)
    }

    const visible = ref(false), selected = ref(0), draft = ref({})
    // Hold the original form during a refresh, including evidence for a superseded verification round.
    const current = ref(null), conflict = ref(''), customBuild = ref(false)
    const linkedVersion = computed(() => {
      if (draft.value.category !== '迭代') return null
      const story = p.d.stories.find(s => s.id === draft.value.story_id)
      const sprint = p.d.iterations.find(i => i.id === story?.iteration_id)
      return p.d.versions?.find(v => v.id === sprint?.version_id)
    })
    function toggleBuild() {
      customBuild.value = !customBuild.value
      draft.value.version = customBuild.value ? '' : linkedVersion.value.title
    }
    const prod = computed(() => (current.value || draft.value).category === '线上生产')
    const iteration = computed(() => draft.value.category === '迭代')
    const canProduct = computed(() => roles(draft.value.reporter).includes('产品'))
    const stories = computed(() => {
      const active = new Set(p.d.iterations.filter(it => it.status === '进行中').map(it => it.id))
      return p.d.stories.filter(s => {
        if (iteration.value) return active.has(s.iteration_id) && testStage.includes(s.status)
        return prod.value || !testStage.includes(s.status)
      })
    })
    const developments = computed(() => p.d.tasks.filter(t => t.story_id === draft.value.story_id && developer.includes(t.type)))
    const executor = t => t.done_by || t.assignee
    const canAsk = b => mine(b) && b.category === '迭代' && b.status === '待修复' && b.fixer === p.d.me
    const action = computed(() => {
      const b = current.value
      if (!b) return selected.value ? '' : 'bug_create'
      if (!mine(b)) return ''
      if (b.status === '待分流') {
        if (b.fixer) return 'bug_route'
        if (draft.value.mode === '请产品澄清') return 'bug_clarify'
        if (['转需求','转工单'].includes(draft.value.mode)) return 'bug_transfer'
        return 'bug_assign'
      }
      if (b.status === '待产品澄清') return 'bug_answer'
      if (canAsk(b) && draft.value.mode === '请产品确认') return 'bug_clarify'
      if (b.status === '待修复') return 'bug_fix'
      if (b.status === '待发版') return 'bug_release'
      return verifying.includes(b.status) ? 'bug_verify' : ''
    })
    function button(b) {
      if (!mine(b)) return '查看'
      return {'待分流':b.fixer ? '指派测试':'分流处理','待产品澄清':'答复澄清','待修复':'提交修复','待发版':'登记发版',
        '待测试':'测试验证','待验收':'提出人验收'}[b.status] || b.status.slice(1)
    }
    const submitLabel = computed(() => {
      switch (action.value) {
        case 'bug_create': return '提交 Bug'
        case 'bug_verify': return draft.value.passed === false ? '重新激活' : '提交验证'
        case 'bug_assign':
        case 'bug_transfer':
        case 'bug_clarify': return draft.value.mode
        default: return action.value ? button(current.value) : ''
      }
    })
    const candidates = computed(() => members.value.filter(u => action.value === 'bug_route'
      ? u.id !== current.value.fixer && roles(u.id).includes('测试')
      : developer.some(r => roles(u.id).includes(r))))
    const destinations = computed(() => {
      const b = current.value || draft.value
      if (b.resolution) return '原单已关闭 · ' + b.resolution
      if (b.category === '迭代') {
        if (action.value === 'bug_clarify' || b.status === '待产品澄清') {
          const pm = b.status === '待产品澄清' ? b.assignee : project.value.pm
          return '产品经理 ' + name(pm) + ' 答复后，交回原修复人 ' + name(b.fixer) + '。提交修复后仍需测试验证。'
        }
        return '直接指派开发任务执行人 → 测试验证 → 关闭'
      }
      if (b.category === '非生产') return '研发负责人分流 → 修复 → 原环境测试 → ' + (b.acceptance ? '提出人验收 → ' : '') + '关闭'
      const release = (action.value === 'bug_fix' ? draft.value.release_required : b.release_required) !== false
      const owner = b.source === '产品' ? '产品验证' : '项目验证'
      return '修复 → 测试验证 → ' + owner + ' → ' + (release ? '发版' : '无需发版') + ' → 线上验证 → 关闭'
    })
    function changeCategory(category) {
      const production = category === '线上生产'
      if (iteration.value || category === '迭代') draft.value.version = ''
      customBuild.value = false
      Object.assign(draft.value, {
        category, environment:production ? '生产' : '测试', story_id:0, task_id:0, acceptance:false,
        source:production ? (canProduct.value ? '产品' : '项目组') : category === '迭代' ? '迭代' : '日常'
      })
    }
    function changeStory() {
      const sr = stories.value.find(s => s.id === draft.value.story_id)
      if (sr) draft.value.module = sr.module
      draft.value.task_id = 0
      if (iteration.value) {
        customBuild.value = !linkedVersion.value
        draft.value.version = linkedVersion.value?.title || ''
      }
    }
    function create(storyId = 0) {
      selected.value = 0
      current.value = null
      conflict.value = ''
      draft.value = {
        reporter:shared.value ? 0 : p.d.me, module:project.value.modules[0] || '',
        priority:2, type:'其他', severity:'一般', end:'', probability:'必现',
        occurred_at:new Date(Date.now() + 8 * 3600000).toISOString().slice(0,16)
      }
      changeCategory(storyId ? '迭代' : project.value.shared || canProduct.value ? '线上生产' : '非生产')
      if (storyId && stories.value.some(s => s.id === storyId)) {
        draft.value.story_id = storyId
        changeStory()
      }
      visible.value = true
    }
    function inspect(b, ask = false) {
      notifyScope(b.id)
      selected.value = b.id
      current.value = {...b}
      conflict.value = ''
      const mode = canAsk(b) ? (ask ? '请产品确认' : '提交修复') : '指派修复'
      draft.value = {stage:b.status, mode, type:b.type, qa:0, fixer:0, passed:null, note:'', fixNote:'', evidence:'',
        release_required:b.release_required !== false,
        environment:prod.value && b.status !== '待线上验证' ? '测试' : b.environment}
      visible.value = true
    }
    watch([() => project.value.id, () => p.focusId], ([,id]) => {
      visible.value = false
      tab.value = 'Bug 清单'
      reset()
      if (id < 0) create(-id)
      if (id > 0) {
        const b = p.d.bugs.find(b => b.id === id)
        // A desk lookup should keep chat available, without opening an edit dialog.
        if (b && assistantRecord?.value !== id) inspect(b)
        else filters.focus = id
      }
    }, {immediate:true})
    watch(()=>filters.focus, (id,previous)=>{
      if(!id && previous && p.focusId===previous) notifyScope()
    })
    const stale = computed(() => !!selected.value &&
      JSON.stringify(current.value) !== JSON.stringify(p.d.bugs.find(b => b.id === selected.value)))
    async function submit() {
      if (p.busy || !action.value || stale.value) return
      const x = draft.value
      const fields = {
        bug_create:x, bug_assign:{fixer:x.fixer,type:x.type}, bug_route:{qa:x.qa},
        bug_clarify:{note:x.note}, bug_answer:{note:x.note}, bug_transfer:{destination:x.mode,note:x.note},
        bug_fix:{note:x.fixNote,release_required:x.release_required},
        bug_verify:{stage:x.stage,passed:x.passed,note:x.note,evidence:x.evidence,environment:x.environment},
        bug_release:{version:x.version,note:x.note}
      }
      const payload = {op:action.value, id:selected.value, ...fields[action.value]}
      if (action.value === 'bug_create' && iteration.value) payload.version_id = linkedVersion.value?.id || 0
      const result = await p.act(payload, project.value, refreshed => {
        if (refreshed && action.value === 'bug_create' && iteration.value && payload.version_id !== (linkedVersion.value?.id || 0)) {
          if (!customBuild.value) draft.value.version = linkedVersion.value?.title || ''
          if (!linkedVersion.value) customBuild.value = true
          conflict.value = '迭代关联版本有变，已保留问题描述。请核对影响版本和测试包号。'
          return
        }
        conflict.value = refreshed ? '已刷新团队数据，已保留填写内容。请核对后再提交。' : '刷新失败，已保留填写内容。请稍后重试。'
      })
      if (result) {
        if (!selected.value) {reset(); tab.value = 'Bug 清单'}
        visible.value = false
      }
    }
    return {tab,selection,today,shift,periodStart,periodEnd,metrics,quality,tables,checks,
      severityOptions,dated,invalidDates,recent,assignees,reportersInScope,exportCSV,
      reportItems,details,drill,categories,kinds,project,roles,shared,name,reporters,statusCounts,filters,reset,mine,counts,rows,
      visible,selected,draft,current,prod,iteration,canProduct,stories,developments,executor,action,
      conflict,linkedVersion,customBuild,toggleBuild,displayStatus,canAsk,button,submitLabel,candidates,destinations,changeCategory,changeStory,create,inspect,stale,submit}
  },
  template: `
    <section class="rd-panel rdb">
      <div class="rd-bar">
        <div class="rdb-tabs rdb-pages" aria-label="Bug 视图">
          <button v-for="v in ['Bug 清单','双周报','质量分析','数据核对']" :key="v" :aria-pressed="tab===v" @click="tab=v">{{v}}</button>
        </div>
        <span class="rd-spacer"></span>
        <button class="rd-btn" :disabled="!!invalidDates" @click="exportCSV">导出 CSV</button>
        <button class="rd-btn primary" :disabled="busy || !roles(d.me).length" @click="create()">提交 Bug</button>
      </div>
      <div class="rd-bar rdb-filters">
        <select v-model="filters.category" :aria-label="tab==='Bug 清单'?'筛选分类':'汇总分类'"><option value="">全部分类</option>
          <option v-for="v in categories" :key="v">{{v}}</option></select>
        <select v-model="filters.module" aria-label="筛选模块"><option value="">全部模块</option>
          <option v-for="v in project.modules" :key="v">{{v}}</option></select>
        <select v-model="filters.severity" aria-label="筛选严重程度"><option value="">全部严重程度</option>
          <option v-for="v in severityOptions" :key="v">{{v}}</option></select>
        <select v-model="filters.priority" aria-label="筛选优先级"><option value="">全部优先级</option>
          <option v-for="v in 4" :key="v" :value="v">P{{v}}</option></select>
        <select v-model="filters.assignee" aria-label="筛选当前指派"><option value="">全部指派</option><option :value="0">未指派</option>
          <option v-for="v in assignees" :key="v" :value="v">{{name(v)}}</option></select>
        <select v-model="filters.reporter" aria-label="筛选实际提出人"><option value="">全部提出人</option>
          <option v-for="v in reportersInScope" :key="v" :value="v">{{name(v)}}</option></select>
        <button class="rd-link" @click="reset()">重置</button>
      </div>
      <div v-if="dated" class="rd-bar rdb-date">
        <span class="rd-muted">创建日期</span>
        <input type="date" v-model="filters.start" aria-label="创建起日">
        <span>至</span>
        <input type="date" v-model="filters.end" aria-label="创建止日">
        <button class="rd-btn small" @click="recent(14)">近两周</button>
        <button class="rd-btn small" @click="recent(30)">扩大至 30 天</button>
        <button class="rd-link" @click="recent(0)">全部日期</button>
        <span v-if="invalidDates" class="rdb-alert" role="alert">创建起日不能晚于止日</span>
      </div>
      <div v-else class="rd-bar rdb-date">
        <button class="rd-btn small" @click="periodEnd=shift(-14)">前两周</button>
        <b>{{periodStart}} 至 {{periodEnd}}</b>
        <button class="rd-btn small" :disabled="periodEnd===today" @click="periodEnd=shift(14)">后两周</button>
        <button class="rd-link" @click="periodEnd=today">最近 14 天</button>
        <span class="rd-spacer"></span>
        <span class="rd-muted">按事件时间统计，不限创建日期。{{details?'导出当前明细':'导出当前汇总'}}</span>
      </div>
      <template v-if="tab==='Bug 清单'">
        <div class="rdb-tabs" aria-label="Bug 范围">
          <button v-for="item in counts" :key="item.label" :aria-pressed="filters.scope===item.label"
              @click="filters.scope=item.label;filters.status=''">{{item.label}} <b>{{item.count}}</b></button>
          <span class="rd-spacer"></span>
          <input v-model="filters.text" type="search" placeholder="编号、标题、公司、版本或成员" aria-label="搜索 Bug">
          <select v-model="filters.status" aria-label="筛选状态"><option value="">全部状态</option>
            <option v-for="item in statusCounts" :key="item.label">{{item.label}}</option></select>
        </div>
        <div class="rdb-tabs rdb-states" aria-label="按状态统计">
          <button v-for="item in statusCounts" :key="item.label" :aria-pressed="filters.status===item.label"
            @click="filters.status=filters.status===item.label?'':item.label">{{item.label}} <b>{{item.count}}</b></button>
          <span v-if="filters.focus" class="rd-tag">关联 #{{filters.focus}}</span>
          <span class="rd-spacer"></span><span class="rd-muted" aria-live="polite">共 {{rows.length}} 条</span>
        </div>
      </template>
      <template v-else>
        <p v-if="tab==='数据核对'" class="rd-muted">核对 {{reportItems.length}} 张原单。未确认指尚未指派修复人的待分流或待产品澄清问题。超期按今天判断。选填项缺失不会阻止流转。</p>
        <div v-if="tab==='数据核对'" class="rdb-checks">
          <button v-for="m in checks" :key="m.label" :aria-pressed="selection===m.key" @click="drill(m)">
            <span>{{m.label}}</span><b>{{m.value}}</b>
          </button>
        </div>
        <template v-else>
          <div class="rdb-metrics">
            <button v-for="m in metrics" :key="m.label" :aria-pressed="selection===m.key" @click="drill(m)">
              <span>{{m.label}}</span><b>{{m.value}}</b>
            </button>
          </div>
          <p class="rd-muted">按北京时间统计。关闭含转单，净增为新增减关闭。重开按验证未通过的次数计算，明细按 Bug 去重。</p>
          <template v-if="tab==='质量分析'">
            <div class="rdb-checks rdb-quality">
              <button v-for="m in quality" :key="m.key" :aria-pressed="selection===m.key" @click="drill(m)">
                <span>{{m.label}}</span><b>{{m.value}}</b>
              </button>
            </div>
            <p class="rd-muted">修复耗时从创建到首次提交修复，按自然小时统计。仅纳入本期首次提交修复的原单，重开不重复计算。</p>
          </template>
          <div :class="{'rd-split':tab==='质量分析'}">
            <div class="rd-scroll" :class="{'rdb-trend':t.name==='六期趋势'}" v-for="t in tables" :key="t.name">
              <table class="rd-table rdb-breakdown">
                <thead><tr><th>{{t.name}}</th><th>新增</th><th>关闭</th><th>净增</th><th>重开次数</th><th>期末未关闭</th></tr></thead>
                <tbody><tr v-for="g in t.groups" :key="g.label"><td>{{g.label}}</td>
                  <td v-for="m in g.cells" :key="m.label">
                    <button class="rd-link" :aria-label="m.label+' '+m.value" :aria-pressed="selection===m.key" @click="drill(m)">{{m.value}}</button>
                  </td>
                </tr></tbody>
              </table>
            </div>
          </div>
        </template>
        <div class="rd-bar rdb-drill" v-if="details">
          <strong>{{details.label}} · {{rows.length}} 张原单</strong>
          <span class="rd-muted">{{details.label.endsWith('净增')?'只列期内新增或关闭其中一项的原单。':''}}显示当前状态</span>
          <span class="rd-spacer"></span><button class="rd-link" @click="selection=''">收起明细</button>
        </div>
        <p v-else class="rd-muted">点击统计项查看对应 Bug 明细。</p>
      </template>
      <div v-if="rows.length" class="rd-scroll">
        <table class="rd-table rdb-table">
          <thead><tr><th>优先级 / 严重程度</th><th>Bug 标题 / 影响版本</th><th>分类 / 环境</th><th>提出人</th>
            <th>当前状态</th><th>经办人</th><th>操作</th></tr></thead>
          <tbody><tr v-for="b in rows" :key="b.id">
            <td><span class="rd-tag" :class="{bad:b.priority===1,warn:b.priority===2}">P{{b.priority}}</span><div class="rd-muted">{{b.severity}}</div></td>
            <td><button class="rd-link" @click="inspect(b)">#{{b.id}} {{b.title}}</button>
              <div class="rd-muted">{{b.module}} · {{b.version}} · {{b.company}}</div></td>
            <td>{{b.category}}<div class="rd-muted">{{b.environment}} · {{b.source}}</div></td>
            <td>{{name(b.reporter)}}</td>
            <td><span class="rd-tag" :class="{ok:b.status==='已关闭',warn:mine(b)}">{{displayStatus(b)}}</span>
              <div v-if="b.resolution" class="rd-muted">{{b.resolution}} #{{b.ticket_id || b.request_id}}</div>
              <div v-if="b.reopens" class="rd-muted">重新激活 {{b.reopens}} 次</div></td>
            <td>{{name(b.assignee)}}<div v-if="b.end" class="rd-muted">{{b.end}} 截止</div></td>
            <td><div class="rd-bar"><button class="rd-btn small" :class="{primary:mine(b)}" @click="inspect(b)">{{button(b)}}</button>
              <button v-if="canAsk(b)" class="rd-link" @click="inspect(b,true)">请产品确认</button>
              <button class="rd-link" @click="open(b.id)">历史</button></div></td>
          </tr></tbody>
        </table>
      </div>
      <div v-else-if="tab!=='Bug 清单' && details" class="rd-empty">本项没有对应原单。</div>
      <div v-else-if="tab==='Bug 清单'" class="rd-empty">{{d.bugs.length ? '没有符合条件的 Bug，请调整筛选范围。' : '暂无 Bug。提交时请根据发生环境和测试目的选择分类。'}}</div>
    </section>

    <el-dialog class="rd-dialog rdb-dialog" append-to-body destroy-on-close width="min(780px, 96vw)"
      v-model="visible" :title="current ? '#' + current.id + ' ' + current.title : '提交 Bug'"
      :close-on-click-modal="false" top="4vh">
      <form id="rd-bug-form" @submit.prevent="submit">
        <div v-if="!selected" class="rd-fields">
          <label>Bug 分类<select :value="draft.category" @change="changeCategory($event.target.value)">
            <option v-for="v in categories" :key="v">{{v}}</option></select></label>
          <label>发生环境<select v-model="draft.environment" :disabled="prod">
            <option v-if="prod">生产</option><template v-else><option>UAT</option><option>测试</option></template></select></label>
          <div class="rd-wide rdb-flow">
            <strong>{{destinations}}</strong>
            <div>{{prod ? '无需发版也要先经测试和业务验证。' : '测试当前研发需求时，即使在 UAT 发现，也请选择迭代 Bug。'}}</div>
          </div>
          <label v-if="shared">实际提出人<select v-model="draft.reporter" required
              @change="prod && (draft.source=canProduct?'产品':'项目组')">
            <option disabled :value="0">选择成员</option><option v-for="u in reporters" :key="u.id" :value="u.id">{{name(u.id)}}</option>
          </select></label>
          <label v-else>提出人<input :value="name(d.me)" readonly></label>
          <label v-if="prod">提出方<select v-model="draft.source">
            <option>项目组</option><option v-if="canProduct">产品</option></select></label>
          <label v-else-if="!iteration">发现环节<select v-model="draft.source">
            <option>日常</option><option>演示</option><option>联调</option></select></label>
          <div v-if="prod && draft.source==='项目组' && !project.shared" role="alert" class="rd-wide rdb-alert">
            请先在「{{ project.kind==='product' ? '产品团队 → 编辑团队' : '项目设置' }}」中指定公共账号，用于项目验证。</div>
          <label v-if="draft.category==='非生产'" class="rd-wide">测试通过后
            <select v-model="draft.acceptance"><option :value="false">直接关闭</option><option :value="true">由实际提出人验收</option></select>
          </label>
          <label class="rd-wide">标题<input v-model.trim="draft.title" required maxlength="200" placeholder="例如，连续提交订单时重复扣款"></label>
          <label :class="{'rd-wide':iteration}">关联研发需求（SR）<select v-model="draft.story_id" @change="changeStory">
            <option :disabled="iteration" :value="0">{{iteration?'请选择测试阶段的研发需求':'不关联'}}</option>
            <option v-for="s in stories" :key="s.id" :value="s.id">#{{s.id}} {{s.title}}</option>
          </select></label>
          <label v-if="iteration" class="rd-wide">对应开发任务<select v-model="draft.task_id">
            <option disabled :value="0">选择开发任务，直接指派给执行人</option>
            <option v-for="t in developments" :key="t.id" :value="t.id">#{{t.id}} {{t.title}} · {{name(executor(t))}}</option>
          </select></label>
          <label>所属模块<select v-model="draft.module" required :disabled="!!draft.story_id">
            <option v-for="v in project.modules" :key="v">{{v}}</option></select></label>
          <label>优先级<select v-model="draft.priority">
            <option v-for="n in 4" :key="n" :value="n">P{{n}}</option></select></label>
          <label>Bug 类型<select v-model="draft.type"><option v-for="v in kinds" :key="v">{{v}}</option></select></label>
          <label>严重程度<select v-model="draft.severity"><option>致命</option><option>严重</option><option>一般</option><option>轻微</option></select></label>
          <label>截止日期（选填）<input v-model="draft.end" type="date"></label>
          <label>发生时间（北京时间）<input v-model="draft.occurred_at" required type="datetime-local" step="60"></label>
          <label>复现概率<select v-model="draft.probability"><option>必现</option><option>高频</option><option>偶现</option><option>仅一次</option><option>未知</option></select></label>
          <div class="rdb-version">
            <label>影响版本<input v-model.trim="draft.version" maxlength="100" required
              :readonly="iteration && (!draft.story_id || (!!linkedVersion && !customBuild))"
              :placeholder="iteration && !linkedVersion ? (draft.story_id ? '迭代未关联版本，请填写实际测试包号' : '请先选择研发需求') : ''"></label>
            <div v-if="linkedVersion" class="rd-bar">
              <small v-if="customBuild">目标版本 {{linkedVersion.title}}</small>
              <button type="button" class="rd-link" @click="toggleBuild">{{customBuild?'使用目标版本':'另填测试包号'}}</button>
            </div>
          </div>
          <label>公司<input v-model.trim="draft.company" maxlength="100" required></label>
          <label>终端<input v-model.trim="draft.terminal" maxlength="100" required placeholder="例如，iOS 18 / Safari"></label>
          <label>影响范围<input v-model.trim="draft.impact" required maxlength="500"></label>
          <label class="rd-wide">复现步骤<textarea v-model.trim="draft.steps" required maxlength="4000" rows="3"></textarea></label>
          <label>实际结果<textarea v-model.trim="draft.actual" required maxlength="4000" rows="2"></textarea></label>
          <label>预期结果<textarea v-model.trim="draft.expected" required maxlength="4000" rows="2"></textarea></label>
          <label class="rd-wide">脱敏截图链接（选填）<input v-model.trim="draft.screenshot" type="url" maxlength="1000" placeholder="仅粘贴可在团队内共享的脱敏链接"></label>
        </div>
        <template v-else-if="current">
          <div class="rd-bar">
            <span class="rd-tag">{{displayStatus(current)}}</span>
            <span>{{name(current.assignee)}}</span><span class="rd-spacer"></span>
            <span>{{current.category}} · {{current.source}} · P{{current.priority}}</span>
          </div>
          <div class="rdb-flow">{{destinations}}</div>
          <dl class="rdb-detail">
            <dt>发生信息</dt><dd>{{(current.occurred_at || '未填写').replace('T',' ')}} · {{current.environment}} · {{current.company}} · {{current.terminal}}</dd>
            <dt>影响范围</dt><dd>{{current.impact}} · {{current.version}} · {{current.module}}</dd>
            <dt>问题类型</dt><dd>{{current.type}} · {{current.severity}} · {{current.probability}}<span v-if="current.end"> · {{current.end}} 截止</span></dd>
            <dt>提出人</dt><dd>{{name(current.reporter)}}<span v-if="current.creator!==current.reporter">（{{name(current.creator)}} 提交）</span></dd>
            <template v-if="current.story_id"><dt>关联工作</dt><dd>
              <button type="button" class="rd-link" @click="go('研发需求',current.story_id)">SR #{{current.story_id}}</button>
              <button v-if="current.task_id" type="button" class="rd-link" @click="go('任务与测试',current.task_id)">任务 #{{current.task_id}}</button>
            </dd></template>
            <template v-if="current.resolution"><dt>分流结果</dt><dd>
              <button type="button" class="rd-link" @click="go('需求与工单',current.ticket_id || current.request_id)">{{current.resolution}} #{{current.ticket_id || current.request_id}}</button>
            </dd></template>
            <template v-if="current.question"><dt>澄清问题</dt><dd>{{current.question}}</dd></template>
            <template v-if="current.answer"><dt>产品答复</dt><dd>{{current.answer}}</dd></template>
            <dt>复现步骤</dt><dd>{{current.steps}}</dd>
            <dt>实际结果</dt><dd>{{current.actual}}</dd>
            <dt>预期结果</dt><dd>{{current.expected}}</dd>
            <template v-if="current.screenshot"><dt>脱敏截图</dt>
              <dd><a class="rd-link" :href="current.screenshot" rel="noopener noreferrer" target="_blank">打开截图 ↗</a></dd></template>
            <template v-if="current.fix_note"><dt>修复说明</dt><dd>{{name(current.fixer)}} · {{current.fix_note}}</dd></template>
            <template v-if="current.release_version"><dt>发版版本</dt><dd>{{current.release_version}} · {{name(current.released_by)}} · {{current.released_at.replace('T',' ')}}</dd></template>
            <template v-if="current.reopens"><dt>重新激活</dt><dd>{{current.reopens}} 次 · 最近未通过原因：{{current.failure_note}}<br>证据：{{current.failure_evidence}}</dd></template>
          </dl>
          <div v-if="action" class="rd-fields rdb-action">
            <label v-if="canAsk(current)" class="rd-wide">处理方式
              <select v-model="draft.mode">
                <option>提交修复</option><option>请产品确认</option>
              </select>
            </label>
            <strong v-else class="rd-wide">{{button(current)}}</strong>
            <label v-if="current.status==='待分流' && !current.fixer" class="rd-wide">处理方式
              <select v-model="draft.mode" @change="draft.note=''">
                <option>指派修复</option><option>请产品澄清</option><option>转工单</option><option>转需求</option>
              </select>
            </label>
            <template v-if="action==='bug_transfer'">
              <div class="rd-wide rdb-alert">仅用于误报的 Bug。将关闭此单并保留记录，创建{{draft.mode==='转需求'?'用户需求':'技术支持工单'}}，
                指派给 {{name(draft.mode==='转需求'?project.pm:project.lead)}}。</div>
              <label class="rd-wide">转单原因<textarea v-model.trim="draft.note" required rows="3" maxlength="1000"></textarea></label>
            </template>
            <label v-else-if="action==='bug_clarify' || action==='bug_answer'" class="rd-wide">
              {{action==='bug_answer'?'产品答复':'需要产品澄清的问题'}}
              <textarea v-model.trim="draft.note" required rows="3" maxlength="1000"></textarea>
            </label>
            <template v-else-if="action==='bug_assign' || action==='bug_route'">
              <label v-if="action==='bug_assign'" class="rd-wide">确认 Bug 类型
                <select v-model="draft.type"><option v-for="v in kinds" :key="v">{{v}}</option></select>
              </label>
              <span v-if="action==='bug_route'" class="rd-wide rd-muted">模块没有可独立验证的测试人员，请指派修复人以外的测试人员。</span>
              <label class="rd-wide">{{action==='bug_assign'?'修复人':'测试人员'}}
                <select v-model="draft[action==='bug_assign'?'fixer':'qa']">
                  <option disabled :value="0">{{candidates.length?'请选择':'暂无合适成员，请先核对团队角色'}}</option>
                  <option v-for="u in candidates" :key="u.id" :value="u.id">{{name(u.id)}} · {{roles(u.id).join(' / ')}}</option>
                </select>
              </label>
            </template>
            <template v-else-if="action==='bug_fix'">
              <label v-if="prod" class="rd-wide">发版要求<select v-model="draft.release_required">
                <option :value="true">需发版</option><option :value="false">无需发版，仍需测试、业务和线上验证</option>
              </select></label>
              <label class="rd-wide">修复说明<textarea v-model.trim="draft.fixNote" required rows="3" maxlength="2000" placeholder="原因、修复内容和验证方法"></textarea></label>
            </template>
            <template v-else-if="action==='bug_release'">
              <label class="rd-wide">发版版本<input v-model.trim="draft.version" maxlength="100" required></label>
              <label class="rd-wide">发版记录<textarea v-model.trim="draft.note" maxlength="2000" rows="3" required placeholder="记录已完成的上线内容和对应发布单"></textarea></label>
            </template>
            <template v-else-if="action==='bug_verify'">
              <label>验证环境<select v-model="draft.environment" :disabled="!prod || current.status==='待线上验证'">
                <template v-if="prod && current.status==='待线上验证'"><option>生产</option></template>
                <template v-else><option>测试</option><option>UAT</option></template>
              </select></label>
              <label>验证结论<select v-model="draft.passed">
                <option disabled :value="null">请选择结论</option>
                <option :value="true">通过</option><option :value="false">不通过，退回原修复人</option>
              </select></label>
              <label class="rd-wide">{{draft.passed===false?'未通过原因':'验证说明'}}<textarea v-model.trim="draft.note" rows="2" required maxlength="2000"></textarea></label>
              <label class="rd-wide">脱敏证据{{draft.passed===false?'':'（选填）'}}<textarea v-model.trim="draft.evidence" :required="draft.passed===false" maxlength="1000" rows="2" placeholder="脱敏测试记录、截图链接或复现数据"></textarea></label>
            </template>
          </div>
        </template>
      </form>
      <template #footer>
        <div v-if="stale" role="alert" class="rdb-alert">原单已更新，已保留填写内容。请复制需要的内容，关闭后重新核对。</div>
        <div v-else-if="conflict" role="alert" class="rdb-alert">{{conflict}}</div>
        <div class="rd-bar">
          <button v-if="current" class="rd-link" @click="visible=false;open(current.id)">历史与评论</button>
          <div class="rd-spacer"></div>
          <button class="rd-btn" @click="visible=false">{{action?'取消':'关闭'}}</button>
          <button v-if="action" class="rd-btn" :class="draft.passed===false?'danger':'primary'" form="rd-bug-form" type="submit"
            :disabled="busy || stale || (action==='bug_create' && (!draft.reporter || iteration && !draft.task_id ||
              prod && draft.source==='项目组' && !project.shared)) || (action==='bug_verify' && draft.passed===null) ||
              (action==='bug_route' && !draft.qa) || (action==='bug_assign' && !draft.fixer)">
            {{submitLabel}}
          </button>
        </div>
      </template>
    </el-dialog>
  `
}
