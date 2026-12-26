// All figures are derived from the same project snapshot as the work forms.
;(() => {
  const sizes = ['大', '中', '小', '微']
  const types = ['产品验收', '前端B', '前端C', '后端', '测试', 'UI']
  const statuses = ['未开始', '进行中', '待设计确认', '已完成']
  const dayMs = 86400000
  const date = value => (value || '').slice(0, 10)
  const chinaDate = (now = Date.now()) => new Date(now + 8 * 3600000).toISOString().slice(0, 10)
  const dayDiff = (first, last) => (Date.parse(last) - Date.parse(first)) / dayMs
  const round = n => Math.round(n * 100) / 100
  const sum = (items, key) => round(items.reduce((n, it) => n + (Number(it[key]) || 0), 0))
  const index = items => new Map(items.map(item => [item.id, item]))
  const emptyCounts = labels => Object.fromEntries(labels.map(key => [key, 0]))
  const finished = t => t.status === '已完成'
  const owner = t => finished(t) ? t.done_by || t.assignee : t.assignee
  const late = (t, today) => !finished(t) && t.end && t.end < today
  const byDeadline = (a, b) => (a.end || 'z').localeCompare(b.end || 'z') || a.priority - b.priority || a.id - b.id

  const bugColumns = {all:'月参与', reported:'月提出', fixed:'月修复', verified:'月验证'}

  // Before events recorded their operation code, the server used fixed titles.
  // Only a completed action counts. Assignments and the current status cannot prove one.
  function bugAction(event) {
    if (event.op) return event.op === 'bug_fix' ? 'fixed' : event.op === 'bug_verify' ? 'verified' : ''
    if (/^已修复，(提交测试|等待负责人指派测试)(（无需发版）|（需发版）)?$/.test(event.title)) return 'fixed'
    if (/^(测试|项目验证|产品验证|线上验证|验收)(通过|未通过，重新激活)（(生产|UAT|测试)）→ /.test(event.title)) return 'verified'
    return ''
  }

  function monthlyBugs(d, member, month) {
    const bugs = index(d.bugs)
    function add(uid, bug, kind, when) {
      const row = member(uid)
      if (!row) return
      const entry = {...bug, actionDate:when, actionLabel:bugColumns[kind].slice(1)}
      for (const key of ['all',kind]) {
        const group = row.monthly[key]
        const prior = group.get(bug.id)
        if (!prior || prior.actionDate <= when) group.set(bug.id, entry)
      }
    }
    for (const bug of d.bugs) {
      if (date(bug.created).startsWith(month)) add(bug.reporter, bug, 'reported', bug.created)
    }
    for (const event of d.events || []) {
      if (!date(event.created).startsWith(month)) continue
      const bug = bugs.get(event.target_id)
      if (!bug) continue
      const kind = bugAction(event)
      if (kind) add(event.creator, bug, kind, event.created)
    }
  }

  function summarize(d, today, month) {
    const users = index(d.users)
    const tasks = index(d.tasks)
    const roles = d.project.roles
    const members = new Map()
    const unclaimed = id => !id || id === d.project.shared || roles[id]?.includes('公共账号')
    // Use project roles plus actual contributors. Admins may also see unrelated user accounts.
    function member(id) {
      if (unclaimed(id)) return
      if (!members.has(id)) {
        const user = users.get(id)
        members.set(id, {id, name: user?.name || user?.username || '用户 #' + id, roles: roles[id] || [],
          team:d.project.member_info?.[id]?.team || '',
          monthly:Object.fromEntries(Object.keys(bugColumns).map(key => [key, new Map()])),
          current: [], done: [], bugs: [], assignedBugs: [], tickets: [], logs: [], sizes: emptyCounts(sizes), types: emptyCounts(types)})
      }
      return members.get(id)
    }
    Object.keys(roles).map(Number).forEach(member)
    const current = d.tasks.filter(t => !finished(t)).sort(byDeadline)
    const done = d.tasks.filter(t => finished(t) && date(t.done_at).startsWith(month))
      .sort((a, b) => b.done_at.localeCompare(a.done_at))
    current.forEach(t => member(t.assignee)?.current.push(t))
    for (const t of done) {
      const row = member(owner(t))
      if (!row) continue
      row.done.push(t)
      row.sizes[t.size]++
      row.types[t.type]++
    }
    for (const log of d.logs) {
      if (date(log.created).startsWith(month)) member(log.creator)?.logs.push(log)
    }
    for (const ticket of d.tickets) {
      if (ticket.status !== '已解决') member(ticket.assignee)?.tickets.push(ticket)
    }
    for (const bug of d.bugs) {
      if (bug.status !== '已关闭') member(bug.assignee)?.assignedBugs.push(bug)
      const task = tasks.get(bug.task_id)
      const related = new Set([bug.reporter, bug.fixer, bug.qa, bug.released_by, bug.assignee, task && owner(task)])
      related.forEach(id => member(id)?.bugs.push(bug))
    }
    monthlyBugs(d, member, month)
    for (const row of members.values()) {
      for (const [key, group] of Object.entries(row.monthly)) {
        row.monthly[key] = [...group.values()].sort((a,b) => b.actionDate.localeCompare(a.actionDate) || b.id-a.id)
      }
      row.hours = sum(row.logs, 'hours')
      row.spent = sum(row.current, 'spent')
      row.remaining = sum(row.current, 'remaining')
      row.overdue = row.current.filter(t => late(t, today))
      row.openBugs = row.bugs.filter(b => b.status !== '已关闭')
    }
    const stalled = d.requests.filter(r => !['已发布','已拒绝'].includes(r.status) && dayDiff(date(r.updated || r.created), today) >= 30)
    // Participation filters are specific to the personal dashboards. A tracked-off
    // assignment is still a real assignment in project totals and in the team board.
    const participants = [...members.values()]
    return {members: participants.filter(m => d.project.member_info?.[m.id]?.tracked !== false),
      participants, current, done, tasks, users, stalled,
      overdue: current.filter(t => late(t, today)),
      unassigned: current.filter(t => unclaimed(t.assignee)),
      bugs: d.bugs.filter(b => b.status !== '已关闭')}
  }

  function bugToday(bugs, today) {
    const open = bugs.filter(b => b.status !== '已关闭')
    const opened = bugs.filter(b => date(b.created) === today)
    const closed = bugs.filter(b => b.status === '已关闭' && date(b.done_at) === today)
    return {opened, closed, net: opened.length - closed.length,
      pending: open.filter(b => b.status === '待修复'),
      fatal: open.filter(b => b.severity === '致命'),
      severe: open.filter(b => b.severity === '严重')}
  }

  const offsetDay = (day, n) => new Date(Date.parse(day) + n * dayMs).toISOString().slice(0, 10)
  const weekday = day => new Date(day).getUTCDay() % 6 !== 0
  function workdays(today) {
    const days = []
    for (let day = today; days.length < 14; day = offsetDay(day, 1)) {
      if (weekday(day)) days.push(day)
    }
    return days
  }

  // Prorate over the whole plan, including days outside the 14-day viewport.
  function timeline(member, dates, today, dailyHours=8) {
    const overdue = [], unscheduled = [], weekend = []
    const unestimated = member.current.filter(t => !(t.estimate > 0) || !Number.isFinite(t.remaining))
    const slots = dates.map(day => ({day, hours: 0, tasks: [], bugs: [], tickets: []}))
    for (const [kind, records] of [['tasks',member.current], ['bugs',member.assignedBugs], ['tickets',member.tickets]]) {
      for (const r of records) {
        if (!r.end) { unscheduled.push(r); continue }
        if (r.end < today) { overdue.push(r); continue }
        if (kind !== 'tasks') {
          const slot = slots.find(s => s.day === r.end)
          if (slot) slot[kind].push(r)
          else if (r.end <= dates.at(-1)) weekend.push(r)
          continue
        }
        const start = r.start > today ? r.start : today
        if (start > dates.at(-1)) continue
        const span = dayDiff(start, r.end) + 1
        let n = Math.floor(span / 7) * 5
        for (let i = 0; i < span % 7; i++) if (weekday(offsetDay(start, i))) n++
        if (!n) { weekend.push(r); continue }
        const cents = Number.isFinite(r.remaining) ? Math.round(r.remaining * 100) : 0
        let i = 0, allocated = 0
        for (const slot of slots) {
          if (slot.day < start || slot.day > r.end) continue
          const throughDay = Math.floor(cents * ++i / n)
          slot.hours = round(slot.hours + (throughDay - allocated) / 100)
          allocated = throughDay
          slot.tasks.push(r)
        }
      }
    }
    const hours = sum(slots,'hours')
    const capacity = round(dates.length * dailyHours)
    // Classify before rounding the displayed percentage, including the exact boundaries.
    const band = hours * 100 > 110 * capacity ? '超载' : hours * 100 < 50 * capacity ? '偏空' : '正常'
    return {slots, overdue, unscheduled, weekend, unestimated, hours, capacity, band, rate:round(hours * 100 / capacity)}
  }

  function requestDeadlines(requests) {
    return requests.filter(r => !['已发布','已拒绝'].includes(r.status)).map(r => {
      const reviewing = ['待认领','待评估','待讨论'].includes(r.status)
      return {...r, end: reviewing ? r.review_due : r.expected_date, dueLabel: reviewing ? '评审' : '期望交付'}
    })
  }

  function acceptanceWait(d, rows, today) {
    const lastReady = new Map()
    for (const event of d.events || []) {
      if (event.title === '测试完毕' && event.created > (lastReady.get(event.target_id) || '')) {
        lastReady.set(event.target_id,event.created)
      }
    }
    const completed = new Map(d.tasks.filter(t => t.type === '测试' && finished(t)).map(t => [t.story_id,t.done_at]))
    return rows.map(t => {
      const since = date(lastReady.get(t.story_id) || completed.get(t.story_id))
      const waitDays = since ? Math.max(0,dayDiff(since,today)) : null
      return {...t,waitDays, waitLevel:waitDays > 5 ? 'bad' : waitDays > 2 ? 'warn' : ''}
    }).sort((a,b) => (b.waitDays ?? -1) - (a.waitDays ?? -1))
  }

  function dayQueue(d, today, user) {
    const yesterday = offsetDay(today, -1)
    const mine = r => !user || owner(r) === user
    const tasks = d.tasks.filter(t => !finished(t))
    const activeBugs = d.bugs.filter(b => b.status !== '已关闭')
    const stories = index(d.stories)
    const active = new Set(d.iterations.filter(i => i.status === '进行中').map(i => i.id))
    const blocked = new Set(activeBugs.filter(b => b.category === '迭代').map(b => b.story_id))
    const dev = new Map()
    for (const t of d.tasks) {
      if (!['后端','前端B','前端C'].includes(t.type)) continue
      if (!dev.has(t.story_id)) dev.set(t.story_id, [])
      dev.get(t.story_id).push(t)
    }
    const integration = d.stories.filter(s => {
      const group = dev.get(s.id) || []
      const backend = group.filter(t => t.type === '后端')
      return active.has(s.iteration_id) && s.status === '开发中' && backend.length > 0
        && backend.every(finished) && group.some(t => t.type !== '后端' && !finished(t))
        && (mine(s) || group.some(mine))
    })
    const eligible = tasks.filter(t => mine(t) && active.has(stories.get(t.story_id)?.iteration_id))
    const ready = (t, type, status) => t.type === type && stories.get(t.story_id)?.status === status
    const acceptance = acceptanceWait(d, eligible.filter(t => ready(t,'产品验收','测试完毕') && !blocked.has(t.story_id)), today)
    // Product review has its own reminder, even when its deadline has passed.
    const waiting = index(acceptance)
    const pending = [...tasks, ...activeBugs, ...d.tickets.filter(t => t.status !== '已解决'),
      ...requestDeadlines(d.requests)].filter(r => mine(r) && !waiting.has(r.id)).sort(byDeadline)
    return {
      yesterday: d.tasks.filter(t => mine(t) && finished(t) && date(t.done_at) === yesterday),
      integration,
      testing: eligible.filter(t => ready(t, '测试','测试可启动')),
      acceptance,
      blocked: [...activeBugs.filter(b => b.category === '迭代' && mine(b)), ...eligible.filter(t => t.status === '待设计确认')],
      due: pending.filter(r => r.end === today),
      overdue: pending.filter(r => r.end && r.end < today)
    }
  }

  // Group once per project. A single overdue Bug can also block handoff.
  function standupPeople(d, today, user, queue=dayQueue(d,today,user)) {
    const people = new Map()
    const waiting = index(queue.acceptance)
    function add(id, key, record) {
      if (!id || (user && id !== user)) return
      if (!people.has(id)) people.set(id, {id,yesterday:new Map(),plan:new Map(),risks:new Map()})
      people.get(id)[key].set(record.id, record)
    }
    for (const row of queue.yesterday) add(owner(row),'yesterday',row)
    for (const row of d.tasks) {
      if (!finished(row) && !waiting.has(row.id) && (row.status === '进行中' || (row.start && row.start <= today && row.end >= today))) {
        add(row.assignee,'plan',row)
      }
    }
    const ready = index(queue.integration)
    for (const row of d.tasks) {
      if (ready.has(row.story_id) && !finished(row) && ['前端B','前端C'].includes(row.type)) {
        add(row.assignee,'plan',ready.get(row.story_id))
      }
    }
    for (const row of [...queue.testing,...queue.due]) add(row.assignee,'plan',row)
    for (const row of [...queue.overdue,...queue.blocked]) add(row.assignee,'risks',row)
    return [...people.values()].map(r => ({id:r.id, yesterday:[...r.yesterday.values()],
      plan:[...r.plan.values()], risks:[...r.risks.values()]})).sort((a,b) => b.risks.length-a.risks.length || a.id-b.id)
  }

  const briefLabels = [['昨日完成','yesterday'],['今日计划','plan'],['卡点','risks']]
  function standupText(person) {
    return briefLabels.map(([label,key]) => label + '　' + (person[key].map(r =>
      '#' + r.id + ' ' + (r.title || '').replace(/\s+/g,' ')).join('、') || '暂无记录')).join('\n')
  }

  // Replay each task's entry, last logged remaining time and completion as dated deltas.
  // A historical curve reflects the current sprint scope; past reassignments are not inferred.
  function burndown(d, sprint, today) {
    if (!sprint) return []
    const days = dayDiff(sprint.start, sprint.end) + 1
    if (!Number.isInteger(days) || days < 1 || days > 3660) return []
    const stories = new Set(d.stories.filter(s => s.iteration_id === sprint.id).map(s => s.id))
    const tasks = d.tasks.filter(t => stories.has(t.story_id))
    if (!tasks.length) return []
    const logs = new Map()
    for (const log of d.logs) {
      if (!logs.has(log.task_id)) logs.set(log.task_id, [])
      logs.get(log.task_id).push(log)
    }
    const deltas = new Array(days).fill(0)
    for (const task of tasks) {
      let previous = 0
      function change(when, hours) {
        const i = Math.max(0, dayDiff(sprint.start, when || sprint.start))
        if (i < days) deltas[i] += hours - previous
        previous = hours
      }
      change(date(task.created), task.estimate)
      const sorted = (logs.get(task.id) || []).sort((a, b) => a.created.localeCompare(b.created) || a.id - b.id)
      for (const log of sorted) change(date(log.created), log.remaining)
      if (finished(task)) change(date(task.done_at || task.updated) || today, 0)
      else change(today, task.remaining)
    }
    const estimate = sum(tasks, 'estimate')
    let total = 0
    return deltas.map((delta, i) => {
      total += delta
      const day = new Date(Date.parse(sprint.start) + dayMs * i).toISOString().slice(0, 10)
      return {day, actual: day <= today ? round(total) : null, ideal: round(estimate * (days - i - 1) / days)}
    })
  }

  function csv(members, month) {
    const header = ['月份', '成员ID', '成员', '角色', '完成任务', ...sizes, ...types,
      '月登记工时', '当前任务', '当前已用工时', '当前剩余工时', '已逾期', '当前关联Bug', '当前未关闭Bug', '当前经办Bug', '待处理工单',
      '团队', ...Object.values(bugColumns).map(label => label+'Bug')]
    if (members[0]?.window) header.push('窗口工时','容量（h）','利用率','负载','未估时项','未排期项','已逾期项')
    const fields = members.map(m => [month, m.id, m.name, m.roles.join('、'), m.done.length,
      ...sizes.map(s => m.sizes[s]), ...types.map(t => m.types[t]), m.hours, m.current.length,
      m.spent, m.remaining, m.overdue.length, m.bugs.length, m.openBugs.length, m.assignedBugs.length, m.tickets.length,
      m.team, ...Object.keys(bugColumns).map(key => m.monthly[key].length),
      ...(m.window ? [m.window.hours,m.window.capacity,m.window.rate+'%',m.window.band,
        m.window.unestimated.length,m.window.unscheduled.length,m.window.overdue.length] : [])])
    const cell = value => {
      const text = String(value)
      return '"' + (/^\s*[=+@-]/.test(text) ? "'" : '') + text.replace(/"/g, '""') + '"'
    }
    return '\uFEFF' + [header, ...fields].map(row => row.map(cell).join(',')).join('\r\n')
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {summarize, burndown, csv, chinaDate, dayQueue, bugToday, timeline, workdays, standupPeople, standupText}
    return
  }

  const Queue = {
    props: ['rows','open','names'],
    data: () => ({limit: 8}),
    template: `
      <div class="rr-queue">
        <div v-for="r in rows.slice(0,limit)" :key="r.id" class="rr-line">
          <div><button class="rd-link" @click="open(r.id)">{{r.title}}</button>
            <div class="rd-muted">#{{r.id}} · {{r.status}}
              <template v-if="r.severity"> · {{r.severity}}</template>
              <template v-if="r.end"> · {{r.dueLabel || '截止'}} {{r.end}}</template>
              <template v-if="r.size"> · 剩余 {{r.remaining}} h</template>
            </div>
          </div>
          <span class="rd-muted" v-if="r.done_by || r.assignee">{{names(r.done_by || r.assignee)}}</span>
        </div>
        <button v-if="limit < rows.length" class="rd-link" @click="limit+=20">显示更多</button>
        <div v-if="!rows.length" class="rr-none">当前没有符合条件的记录。</div>
      </div>`
  }

  const Capacity = {
    components: {Queue},
    props: ['rows','open','today','names'],
    data: () => ({member: 0, selected: ''}),
    computed: {
      dates() { return workdays(this.today) },
      plans() { return this.rows.map(row => ({...row.window, row})) },
      plan() { return this.plans.find(p => p.row.id === this.member) },
      detail() {
        if (!this.plan) return []
        const slot = this.plan.slots.find(s => s.day === this.selected)
        if (slot) return [...slot.tasks,...slot.bugs,...slot.tickets]
        const {row, overdue, unscheduled, weekend, unestimated} = this.plan
        return {'任务':row.current,'Bug':row.assignedBugs,'工单':row.tickets,
          '已逾期':overdue,'未估时':unestimated,'未排期':unscheduled,'周末':weekend}[this.selected] || []
      }
    },
    methods: {
      choose(id, key) {
        this.member = this.member === id && this.selected === key ? 0 : id
        this.selected = key
      }
    },
    template: `
    <section class="rd-panel">
      <div class="rd-bar"><h3>未来 14 个工作日</h3><span class="rd-muted">按周一至周五排布 · 点击数字看明细</span><span class="rd-spacer"></span><span class="rd-muted">{{dates[0]}} 至 {{dates.at(-1)}}</span></div>
      <div class="rd-scroll rr-table rr-capacity" tabindex="0" aria-label="工作日排期，可左右滚动">
        <table class="rd-table">
          <thead>
            <tr><th>当前经办</th><th>利用率</th><th>任务</th><th>Bug</th><th>工单</th><th>已逾期</th><th>未估时</th><th>未排期</th><th>周末</th>
              <th v-for="day in dates" :key="day">{{day.slice(5)}}<br>{{'日一二三四五六'[new Date(day).getUTCDay()]}}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="p in plans" :key="p.row.id">
              <td>{{p.row.name}}</td>
              <td><b :class="{'rr-danger':p.band==='超载'}">{{p.rate}}% · {{p.band}}</b><div class="rd-muted">{{p.hours}} / {{p.capacity}} h</div></td>
              <td v-for="[key,list] in [['任务',p.row.current],['Bug',p.row.assignedBugs],['工单',p.row.tickets],['已逾期',p.overdue],['未估时',p.unestimated],['未排期',p.unscheduled],['周末',p.weekend]]" :key="key">
                <button v-if="list.length" class="rd-link" :class="{'rr-danger':key==='已逾期'}"
                  :aria-label="p.row.name+' '+key+' '+list.length+' 项'" @click="choose(p.row.id,key)">{{ list.length }}</button>
                <span v-else class="rd-muted">—</span>
              </td>
              <td v-for="s in p.slots" :key="s.day">
                <button v-if="s.tasks.length || s.bugs.length || s.tickets.length" class="rr-slot"
                  :aria-pressed="member===p.row.id && selected===s.day" @click="choose(p.row.id,s.day)">
                  <b v-if="s.tasks.length">{{ s.hours }} h</b>
                  <span v-if="s.bugs.length">Bug {{s.bugs.length}}</span>
                  <span v-if="s.tickets.length">工单 {{s.tickets.length}}</span>
                </button>
                <span v-else class="rd-muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="rd-muted">任务从今天或计划开始日中较晚的一天起，至截止日止，按工作日平摊剩余工时。Bug 和工单按截止日计件。逾期、未填截止日、近期仅周末可安排的事项单列。未估时指未填有效预计或剩余工时，剩余填零不算缺失。任务、Bug 和工单总数含窗口外的未结事项。</p>
      <div v-if="plan" class="rr-inset">
        <div class="rd-bar"><b>{{plan.row.name}} · {{selected}}</b><span class="rd-spacer"></span><button class="rd-link" @click="member=0">收起明细</button></div>
        <queue :rows="detail" :open="open" :names="names"/>
      </div>
    </section>`
  }

  const BurnChart = {
    props: ['d', 'today', 'go'],
    data: () => ({selection: 0}),
    computed: {
      sprint() {
        return this.d.iterations.find(it => it.id === this.selection)
          || this.d.iterations.find(it => it.status === '进行中') || this.d.iterations[0]
      },
      points() { return burndown(this.d, this.sprint, this.today) },
      actual() { return this.points.filter(p => p.actual != null) },
      height() { return Math.max(1, ...this.points.map(p => Math.max(p.ideal, p.actual))) }
    },
    methods: {
      x(i) { return 56 + (this.points.length === 1 ? 366 : i * 732 / (this.points.length - 1)) },
      y(hours) { return 194 - 172 * hours / this.height },
      line(items, key) { return items.map((p, i) => this.x(i) + ',' + this.y(p[key])).join(' ') },
      round
    },
    template: `
    <section class="rd-panel">
      <div class="rd-bar">
        <h3>迭代燃尽图</h3>
        <span class="rd-muted">每日结束时的剩余工时</span>
        <span class="rd-spacer"></span>
        <select v-if="sprint" :value="sprint.id" @change="selection = Number($event.target.value)" aria-label="选择燃尽图迭代">
          <option v-for="it in d.iterations" :key="it.id" :value="it.id">{{ it.title }}</option>
        </select>
        <button class="rd-link" @click="go('迭代与版本')">迭代与版本 →</button>
      </div>
      <template v-if="points.length">
        <div class="rr-legend"><span>实际剩余</span><span>理想剩余</span>
          <b v-if="actual.length">{{ actual.at(-1).day }} · {{ actual.at(-1).actual }} h</b>
        </div>
        <div class="rd-scroll">
          <svg class="rr-chart" role="img" aria-label="迭代燃尽图" viewBox="0 0 810 226">
            <g v-for="i in [0,1,2,3,4]" :key="i">
              <line x1="56" x2="788" :y1="y(height*i/4)" :y2="y(height*i/4)" stroke="#e2e8ef"/>
              <text x="46" :y="y(height*i/4)+4" text-anchor="end">{{round(height*i/4)}}</text>
            </g>
            <polyline :points="line(points,'ideal')" stroke="#788ba5" stroke-dasharray="6 5" stroke-width="2" fill="none"/>
            <polyline :points="line(actual,'actual')" stroke="#087f72" stroke-width="3" fill="none" stroke-linejoin="round"/>
            <g v-for="(p,i) in points" :key="p.day">
              <text v-if="i % Math.ceil(points.length/10) === 0" :x="x(i)" y="216" text-anchor="middle">{{ p.day.slice(5) }}</text>
              <circle v-if="p.actual != null" :cx="x(i)" :cy="y(p.actual)" :r="points.length<=50 || i===actual.length-1 ? 4 : 1.5" fill="#087f72">
                <title>{{ p.day }} · 剩余 {{ p.actual }} h · 理想 {{ p.ideal }} h</title>
              </circle>
            </g>
          </svg>
        </div>
        <details class="rr-breakdown">
          <summary>查看每日数值和计算方式</summary>
          <p class="rd-muted">按当前迭代内的任务回算。自任务创建日起按预计工时计入，之后取每天最后一条日志中的剩余工时，完成后归零，今天取当前值。理想线将全部预计工时按自然日平摊。历史范围变更或任务重开可能影响回算。</p>
          <div class="rd-scroll">
            <table class="rd-table"><thead><tr><th>日期</th><th>实际剩余（h）</th><th>理想剩余（h）</th></tr></thead>
              <tbody><tr v-for="p in points" :key="p.day"><td>{{ p.day }}</td><td>{{ p.actual ?? '—' }}</td><td>{{ p.ideal }}</td></tr></tbody>
            </table>
          </div>
        </details>
      </template>
      <div v-else class="rd-empty">{{ sprint ? '需要有效的迭代日期和已拆分的任务才能绘图。' : '创建迭代并拆分任务后，可查看剩余工时的变化。' }}</div>
    </section>`
  }

  const DetailList = {
    props: ['rows','heading','empty','open','go','page','today','names'],
    data: () => ({limit: 8}),
    methods: {late, date},
    template: `
    <div class="rr-list">
      <div class="rd-bar"><h3>{{ heading }}</h3><span class="rd-muted">{{ rows.length }} 项</span></div>
      <div v-for="r in rows.slice(0,limit)" :key="r.id" class="rr-line">
        <div>
          <button class="rd-link" @click="open(r.id)">{{ r.title }}</button>
          <div class="rd-muted">
            #{{r.id}} · {{r.status}}
            <template v-if="r.actionDate"> · {{r.actionDate.slice(0,16).replace('T',' ')}} {{r.actionLabel}}</template>
            <template v-if="r.size">
              · {{r.size}} · 已用 {{r.spent || 0}} h
              <template v-if="r.status==='已完成'"> · {{date(r.done_at)}} 完成</template>
              <template v-else> · 剩余 {{ r.remaining }} h
                <span v-if="r.end" :class="{'rr-danger': late(r,today)}"> · {{r.end}} {{ late(r,today) ? '已逾期' : '截止' }}</span>
              </template>
            </template>
            <template v-if="r.category"> · {{r.category}} · 重开 {{r.reopens || 0}} 次</template>
            <template v-if="r.assignee && !r.size"> · 经办 {{names(r.assignee)}}</template>
            <template v-if="r.fixer"> · 修复 {{names(r.fixer)}}</template>
          </div>
        </div>
        <button class="rd-link" @click="go(page,r.id)">{{ page==='Bug 管理' ? '查看 Bug' : '查看任务' }} →</button>
      </div>
      <button v-if="rows.length>limit" class="rd-link" @click="limit+=20">显示更多</button>
      <div v-if="!rows.length" class="rr-none">{{ empty }}</div>
    </div>`
  }

  const People = {
    props: ['d','model','today','month','page','open','go','focusId'],
    components: {DetailList, BurnChart, Capacity, Queue},
    emits: ['update:month'],
    data() { return {dailyHours:8, loadFilter:'全部', team:null, role:'', user:this.focusId || 0, selected:0, breakdown:'规模', drill:'', sizes, types, bugColumns} },
    watch: {
      teams(teams) { if (!teams.includes(this.team)) this.team = null },
      roles(roles) { if (!roles.includes(this.role)) this.role = '' },
      roster: {immediate:true, handler(list) {
        if (!list.some(r => r.id === this.user)) this.user = 0
        if (!list.some(r => r.id === this.selected)) this.resetDetail()
      }},
      month() { this.drill = '' }
    },
    computed: {
      isReport() { return this.page === '报表' },
      isBugs() { return this.breakdown === 'Bug' },
      teams() { return [...new Set(this.model.members.map(m => m.team))].sort() },
      group() { return this.model.members.filter(m => this.team === null || this.team === m.team) },
      roles() { return [...new Set(this.group.flatMap(r => r.roles))] },
      roster() { return this.group.filter(r => !this.role || r.roles.includes(this.role)) },
      candidates() {
        const members = this.roster.filter(r => !this.user || r.id === this.user)
        if (this.isReport) return members.sort((a,b) => b.done.length - a.done.length || b.hours - a.hours)
        const dates = workdays(this.today)
        return members.map(m => ({...m,window:timeline(m,dates,this.today,this.dailyHours)}))
          .sort((a,b) => b.window.hours - a.window.hours || b.remaining - a.remaining || b.overdue.length - a.overdue.length)
      },
      groups() {
        if (this.isReport) return {'全部':this.candidates}
        const groups = {'全部':this.candidates,'超载':[],'正常':[],'偏空':[],'未估时':[],'未排期':[],'有逾期':[]}
        for (const row of this.candidates) {
          const w = row.window
          groups[w.band].push(row)
          if (w.unestimated.length) groups['未估时'].push(row)
          if (w.unscheduled.length) groups['未排期'].push(row)
          if (w.overdue.length) groups['有逾期'].push(row)
        }
        return groups
      },
      rows() { return this.groups[this.loadFilter] || this.candidates },
      max() { return Math.max(1, ...this.rows.map(r => r.remaining)) },
      columns() { return this.breakdown === '规模' ? sizes : types },
      taskKey() { return this.breakdown === '规模' ? 'size' : 'type' },
      detail() {
        if (!this.drill || !this.active) return []
        return this.isBugs ? this.active.monthly[this.drill] : this.active.done.filter(t => t[this.taskKey] === this.drill)
      },
      active() { return this.rows.find(r => r.id === this.selected) || this.rows[0] },
      totals() {
        const done = this.rows.flatMap(r => r.done)
        return {done: done.length, hours: sum(this.rows,'hours'), remaining: sum(this.rows,'remaining'),
          current: this.rows.reduce((n,r) => n+r.current.length, 0)}
      }
    },
    methods: {
      setCapacity(input) {
        const value = input.valueAsNumber
        if (input.checkValidity() && Number.isFinite(value)) this.dailyHours = value
        input.value = String(this.dailyHours)
        this.resetDetail()
      },
      resetDetail(id=0) { this.selected=id; this.drill='' },
      choose(id, key) {
        this.drill = this.selected === id && this.drill === key ? '' : key
        this.selected = id
      },
      exportCsv() {
        const file = new Blob([csv(this.rows, this.month)], {type: 'text/csv;charset=utf-8'})
        const link = document.createElement('a')
        link.href = URL.createObjectURL(file)
        const {kind, product, title} = this.d.project
        const prefix = kind === 'product' ? product.replace(/[\\/:*?"<>|\x00-\x1f]+/g,'_') : title
        link.download = prefix + '-成员月报-' + this.month + '.csv'
        link.click()
        setTimeout(() => URL.revokeObjectURL(link.href), 3000)
      },
      names(id) { return this.model.users.get(id)?.name || (id ? '用户 #' + id : '待指派') }
    },
    template: `
    <div class="rr-stack">
      <section class="rd-panel">
        <div class="rd-bar">
          <h3>{{ isReport ? '成员月报' : '成员负载' }}</h3>
          <input type="month" aria-label="完成月份" :value="month" @change="$emit('update:month',$event.target.value || today.slice(0,7))">
          <select v-if="teams.some(Boolean)" aria-label="筛选团队" v-model="team" @change="user=0; role=''; resetDetail()">
            <option :value="null">全部团队</option>
            <option v-for="item in teams" :key="item" :value="item">{{ item || '未分组' }}</option>
          </select>
          <select aria-label="筛选角色" v-model="role" @change="user=0; resetDetail()">
            <option value="">全部角色</option><option v-for="r in roles" :key="r">{{r}}</option>
          </select>
          <select aria-label="筛选成员" v-model="user" @change="resetDetail()">
            <option :value="0">全部成员</option>
            <option v-for="r in roster" :key="r.id" :value="r.id">{{ r.name }}</option>
          </select>
          <span class="rd-spacer"></span>
          <button class="rd-btn" :disabled="!rows.length" @click="exportCsv">导出 CSV</button>
        </div>
        <div v-if="!isReport" class="rr-load">
          <div class="rd-bar">
            <label>每日容量（小时） <input type="number" min="0.5" max="24" step="0.5" :value="dailyHours" @change="setCapacity($event.target)"></label>
            <span class="rd-muted">按人统计 · 未来 14 个工作日摊分工时 ÷ {{dailyHours * 14}} h。超过 110% 为超载，低于 50% 为偏空。</span>
          </div>
          <div class="rr-stats">
            <button v-for="(list,label) in groups" :key="label" :aria-pressed="loadFilter===label"
              :aria-label="label+' '+list.length+' 人'" @click="loadFilter=loadFilter===label?'全部':label; resetDetail()">
              {{label}}<b :class="{'rr-danger':list.length && ['超载','有逾期'].includes(label)}">{{list.length}} 人</b>
            </button>
          </div>
        </div>
        <div class="rr-summary">
          <div v-for="item in [['月完成任务', totals.done,'项'],['月登记工时',totals.hours,'h'],['当前任务',totals.current,'项'],['当前剩余',totals.remaining,'h']]" :key="item[0]">
            {{item[0]}}<strong>{{item[1]}}</strong> {{item[2]}}
          </div>
        </div>
        <div class="rd-bar">
          <b>{{month}} {{isBugs ? 'Bug 参与情况' : '完成任务'}}</b>
          <div class="rr-tabs">
            <button v-for="s in ['规模','类型','Bug']" :key="s" :aria-pressed="breakdown===s"
              @click="breakdown=s; drill=''">{{s==='Bug' ? '月度 Bug' : '按'+s}}</button>
          </div>
          <span class="rd-muted">点数字查看明细，点成员查看当前任务与关联 Bug</span>
        </div>
        <div v-if="rows.length" class="rd-scroll rr-table rr-people">
          <table class="rd-table">
            <thead><tr><th>成员 / 角色</th>
              <template v-if="isBugs">
                <th v-for="(label,key) in bugColumns" :key="key">{{label}}</th>
                <th>当前经办</th>
              </template>
              <template v-else>
                <th>月完成</th><th v-for="s in columns" :key="s">{{s}}</th>
                <th>月工时</th><th>当前任务</th><th>已用 / 剩余（h）</th><th>任务逾期</th>
              </template>
              <th>当前未关 / 关联 Bug</th>
            </tr></thead>
            <tbody><tr v-for="r in rows" :key="r.id" :class="{chosen: r.id===active.id}" @click="resetDetail(r.id)">
              <td><button class="rd-link" :aria-pressed="r.id===active.id">{{r.name}}</button>
                <div class="rd-muted">{{ [r.team,...r.roles].filter(Boolean).join(' · ') || '历史参与人' }}</div>
                <div v-if="r.window" :class="r.window.band==='超载' ? 'rr-danger' : 'rd-muted'">{{r.window.rate}}% · {{r.window.band}}</div>
              </td>
              <template v-if="isBugs">
                <td v-for="(label,key) in bugColumns" :key="key">
                  <button v-if="r.monthly[key].length" class="rd-link rr-count" :aria-pressed="selected===r.id && drill===key"
                    :aria-label="r.name+' '+label+' '+r.monthly[key].length+' 项'" @click.stop="choose(r.id,key)">{{r.monthly[key].length}}</button>
                  <span v-else class="rd-muted">0</span>
                </td>
                <td>{{r.assignedBugs.length}}</td>
              </template>
              <template v-else>
                <td><b>{{r.done.length}}</b></td>
                <td v-for="s in columns" :key="s">
                  <button v-if="r[taskKey+'s'][s]" class="rd-link rr-count" :aria-pressed="selected===r.id && drill===s"
                    :aria-label="r.name+' '+s+' '+r[taskKey+'s'][s]+' 项'" @click.stop="choose(r.id,s)">{{r[taskKey+'s'][s]}}</button>
                  <span v-else class="rd-muted">0</span>
                </td>
                <td>{{r.hours}} h</td><td>{{r.current.length}}</td>
                <td>{{r.spent}} / <b>{{r.remaining}}</b><div class="rr-track"><div :style="{width:(r.remaining/max)*100+'%'}"></div></div></td>
                <td :class="{'rr-danger':r.overdue.length}">{{r.overdue.length}}</td>
              </template>
              <td>{{r.openBugs.length}} / {{r.bugs.length}}</td>
            </tr></tbody>
          </table>
        </div>
        <div v-else class="rd-empty">没有符合条件的团队成员。
          <button v-if="loadFilter!=='全部'" class="rd-link" @click="loadFilter='全部'">清除负载筛选</button>
        </div>
        <p v-if="isBugs" class="rd-muted">月提出按创建日期和实际提出人统计。月修复、月验证按提交人及操作日期统计，验证含测试、业务验收和线上验证，含未通过。每人每项按 Bug 编号去重，月参与合并三项后去重。明细显示所选月份内最后一次对应操作及当前状态。</p>
        <p v-else class="rd-muted">完成任务按完成人和完成月份统计，工时按登记人和登记月份统计。当前任务和关联 Bug 不限月份。剩余工时条以列表中最高值为基准。</p>
        <div v-if="active && drill" class="rr-inset rr-drill">
          <div class="rd-bar"><b>{{active.name}} · {{month}}</b><span class="rd-spacer"></span>
            <button class="rd-link" @click="drill=''">收起明细</button>
          </div>
          <detail-list :key="active.id+'-'+drill" :rows="detail" :heading="isBugs ? bugColumns[drill]+' Bug' : drill+' · 月完成明细'"
            empty="当前没有符合条件的记录" :page="isBugs ? 'Bug 管理' : '任务与测试'" :open="open" :go="go" :today="today" :names="names"/>
        </div>
        <button v-if="model.unassigned.length" class="rd-link" @click="go('协同看板',-1)">{{model.unassigned.length}} 项待指派任务未计入成员负载 →</button>
      </section>
      <capacity v-if="!isReport && rows.length" :rows="rows" :today="today" :names="names" :open="open"/>
      <section v-if="active" :key="active.id" class="rd-panel">
        <div class="rd-bar">
          <h3>{{ active.name }}</h3><span class="rd-muted">{{active.roles.join(' · ')}}</span>
          <span class="rd-spacer"></span><span class="rd-muted">{{ month }} 完成</span>
          <span class="rd-tag" v-for="s in types.filter(t=>active.types[t])" :key="s">{{s}} {{ active.types[s] }}</span>
          <span v-if="!active.done.length">0 项</span>
        </div>
        <div class="rr-detail">
          <div>
            <detail-list :rows="active.current" heading="当前任务" empty="暂无未完成任务" page="任务与测试" :open="open" :go="go" :today="today"/>
            <template v-if="active.tickets.length">
              <h3 class="rr-sub">待处理工单 · {{ active.tickets.length }}</h3>
              <queue :rows="active.tickets" :open="open" :names="names"/>
            </template>
          </div>
          <detail-list :rows="active.done" heading="月完成明细" empty="所选月份暂无完成记录" page="任务与测试" :open="open" :go="go" :today="today"/>
          <detail-list :rows="active.bugs" heading="关联 Bug" empty="暂无关联 Bug" page="Bug 管理" :open="open" :go="go" :names="names"/>
        </div>
        <p class="rd-muted">关联 Bug 包含本人提出、修复、测试、发版、当前处理或直接关联本人任务的记录。每人按 Bug 编号去重，跨人可能重复。</p>
      </section>
      <burn-chart v-if="isReport" :d="d" :today="today" :go="go"/>
    </div>`
  }


  const stages = [
    ['产品评审', ['草稿','待产品评审','产品退回']],
    ['技术评审', ['待技术设计','待技术评审','技术退回']],
    ['拆分与开发', ['待拆分','开发中']],
    ['测试与验收', ['测试可启动','测试中','测试完毕']],
    ['交付', ['已验收','已发布']]
  ]
  const boardGroups = [['任务状态', 'tasks'], ['需求阶段','stories'], ['风险','risks'], ['待指派','unassigned']]
  const lanes = ['UI','后端','前端B','前端C','测试','产品验收']

  const Board = {
    props: ['d','model','focusId','go','open','today','names','risks'],
    data() { return {sprint: this.focusId > 0 ? this.focusId : 0, member: 0, stage:'', includeDone:true,
      tab: this.focusId === -1 ? 'unassigned' : 'tasks', boardGroups, stages} },
    computed: {
      stories() { return index(this.d.stories) },
      // Keep all teammates' handoffs visible within each matching demand.
      storyTasks() {
        const groups = new Map()
        for (const t of this.d.tasks) {
          if (!groups.has(t.story_id)) groups.set(t.story_id,[])
          groups.get(t.story_id).push(t)
        }
        return groups
      },
      items() {
        const matches = (story, iterationId=story?.iteration_id) => (!this.sprint || (iterationId || -1) === this.sprint)
          && (!this.stage || story?.status === this.stage)
          && (this.includeDone || !['已验收','已发布'].includes(story?.status))
        const mine = r => !this.member || owner(r) === this.member
        const taskMatches = t => matches(this.stories.get(t.story_id)) && mine(t) && (this.includeDone || !finished(t))
        const tasks = this.d.tasks.filter(taskMatches).sort(byDeadline)
        const stories = this.d.stories.filter(s => matches(s) && (mine(s) || this.storyTasks.get(s.id)?.some(mine)))
        const matchesIssue = r => {
          const story = this.stories.get(r.story_id || this.model.tasks.get(r.task_id)?.story_id || r.id)
          return matches(story, r.page === '迭代与版本' ? r.id : story?.iteration_id) && mine(r)
        }
        const risks = this.risks.filter(matchesIssue)
        const waiting = [
          [this.model.unassigned, '待指派任务', '任务与测试'],
          [this.d.requests.filter(r => r.status === '待认领'), '待认领需求', '需求与工单'],
          [this.d.stories.filter(s => s.status === '待拆分'), '待拆分需求', '研发需求'],
          [this.d.bugs.filter(b => b.status === '待分流'), '待分流 Bug', 'Bug 管理']
        ]
        const unassigned = waiting.flatMap(([items, reason, page]) =>
          items.filter(matchesIssue).map(r => ({...r, reason, page})))
        return {tasks, stories, risks, unassigned}
      },
      columns() {
        const list = this.items[this.tab]
        if (this.tab === 'tasks') return statuses.filter(s => this.includeDone || s !== '已完成')
          .map(s => [s, list.filter(t => t.status === s)])
        if (this.tab === 'stories') return stages.filter(([s, values]) => (!this.stage || values.includes(this.stage))
          && (this.includeDone || s !== '交付')).map(([s, values]) => [s, list.filter(t => values.includes(t.status))])
        return [...new Set(list.map(t => t.reason))].map(s => [s, list.filter(t => t.reason === s)])
      }
    },
    methods: {
      late, owner, sum, finished,
      progress(story) {
        const tasks = this.storyTasks.get(story.id) || []
        return lanes.map(name => {
          const rows = tasks.filter(t => t.type === name)
          const skip = story.skip_lanes?.includes(name) || (name === 'UI' && !story.ui)
          return {name, rows, count:rows.filter(finished).length, skip}
        })
      }
    },
    template: `
    <div class="rr-stack">
      <section class="rd-panel">
        <div class="rd-bar">
          <h3>协同看板</h3>
          <select v-model="sprint" aria-label="筛选迭代">
            <option :value="0">全部迭代</option>
            <option v-for="i in d.iterations" :value="i.id" :key="i.id">{{ i.title }}</option>
            <option :value="-1">未排期</option>
          </select>
          <select v-model="member" aria-label="筛选成员">
            <option :value="0">全部成员</option><option v-for="m in model.participants" :key="m.id" :value="m.id">{{m.name}}</option>
          </select>
          <select v-model="stage" aria-label="筛选阶段">
            <option value="">全部阶段</option>
            <optgroup v-for="[group,values] in stages" :key="group" :label="group">
              <option v-for="value in values" :key="value">{{value}}</option>
            </optgroup>
          </select>
          <label class="rr-toggle"><input type="checkbox" v-model="includeDone"> 含已完成</label>
          <span class="rd-spacer"></span>
          <span class="rd-muted">已用 {{sum(items.tasks,'spent')}} h · 剩余 {{sum(items.tasks,'remaining')}} h</span>
          <button class="rd-btn" @click="go('任务与测试')">管理任务 →</button>
        </div>
        <div class="rr-tabs rr-navigation">
          <button v-for="[name,key] in boardGroups" :key="key" :aria-pressed="tab===key" @click="tab=key">{{name}} {{items[key].length}}</button>
        </div>
        <p v-if="tab==='stories'" class="rd-muted">按需求展示各岗位已完成数和任务总数。筛选成员后，保留其负责或参与的需求及全部岗位。点击任务可查看原单。</p>
      </section>
      <div class="rr-board" :class="{'rr-board-wide':columns.length<=2,'rr-stories':tab==='stories'}" v-if="items[tab].length">
        <section v-for="[label,rows] in columns" :key="label" class="rr-col">
          <div class="rd-bar"><h3>{{label}}</h3><span class="rd-muted">{{rows.length}}</span></div>
          <div v-for="item in rows" :key="item.id" class="rr-card">
            <div class="rd-bar"><span class="rd-muted">#{{item.id}}</span>
              <span v-if="item.priority" class="rd-tag" :class="{bad:item.priority===1}">P{{item.priority}}</span>
              <span v-if="item.size" class="rd-muted">{{item.size}}</span>
              <span v-if="late(item,today)" class="rr-danger">已逾期</span>
            </div>
            <button class="rd-link" @click="open(item.id)">{{item.title}}</button>
            <div v-if="tab==='stories'" class="rr-lanes">
              <div v-for="lane in progress(item)" :key="lane.name" class="rr-lane">
                <b>{{lane.name}}</b>
                <span v-if="!lane.rows.length" :class="lane.skip?'rd-muted':'rr-missing'">{{lane.skip?'不需要':'未拆'}}</span>
                <template v-else>
                  <span :class="lane.count===lane.rows.length?'rr-finished':'rd-muted'">{{lane.count}}/{{lane.rows.length}}</span>
                  <button v-for="task in lane.rows" :key="task.id" class="rd-link" @click="open(task.id)"
                    :title="task.title" :class="{'rr-danger':late(task,today),'rr-finished':finished(task)}">
                    #{{task.id}} {{names(owner(task))}} · {{task.status}}{{late(task,today)?' · 逾期':''}}
                  </button>
                </template>
              </div>
            </div>
            <div v-if="item.story_id" class="rd-muted">{{stories.get(item.story_id)?.title}}</div>
            <div v-if="item.size" class="rd-muted">已用 {{item.spent || 0}} h · 剩余 {{item.remaining || 0}} h</div>
            <div v-if="item.end" class="rd-muted">{{item.end}} 截止</div>
            <div class="rd-bar"><span>{{names(owner(item))}}</span><span class="rd-spacer"></span>
              <button class="rd-link" @click="go(item.page || (item.size ? '任务与测试' : '研发需求'),item.id)">{{item.status}} →</button>
            </div>
          </div>
          <div v-if="!rows.length" class="rr-none">暂无记录</div>
        </section>
      </div>
      <div v-else class="rd-panel rd-empty">当前范围下没有{{ boardGroups.find(x=>x[1]===tab)[0] }}记录。
        <button v-if="sprint || member || stage || !includeDone" class="rd-link" @click="member=0;sprint=0;stage='';includeDone=true">清除筛选</button>
        <button v-else-if="tab==='tasks' || tab==='stories'" class="rd-link" @click="go('研发需求')">查看研发需求 →</button>
      </div>
    </div>`
  }

  const Daily = {
    components: {Queue},
    props: ['d','model','go','open','today','names','records'],
    data() { return {day: this.today, member: 0, limit: 15, queueTab:'',
      mode:'按类型', blockersOnly:false, copied:0, manual:'', briefLabels,
      queues:[['昨日完成','yesterday'],['今日可联调','integration'],['可测试','testing'],['待验收','acceptance'],
        ['阻塞','blocked'],['今日到期','due'],['已逾期','overdue']]} },
    computed: {
      queue() { return dayQueue(this.d, this.today, this.member) },
      people() {
        const rows = standupPeople(this.d,this.today,this.member,this.queue)
        return this.blockersOnly ? rows.filter(r=>r.risks.length) : rows
      },
      acceptanceGroups() {
        const groups = new Map()
        for (const t of this.queue.acceptance) {
          if (!groups.has(t.assignee)) groups.set(t.assignee,[])
          groups.get(t.assignee).push(t)
        }
        return [...groups.entries()]
      },
      dayLogs() { return this.custom(this.d.logs, 'created', r => r.creator) },
      dayEvents() { return this.custom(this.d.events, 'created', r => r.creator) },
      dayTasks() { return this.custom(this.d.tasks.filter(finished), 'done_at', owner) },
      createdBugs() { return this.custom(this.d.bugs, 'created', r => r.reporter) },
      closedBugs() { return this.custom(this.d.bugs.filter(b => b.status === '已关闭'), 'done_at', r => r.fixer) }
    },
    methods: {
      async copyBrief(row) {
        const text = standupText(row)
        this.manual = ''
        this.copied = 0
        try {
          await navigator.clipboard.writeText(text)
          this.copied = row.id
        } catch { this.manual = text }
      },
      custom(records, key, who) {
        return records.filter(r => date(r[key]) === this.day && (!this.member || who(r) === this.member))
          .sort((a,b) => b[key].localeCompare(a[key]) || b.id-a.id)
      },
      shift(offset) { this.day = new Date(Date.parse(this.day) + offset * dayMs).toISOString().slice(0,10) },
      sum, owner
    },
    template: `
    <div class="rr-stack">
      <section class="rd-panel">
        <div class="rd-bar">
          <h3>每日进度</h3>
          <button class="rd-btn small" @click="shift(-1)">前一天</button>
          <input type="date" aria-label="查看日期" :max="today" :value="day" @change="day=$event.target.value && $event.target.value<=today ? $event.target.value : today">
          <button class="rd-btn small" :disabled="day>=today" @click="shift(1)">后一天</button>
          <button class="rd-link" @click="day=today">今天</button>
          <span class="rd-spacer"></span>
          <select v-model="member" aria-label="筛选成员"><option :value="0">全部成员</option>
            <option v-for="u in model.participants" :value="u.id" :key="u.id">{{u.name}}</option>
          </select>
          <button class="rd-btn primary" @click="go('任务与测试')">登记工时 →</button>
        </div>
        <div class="rr-summary">
          <div>登记工时<strong>{{sum(dayLogs,'hours')}}</strong> h</div>
          <div>完成任务<strong>{{dayTasks.length}}</strong> 项</div>
          <div>提出 Bug<strong>{{createdBugs.length}}</strong> 个</div>
          <div>关闭 Bug<strong>{{closedBugs.length}}</strong> 个</div>
        </div>
        <div v-if="day===today" class="rr-standup">
          <div class="rd-bar">
            <h3>今日交接</h3>
            <div class="rr-tabs">
              <button v-for="label in ['按类型','按人']" :key="label" :aria-pressed="mode===label"
                @click="mode=label; manual=''; copied=0">{{label}}</button>
            </div>
            <label v-if="mode==='按人'" class="rr-toggle"><input type="checkbox" v-model="blockersOnly"> 仅看有卡点</label>
          </div>
          <template v-if="mode==='按类型'">
            <div class="rr-stats">
              <button v-for="[label,key] in queues" :key="key" :aria-pressed="queueTab===key" @click="queueTab=queueTab===key?'':key">
                {{label}}<b :class="{'rr-danger':queue[key].length && ['blocked','overdue'].includes(key)}">{{queue[key].length}}</b>
              </button>
            </div>
            <p class="rd-muted">可联调指后端均已完成、前端仍有未完成任务的在研需求。阻塞含未关闭的迭代 Bug 和待产品确认的 UI 任务。点击各项查看明细。</p>
            <div v-if="queueTab==='acceptance'" class="rr-acceptance">
              <p class="rd-muted">按产品验收人分组。从最近一次测试完毕起，等待超过 2 天标黄，超过 5 天标红。待验收单独提醒，不计入研发卡点。</p>
              <div v-for="[who,items] in acceptanceGroups" :key="who">
                <h4>{{names(who)}} · {{items.length}} 项</h4>
                <div v-for="t in items" :key="t.id" class="rr-line">
                  <button class="rd-link" @click="open(t.id)">#{{t.id}} {{t.title}}</button>
                  <span class="rd-tag" :class="t.waitLevel">{{t.waitDays===null ? '暂无测试完成日期' : '等待 '+t.waitDays+' 天'}}</span>
                </div>
              </div>
              <div v-if="!acceptanceGroups.length" class="rr-none">当前没有待验收的任务。</div>
            </div>
            <queue v-else-if="queueTab" :key="queueTab" :rows="queue[queueTab]" :open="open" :names="names"/>
          </template>
          <template v-else>
            <p class="rd-muted">今日计划包括进行中、排期覆盖今天、可联调、可测试及今天到期的事项。卡点包括阻塞和逾期。待验收请在「按类型」中查看。</p>
            <article v-for="person in people" :key="person.id" class="rr-person">
              <div class="rd-bar">
                <b>{{names(person.id)}}</b>
                <span v-if="person.risks.length" class="rd-tag warn">{{person.risks.length}} 个卡点</span>
                <span class="rd-spacer"></span>
                <span class="rd-muted" v-if="copied===person.id" role="status">已复制</span>
                <button class="rd-btn small" :aria-label="names(person.id)+' 复制三句话'" @click="copyBrief(person)">复制三句话</button>
              </div>
              <div class="rr-brief">
                <div v-for="[label,key] in briefLabels" :key="key">
                  <div class="rd-muted">{{label}}</div>
                  <button v-for="record in person[key]" :key="record.id" class="rd-link"
                    @click="open(record.id)">#{{record.id}} {{record.title}}</button>
                  <span v-if="!person[key].length" class="rd-muted">暂无记录</span>
                </div>
              </div>
            </article>
            <div v-if="!people.length" class="rr-none">{{ blockersOnly ? '当前没有卡点。' : '当前没有需要交接的事项。' }}</div>
            <label v-if="manual" class="rd-muted">自动复制不可用，请选中下方三句话手动复制。
              <textarea class="rd-copy" rows="3" readonly :value="manual" @focus="$event.target.select()"></textarea>
            </label>
          </template>
        </div>
        <h3>工时日志</h3>
        <div class="rd-scroll rr-table" v-if="dayLogs.length">
          <table class="rd-table"><thead><tr><th>时间</th><th>成员</th><th>任务</th><th>本次投入</th><th>登记后剩余</th><th>进展说明</th></tr></thead>
            <tbody><tr v-for="l in dayLogs" :key="l.id">
              <td>{{l.created.slice(11,16)}}</td><td>{{names(l.creator)}}</td>
              <td><button class="rd-link" @click="open(l.task_id)">{{model.tasks.get(l.task_id)?.title || '#'+l.task_id}}</button></td>
              <td>{{l.hours}} h</td><td>{{l.remaining}} h</td><td>{{l.note || '—'}}</td>
            </tr></tbody>
          </table>
        </div>
        <div v-else class="rr-none">当天暂无工时记录。</div>
      </section>
      <div class="rd-split">
        <section class="rd-panel">
          <h3>交付与质量</h3>
          <div v-for="[label,rows] in [['完成任务',dayTasks],['提出 Bug',createdBugs],['关闭 Bug',closedBugs]]" :key="label">
            <div v-for="r in rows" :key="r.id" class="rr-line">
              <div><span class="rd-tag">{{label}}</span> <button class="rd-link" @click="open(r.id)">{{r.title}}</button></div>
              <span class="rd-muted">{{ r.size ? names(owner(r)) : label==='提出 Bug' ? names(r.reporter) : r.fixer ? names(r.fixer) : r.resolution || '—' }}</span>
            </div>
          </div>
          <div class="rr-none" v-if="!dayTasks.length && !createdBugs.length && !closedBugs.length">当天暂无交付或 Bug 变化。</div>
          <p class="rd-muted">任务按完成人统计，Bug 按提出人或修复人统计。重开后，以最新完成或关闭状态为准。</p>
        </section>
        <section class="rd-panel">
          <h3>工作动态</h3>
          <div class="rr-line" v-for="e in dayEvents.slice(0,limit)" :key="e.id">
            <div>
              <div class="rd-muted">{{e.created.slice(11,16)}} · {{names(e.creator)}} · {{e.title}}</div>
              <button class="rd-link" v-if="records.has(e.target_id)" @click="open(e.target_id)">{{records.get(e.target_id).title}}</button>
              <div v-if="e.note">{{e.note}}</div>
            </div>
          </div>
          <button v-if="dayEvents.length>limit" class="rd-link" @click="limit+=20">显示更多</button>
          <div class="rr-none" v-if="!dayEvents.length">当天暂无工作动态。</div>
        </section>
      </div>
    </div>`
  }


  const Overview = {
    inject: {hubTodos: {from:'deliveryTodos', default:null}},
    components: {Queue},
    props: ['d','model','today','go','open','names','risks'],
    data: () => ({limit: 8, filter: '', mine: 8, bugTab: '', bugTabs:[['今日新增','opened'],['当日关闭','closed'],['待修复','pending'],['致命未关闭','fatal'],['严重未关闭','severe']]}),
    computed: {
      quality() { return bugToday(this.d.bugs, this.today) },
      empty() { return !['requests','tickets','stories','tasks','iterations','versions','bugs'].some(k => this.d[k].length) },
      complete() { return this.d.tasks.length - this.model.current.length },
      percent() { return this.d.tasks.length ? Math.round(this.complete * 100 / this.d.tasks.length) : 0 },
      metrics() {
        return [
          ['用户需求', this.d.requests.length, '跟进中 ' + this.d.requests.filter(r=>!['已发布','已拒绝'].includes(r.status)).length,'需求与工单'],
          ['研发需求', this.d.stories.length, '已验收或发布 ' + this.d.stories.filter(r=>['已验收','已发布'].includes(r.status)).length,'研发需求'],
          ['本月完成任务', this.model.done.length, '当前任务 ' + this.model.current.length, '成员负载'],
          ['未关闭 Bug', this.model.bugs.length, '线上生产 ' + this.model.bugs.filter(b=>b.category==='线上生产').length, 'Bug 管理']
        ]
      },
      active() { return this.d.iterations.filter(it => it.status === '进行中') },
      reasons() { return [...new Set(this.risks.map(r => r.reason))] },
      filtered() { return this.risks.filter(r => !this.filter || r.reason === this.filter) },
      todo() {
        if (this.hubTodos) return this.hubTodos
        // Standalone report embeds do not mount the project hub.
        const {me, project} = this.d
        const mine = r => r.assignee === me ||
          (r.status === '待认领' && project.roles[me]?.includes('产品')) ||
          (r.status === '待设计确认' && me === project.pm) ||
          (r.reporter === me && ['待项目验证','待线上验证'].includes(r.status))
        return [
          [this.model.current,'任务与测试'], [this.model.bugs,'Bug 管理'],
          [this.d.requests.filter(r => ['待评估','待认领','已通过','待讨论'].includes(r.status)), '需求与工单'],
          [this.d.tickets.filter(t => t.status === '待处理'),'需求与工单'],
          [this.d.stories.filter(s => !['已发布','已验收'].includes(s.status)), '研发需求']
        ].flatMap(([list,page]) => list.filter(mine).map(r => ({...r,page})))
      }
    },
    methods: {sum},
    template: `
    <div class="rr-stack">
      <section class="rr-hero">
        <div class="rr-ring">
          <svg viewBox="0 0 100 100" aria-hidden="true">
            <circle cx="50" cy="50" r="43" fill="none" stroke="#3b4d64" stroke-width="6"/>
            <circle cx="50" cy="50" r="43" fill="none" stroke="#63d7bd" stroke-width="6" pathLength="100" :stroke-dasharray="percent+' 100'" transform="rotate(-90 50 50)"/>
          </svg>
          <b>{{ d.tasks.length ? percent+'%' : '—' }}</b>
        </div>
        <div class="rr-progress">
          <div class="rr-label">{{ d.project.kind==='product' ? '产品' : '项目' }}任务进度 · {{today}}</div>
          <h2>{{empty ? '从第一条用户需求开始' : '已完成 ' + complete + ' / ' + d.tasks.length + ' 项任务'}}</h2>
          <div v-if="empty">录入用户需求，拆分研发需求，再安排迭代与任务。</div>
          <div v-else>已用 {{sum(d.tasks,'spent')}} h <span>·</span> 剩余 {{sum(model.current,'remaining')}} h <span>·</span> 预计 {{sum(d.tasks,'estimate')}} h</div>
        </div>
        <div class="rr-actions">
          <button v-if="empty" @click="go('需求与工单')">录入用户需求</button>
          <button v-else @click="go('协同看板')">进入协同看板 →</button>
          <button @click="go(empty ? '迭代与版本' : '报表')">{{empty ? '规划迭代与版本' : '查看成员月报'}}</button>
        </div>
      </section>
      <section class="rd-panel rr-metrics">
        <button v-for="[label,n,caption,page] in metrics" :key="label" @click="go(page)">
          <span>{{label}} <span>↗</span></span><strong>{{n}}</strong><small>{{caption}}</small>
        </button>
      </section>
      <section v-if="!empty" class="rd-panel rr-quality">
        <div class="rd-bar"><h3>Bug 动态</h3><span class="rd-muted">按今天新增和关闭的记录计算净增</span>
          <span class="rd-spacer"></span><button class="rd-link" @click="go('Bug 管理')">Bug 管理 →</button></div>
        <div class="rr-stats">
          <button v-for="[label,key] in bugTabs" :key="key" :aria-pressed="bugTab===key" @click="bugTab=bugTab===key?'':key">
            {{label}}<b :class="{'rr-danger':quality[key].length && ['fatal','severe'].includes(key)}">{{quality[key].length}}</b>
          </button>
          <div><span>Bug 净增</span><b :class="{'rr-danger':quality.net>0}">{{quality.net>0?'+':''}}{{quality.net}}</b></div>
        </div>
        <queue v-if="bugTab" :key="bugTab" :rows="quality[bugTab]" :open="open" :names="names"/>
      </section>
      <div class="rr-halves">
        <section class="rd-panel">
          <div class="rd-bar"><h3>需要关注</h3>
            <span class="rd-tag" :class="{bad:risks.length}">{{risks.length}}</span><span class="rd-spacer"></span>
            <select v-if="reasons.length || filter" v-model="filter" aria-label="筛选风险">
              <option value="">全部风险</option><option v-for="s in reasons" :key="s">{{s}}</option>
            </select>
          </div>
          <div v-for="r in filtered.slice(0,limit)" :key="r.id" class="rr-line">
            <div>
              <button class="rd-link" @click="open(r.id)">{{r.title}}</button>
              <div class="rd-muted">{{names(r.assignee)}} · {{r.status}}<template v-if="r.end"> · {{ r.dueLabel || '截止' }} {{r.end}}</template></div>
            </div>
            <button class="rd-tag warn" @click="go(r.page,r.id)">{{r.reason}} →</button>
          </div>
          <div v-if="!filtered.length" class="rr-none">{{empty ? '任务逾期、需求连续 30 天无更新或高优先级 Bug 未关闭时，会在这里提醒。' : '当前范围内没有风险提醒。'}}</div>
          <button class="rd-link" v-if="filtered.length>limit" @click="limit+=20">显示更多</button>
        </section>
        <section class="rd-panel">
          <div class="rd-bar"><h3>我的待办</h3><span class="rd-tag">{{todo.length}}</span>
            <span class="rd-spacer"></span><button class="rd-link" @click="go('每日进度')">每日进度 →</button>
          </div>
          <div class="rr-line" v-for="r in todo.slice(0,mine)" :key="r.id">
            <div><button class="rd-link" @click="open(r.id)">{{r.title}}</button>
              <div class="rd-muted">{{r.page}}<template v-if="r.end"> · {{r.end}} 截止</template></div>
            </div>
            <button class="rd-link" @click="go(r.page,r.id)">{{r.status}} →</button>
          </div>
          <div v-if="!todo.length" class="rr-none">暂无指派给你的待办。</div>
          <button class="rd-link" v-if="todo.length>mine" @click="mine+=20">显示更多</button>
        </section>
      </div>
      <section class="rd-panel">
        <div class="rd-bar"><h3>进行中的迭代</h3><span class="rd-spacer"></span>
          <button class="rd-link" @click="go('迭代与版本')">迭代与版本 →</button>
        </div>
        <div v-for="it in active" :key="it.id" class="rr-line">
          <div>
            <button class="rd-link" @click="open(it.id)">{{it.title}}</button>
            <div class="rd-muted">{{it.start}} 至 {{it.end}} {{ it.goal }}</div>
          </div>
          <button class="rd-link" @click="go('协同看板',it.id)">查看迭代看板 →</button>
        </div>
        <div v-if="!active.length" class="rr-none">暂无进行中的迭代。产品或研发负责人可在「迭代与版本」中启动迭代。</div>
      </section>
    </div>`
  }

  window.DeliveryReports = {
    name: 'DeliveryReports',
    props: ['d','act','open','go','page','busy','focusId'],
    components: {People, Overview, Board, Daily},
    data() {
      const today = chinaDate()
      return {today, month: today.slice(0, 7), timer: null}
    },
    watch: {
      page(next, prior) { if (prior === '研发健康度') this.month = this.today.slice(0,7) }
    },
    mounted() {
      this.timer = setInterval(() => {
        const today = chinaDate()
        if (this.month === this.today.slice(0,7)) this.month = today.slice(0,7)
        this.today = today
      }, 30000)
    },
    beforeUnmount() { clearInterval(this.timer) },
    computed: {
      model() { return summarize(this.d, this.today, this.page === '研发健康度' ? this.today.slice(0,7) : this.month) },
      records() { return index(['requests','stories','tickets','versions','iterations','tasks','bugs'].flatMap(k => this.d[k])) },
      risks() {
        const stalled = new Set(this.model.stalled.map(r => r.id))
        const due = requestDeadlines(this.d.requests)
        const overdue = due.filter(r => !stalled.has(r.id) && r.end && r.end < this.today)
        const groups = [
          [due.filter(r => stalled.has(r.id)), '30 天未更新', '需求与工单'],
          [overdue.filter(r => r.dueLabel === '评审'), '需求评审逾期', '需求与工单'],
          [overdue.filter(r => r.dueLabel !== '评审'), '超出期望日期', '需求与工单'],
          [this.d.tickets.filter(t => t.status !== '已解决' && t.end && t.end < this.today), '工单逾期','需求与工单'],
          [this.model.bugs.filter(b => b.end && b.end < this.today), 'Bug 逾期','Bug 管理'],
          [this.model.overdue, '任务逾期', '任务与测试'],
          [this.model.bugs.filter(b => b.priority <= 2 && !(b.end && b.end < this.today)), 'P1 / P2 未关闭', 'Bug 管理'],
          [this.model.unassigned.filter(t => !late(t,this.today)), '任务待指派', '任务与测试'],
          [this.d.iterations.filter(it => late(it,this.today)), '迭代逾期', '迭代与版本']
        ]
        return groups.flatMap(([items,reason,page]) => items.map(r => ({...r,reason,page})))
      }
    },
    methods: {
      names(id) {
        if (!id) return '待指派'
        if (id === this.d.project.shared) return '公共账号'
        const u = this.model.users.get(id)
        return u?.name || u?.username || '用户 #' + id
      }
    },
    template: `
    <div class="rr" :key="page+'-'+d.project.id+'-'+(focusId||0)">
      <overview v-if="page==='研发健康度'" :d="d" :model="model" :today="today" :go="go" :open="open" :names="names" :risks="risks"/>
      <daily v-else-if="page==='每日进度'" :d="d" :model="model" :today="today" :go="go" :open="open" :names="names" :records="records"/>
      <board v-else-if="page==='协同看板'" :d="d" :model="model" :today="today" :go="go" :open="open" :names="names" :risks="risks" :focus-id="focusId"/>
      <people v-else :d="d" :model="model" :today="today" :go="go" :open="open" v-model:month="month" :page="page" :focus-id="focusId"/>
    </div>`
  }
})()
