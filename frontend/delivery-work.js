// The hub owns project state. Dialog drafts remain local until the action succeeds.
window.DeliveryWork = {
  name: 'DeliveryWork',
  components: {DeliveryAutomation:window.DeliveryAutomation,PrdPrecheck:window.PrdPrecheck,DeliveryRevisionPicker:window.DeliveryRevisionPicker,DeliveryReviewMaterials:window.DeliveryReviewMaterials,DeliveryDelegate:window.DeliveryDelegate},
  props: ['d','act','open','go','page','busy','focusId'],
  setup(p) {
    const { computed, ref, reactive, watch } = Vue
    const {api, reviewed, canPrecheck} = Vue.inject('deliveryReview', {reviewed:()=>false})
    const picked = ref([]), pendingRevision = ref(false), reviewAccess = ref(false)
    const decision = Vue.shallowRef(null), precheckKey = ref(0)
    const project = computed(() => p.d.project)
    const teamPage = computed(() => project.value.kind === 'product' ? '产品团队 → 编辑团队' : '项目设置')
    const roles = id => project.value.roles[id] || []
    const can = (...allowed) => p.d.admin || allowed.some(r => roles(p.d.me).includes(r))
    const owner = id => id === p.d.me
    const members = computed(() => p.d.users.filter(u => roles(u.id).length))
    const shared = computed(() => p.d.me === project.value.shared || roles(p.d.me).includes('公共账号'))
    const byRole = role => members.value.filter(u => roles(u.id).includes(role))
    const people = computed(() => new Map(p.d.users.map(u => [u.id, u.name || u.username])))
    const name = id => people.value.get(id) || (id ? '#' + id : '—')
    const records = computed(() => new Map([
      ...p.d.requests, ...p.d.tickets, ...p.d.versions, ...p.d.iterations,
      ...p.d.stories, ...p.d.tasks, ...p.d.bugs
    ].map(row => [row.id, row])))
    const get = id => records.value.get(id) || {}
    const requestIds = story => [story.request_id, ...(story.linked_request_ids || [])]
    const group = (collection, field) => {
      const groups = computed(() => {
        const index = new Map()
        for (const r of p.d[collection]) {
          for (const id of typeof field === 'function' ? field(r) : [r[field]]) {
            if (!index.has(id)) index.set(id, [])
            index.get(id).push(r)
          }
        }
        return index
      })
      return id => groups.value.get(id) || []
    }
    const children = group('stories', requestIds)
    const scheduled = group('stories', 'iteration_id')
    const iterations = group('iterations', 'version_id')
    const tasks = group('tasks', 'story_id')
    const bugs = group('bugs', 'story_id')
    const logs = group('logs', 'task_id')
    const unresolved = id => bugs(id).filter(b => b.category === '迭代' && b.status !== '已关闭')
    const done = t => t.status === '已完成'
    const accepted = s => ['已验收','已发布'].includes(s.status)
    const complete = items => items.filter(done).length
    const completedStories = id => scheduled(id).filter(accepted).length
    const releaseGroups = computed(() => iterations(0).length ? [{id:0}, ...p.d.versions] : p.d.versions)
    const versionTitle = i => get(i.version_id).title || '未关联版本'
    const openIterations = computed(() => p.d.iterations.filter(i => !done(i)))
    const openVersions = computed(() => p.d.versions.filter(v => v.status !== '已发布'))
    const pending = computed(() => p.d.stories.filter(s => !s.iteration_id && !accepted(s)))
    const reporters = computed(() => members.value.filter(u => !roles(u.id).includes('公共账号') && u.id !== project.value.shared))
    const isTicket = r => ['待处理','已解决'].includes(r.status)
    const isClosed = r => ['已解决','已发布','已拒绝','已拆分'].includes(r.status)
    const canSplit = r => ['待评估','已通过','已拆分'].includes(r.status)
    const reviewable = r => ['待评估','待讨论'].includes(r.status)
    const today = () => new Date(Date.now() + 8 * 3600000).toISOString().slice(0,10)
    const overdue = r => r.review_due && (reviewable(r) || r.status==='待认领') && r.review_due < today()
    const ticketOverdue = r => r.status === '待处理' && r.end && r.end < today()
    const fmt = value => Math.round(value * 100) / 100
    function tone(status) {
      if (['已解决','已完成','已发布','已通过','已验收','测试完毕','测试可启动'].includes(status)) return 'ok'
      if (status.includes('退回') || status==='已拒绝') return 'bad'
      if (status.startsWith('待')) return 'warn'
      return ''
    }
    const notifyScope=Vue.inject('deliveryScope',()=>{})
    const defaults = {scope:'', text:'', stage:'', iteration:0, story:0, person:0, reporter:0, order:'', focus:0}
    const nav = reactive({...defaults})
    watch(()=>nav.focus,(id,previous)=>{
      if(!id && previous && p.focusId===previous) notifyScope()
    })
    const tabs = computed(() => ({
      '需求与工单': ['全部','用户需求','技术支持工单','待我处理','评审超期','工单超期'],
      '研发需求': ['全部','待评审','未排期','开发与测试','已验收','已发布'],
      '任务与测试': ['未关闭','指派给我','由我参与','由我指派','需求变更','全部']
    })[p.page] || [])
    function reset(focus = 0) {
      Object.assign(nav, defaults, {scope:focus === -1 ? '未排期' : focus ? '全部' : tabs.value[0],
        focus:Math.max(0,focus)})
    }
    function chooseScope(tab) {
      nav.scope = tab
      nav.focus = 0
      if (p.page === '需求与工单') nav.stage = ''
    }
    const source = computed(() => {
      if (p.page === '需求与工单') {
        return [...p.d.requests, ...p.d.tickets].sort((a,b) => b.id - a.id)
      }
      return p.page === '研发需求' ? p.d.stories : p.d.tasks
    })
    const stages = computed(() => [...new Set(source.value.map(r => r.status))])
    const reporterIds = computed(() => [...new Set(source.value.map(r => r.reporter).filter(Boolean))])
    function matchesScope(row, story) {
      switch (nav.scope) {
        case '用户需求': return !isTicket(row)
        case '技术支持工单': return isTicket(row)
        case '评审超期': return overdue(row)
        case '工单超期': return ticketOverdue(row)
        case '待我处理': return !isClosed(row) && (row.assignee === p.d.me || (row.status === '待认领' && can('产品')))
        case '待评审': return row.status.endsWith('评审')
        case '未排期': return !row.iteration_id && !accepted(row)
        case '开发与测试': return ['待拆分','开发中','测试可启动','测试中','测试完毕'].includes(row.status)
        case '已验收': case '已发布': return row.status === nav.scope
        case '未关闭': return !done(row)
        case '指派给我': return row.assignee === p.d.me
        case '由我参与': return [row.creator,row.assignee,row.done_by].includes(p.d.me) || logs(row.id).some(l => l.creator === p.d.me)
        case '由我指派': return row.assigned_by === p.d.me
        case '需求变更': return story.changes > 0
        default: return true
      }
    }
    const matches = computed(() => {
      const q = nav.text.trim().toLowerCase()
      return source.value.filter(row => {
        const story = row.story_id ? get(row.story_id) : row
        if (nav.focus && ![row.id, story.id, ...requestIds(story), story.iteration_id].includes(nav.focus)) return false
        if (nav.reporter && nav.reporter !== row.reporter) return false
        if (nav.story && nav.story !== story.id || nav.iteration && nav.iteration !== story.iteration_id) return false
        if (!matchesScope(row, story)) return false
        return !q || [row.title,'#'+row.id, row.customer, row.type, row.category, story.module, story.title, name(row.assignee),
          row.reporter && name(row.reporter),row.description,row.expected,row.result,row.review_note]
          .some(v => v && v.toLowerCase().includes(q))
      })
    })
    const byStage = r => !nav.stage || nav.stage === r.status
    const byPerson = r => !nav.person || nav.person === r.assignee
    // Keep alternatives visible within each dimension while respecting the other filters.
    function distribution(field, predicate, active) {
      const counts = new Map()
      for (const r of matches.value) if (predicate(r)) {
        counts.set(r[field], (counts.get(r[field]) || 0) + 1)
      }
      if (active && !counts.has(active)) counts.set(active,0)
      return [...counts].map(([value,count]) => ({value,count})).sort((a,b) => b.count-a.count)
    }
    const statusCounts = computed(() => distribution('status',byPerson,nav.stage))
    const ownerCounts = computed(() => distribution('assignee',byStage,nav.person))
    const rows = computed(() => {
      const items = matches.value.filter(r => byStage(r) && byPerson(r))
      if (!nav.order) return items
      const dateOrder = nav.order.startsWith('date')
      const direction = nav.order.endsWith('Asc') ? 1 : -1
      const key = r => dateOrder ? (isTicket(r) ? r.end : r.expected_date) : r.priority
      return items.sort((a,b) => {
        const x = key(a), y = key(b)
        if (!x || !y) return Number(!!y)-Number(!!x) || b.id-a.id
        return x === y ? b.id-a.id : (x < y ? -direction : direction)
      })
    })
    const total = field => fmt(rows.value.reduce((sum, r) => sum + (r[field] || 0), 0))
    const totals = computed(() => ['estimate','spent','remaining'].map(total))

    const dev = ['后端','前端B','前端C']
    const storyTypes = s => {
      if (!s.iteration_id || !['待拆分','开发中','测试可启动'].includes(s.status)) return []
      const assigned = tasks(s.id).map(t => t.type)
      const types = can('研发负责人') ? [...dev] : []
      if (can('研发负责人') && !assigned.includes('测试')) types.push('测试')
      if (roles(p.d.me).includes('UI') && s.ui && !assigned.includes('UI')) types.push('UI')
      return types
    }
    const assignable = computed(() => p.d.stories.filter(s => storyTypes(s).length))
    function storyAction(s) {
      if (['草稿','产品退回'].includes(s.status) && can('产品')) return 'story_submit'
      if (s.status === '待产品评审' && can('研发负责人')) return 'story_review'
      if (['待技术设计','技术退回'].includes(s.status) && can('研发负责人', ...dev)) return 'story_design'
      if (s.status === '待技术评审' && can('研发负责人')) return 'story_tech'
      return ''
    }
    function hold(t) {
      if (done(t) || t.status === '待设计确认') return ''
      const s = get(t.story_id)
      if (get(s.iteration_id).status !== '进行中') return '等待启动迭代'
      if (t.type === '测试' && !['测试可启动','测试中'].includes(s.status)) return '等待开发与设计完成'
      if (t.type === '产品验收' && (s.status !== '测试完毕' || unresolved(s.id).length)) return '等待测试完毕'
      return ''
    }
    const canWork = t => !done(t) && t.status !== '待设计确认' && !hold(t) && owner(t.assignee)
    const canEdit = t => !done(t) && (t.type === 'UI' ? owner(t.assignee) && roles(p.d.me).includes('UI') : can('研发负责人'))
    const finishTitle = t => ({ UI:'提交设计', 测试:'提交测试结果', 产品验收:'产品验收' })[t.type] || '完成任务'
    const actionTitle = {
      request_create:'登记用户需求', ticket_create:'提交技术支持工单', request_edit:'编辑用户需求',
      ticket_resolve:'解决工单', request_claim:'认领需求', request_review:'产品评估', story_create:'拆分研发需求',
      story_edit:'变更需求', story_plan:'迭代排期', story_submit:'提交产品评审',
      story_review:'产品评审', story_design:'技术设计', story_tech:'技术评审',
      version_create:'规划版本', iteration_create:'新建迭代', iteration_start:'启动迭代',
      iteration_finish:'完成迭代', iteration_promise:'承诺交付', version_release:'发布版本', task_create:'拆分任务',
      task_edit:'调整任务', task_log:'登记工时', task_confirm:'确认设计', task_return:'退回开发'
    }
    const op = ref(''), visible = ref(false), form = ref({}), record = ref({})
    const desk = Vue.inject('storyDesk', null)
    const openProof = id => desk.show({project_id:project.value.id,id,kind:'stories'},'criteria')
    const assessment = computed(()=>p.d.patrol?.projects.find(t=>t.id===project.value.id)?.versions.find(v=>v.id===record.value.id))
    const coverage = computed(()=>assessment.value?.evidence)
    const releaseChanged = computed(()=>op.value==='version_release' && form.value.evidence_token!==assessment.value?.evidence_token)
    const submitting = ref(false), error = ref('')
    const original = ref('')
    const linkFromStory = computed(() => !!record.value.request_id)
    const linkOptions = computed(() => {
      const row = record.value
      if (linkFromStory.value) {
        const linked = new Set(requestIds(row))
        return p.d.requests.filter(r => canSplit(r) && !linked.has(r.id))
      }
      return p.d.stories.filter(s => !accepted(s) && !requestIds(s).includes(row.id))
    })
    const linkTarget = computed(() => linkFromStory.value ? form.value.request_id : form.value.id)
    const title = computed(() => {
      if (op.value === 'iteration_version') return record.value.version_id ? '调整版本' : '关联版本'
      if (op.value === 'story_link_request') return linkFromStory.value ? '关联用户需求' : '关联已有研发需求'
      return op.value === 'task_finish' ? finishTitle(record.value) : actionTitle[op.value]
    })
    const selectedStory = computed(() => get(form.value.story_id || record.value.story_id))
    const taskTypes = computed(() => storyTypes(selectedStory.value))
    const testPlan = computed(() => p.d.plans.find(plan => plan.id === form.value.plan_id))
    const testNotPassed = computed(() => (op.value === 'task_finish' && record.value.has_tracking_plan)
      || (!!form.value.plan_id && (!testPlan.value?.total || testPlan.value.passed !== testPlan.value.total)))
    const assignees = computed(() => {
      if (op.value === 'ticket_create') return members.value
      if (op.value.startsWith('request_')) return members.value.filter(u => roles(u.id).includes('产品') || u.id === project.value.shared)
      if (form.value.type === 'UI') return members.value.filter(u => u.id === (record.value.assignee && op.value === 'task_edit' ? record.value.assignee : p.d.me))
      if (form.value.type === '产品验收') return members.value.filter(u => u.id === project.value.pm)
      return byRole(form.value.type)
    })
    function selectType() {
      const f = form.value
      const preferred = f.type === '测试' ? project.value.qa_map[selectedStory.value.module] : p.d.me
      f.assignee = assignees.value.find(u => u.id === preferred)?.id || assignees.value[0]?.id || 0
    }
    function selectStory(type) {
      const f = form.value, s = selectedStory.value, sprint = get(s.iteration_id)
      Object.assign(f, {title:s.title, priority:s.priority, type:type || taskTypes.value[0], start:sprint.start, end:sprint.end})
      selectType()
    }
    function begin(action, row = {}, type) {
      decision.value = null
      picked.value = []
      pendingRevision.value = false
      reviewAccess.value = false
      op.value = action
      error.value = ''
      record.value = row
      original.value = row.id ? JSON.stringify(get(row.id)) : ''
      const {title, description, customer, expected, reporter, assignee, priority, criteria,
        module, ui, prd, prototype, start, end, size, estimate} = row
      const proj = project.value
      let fields = {}
      switch (action) {
        case 'request_create': case 'ticket_create':
          fields = {title:'',customer:proj.kind==='product' ? proj.product : '',description:'',expected:'',reporter:reporters.value.some(u => u.id===p.d.me) ? p.d.me : 0, assignee:proj.pm, priority:3}
          if (action === 'request_create') Object.assign(fields, {category:'新功能',expected_date:''})
          else Object.assign(fields, {module:proj.modules[0],type:'其他',end:''})
          break
        case 'request_edit': fields = {title,description,customer,expected,reporter,assignee,priority,category:row.category,expected_date:row.expected_date}; break
        case 'request_review': fields = {decision:'通过',note:''}; break
        case 'story_link_request': fields = row.request_id ? {id:row.id,request_id:0} : {id:0,request_id:row.id}; break
        case 'story_create': fields = {request_id:row.id, title,description,priority,criteria:'',ui:false,module:proj.modules[0],iteration_id:0,prd:'',prototype:''}; break
        case 'story_edit': fields = {title,description,priority,criteria,module,ui,prd,prototype,note:''}; break
        case 'story_plan': fields = {iteration_id:row.iteration_id || openIterations.value[0]?.id || 0}; break
        case 'story_submit': fields = {prd,prototype}; break
        case 'story_design': fields = {design:row.design || ''}; break
        case 'story_review': case 'story_tech': case 'task_confirm': fields = {passed:true,note:''}; break
        case 'version_create': fields = {title:'',date:'',goal:''}; break
        case 'iteration_create': fields = {title:'',start:'',end:row.date || '',goal:'',version_id:row.id || 0}; break
        case 'iteration_version': fields = {version_id:row.version_id}; break
        case 'iteration_promise': fields = {promised:row.promised || row.end, note:''}; break
        case 'task_create': fields = {story_id:row.id, size:'小', estimate:4}; break
        case 'task_edit': fields = {title:title.replace(/^【[^】]+】\s*/,''),type:row.type,assignee,priority,start,end,size,estimate}; break
        case 'task_log': fields = {hours:'',remaining:row.remaining,note:''}; break
        case 'task_finish': fields = {result:''}; if (row.type === '测试') fields.plan_id = get(row.story_id).plan_id || row.tracking_plan_id || 0; break
        case 'task_return': fields = {task_id:0,note:''}; break
        case 'ticket_resolve': case 'iteration_finish': fields = {note:''}; break
        case 'version_release': fields = {note:'',confirm_release:false,exception_reason:'',evidence_token:assessment.value?.evidence_token}; break
      }
      // A subsequent text-only submission or draft is visible to all team members.
      if (row.review_round_id && ['story_edit','story_submit'].includes(action)) {
        fields.prd = fields.prototype = ''
      }
      form.value = fields
      if (action === 'task_create') selectStory(type)
      visible.value = true
    }
    const review = computed(() => ['story_review','story_tech','task_confirm'].includes(op.value))
    const stale = computed(() => {
      const r = record.value
      if (!r.id) return false
      const current = get(r.id)
      // Two edits can share the same timestamp. Compare the original persisted fields.
      return !current.id || JSON.stringify(current) !== original.value
    })
    // Precheck and submission must refer to the very same story, documents and revisions.
    const reviewPayload = computed(() => {
      if(op.value!=='story_submit' || !visible.value || stale.value || pendingRevision.value)return null
      const {prd,prototype}=form.value
      if(!prd?.trim() && !picked.value.length)return null
      const payload={op:'story_submit',id:record.value.id,project_id:project.value.id,
        revision:project.value.revision,prd,prototype}
      if(picked.value.length){
        payload.library_id=picked.value[0].library_id
        payload.prd_revisions=picked.value.map(({feature_id,revision_id,expected_updated_at})=>({feature_id,revision_id,expected_updated_at}))
      }
      return payload
    })
    const blocked = computed(() => {
      const f = form.value
      return submitting.value || p.busy || stale.value || releaseChanged.value
        || (op.value==='version_release' && (!f.confirm_release || !coverage.value ||
          ((coverage.value.missing||coverage.value.stale) && f.exception_reason.length<5))) || ('reporter' in f && !f.reporter)
        || (op.value === 'story_submit' && (!reviewPayload.value || decision.value?.request!==reviewPayload.value))
        || (record.value.review_round_id && !reviewAccess.value && (op.value==='story_design' || (review.value && f.passed)))
        || ('assignee' in f && !f.assignee) || (op.value === 'story_plan' && !openIterations.value.length)
        || (op.value === 'story_link_request' && !linkOptions.value.some(item => item.id === linkTarget.value))
        || (op.value === 'iteration_version' && f.version_id === record.value.version_id)
        || (op.value === 'task_return' && !f.task_id)
        || (op.value === 'task_finish' && (testNotPassed.value || (record.value.type === '测试' && !!unresolved(record.value.story_id).length)))
    })
    async function save() {
      if (blocked.value) return
      const operation = op.value, payload = {op:operation, ...form.value}
      if (operation !== 'story_link_request' && !operation.endsWith('_create')) payload.id = record.value.id
      if (operation === 'story_submit') {
        Object.assign(payload,reviewPayload.value)
        if(decision.value.token)payload.precheck_token=decision.value.token
      }
      if (operation === 'task_edit') delete payload.type
      if (operation === 'task_create' || operation === 'task_edit') {
        if (!payload.assignee) { error.value = '请先在「'+teamPage.value+'」中配置对应角色的成员。'; return }
      }
      if (payload.start && payload.start > payload.end) { error.value = '结束日期不能早于开始日期。'; return }
      if (operation === 'task_finish' && testNotPassed.value) { error.value = '请先完成关联测试计划的全部用例。'; return }
      submitting.value = true
      try {
        error.value = ''
        const result = await p.act(payload, project.value, (refreshed,reason) => {
          if(payload.precheck_token){
            decision.value=null
            precheckKey.value++
            error.value=(reason || '预检依据已变化。') + (payload.prd_revisions ? ' 请刷新版本并核对文档。' : '')
            return
          }
          if (refreshed && operation === 'story_review' && reason) {
            error.value = reason
            return
          }
          if (refreshed && payload.prd_revisions) {
            error.value = '工作区已刷新，请点「刷新版本」，核对关联文档后再次提交。'
            return
          }
          error.value = refreshed ? '工作区已刷新，已保留本次填写的内容。请核对后再次提交。' : '刷新失败，已保留本次填写的内容。请稍后重试。'
        })
        if (!result) return
        visible.value = false
        if (operation === 'story_create') p.go('研发需求', result.id)
        else if (operation === 'task_create') p.go('任务与测试', payload.story_id)
        else if (operation.endsWith('_create')) reset()
      } finally { submitting.value = false }
    }
    watch([() => p.page, () => p.focusId, () => p.d.project.id], () => {
      reset(p.focusId || 0)
      visible.value = false
    }, {immediate:true})
    return {api, desk, openProof, coverage, assessment, releaseChanged, canPrecheck, reviewPayload, decision, precheckKey,
      project, reviewed, picked, pendingRevision, reviewAccess, teamPage, releaseGroups, versionTitle, roles, can, owner, members, shared, name, get, children, scheduled, iterations, tasks, bugs, logs, reviewable, overdue,
      unresolved, done, accepted, complete, completedStories, openIterations, openVersions, pending,
      reporters, isTicket, isClosed, fmt, tone, nav, tabs, reset, stages, rows, totals, storyTypes,
      reporterIds, statusCounts, ownerCounts, ticketOverdue, chooseScope,
      assignable, storyAction, hold, canWork, canEdit, finishTitle, actionTitle, op, visible, form, record,
      submitting, error, title, selectedStory, taskTypes, testPlan, testNotPassed, assignees, selectType,
      selectStory, begin, review, save, dev, blocked, stale, canSplit, linkOptions, linkFromStory, linkTarget}
  },
  template: `
  <div class="rdw">
    <div class="rdw-entry" v-if="page==='需求与工单'">
      <button type="button" @click="begin('request_create')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 3h10l4 4v14H5zM14 3v5h5M9 12h6M9 16h4"/></svg>
        <span><strong>登记用户需求</strong><small>新功能、体验优化、业务规则调整</small></span>
      </button>
      <button type="button" @click="begin('ticket_create')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 15v-3a9 9 0 0 1 18 0v5c0 3-2 4-6 4h-2M3 12h4v6H5a2 2 0 0 1-2-2zM21 12h-4v6h3"/></svg>
        <span><strong>提交技术支持工单</strong><small>配置协助、数据查询、使用咨询</small></span>
      </button>
      <button type="button" @click="go('Bug 管理')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 12a6 6 0 0 1 12 0v3a6 6 0 0 1-12 0zm6 0v8M9 7 6 3m9 4 3-4M3 8l3 2m12 0 3-2M2 14h4m12 0h4M6 18l-3 2m15-2 3 2"/></svg>
        <span><strong>报告 Bug</strong><small>已有功能异常、迭代测试发现的缺陷</small></span>
      </button>
    </div>

    <template v-if="page==='迭代与版本'">
      <div class="rd-panel rd-bar">
        <strong>迭代与发布计划</strong>
        <span class="rd-muted">{{ openVersions.length }} 个版本待发布 · {{ openIterations.length }} 个迭代未完成</span>
        <span class="rd-spacer"></span>
        <button class="rd-link" @click="go('研发需求',-1)">未排期需求 {{ pending.length }}</button>
        <button v-if="can('产品')" type="button" class="rd-btn" @click="begin('version_create')">规划版本</button>
        <button v-if="can('产品','研发负责人')" type="button" class="rd-btn primary" @click="begin('iteration_create')">新建迭代</button>
      </div>
      <section v-for="v in releaseGroups" :key="v.id" class="rd-panel rdw-version" :class="{ 'rdw-target': v.id && nav.focus===v.id }">
        <div v-if="!v.id" class="rd-bar">
          <strong>未关联版本的迭代</strong>
          <span class="rd-muted">可正常排期、执行和验收。安排发布时再关联版本。</span>
        </div>
        <div v-else class="rd-bar">
          <button class="rd-link rdw-heading" @click="open(v.id)">{{ v.title }}</button>
          <span class="rd-tag" :class="tone(v.status)">{{ v.status }}</span>
          <span>目标发布日期 {{ v.date }}</span>
          <code v-if="v.branch">{{ v.branch }}</code>
          <span class="rd-spacer"></span>
          <template v-if="v.status!=='已发布'">
            <button v-if="d.patrol" class="rd-link" @click="go('发布风险评估',v.id)">风险评估</button>
            <button v-if="can('产品','研发负责人')" class="rd-btn" @click="begin('iteration_create',v)">添加迭代</button>
            <button v-if="owner(project.release) && roles(d.me).includes('发版')" :disabled="!iterations(v.id).length || !iterations(v.id).every(done)"
              class="rd-btn primary" @click="begin('version_release',v)">发布版本</button>
          </template>
        </div>
        <p v-if="v.goal">{{ v.goal }}</p>
        <p v-if="v.release_evidence">发布时有效依据 {{v.release_evidence.verified}} / {{v.release_evidence.total}}
          · 缺失 {{v.release_evidence.missing}} · 失效 {{v.release_evidence.stale}} · 发版人 {{name(v.done_by)}}
          <span v-if="v.exception_reason"> · 例外理由 {{v.exception_reason}}（SR #{{v.release_gaps.join('、#')}}）</span>
        </p>
        <div v-for="i in iterations(v.id)" :key="i.id" class="rdw-sprint" :class="{ 'rdw-target': nav.focus===i.id }">
          <div>
            <div class="rd-bar">
              <button class="rd-link" @click="open(i.id)">{{ i.title }}</button>
              <span class="rd-tag" :class="tone(i.status)">{{ i.status }}</span>
            </div>
            <small>{{ i.start }} 至 {{ i.end }}</small>
            <small v-if="i.promised">承诺交付 {{ i.promised }}</small>
            <p v-if="i.goal">{{ i.goal }}</p>
          </div>
          <div>
            <button v-if="scheduled(i.id).length" class="rd-link" @click="go('研发需求',i.id)">
              已验收 {{ completedStories(i.id) }} / {{ scheduled(i.id).length }} 项
            </button>
            <button v-else class="rd-link" @click="go('研发需求',-1)">从研发需求安排迭代</button>
            <progress v-if="scheduled(i.id).length" :max="scheduled(i.id).length" :value="completedStories(i.id)" aria-label="验收进度"></progress>
          </div>
          <div class="rd-bar">
            <button v-if="can('产品') && v.status!=='已发布'" class="rd-btn small" @click="begin('iteration_promise',i)">{{ i.promised ? '调整承诺' : '承诺交付' }}</button>
            <button v-if="scheduled(i.id).length" class="rd-btn small" @click="go('任务与测试',i.id)">查看任务</button>
            <template v-if="can('研发负责人','产品')">
              <button v-if="v.status!=='已发布'" class="rd-btn small" @click="begin('iteration_version',i)">{{v.id ? '调整版本' : '关联版本'}}</button>
              <button v-if="i.status==='未开始'" class="rd-btn small primary" @click="begin('iteration_start',i)">启动迭代</button>
              <button v-if="i.status==='进行中'" class="rd-btn small" @click="begin('iteration_finish',i)"
                :disabled="!scheduled(i.id).length || !scheduled(i.id).every(accepted)">完成迭代</button>
            </template>
          </div>
        </div>
        <div v-if="!iterations(v.id).length" class="rd-empty">暂无迭代。请由产品或研发负责人安排迭代日期与目标。</div>
        <small v-else-if="v.id && v.status!=='已发布'">需求全部验收后可完成迭代，所有迭代完成后仅限指定发版人 {{ name(project.release) }} 发布版本。</small>
      </section>
      <div v-if="!releaseGroups.length" class="rd-panel rd-empty">暂无迭代或版本。产品或研发负责人可先新建迭代，确定发布时间后再关联版本。</div>
    </template>

    <section class="rd-panel" v-else>
      <div class="rd-bar rdw-tools">
        <div class="rdw-tabs" role="group" :aria-label="page+'范围'">
          <button v-for="tab in tabs" :key="tab" type="button" :aria-pressed="tab===nav.scope"
            @click="chooseScope(tab)">{{ tab }}</button>
        </div>
        <span class="rd-spacer"></span>
        <template v-if="page==='研发需求'">
          <button class="rd-btn" @click="go('迭代与版本')">迭代与版本</button>
          <button class="rd-btn primary" @click="go('需求与工单')">从用户需求拆分</button>
        </template>
        <template v-if="page==='任务与测试'">
          <button v-if="d.can_qa" class="rd-btn" @click="go('测试计划')">测试计划</button>
          <button v-if="assignable.length" class="rd-btn primary" @click="begin('task_create',assignable[0])">新建任务</button>
          <button v-else class="rd-btn" @click="go('研发需求')">查看研发需求</button>
        </template>
      </div>
      <delivery-automation v-if="page==='研发需求' && d.can_qa && d.qa_automation" :key="project.id"
        :settings="d.qa_automation" :project="project" @saved="d.qa_automation=$event" @open="open"/>
      <div class="rd-bar rdw-filters">
        <input type="search" v-model="nav.text" :placeholder="page==='需求与工单'?'编号、标题、客户、成员或描述':'搜索编号、标题或负责人'" aria-label="搜索编号、标题或负责人">
        <select v-model="nav.stage" aria-label="状态筛选"><option value="">全部状态</option><option v-for="s in stages" :key="s">{{ s }}</option></select>
        <select v-model="nav.person" aria-label="指派给"><option :value="0">全部负责人</option>
          <option v-for="u in members" :key="u.id" :value="u.id">{{ name(u.id) }}</option>
        </select>
        <template v-if="page==='需求与工单'">
          <select v-model="nav.reporter" aria-label="按实际提出人筛选"><option :value="0">全部实际提出人</option>
            <option v-for="id in reporterIds" :key="id" :value="id">{{ name(id) }}</option>
          </select>
          <select v-model="nav.order" aria-label="需求与工单排序">
            <option value="">最新登记优先</option>
            <option value="dateAsc">期望 / 截止日期从早到晚</option>
            <option value="dateDesc">期望 / 截止日期从晚到早</option>
            <option value="priorityAsc">优先级从高到低</option>
            <option value="priorityDesc">优先级从低到高</option>
          </select>
        </template>
        <select v-if="page!=='需求与工单'" v-model="nav.iteration" aria-label="按迭代筛选"><option :value="0">全部迭代</option>
          <option v-for="i in d.iterations" :key="i.id" :value="i.id">{{ i.title }} · {{ versionTitle(i) }}</option>
        </select>
        <select v-if="page==='任务与测试'" v-model="nav.story" aria-label="按研发需求筛选"><option :value="0">全部需求</option>
          <option v-for="s in d.stories" :key="s.id" :value="s.id">#{{ s.id }} {{ s.title }}</option>
        </select>
        <button class="rd-link" @click="reset()">重置</button>
        <span class="rd-spacer"></span>
        <span class="rd-muted" aria-live="polite">共 {{ rows.length }} 项</span>
      </div>
      <div v-if="page==='需求与工单' && (statusCounts.length || ownerCounts.length)" class="rdw-distribution">
        <div class="rdw-tabs" role="group" aria-label="状态分布">
          <span>状态分布</span>
          <button v-for="s in statusCounts" :key="s.value" :aria-pressed="nav.stage===s.value"
            @click="nav.stage=nav.stage===s.value?'':s.value">{{ s.value }} <b>{{ s.count }}</b></button>
        </div>
        <div class="rdw-tabs" role="group" aria-label="当前指派">
          <span>当前指派</span>
          <button v-for="u in ownerCounts" :key="u.value" :aria-pressed="nav.person===u.value"
            @click="nav.person=nav.person===u.value?0:u.value">{{ name(u.value) }} <b>{{ u.count }}</b></button>
        </div>
      </div>
      <div v-if="nav.focus" class="rdw-notice rd-bar">
        <span>当前范围 · #{{ nav.focus }} {{ get(nav.focus).title }}</span>
        <button class="rd-link" @click="nav.focus=0">查看全部</button>
      </div>

      <div v-if="!rows.length" class="rd-empty">
        <template v-if="nav.focus || nav.text || nav.iteration || nav.story || nav.stage || nav.person || nav.reporter || nav.scope!=='全部' && nav.scope!=='未关闭'">
          暂无符合条件的记录。<button class="rd-link" @click="reset();nav.scope='全部'">查看全部</button>
        </template>
        <template v-else-if="page==='需求与工单'">暂无需求或工单。请根据要解决的问题选择上方入口。</template>
        <template v-else-if="page==='研发需求'">暂无研发需求。产品负责人可在用户需求中将一个业务目标拆成多项研发需求。</template>
        <template v-else-if="d.tasks.length">当前没有未关闭的任务。<button class="rd-link" @click="nav.scope='全部'">查看已完成任务</button></template>
        <template v-else>暂无任务。请先完成技术评审并安排迭代，再由研发负责人拆分任务。</template>
      </div>

      <div class="rd-scroll" v-else-if="page==='需求与工单'">
        <table class="rd-table"><thead><tr><th>类型 / ID</th><th>标题与来源</th><th>状态与期限</th><th>提出人</th><th>指派给</th><th>优先级</th><th>期望结果</th><th>操作</th></tr></thead>
          <tbody><tr v-for="r in rows" :key="r.id">
            <td>{{ isTicket(r) ? '工单' : 'UR' }} #{{ r.id }}</td>
            <td class="rdw-subject"><button class="rd-link" @click="open(r.id)">{{ r.title }}</button>
              <small>{{ r.customer || '未填写来源' }}<template v-if="r.category"> · {{ r.category }}</template><template v-if="r.type"> · {{ r.module }} / {{ r.type }}</template></small>
              <small v-if="r.expected_date">期望上线 {{ r.expected_date }}</small>
              <small v-if="r.bug_id"><button class="rd-link" @click="go('Bug 管理',r.bug_id)">由 Bug #{{ r.bug_id }} 转入</button></small>
              <small class="rdw-clamp" v-if="r.review_note" :title="r.review_note">{{ name(r.reviewer) }} · {{ r.review_decision }} · {{ r.review_note }}</small>
              <button class="rd-link" v-if="children(r.id).length" @click="go('研发需求',r.id)">{{ children(r.id).length }} 项研发需求</button>
            </td>
            <td>
              <span class="rd-tag" :class="tone(r.status)">{{ r.status }}</span>
              <small v-if="r.review_due && (reviewable(r) || r.status==='待认领')" :class="{'rdw-high':overdue(r)}">
                {{ overdue(r) ? '评审超期' : '评审截至' }} {{ r.review_due }}
              </small>
              <small v-if="r.end" :class="{'rdw-high':ticketOverdue(r)}">{{ ticketOverdue(r) ? '工单超期' : '截至' }} {{ r.end }}</small>
            </td>
            <td>{{ name(r.reporter) }}</td><td>{{ name(r.assignee) }}</td>
            <td><b :class="{'rdw-high':r.priority===1}">P{{ r.priority }}</b></td><td><span class="rdw-clamp" :title="r.expected">{{ r.expected || '—' }}</span></td>
            <td><div class="rdw-actions">
              <button v-if="r.status==='待处理' && owner(r.assignee)" class="rd-btn small primary" @click="begin('ticket_resolve',r)">解决工单</button>
              <button v-if="r.status==='待认领' && can('产品')" class="rd-btn small primary" @click="begin('request_claim',r)">认领需求</button>
              <button v-if="reviewable(r) && owner(r.assignee) && can('产品')" class="rd-btn small primary" @click="begin('request_review',r)">产品评估</button>
              <button v-if="canSplit(r) && can('产品')" class="rd-btn small" :class="{primary:r.status!=='待评估'}" @click="begin('story_create',r)">{{ children(r.id).length ? '继续拆分' : '拆分研发需求' }}</button>
              <button v-if="canSplit(r) && can('产品')" class="rd-link" @click="begin('story_link_request',r)">关联已有研发需求</button>
              <button v-if="['待认领','待评估','待讨论','已通过'].includes(r.status) && (owner(r.creator)||can('产品'))" class="rd-btn small" @click="begin('request_edit',r)">编辑</button>
              <button class="rd-link" @click="open(r.id)">详情</button>
            </div></td>
          </tr></tbody>
        </table>
      </div>

      <div class="rd-scroll" v-else-if="page==='研发需求'">
        <p v-if="rows.some(reviewed)" class="rd-context">手动委派将按当前模型模式分析本轮评审资料和快照文字。依据明确时小卡会生成草稿并自检，疑点进入待办。再次点击可打开原任务，人工采纳后才入库。</p>
        <table class="rd-table"><thead><tr><th>研发需求 / 来源</th><th>当前阶段</th><th>模块 / 优先级</th><th>迭代 / 版本</th><th>任务 / Bug</th><th>操作</th></tr></thead>
          <tbody><tr v-for="s in rows" :key="s.id">
            <td class="rdw-subject">
              <button class="rd-link" @click="open(s.id)">SR #{{ s.id }} {{ s.title }}</button>
              <small><button class="rd-link" @click="open(s.request_id)">UR #{{ s.request_id }}</button>
                <template v-for="id in s.linked_request_ids" :key="id"> · <button class="rd-link" @click="open(id)">UR #{{ id }}</button></template>
                <template v-if="s.ui"> · 需要 UI</template><template v-if="s.changes"> · 变更 {{ s.changes }} 次</template>
              </small>
            </td>
            <td><span class="rd-tag" :class="tone(s.status)">{{ s.status }}</span><small v-if="s.assignee">{{ name(s.assignee) }}</small></td>
            <td>{{ s.module }}<small :class="{'rdw-high':s.priority===1}">P{{ s.priority }}</small></td>
            <td>
              <template v-if="s.iteration_id">
                <button class="rd-link" @click="go('迭代与版本',s.iteration_id)">{{ get(s.iteration_id).title }}</button>
                <small>{{ versionTitle(get(s.iteration_id)) }} · {{ get(s.iteration_id).status }}</small>
              </template>
              <span v-else class="rd-muted">未排期</span>
            </td>
            <td>
              <button v-if="desk?.enabled" class="rd-link" @click="openProof(s.id)">验收依据</button>
              <button v-if="tasks(s.id).length" class="rd-link" @click="go('任务与测试',s.id)">{{ complete(tasks(s.id)) }} / {{ tasks(s.id).length }} 已完成</button>
              <span v-else class="rd-muted">暂无任务</span>
              <small v-if="bugs(s.id).length" :class="{'rdw-high':unresolved(s.id).length}">{{ bugs(s.id).length }} 个 Bug · {{ unresolved(s.id).length }} 个迭代 Bug 未关闭</small>
              <small v-if="s.plan_id && d.can_qa"><button class="rd-link" @click="go('测试计划',s.plan_id)">测试计划 #{{ s.plan_id }}</button></small>
            </td>
            <td><div class="rdw-actions">
              <delivery-delegate v-if="reviewed(s)" :key="s.review_round_id" :story="s" :compact="true"/>
              <button v-if="storyAction(s)" class="rd-btn small primary" @click="begin(storyAction(s),s)">{{ actionTitle[storyAction(s)] }}</button>
              <button v-if="storyTypes(s).includes('后端')" class="rd-btn small primary" @click="begin('task_create',s)">拆分任务</button>
              <button v-if="storyTypes(s).includes('UI')" class="rd-btn small" @click="begin('task_create',s,'UI')">创建 UI 任务</button>
              <template v-if="can('产品') && !accepted(s)">
                <button v-if="!tasks(s.id).length" class="rd-btn small" @click="begin('story_edit',s)">变更需求</button>
                <button class="rd-link" @click="begin('story_link_request',s)">关联用户需求</button>
                <button v-if="tasks(s.id).every(t=>t.status==='未开始' && !t.spent)" class="rd-btn small" @click="begin('story_plan',s)">{{ s.iteration_id ? '调整排期' : '迭代排期' }}</button>
              </template>
              <button class="rd-link" @click="open(s.id)">详情</button>
            </div></td>
          </tr></tbody>
        </table>
      </div>

      <template v-else>
        <div class="rdw-totals">
          <span>已完成 <strong>{{ complete(rows) }} / {{ rows.length }}</strong></span>
          <span v-for="(label,i) in ['预计','已耗','剩余']" :key="label">{{ label }} <strong>{{ totals[i] }}</strong> 小时</span>
        </div>
        <div class="rd-scroll">
          <table class="rd-table"><thead><tr><th>ID</th><th>任务名</th><th>状态</th><th>指派给</th><th title="优先级">P</th><th>完成者</th><th>工时 <small>预计 / 已耗 / 剩余</small></th><th>操作</th></tr></thead>
            <tbody><tr v-for="t in rows" :key="t.id">
              <td>#{{ t.id }}</td>
              <td class="rdw-subject">
                <button class="rd-link" @click="open(t.id)">{{ t.title }}</button>
                <small><button class="rd-link" @click="go('研发需求',t.story_id)">SR #{{ t.story_id }}</button>
                  · {{ t.size }} · {{ t.start }} 至 {{ t.end }}
                  <template v-if="get(t.story_id).changes"> · 需求变更 {{ get(t.story_id).changes }} 次</template>
                </small>
                <small v-if="t.type==='测试' && get(t.story_id).plan_id && d.can_qa">
                  <button class="rd-link" @click="go('测试计划',get(t.story_id).plan_id)">测试计划 #{{ get(t.story_id).plan_id }}</button>
                </small>
              </td>
              <td>
                <span class="rd-tag" :class="tone(t.status)">{{ t.status }}</span>
                <small v-if="hold(t)">{{ hold(t) }}</small>
                <small v-if="t.type==='测试' && unresolved(t.story_id).length" class="rdw-high">
                  有 {{ unresolved(t.story_id).length }} 个未关闭的迭代 Bug
                  <button v-for="b in unresolved(t.story_id)" class="rd-link" :key="b.id" @click="open(b.id)">#{{ b.id }}</button>
                </small>
              </td>
              <td>{{ name(t.assignee) }}</td><td><b :class="{'rdw-high':t.priority===1}">{{ t.priority }}</b></td>
              <td>{{ name(t.done_by) }}<small v-if="t.done_at">{{ t.done_at.slice(0,10) }}</small></td>
              <td>{{ fmt(t.estimate) }} / {{ fmt(t.spent) }} / {{ fmt(t.remaining) }}<small v-if="logs(t.id).length">{{ logs(t.id).length }} 次登记</small></td>
              <td><div class="rdw-actions">
                <template v-if="canWork(t)">
                  <button class="rd-btn small primary" @click="begin('task_log',t)">登记工时</button>
                  <button v-if="desk?.enabled&&t.type==='测试'" class="rd-link" @click="openProof(t.story_id)">验收依据</button>
                  <button v-if="t.status==='进行中'" class="rd-btn small" @click="begin('task_finish',t)"
                    :disabled="t.type==='测试' && !!unresolved(t.story_id).length">{{ finishTitle(t) }}</button>
                  <button v-if="t.type==='产品验收'" class="rd-btn small danger" @click="begin('task_return',t)">退回开发</button>
                  <button v-if="t.type==='测试'" class="rd-btn small" @click="go('Bug 管理',-t.story_id)">提交迭代 Bug</button>
                </template>
                <button v-if="t.status==='待设计确认' && roles(d.me).includes('产品')" class="rd-btn small primary" @click="begin('task_confirm',t)">确认设计</button>
                <button v-if="canEdit(t)" class="rd-btn small" @click="begin('task_edit',t)">调整任务</button>
                <button class="rd-link" @click="open(t.id)">详情</button>
              </div></td>
            </tr></tbody>
          </table>
        </div>
      </template>
    </section>


    <el-dialog v-if="op" v-model="visible" :title="title" width="min(94vw, 660px)" class="rd-dialog rdw-dialog"
      append-to-body destroy-on-close :close-on-click-modal="false" :show-close="!submitting" :close-on-press-escape="!submitting">
      <form class="rd-fields" @submit.prevent="save" @input="error=''">
        <div v-if="op==='version_create' || op==='version_release'" class="rd-wide rdw-notice">
          <b v-if="project.kind==='product'">所属产品 · {{ project.product }}</b>
          <b v-else>交付项目 · {{ project.title }}（{{ project.product }}）</b>
        </div>
        <div v-if="record.id && op!=='task_create'" class="rd-wide rdw-notice">
          <b>#{{ record.id }} {{ record.title }}</b> · {{ record.status }}
          <p v-if="op==='story_create'">{{ record.customer }} · {{ record.expected }}</p>
          <p v-if="op==='task_log' || op==='task_finish'">
            预计 {{ record.estimate }} 小时 · 已耗 {{ record.spent }} 小时 · 剩余 {{ record.remaining }} 小时
          </p>
        </div>

        <template v-if="['request_create','request_edit','ticket_create'].includes(op)">
          <label class="rd-wide">标题<input v-model.trim="form.title" required maxlength="160" placeholder="简述需要解决的问题"></label>
          <label :class="{'rd-wide':op==='ticket_create'}">{{project.kind==='product'?'需求来源':'客户 / 项目'}}<input v-model.trim="form.customer" required maxlength="120" :placeholder="project.kind==='product'?'产品、客户或反馈渠道':'填写客户或项目名称'"></label>
          <label v-if="op!=='ticket_create'">需求类型
            <select v-model="form.category" required><option>新功能</option><option>体验优化</option><option>规则调整</option></select>
          </label>
          <template v-if="op==='ticket_create'">
            <label>所属模块<select v-model="form.module" required><option v-for="m in project.modules" :key="m">{{ m }}</option></select></label>
            <label>支持类型<select v-model="form.type" required>
              <option v-for="t in ['权限','数据修复','导出迁移','OTA支持','配置','咨询','其他']" :key="t">{{ t }}</option>
            </select></label>
            <label>截止日期（选填）<input type="date" v-model="form.end"></label>
          </template>
          <template v-else>
            <label>期望上线日期（选填）<input type="date" v-model="form.expected_date"></label>
            <small class="rdw-caption">产品应在登记后 5 天内评审。{{ op==='request_edit' ? '保存后重新评估，原评审期限不变。' : '' }}</small>
          </template>
          <label class="rd-wide">问题描述<textarea v-model.trim="form.description" required rows="3" maxlength="4000" placeholder="谁在什么场景下遇到了什么问题？"></textarea></label>
          <label class="rd-wide">期望结果<textarea v-model.trim="form.expected" required rows="2" maxlength="4000" placeholder="说明期望的行为、结果或交付时间"></textarea></label>
          <label>实际提出人
            <select v-model="form.reporter" required :disabled="!shared">
              <option :value="0" disabled>请选择实际提出人</option>
              <option v-for="u in reporters" :key="u.id" :value="u.id">{{ name(u.id) }}</option>
            </select>
          </label>
          <small class="rdw-caption" v-if="shared">使用公共账号提交时，须指定实际提出人。</small>
          <small class="rdw-high" v-else-if="!form.reporter">请先在「{{teamPage}}」中将自己加入团队。</small>
        </template>
        <div v-if="op==='request_claim'" class="rd-wide">认领后将由你负责评估这条用户需求，并拆分为一项或多项研发需求。</div>
        <template v-if="op==='request_review'">
          <div class="rd-wide rdw-source">
            <b>需求描述</b><p>{{ record.description }}</p>
            <b>期望结果</b><p>{{ record.expected }}</p>
            <template v-if="record.review_note"><b>上次结论 · {{ record.review_decision }}</b><p>{{ record.review_note }}</p></template>
          </div>
          <label>评估结论<select v-model="form.decision"><option>通过</option><option>待讨论</option><option>拒绝</option></select></label>
          <small class="rdw-caption" v-if="form.decision==='拒绝'">拒绝后将结束此需求，不能再拆分。</small>
          <label class="rd-wide">评估原因<textarea rows="3" v-model.trim="form.note" required maxlength="4000" placeholder="说明结论依据及后续行动"></textarea></label>
        </template>
        <label v-if="op==='ticket_resolve'" class="rd-wide">处理结果
          <textarea v-model.trim="form.note" rows="4" maxlength="4000" required placeholder="记录处理过程、解决方案与验证结果"></textarea>
        </label>

        <template v-if="op==='story_link_request'">
          <label v-if="linkFromStory" class="rd-wide">选择用户需求
            <select v-model="form.request_id" :disabled="!linkOptions.length">
              <option :value="0">{{ linkOptions.length ? '请选择用户需求' : '暂无其他可拆分的用户需求' }}</option>
              <option v-for="r in linkOptions" :key="r.id" :value="r.id">UR #{{ r.id }} {{ r.title }} · {{ r.customer }} · {{ r.status }}</option>
            </select>
          </label>
          <label v-else class="rd-wide">选择研发需求
            <select v-model="form.id" :disabled="!linkOptions.length">
              <option :value="0">{{ linkOptions.length ? '请选择已有研发需求' : '暂无其他未验收的研发需求' }}</option>
              <option v-for="s in linkOptions" :key="s.id" :value="s.id">SR #{{ s.id }} {{ s.title }} · {{ s.module }} · {{ s.status }}</option>
            </select>
          </label>
          <div v-if="linkTarget" class="rd-wide rdw-source">
            <b>用户期望</b><p>{{ get(form.request_id).expected || '—' }}</p>
            <b>研发需求验收标准</b><p>{{ get(form.id).criteria || '—' }}</p>
          </div>
          <small class="rd-wide rdw-caption">请确认验收标准覆盖用户期望。关联保留原始来源，不重复建单。全部关联的研发需求发布后，用户需求才会显示「已发布」。</small>
        </template>

        <template v-if="['story_create','story_edit'].includes(op)">
          <label class="rd-wide">研发需求标题<input v-model.trim="form.title" required maxlength="160"></label>
          <label>所属模块<select v-model="form.module" required><option v-for="m in project.modules" :key="m">{{ m }}</option></select></label>
          <label class="rdw-check"><input type="checkbox" v-model="form.ui"> 需要 UI 设计与产品确认</label>
          <label class="rd-wide">需求描述<textarea required rows="3" maxlength="4000" v-model.trim="form.description"></textarea></label>
          <label class="rd-wide">验收标准<textarea required rows="3" maxlength="4000" v-model.trim="form.criteria" placeholder="列出能明确验证的条件与预期结果"></textarea></label>
          <label v-if="op==='story_edit'" class="rd-wide">变更原因
            <textarea required rows="2" maxlength="4000" v-model.trim="form.note" placeholder="保存后会回到草稿，需重新评审"></textarea>
          </label>
        </template>
        <template v-if="['story_create','story_edit','story_submit'].includes(op)">
          <p v-if="record.review_round_id" class="rd-wide rd-context">此前的评审资料保留在需求详情中。重提时请重新选择版本。草稿或未关联版本的正文和链接对团队成员可见。</p>
          <delivery-revision-picker v-if="op==='story_submit'" @selection="picked=$event" @pending="pendingRevision=$event"/>
          <label class="rd-wide">产品需求文档 PRD{{ op==='story_submit' && !picked.length ? '' : '（选填）' }}
            <textarea rows="2" maxlength="4000" v-model.trim="form.prd" :required="op==='story_submit' && !picked.length" placeholder="填写文档链接或正文"></textarea>
          </label>
          <label class="rd-wide">原型链接（选填）<input type="url" v-model.trim="form.prototype" maxlength="1000"
            @keydown.enter="op==='story_submit' && $event.preventDefault()" placeholder="可粘贴 Figma 链接，仅保存地址"></label>
          <prd-precheck v-if="op==='story_submit' && visible" :key="precheckKey" class="rd-wide"
            :api="api" path="/api/delivery/review-precheck" :request="reviewPayload" :delivery="true"
            :disabled="busy || submitting || stale || pendingRevision" :restricted="!canPrecheck"
            @decision="decision=$event; if($event)error=''"/>
        </template>
        <template v-if="['story_create','story_plan'].includes(op)">
          <label v-if="openIterations.length">排入迭代
            <select v-model="form.iteration_id" :required="op==='story_plan'">
              <option v-if="op==='story_create'" :value="0">暂不排期</option>
              <option v-for="i in openIterations" :key="i.id" :value="i.id">{{ versionTitle(i) }} · {{ i.title }} · {{ i.start }} 至 {{ i.end }}</option>
            </select>
          </label>
          <div v-else class="rd-wide rdw-notice">暂无可用迭代。
            <button type="button" class="rd-link" v-if="op==='story_plan'" @click="go('迭代与版本')">前往新建迭代</button>
            <template v-else>可先保存为草稿，再到「迭代与版本」中安排日期。</template>
          </div>
        </template>
        <delivery-review-materials v-if="record.review_round_id && ['story_design','story_review','story_tech'].includes(op)"
          :story="record" @access="reviewAccess=$event"/>
        <label v-if="op==='story_design'" class="rd-wide">技术设计方案
          <textarea v-model.trim="form.design" rows="6" required maxlength="4000" placeholder="填写方案、影响范围、测试要点或设计文档链接"></textarea>
        </label>
        <template v-if="review">
          <div class="rd-wide rdw-source">
            <template v-if="op==='task_confirm'"><b>设计交付</b><p>{{ record.result }}</p></template>
            <template v-else>
              <b>需求描述</b><p>{{ record.description }}</p>
              <b>验收标准</b><p>{{ record.criteria }}</p>
              <template v-if="!record.review_round_id">
                <b>PRD</b><p>{{ record.prd || '—' }}</p>
                <template v-if="record.prototype"><b>原型</b><p>{{ record.prototype }}</p></template>
                <template v-if="op==='story_tech'"><b>技术设计</b><p>{{ record.design }}</p></template>
              </template>
            </template>
          </div>
          <label class="rd-wide">评审结论
            <select v-model="form.passed"><option :value="true">通过</option><option :value="false">退回修改</option></select>
          </label>
          <label class="rd-wide">评审意见<textarea v-model.trim="form.note" required rows="3" maxlength="4000" placeholder="请说明结论或需要修改的内容"></textarea></label>
          <div v-if="op==='story_review' && (!record.review_round_id || reviewAccess || !form.passed)" class="rd-wide rd-context" role="status">
            <template v-if="!record.review_round_id">本轮未关联 PRD 版本，手填的正文和链接不会同步到 AI 知识库。</template>
            <template v-else-if="!form.passed">退回修改不会更新 AI 知识库。</template>
            <template v-else>点击「确认通过」后，本轮锁定的 PRD 正文将同步到团队 AI 知识库，旧版自动归档。新来源默认允许小卡引用，已有来源沿用原授权。已撤回的文档需管理员先恢复授权。</template>
          </div>
        </template>

        <template v-if="op==='version_create'">
          <label>版本号<input required v-model.trim="form.title" maxlength="80" placeholder="如 3.2.0"></label>
          <label>目标发布日期<input type="date" required v-model="form.date"></label>
          <label class="rd-wide">版本目标（选填）<textarea v-model.trim="form.goal" maxlength="4000" rows="3"></textarea></label>
          <div class="rd-wide rdw-caption">发布时记录分支 <code>release/{{ form.title || '版本号' }}</code></div>
        </template>
        <template v-if="op==='iteration_create'">
          <label class="rd-wide">迭代名称<input required v-model.trim="form.title" maxlength="120"></label>
          <label class="rd-wide">迭代目标<textarea v-model.trim="form.goal" required maxlength="4000" rows="3"></textarea></label>
        </template>
        <template v-if="op==='iteration_create'||op==='iteration_version'">
          <label class="rd-wide">关联版本
            <select v-model="form.version_id">
              <option :value="0">暂不关联版本</option>
              <option v-for="v in openVersions" :key="v.id" :value="v.id"
                :disabled="op==='iteration_version' && record.end>v.date">
                {{ v.title }} · 目标发布 {{ v.date }}{{ op==='iteration_version' && record.end>v.date ? '（早于迭代结束日）' : '' }}
              </option>
            </select>
          </label>
          <small v-if="op==='iteration_version' && !openVersions.length" class="rd-wide rdw-caption">暂无计划中的版本，请产品负责人先规划版本。</small>
          <small v-else-if="op==='iteration_version'" class="rd-wide rdw-caption">
            迭代结束日为 {{ record.end }}。{{ form.version_id ? '本迭代的全部需求将随所选版本发布。' : record.version_id ? '解除后，已验收的需求将暂不列入发版清单。' : '请选择目标发布日期不早于迭代结束日的版本。' }}
          </small>
          <small v-else class="rd-wide rdw-caption">可先安排研发需求和任务，待发布时间确定后再关联版本。</small>
        </template>
        <div class="rd-wide" v-if="op==='iteration_start'">计划从 {{ record.start }} 至 {{ record.end }}，当前有 {{ scheduled(record.id).length }} 项研发需求。启动后可登记工时。</div>
        <template v-if="op==='iteration_promise'">
          <label class="rd-wide">承诺交付日期<input type="date" v-model="form.promised" required></label>
          <label class="rd-wide">说明（选填）<textarea rows="2" v-model.trim="form.note" maxlength="4000" placeholder="说明交付范围或改期原因"></textarea></label>
        </template>
        <label class="rd-wide" v-if="op==='iteration_finish'">迭代复盘<textarea v-model.trim="form.note" required maxlength="4000" rows="4" placeholder="记录达成情况、遗留问题及行动项"></textarea></label>
        <template v-if="op==='version_release'">
          <div class="rd-wide">仅登记版本及关联需求的发布状态，记录分支 <code>release/{{ record.title }}</code>，不执行部署。</div>
          <div class="rd-wide rdw-notice" v-if="coverage">
            <b>发布风险 · {{assessment.level}}</b>　验收依据 {{coverage.verified}} / {{coverage.total}}（含人工 {{coverage.manual}}）
            · 缺失 {{coverage.missing}} · 失效 {{coverage.stale}}
            <p v-for="issue in assessment.issues" :key="issue.code">{{issue.title}} · #{{issue.ids.join('、#')}}</p>
          </div>
          <div v-if="releaseChanged||!coverage" class="rd-wide rdw-high">评估结果已变化或暂不可用，请关闭窗口并刷新后核对。</div>
          <label v-if="coverage&&(coverage.missing||coverage.stale)" class="rd-wide">例外理由
            <textarea v-model.trim="form.exception_reason" rows="2" minlength="5" maxlength="500" required placeholder="先请测试补证。确需例外时说明风险与补救安排，团队可见，至少 5 字。"></textarea>
          </label>
          <label class="rd-wide rdw-check"><input v-model="form.confirm_release" required type="checkbox">我已核对本次范围和风险，确认登记发布</label>
          <label class="rd-wide">发布说明<textarea v-model.trim="form.note" required maxlength="4000" rows="4"></textarea></label>
        </template>

        <template v-if="op==='task_create' || op==='task_edit'">
          <label v-if="op==='task_create'" class="rd-wide">关联研发需求
            <select v-model="form.story_id" @change="selectStory()" required>
              <option v-for="s in assignable" :key="s.id" :value="s.id">SR #{{ s.id }} {{ s.title }} · {{ get(s.iteration_id).title }}</option>
            </select>
          </label>
          <label>任务类型
            <select v-model="form.type" @change="selectType" :disabled="op==='task_edit'" required>
              <option v-for="type in (op==='task_create' ? taskTypes : [record.type])" :key="type">{{ type }}</option>
            </select>
          </label>
          <label>规模<select v-model="form.size" required><option>大</option><option>中</option><option>小</option><option>微</option></select></label>
          <label class="rd-wide">任务名称 · 自动添加【{{ form.type }}】前缀<input v-model.trim="form.title" required maxlength="150"></label>
          <label>预计工时（小时）<input v-model.number="form.estimate" required type="number" min="0.01" step="0.01"></label>
          <p class="rdw-caption">迭代日期 {{ get(selectedStory.iteration_id).start }} 至 {{ get(selectedStory.iteration_id).end }}</p>
          <div v-if="form.type==='测试' && op==='task_create'" class="rd-wide rdw-notice">保存后将自动新建【产品验收】任务，指派给 {{ name(project.pm) }}，预计 1 小时。</div>
          <div v-if="form.type==='UI'" class="rd-wide rdw-notice">由设计师本人领取并提交设计，产品确认后完成。</div>
        </template>
        <template v-if="['iteration_create','task_create','task_edit'].includes(op)">
          <label>开始日期<input type="date" v-model="form.start" required></label>
          <label>结束日期<input type="date" v-model="form.end" :min="form.start" :max="op==='iteration_create' ? get(form.version_id).date : undefined" required></label>
        </template>
        <label v-if="'assignee' in form">指派给
          <select v-model="form.assignee" required :disabled="form.type==='UI' || form.type==='产品验收' || (op==='task_edit' && (record.status!=='未开始' || record.spent>0))">
            <option :value="0" disabled>请选择负责人</option>
            <option v-for="u in assignees" :key="u.id" :value="u.id">{{ name(u.id) }}{{ u.id===project.shared ? '（公共账号）' : '' }}</option>
          </select>
          <span class="rdw-high" v-if="!assignees.length">请先在「{{teamPage}}」中配置对应角色。</span>
        </label>
        <label v-if="'priority' in form">优先级
          <select v-model="form.priority" required><option v-for="i in 4" :key="i" :value="i">P{{ i }} · {{ ['紧急','高','中','低'][i-1] }}</option></select>
        </label>
        <template v-if="op==='task_log'">
          <label>本次投入（小时）<input type="number" required min="0.01" step="0.01" v-model.number="form.hours"></label>
          <label>预计剩余（小时）<input type="number" required min="0" step="0.01" v-model.number="form.remaining"></label>
          <label class="rd-wide">工作进展<textarea required rows="3" maxlength="4000" v-model.trim="form.note" placeholder="记录今天的工作、结果和遇到的问题"></textarea></label>
          <div class="rd-wide rdw-caption">工时记入当天。工作结束后，请在当天提交完成结果。</div>
        </template>
        <template v-if="op==='task_finish'">
          <div v-if="record.type==='产品验收'" class="rd-wide rdw-source">
            <b>验收标准</b><p>{{ selectedStory.criteria }}</p>
            <b>测试结果</b><p>{{ tasks(record.story_id).find(t=>t.type==='测试')?.result }}</p>
          </div>
          <template v-if="record.type==='测试'">
            <label class="rd-wide" v-if="d.can_qa">关联测试计划（选填）
              <select v-model="form.plan_id" :disabled="!!(selectedStory.plan_id || record.tracking_plan_id)">
                <option :value="0">不关联计划</option>
                <option v-for="plan in d.plans" :value="plan.id" :key="plan.id">{{ plan.title }} · 已通过 {{ plan.passed }} / {{ plan.total }}</option>
              </select>
            </label>
            <small v-if="record.tracking_plan_id && d.can_qa" class="rd-wide rdw-caption">沿用跟踪计划，完成测试后正式关联。如需调整，请先到测试总览更换或取消跟踪。</small>
            <div v-if="testNotPassed" class="rd-wide rdw-high">
              {{ !d.can_qa ? '请联系管理员开通测试计划权限。' : testPlan ? '关联计划尚未全部通过。' : record.tracking_plan_id ? '跟踪计划不可用，请在测试总览调整。' : '关联计划不可用，请先恢复原计划。' }}
              <button v-if="testPlan" type="button" class="rd-link" @click="go('测试计划',form.plan_id)">查看计划</button>
            </div>
          </template>
          <label class="rd-wide">{{ ({UI:'设计稿链接与交付说明',测试:'实际测试结果',产品验收:'验收意见'})[record.type] || '完成结果' }}
            <textarea required rows="4" maxlength="4000" v-model.trim="form.result"></textarea>
          </label>
        </template>
        <template v-if="op==='task_return'">
          <label class="rd-wide">退回的开发任务
            <select v-model="form.task_id" required>
              <option :value="0" disabled>请选择需要返工的任务</option>
              <option v-for="t in tasks(record.story_id).filter(t=>done(t) && dev.includes(t.type))" :key="t.id" :value="t.id">#{{ t.id }} {{ t.title }} · {{ name(t.done_by) }}</option>
            </select>
          </label>
          <label class="rd-wide">退回原因<textarea required rows="3" maxlength="4000" v-model.trim="form.note"></textarea></label>
          <div class="rd-wide rdw-notice">将重新打开所选开发任务，并把关联测试任务重置为未开始。</div>
        </template>
        <div class="rd-wide rdw-high" role="alert" v-if="stale">记录已更新，已保留本次填写的内容。请复制需要的内容，关闭后重新核对。</div>
        <div class="rd-wide rdw-high" role="alert" v-else-if="error">{{ error }}</div>
        <div class="rd-wide rdw-footer">
          <button type="button" class="rd-btn" :disabled="submitting" @click="visible=false">取消</button>
          <button type="submit" class="rd-btn" :class="op==='task_return' || review && !form.passed ? 'danger' : 'primary'"
            :disabled="blocked">
            {{ submitting ? '提交中…' : review ? (form.passed ? '确认通过' : '确认退回') : op==='story_create' ? '保存草稿' : '确认' + title }}
          </button>
        </div>
      </form>
    </el-dialog>
  </div>
  `
}
