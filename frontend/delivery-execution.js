// Execution rollup follows the current story assignments, including tasks logged before a move.
;(() => {
  const dayMs = 86400000
  const chinaDay = () => new Date(Date.now() + 8*3600000).toISOString().slice(0,10)
  const number = v => Number(v) || 0
  const round = n => Math.round(n * 100) / 100
  const done = row => row.status === '已完成'
  const states = ['全部','进行中','未开始','已完成','已延期']
  const sections = {tasks:'任务', stories:'研发需求', bugs:'迭代 Bug', events:'最近动态'}
  const matches = (r,state) => state === '全部' || (state === '已延期' ? r.delay > 0 : state === r.it.status)
  const latest = (a,b) => b.created.localeCompare(a.created) || b.id-a.id
  const rank = r => r.delay > 0 ? 0 : states.indexOf(r.it.status)

  function rollup(d,today) {
    const versions = new Map(d.versions.map(v => [v.id,v.title]))
    const sprints = new Map()
    // Entry IDs are unique across iterations, stories, tasks and bugs in a workspace.
    const owners = new Map(), targets = new Map()
    function link(row,r) {
      owners.set(row.id,r)
      targets.set(row.id,row)
    }
    const first = Date.parse(today) - 6*dayMs
    for (const it of d.iterations) {
      const delay = done(it) || !it.end ? 0 : (Date.parse(today)-Date.parse(it.end))/dayMs
      const r = {it,delay,version:versions.get(it.version_id),stories:[],tasks:[],bugs:[],events:[],
        finished:0,open:0,estimate:0,spent:0,remaining:0,week:Array(7).fill(0)}
      sprints.set(it.id,r)
      link(it,r)
    }
    let pending = 0
    for (const s of d.stories) {
      const r = sprints.get(s.iteration_id)
      if (!s.iteration_id && !['已验收','已发布'].includes(s.status)) pending++
      if (!r) continue
      r.stories.push(s)
      link(s,r)
    }
    for (const t of d.tasks) {
      const r = owners.get(t.story_id)
      if (!r) continue
      r.tasks.push(t)
      link(t,r)
      r.estimate += number(t.estimate)
      r.spent += number(t.spent)
      if (done(t)) r.finished++
      else r.remaining += number(t.remaining)
    }
    for (const b of d.bugs) {
      const r = owners.get(b.story_id)
      if (!r || b.category !== '迭代') continue
      r.bugs.push(b)
      if (b.status !== '已关闭') r.open++
      link(b,r)
    }
    for (const log of d.logs) {
      const r = owners.get(log.task_id)
      if (!r) continue
      const i = (Date.parse(log.created.slice(0,10))-first)/dayMs
      if (i >= 0 && i < 7) r.week[i] += number(log.hours)
    }
    for (const e of d.events) owners.get(e.target_id)?.events.push(e)
    for (const r of sprints.values()) r.events.sort(latest)
    const rows = [...sprints.values()].sort((a,b) => rank(a)-rank(b)
      || (done(a) ? b.it.end.localeCompare(a.it.end) : a.it.end.localeCompare(b.it.end)) || b.it.id-a.it.id)
    return {rows,pending,targets}
  }

  function totals(rows,today) {
    const week = Array.from({length:7},(_,i) => ({
      date:new Date(Date.parse(today) - (6-i)*dayMs).toISOString().slice(0,10),hours:0
    }))
    const total = {stories:0,tasks:0,finished:0,open:0,estimate:0,spent:0,remaining:0}
    for (const r of rows) {
      total.stories += r.stories.length
      total.tasks += r.tasks.length
      for (const key of ['finished','open','estimate','spent','remaining']) total[key] += r[key]
      r.week.forEach((hours,i) => {week[i].hours += hours})
    }
    const hours = round(week.reduce((n,d) => n+d.hours,0))
    const max = Math.max(...week.map(day=>day.hours)) || 1
    return {total,week,hours,max}
  }

  const Activity = {
    props:['items','targets','open','person'],
    template:`
      <div class="rde-activity">
        <div v-for="e in items" :key="e.id">
          <time :datetime="e.created" :title="e.created">{{e.created.slice(5,16).replace('T',' ')}}</time>
          <span>{{person(e.creator)}} · {{e.title}}</span>
          <button class="rd-link" @click="open(e.target_id)">{{targets.get(e.target_id).title}}</button>
        </div>
        <div v-if="!items.length" class="rd-muted">暂无相关动态</div>
      </div>`
  }

  window.DeliveryExecution = {
    name:'DeliveryExecution',props:['d','page','go','open','focusId','act','busy'],components:{Activity},
    setup(p) {
      const {ref,computed,watch,onMounted,onBeforeUnmount} = Vue
      const today = ref(chinaDay()), query = ref(''), state = ref('全部')
      const selected = ref(p.focusId || 0), section = ref('tasks'), limit = ref(30), detailLimit = ref(20)
      let timer
      onMounted(()=>{timer=setInterval(()=>{today.value=chinaDay()},30000)})
      onBeforeUnmount(()=>clearInterval(timer))
      const users = computed(()=>new Map(p.d.users.map(u=>[u.id,u.name || u.username])))
      const person = id => users.value.get(id) || (id ? '成员 #'+id : '未指派')
      const data = computed(()=>rollup(p.d,today.value))
      const found = computed(()=>{
        const term = query.value.trim().toLowerCase()
        return data.value.rows.filter(r=>!term || [r.it.title,r.version].some(s=>s?.toLowerCase().includes(term)))
      })
      const filters = computed(()=>states.map(label=>[label,found.value.filter(r=>matches(r,label)).length]))
      const rows = computed(()=>found.value.filter(r=>matches(r,state.value)))
      const summary = computed(()=>totals(rows.value,today.value))
      const recent = computed(()=>rows.value.flatMap(r=>r.events.slice(0,6)).sort(latest).slice(0,6))
      const visible = computed(()=>rows.value.slice(0,limit.value))
      watch([selected,rows],([id,list])=>{
        if (id) limit.value = Math.max(limit.value,list.findIndex(r=>r.it.id===id)+1)
      },{immediate:true})
      function clear() {
        query.value=''
        state.value='全部'
      }
      function toggle(r) {
        selected.value = selected.value===r.it.id ? 0 : r.it.id
        section.value = 'tasks'
      }
      function progress(r) {
        return r.finished === r.tasks.length ? 100 : Math.floor(100*r.finished/r.tasks.length)
      }
      watch([query,state],()=>{selected.value=0;limit.value=30},{flush:'sync'})
      watch([selected,section],()=>{detailLimit.value=20})
      watch(()=>p.focusId,id=>{clear();selected.value=id;section.value='tasks'})
      return {today,query,state,selected,section,sections,limit,detailLimit,filters,rows,summary,recent,visible,
        data,person,clear,toggle,progress,round,done}
    },
    template:`
      <div class="rde">
        <div class="rd-bar rde-filter">
          <div class="rde-tabs" role="group" aria-label="迭代状态">
            <button v-for="[label,n] in filters" :key="label" :aria-pressed="state===label" @click="state=label">{{label}} <span>{{n}}</span></button>
          </div>
          <span class="rd-spacer"></span>
          <input type="search" v-model="query" aria-label="搜索迭代或版本" placeholder="搜索迭代或版本">
          <button v-if="query || state!=='全部'" class="rd-link" @click="clear">清除筛选</button>
        </div>
        <section v-if="!rows.length" class="rd-panel rd-empty">
          <h3>{{data.rows.length?'没有符合条件的迭代':'暂无迭代'}}</h3>
          <p>{{data.rows.length?'请更换状态或搜索词。':'在「迭代与版本」中规划迭代，再把研发需求排入迭代。'}}</p>
          <button v-if="!data.rows.length" class="rd-btn" @click="go('迭代与版本')">迭代与版本</button>
        </section>
        <template v-else>
          <section class="rd-panel rde-summary">
            <div class="rde-metrics">
              <div>研发需求<strong>{{summary.total.stories}}</strong></div>
              <div>已完成 / 总任务<strong>{{summary.total.finished}} / {{summary.total.tasks}}</strong></div>
              <div>未关闭迭代 Bug<strong :class="{'rde-warn':summary.total.open}">{{summary.total.open}}</strong></div>
              <div>预计工时 (h)<strong>{{round(summary.total.estimate)}}</strong></div>
              <div>已用工时 (h)<strong>{{round(summary.total.spent)}}</strong></div>
              <div>剩余工时 (h)<strong>{{round(summary.total.remaining)}}</strong></div>
            </div>
            <div class="rde-week">
              <div class="rd-bar">近 7 天登记工时<span class="rd-spacer"></span><b>{{summary.hours}} h</b></div>
              <ol class="rde-days">
                <li v-for="day in summary.week" :key="day.date" :title="day.date+' · '+round(day.hours)+' h'">
                  <b>{{round(day.hours)}}</b>
                  <i :style="{height:(day.hours/summary.max)*38+'px'}"></i>
                  <small>{{day.date===today?'今天':day.date.slice(5)}}</small>
                </li>
              </ol>
            </div>
          </section>
          <section class="rd-panel rde-list">
            <div class="rd-bar">
              <h3>迭代执行清单</h3>
              <span class="rd-muted">{{rows.length}} 个迭代 · 按当前筛选统计</span>
              <span class="rd-spacer"></span>
              <button class="rd-link" @click="go('迭代与版本')">迭代与版本 →</button>
            </div>
            <div class="rde-grid rde-head" aria-hidden="true">
              <span>迭代 / 版本</span><span>状态</span><span>计划完成</span><span>研发需求</span><span>任务进度</span><span>预计 / 已用 / 剩余 (h)</span><span>未关闭 Bug</span>
            </div>
            <article v-for="r in visible" :key="r.it.id" :class="{'rde-active':selected===r.it.id}">
              <div class="rde-grid">
                <div class="rde-title">
                  <button class="rd-link rde-name" :aria-expanded="selected===r.it.id" @click="toggle(r)">{{r.it.title}}</button>
                  <small>#{{r.it.id}} · {{r.version || '未关联版本'}}</small>
                </div>
                <div class="rde-state"><span class="rd-tag" :class="{ok:r.it.status==='进行中'}">{{r.it.status}}</span></div>
                <div class="rde-end" data-label="计划完成">
                  {{r.it.end}}
                  <small v-if="r.delay>0" class="rde-warn">延期 {{r.delay}} 天</small>
                  <small v-else-if="!done(r.it)&&r.it.end===today" class="rde-warn">今天到期</small>
                </div>
                <div class="rde-count" data-label="研发需求">{{r.stories.length}}</div>
                <div class="rde-progress" data-label="任务进度">
                  <template v-if="r.tasks.length">
                    <div>{{r.finished}} / {{r.tasks.length}}<b>{{progress(r)}}%</b></div>
                    <div class="rde-track"><i :style="{width:progress(r)+'%'}"></i></div>
                  </template>
                  <small v-else>未拆任务</small>
                </div>
                <div class="rde-hours" data-label="预计 / 已用 / 剩余 (h)">{{round(r.estimate)}} / {{round(r.spent)}} / <b>{{round(r.remaining)}}</b></div>
                <div class="rde-bug" :class="{'rde-warn':r.open}" data-label="未关闭 Bug">{{r.open}}</div>
              </div>
              <div v-if="selected===r.it.id" class="rde-details">
                <div class="rd-bar">
                  <div class="rde-tabs" role="group" aria-label="迭代明细">
                    <button v-for="(label,key) in sections" :key="key" :aria-pressed="section===key" @click="section=key">{{label}} <span>{{r[key].length}}</span></button>
                  </div>
                  <span class="rd-spacer"></span>
                  <button class="rd-link" @click="open(r.it.id)">迭代详情</button>
                  <button class="rd-btn small" @click="go('协同看板',r.it.id)">协同看板</button>
                </div>
                <activity v-if="section==='events'" :items="r.events.slice(0,detailLimit)" :targets="data.targets" :open="open" :person="person"/>
                <template v-else>
                  <div class="rde-line" v-for="item in r[section].slice(0,detailLimit)" :key="item.id">
                    <span>#{{item.id}} {{item.type}}</span>
                    <button class="rd-link" @click="open(item.id)">{{item.title}}</button>
                    <span>{{item.status}}</span>
                    <span>{{person(item.done_by || item.assignee)}}</span>
                    <span v-if="section==='tasks'">剩余 {{done(item)?0:item.remaining}} h</span>
                    <span v-if="section==='tasks' && !done(item) && item.end && item.end<today" class="rde-warn">任务逾期</span>
                  </div>
                  <div class="rd-muted" v-if="!r[section].length">暂无{{sections[section]}}</div>
                </template>
                <button v-if="r[section].length>detailLimit" class="rd-link" @click="detailLimit+=20">更多明细</button>
              </div>
            </article>
            <button v-if="rows.length>visible.length" class="rd-link" @click="limit+=30">显示更多迭代</button>
            <div class="rd-muted rde-note">点迭代名称查看明细。进度按已完成任务数占比计算，延期按北京时间的计划完成日计算。仅统计当前排入迭代的需求及其任务、迭代类 Bug。</div>
          </section>
          <section class="rd-panel rde-feed">
            <h3>最近动态</h3>
            <activity :items="recent" :targets="data.targets" :open="open" :person="person"/>
          </section>
        </template>
        <div v-if="data.pending" class="rd-bar rd-muted">
          以下需求未计入迭代统计
          <button class="rd-link" @click="go('研发需求',-1)">未排期需求 {{data.pending}}</button>
        </div>
      </div>`
  }
})()
