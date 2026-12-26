// Read-only projections of the current project. All release actions stay on the source records.
;(() => {
  const dayMs = 86400000
  const chinaDate = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai'})
  const date = x => (x || '').slice(0,10)
  const day = x => Date.parse(date(x)) / dayMs
  const byId = rows => new Map(rows.map(x => [x.id,x]))
  const unique = rows => [...new Set(rows.filter(Boolean))]
  const isStory = x => x.kind === '研发需求'
  const waitsForVersion = s => s.status === '已验收' && !s.version
  const waitingRelease = s => s.status === '已验收' && s.version?.status === '计划中'
  const isTask = x => x.kind === '未挂需求的任务'
  const key = s => String(s??'').trim().toLowerCase()
  function index(rows, ids) {
    const map = new Map()
    for (const row of rows) for (const id of ids(row)) {
      if (!map.has(id)) map.set(id,[])
      map.get(id).push(row)
    }
    return id => map.get(id) || []
  }

  function projectView(d) {
    const today = day(chinaDate.format(new Date()))
    const requests = byId(d.requests), iterations = byId(d.iterations), versions = byId(d.versions)
    const name = new Map(d.users.map(u => [u.id, u.name || u.username]))
    const person = id => name.get(id) || (id ? '成员 #'+id : '未指派')
    const entries = index(d.events, e => [e.target_id])
    function wait(row) {
      // Only the start of the latest uninterrupted stint counts. Comments never reset the clock.
      let since
      const events = entries(row.id)
      for (let i = events.length-1; i>=0; i--) {
        const e = events[i]
        if (e.title==='评论') continue
        if (e.status!==row.status) break
        since = e.created
      }
      const age = today - day(since || row.updated)
      return Number.isFinite(age) ? Math.max(0,age) : null
    }
    function item(row, story) {
      const ur = story ? unique([story.request_id,...(story.linked_request_ids || [])]).map(id=>requests.get(id)).filter(Boolean) : []
      const it = iterations.get(story?.iteration_id)
      const version = versions.get(it?.version_id)
      return {...row,kind:row===story?'研发需求':'Bug',ur,it,version,wait:wait(row),
        owners:ur.length ? unique(ur.map(x=>x.assignee)) : unique([row.assignee]),
        target:it?.promised || version?.date || it?.end || row.end || ''}
    }
    const stories = d.stories.map(s=>item(s,s))
    const storyMap = byId(d.stories)
    const bugs = d.bugs.map(b=>item(b,storyMap.get(b.story_id)))
    const loose = (d.tasks||[]).filter(t=>!t.story_id && t.status==='已完成' && !t.released_at && !t.closed_at)
      .map(t=>({...item(t),kind:'未挂需求的任务',it:iterations.get(t.iteration_id)}))
    const unplanned = stories.filter(waitsForVersion)
    const pending = [...stories.filter(waitingRelease),...bugs.filter(b=>b.status==='待发版'),...loose]
      .sort((a,b)=>(b.wait??-1)-(a.wait??-1) || a.id-b.id)
    const released = []
    for (const s of stories) if (s.status==='已发布') {
      released.push({...s,published:s.done_at || s.version?.done_at,ver:s.version?.title,by:s.version?.done_by})
    }
    for (const b of bugs) {
      // A later verification failure may clear the latest release version on the Bug.
      const history = entries(b.id).filter(e=>e.op==='bug_release' || e.title==='登记发版，等待线上验证')
      for (const event of history) {
        const ver = event.created===b.released_at && b.release_version || String(event.note||'').split(' · ')[0]
        released.push({...b,published:event.created,by:event.creator,ver})
      }
      if (b.released_at && b.release_version && !history.some(e=>e.created===b.released_at)) {
        released.push({...b,published:b.released_at,by:b.released_by,ver:b.release_version})
      }
    }
    released.sort((a,b)=>(b.published||'').localeCompare(a.published||'') || b.id-a.id)
    const related = index(stories,s=>s.ur.map(u=>u.id))
    const inIteration = index(stories,s=>[s.it?.id])
    const inVersion = index(stories,s=>[s.version?.id])
    // A closed iteration Bug is traceable through its delivered story, not a separate release.
    // Iterations can be reassigned after intake. Follow the final release, not the original build.
    const regressions = new Map()
    for (const b of bugs) {
      if (b.category!=='迭代' || b.status!=='已关闭' || storyMap.get(b.story_id)?.status!=='已发布') continue
      if (b.version?.status!=='已发布') continue
      regressions.set(b.id,b)
    }
    const byVersion = index(regressions.values(), b=>[b.version.id])
    const releases = new Map(d.versions.map(v=>[key(v.title),{
      ...v,items:inVersion(v.id),fixes:[],regressions:byVersion(v.id)
    }]))
    for (const bug of released.filter(x=>!isStory(x))) {
      const k = key(bug.ver)
      if (!releases.has(k)) releases.set(k,{title:bug.ver||'版本未记录',status:'独立登记',items:[],fixes:[],done_at:bug.published})
      releases.get(k).fixes.push(bug)
    }
    const plans = {
      用户需求进度:d.requests.map(r=>({...r,items:related(r.id)})),
      产品迭代:d.iterations.map(i=>({...i,items:inIteration(i.id),version:versions.get(i.version_id)})),
      版本记录:[...releases.values()].sort((a,b)=>(b.done_at||b.date||'').localeCompare(a.done_at||a.date||'')),
    }
    plans.路线图 = [...plans.产品迭代].sort((a,b)=>(a.start||'').localeCompare(b.start||''))
    return {plans,pending,unplanned,released,related,person,today,bugs}
  }

  function csv(name, rows) {
    const safe = value => {
      let text = String(value??'')
      if (/^\s*[=+@-]/.test(text)) text="'"+text
      return '"'+text.replaceAll('"','""')+'"'
    }
    const data = rows.map(row=>row.map(safe).join(',')).join('\r\n')
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob(['\uFEFF'+data],{type:'text/csv;charset=utf-8'}))
    link.download = name+'.csv'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(link.href),2000)
  }

  window.DeliveryRelease = {
    name:'DeliveryRelease', props:['d','page','open','go','act','busy','focusId'],
    setup(p) {
      const {computed,ref,reactive,watch}=Vue
      const view = computed(()=>projectView(p.d))
      const person = id=>view.value.person(id)
      const planning = computed(()=>p.page==='产品计划总览')
      const tabs = computed(()=>planning.value ? Object.keys(view.value.plans) : ['待发版','已发版'])
      const tab = ref(''), filter = reactive({}), expanded = ref(new Set()), copyText = ref(''), notice = ref('')
      const waiting = computed(()=>tab.value==='待发版')
      const grouped = computed(()=>waiting.value && filter.group==='按用户需求')
      function reset() {
        Object.assign(filter,{text:'',iteration:0,owner:0,late:false,kind:'全部',days:7,date:''})
        expanded.value=new Set()
      }
      function switchTab(t) {
        tab.value=t
        filter.group='按用户需求'
        reset()
      }
      watch([()=>p.page,()=>p.d.project.id,()=>p.focusId],()=>{
        switchTab(planning.value && p.focusId === -1 ? '路线图' : tabs.value[0])
        if (p.focusId>0) filter.text='#'+p.focusId
      }, {immediate:true})
      watch([filter,tab,()=>p.d.project.revision],()=>{copyText.value='';notice.value=''})
      const query=computed(()=>key(filter.text))
      const exact=computed(()=>query.value.match(/^(?:(ur|sr|bug|task)\s*)?#?\s*(\d+)$/))
      const ids=(x,type)=>exact.value && (!exact.value[1] || exact.value[1]===type) && +exact.value[2]===x?.id
      const contains=(...words)=>!exact.value && words.some(w=>key(w).includes(query.value))
      const matchesUr=u=>ids(u,'ur') || contains(u.title,u.customer,u.status,person(u.assignee))
      function mainMatch(x) {
        return ids(x,isStory(x)?'sr':isTask(x)?'task':'bug') || contains(x.title,x.status,x.module,x.ver,x.it?.title,x.version?.title,
          x.company,person(x.assignee),person(x.by))
      }
      function matches(x) {
        return mainMatch(x) || x.ur.some(u=>(!filter.owner||u.assignee===filter.owner)&&matchesUr(u))
      }
      function scoped(x) {
        if (filter.iteration && x.it?.id!==filter.iteration) return false
        if (filter.owner && !x.owners.includes(filter.owner)) return false
        if (waiting.value) {
          if (filter.late && !(x.wait>3)) return false
        } else {
          const n=view.value.today-day(x.published)
          if (!(n>=0 && n<filter.days) || (filter.date && date(x.published)!==filter.date)) return false
        }
        return matches(x)
      }
      const scopedRows=computed(()=>(waiting.value?view.value.pending:view.value.released).filter(scoped))
      const unplanned=computed(()=>waiting.value && ['全部','研发需求'].includes(filter.kind) ? view.value.unplanned.filter(scoped) : [])
      const byKind=kind=>kind==='全部'?scopedRows.value:scopedRows.value.filter(x=>x.kind===kind)
      const rows=computed(()=>byKind(filter.kind))
      const regression=computed(()=>{
        const stories=new Set(rows.value.filter(isStory).map(x=>x.id))
        const included=new Set(rows.value.filter(x=>x.kind==='Bug').map(x=>x.id))
        return view.value.bugs.filter(b=>b.category==='迭代' && stories.has(b.story_id) && !included.has(b.id))
      })
      const groups=computed(()=>{
        const map = new Map()
        for (const x of rows.value) {
          const ur=x.ur.length ? x.ur : [null]
          for (const u of ur) {
            if (u && filter.owner && u.assignee!==filter.owner) continue
            if (u && !mainMatch(x) && !matchesUr(u)) continue
            const id=u?.id || (isTask(x)?-1:0)
            if(!map.has(id)) map.set(id,{id,u,items:[]})
            map.get(id).items.push(x)
          }
        }
        return [...map.values()].map(g=>{
          const remaining = view.value.related(g.id).filter(s=>s.status!=='已发布')
          const other=remaining.filter(s=>!waitingRelease(s))
          const can=remaining.length-other.length
          const status = g.id===-1 ? '未挂需求' : !remaining.length ? '独立发版' : can===remaining.length ? '全部可发' : '部分可发 '+can+' / '+remaining.length
          const scope=remaining.length?remaining:g.items
          return {...g,status,other,complete:remaining.length===can,iterations:unique(scope.map(x=>x.it?.title)),
            target:scope.every(x=>x.target)?unique(scope.map(x=>x.target)).sort().at(-1):'',wait:g.items[0].wait}
        })
      })
      const daily=computed(()=>{
        const group=index(rows.value,x=>[date(x.published)])
        return unique(rows.value.map(x=>date(x.published))).map(day=>({day,items:group(day)}))
      })
      const linked=x=>[...x.items,...(x.fixes||[]),...(x.regressions||[])]
      const plans=computed(()=>{
        const ur=tab.value==='用户需求进度', iteration=['产品迭代','路线图'].includes(tab.value)
        return (view.value.plans[tab.value]||[]).filter(x=>{
          const items=linked(x)
          if (filter.iteration && !(iteration ? x.id===filter.iteration : items.some(s=>s.it?.id===filter.iteration))) return false
          if (filter.owner && !(ur ? x.assignee===filter.owner : items.some(s=>s.owners.includes(filter.owner)) || x.assignee===filter.owner)) return false
          if (!query.value) return true
          const direct = ur ? matchesUr(x) : ids(x,'') || contains(x.title,x.status,x.branch,x.release_note,x.version?.title,person(x.assignee))
          return direct || items.some(ur?mainMatch:matches)
        })
      })
      const period = computed(()=>{
        const starts=plans.value.map(i=>day(i.start)).filter(Number.isFinite)
        const ends=plans.value.map(i=>day(i.end)).filter(Number.isFinite)
        const first=Math.min(...starts), last=Math.max(...ends)
        return {first,length:last-first+1}
      })
      function bar(i) {
        const {first,length}=period.value
        return {marginLeft:(day(i.start)-first)*100/length+'%',width:(day(i.end)-day(i.start)+1)*100/length+'%'}
      }
      const progress=x=>{
        const list=x.items
        if (!list.length) return tab.value==='用户需求进度'?'尚未拆分':'暂无研发需求'
        const unlinked=list.filter(waitsForVersion).length
        return list.filter(s=>s.status==='已发布').length+' 已发布 · '+list.filter(waitingRelease).length+' 待发版'+
          (unlinked?' · '+unlinked+' 待关联版本':'')+' / '+list.length+' 项'
      }
      function toggle(k) {
        if (expanded.value.has(k)) expanded.value.delete(k)
        else expanded.value.add(k)
      }
      const route=()=>({'用户需求进度':'需求与工单','产品迭代':'迭代与版本','版本记录':'迭代与版本'})[tab.value]
      function exportList() {
        const {kind, product, title} = p.d.project
        const prefix = kind === 'product' ? product.replace(/[\\/:*?"<>|\x00-\x1f]+/g,'_') : title
        csv(prefix+'-发版回归清单',[['产品','项目','类别','编号','标题','阶段','负责人','等待天数','关联测试计划','回归重点','用户需求编号','迭代','预计日期','跟进人','关联研发需求'],
          ...[...rows.value,...regression.value].map(x=>[product,kind==='product'?'':title,x.kind,x.id,x.title,x.status,person(x.assignee),
            x.wait,x.plan_id||'',x.criteria||x.steps||'',x.ur.map(u=>u.id).join('、'),x.it?.title,x.target,x.owners.map(person).join('、'),x.story_id||''])])
      }
      async function copyList() {
        const text=rows.value.map(x=>x.kind+' #'+x.id+' '+x.title).join('\n')
        try {
          await navigator.clipboard.writeText(text)
          notice.value='发版内容已复制'
        } catch {
          copyText.value=text
          notice.value='请选中下方文本手动复制'
        }
      }
      return {filter,tab,tabs,planning,waiting,grouped,reset,switchTab,rows,groups,plans,linked,daily,byKind,unplanned,waitsForVersion,
        person,progress,bar,expanded,toggle,exportList,copyList,copyText,notice,route,isStory,isTask,regression,date,
        details:x=>p.go(isStory(x)?'研发需求':isTask(x)?'任务与测试':'Bug 管理',x.id)}
    },
    template:`
    <section class="rd-release rd-panel">
      <div class="rrl-tabs">
        <button v-for="t in tabs" :key="t" :aria-pressed="tab===t" @click="switchTab(t)">{{t}}</button>
      </div>
      <div class="rd-bar rrl-filters">
        <input type="search" v-model="filter.text" placeholder="搜索标题、负责人或编号" aria-label="搜索标题、负责人或编号">
        <select v-model="filter.iteration" aria-label="迭代筛选">
          <option :value="0">全部迭代</option>
          <option v-for="i in d.iterations" :key="i.id" :value="i.id">{{i.title}}</option>
        </select>
        <select v-model="filter.owner" aria-label="跟进人">
          <option :value="0">全部跟进人</option>
          <option v-for="u in d.users" :key="u.id" :value="u.id">{{person(u.id)}}</option>
        </select>
        <button class="rd-link" @click="reset">重置</button>
        <template v-if="waiting">
          <span class="rd-spacer"></span>
          <button class="rd-btn" :disabled="!rows.length" @click="exportList">导出回归清单</button>
          <button class="rd-btn primary" :disabled="!rows.length" @click="copyList">复制发版内容</button>
        </template>
      </div>

      <template v-if="planning">
        <p class="rd-muted" v-if="tab==='版本记录'">可输入 UR #编号、SR #编号或 Bug #编号查找版本。已关闭的迭代 Bug 随研发需求列入已发布版本，独立发版的 Bug 按登记版本归组。</p>
        <p class="rd-muted" v-else-if="tab==='路线图'">按迭代起止日期排列。在「迭代与版本」中可调整承诺日期、关联版本。</p>
        <p class="rd-muted" v-else>展开查看关联的研发需求、迭代和版本。点击标题查看详情。</p>
        <div v-if="!plans.length" class="rd-empty">暂无符合条件的记录</div>
        <div v-else-if="tab==='路线图'" class="rrl-road">
          <div class="rrl-segment" v-for="x in plans" :key="x.id">
            <div class="rd-bar">
              <button class="rd-link" @click="open(x.id)">#{{x.id}} {{x.title}}</button>
              <span class="rd-tag">{{x.status}}</span>
              <span>{{x.start||'未排期'}} 至 {{x.end||'未排期'}}</span>
            </div>
            <div class="rrl-track" v-if="x.start && x.end"><span :style="bar(x)"></span></div>
            <div class="rd-muted rd-bar">
              <span>承诺 {{x.promised||'待定'}}</span>
              <button v-if="x.version" class="rd-link" @click="open(x.version.id)">{{x.version.title}}</button>
              <span>目标发布 {{x.version?.date||'待定'}}</span>
              <span>{{progress(x)}}</span>
            </div>
          </div>
        </div>
        <div v-else class="rd-scroll">
          <table class="rd-table">
            <thead><tr><th>{{tab==='用户需求进度'?'用户需求':tab==='产品迭代'?'迭代':'版本'}}</th><th>状态</th><th>负责人</th><th>研发需求进度</th><th>关键日期</th><th>操作</th></tr></thead>
            <tbody v-for="x in plans" :key="x.id||x.title">
              <tr>
                <td>
                  <button v-if="x.id" class="rd-link" @click="open(x.id)">#{{x.id}} {{x.title}}</button>
                  <b v-else>{{x.title}}</b>
                  <div v-if="x.customer||x.version||x.branch" class="rd-muted">{{x.customer||x.version?.title||x.branch}}</div>
                </td>
                <td><span class="rd-tag">{{x.status}}</span></td>
                <td>{{person(x.assignee||x.done_by||x.fixes?.[0]?.by)}}</td>
                <td>{{progress(x)}}
                  <div v-if="x.regressions?.length" class="rd-muted">迭代 Bug {{x.regressions.length}} 条</div>
                  <div v-if="x.fixes?.length" class="rd-muted">Bug 发版 {{x.fixes.length}} 次</div>
                </td>
                <td>
                  <template v-if="tab==='产品迭代'">{{x.start||'待定'}} 至 {{x.end||'待定'}}<div>承诺 {{x.promised||'待定'}}</div></template>
                  <template v-else-if="tab==='版本记录'"><div v-if="x.date">目标 {{x.date}}</div>{{x.done_at?'发版 '+date(x.done_at):'待发布'}}</template>
                  <template v-else>
                    <div v-if="x.expected_date">期望 {{x.expected_date}}</div>
                    <div v-if="x.done_at">发布 {{date(x.done_at)}}</div>
                    <div v-else-if="x.review_due">评估截止 {{x.review_due}}</div>
                    <template v-else-if="!x.expected_date">—</template>
                  </template>
                </td>
                <td>
                  <button v-if="x.items.length||x.fixes?.length" class="rd-link rrl-expand" @click="toggle(x.id||x.title)"
                    :aria-expanded="expanded.has(x.id||x.title)" :aria-label="(expanded.has(x.id||x.title)?'收起':'展开')+'关联 #'+(x.id||x.title)">
                    {{expanded.has(x.id||x.title)?'收起':'展开'}}关联
                  </button>
                  <button v-if="x.id" class="rd-link" @click="go(route(),x.id)">前往{{route()}}</button>
                </td>
              </tr>
              <tr v-if="expanded.has(x.id||x.title)">
                <td colspan="6" class="rrl-related">
                  <p v-if="x.release_note">{{x.release_note}}</p>
                  <div class="rd-bar" v-for="s in linked(x)" :key="s.id+'-'+s.published">
                    <span>{{s.category==='迭代'?'迭代 Bug':s.kind}}</span>
                    <button class="rd-link" @click="open(s.id)">#{{s.id}} {{s.title}}</button>
                    <span>{{s.status}}</span>
                    <span class="rd-muted" v-if="s.category==='迭代'">{{s.qa?'回归人 '+person(s.qa):''}}</span>
                    <span class="rd-muted" v-else>{{person(s.assignee)}}</span>
                    <span class="rd-muted" v-if="s.it">{{s.it.title}}</span>
                    <span class="rd-muted">{{s.ver||s.version?.title}}</span>
                    <span v-if="s.published">发版 {{date(s.published)}}</span>
                    <span v-else-if="s.category==='迭代' && s.done_at">关闭 {{date(s.done_at)}}</span>
                    <span v-else-if="s.category!=='迭代' && s.target">预计 {{s.target}}</span>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>

      <template v-else>
        <div class="rd-bar rrl-options">
          <template v-if="waiting">
            <button v-for="mode in ['按用户需求','逐项清单']" :key="mode" class="rd-btn small" :class="{primary:filter.group===mode}" @click="filter.group=mode">{{mode}}</button>
            <button class="rd-btn small" :aria-pressed="filter.late" :class="{primary:filter.late}" @click="filter.late=!filter.late">仅超 3 天</button>
          </template>
          <template v-else>
            <button v-for="n in [7,30,90]" :key="n" class="rd-btn small" :class="{primary:filter.days===n}" @click="filter.days=n;filter.date=''">近 {{n}} 天</button>
            <input type="date" aria-label="发版日期" v-model="filter.date">
          </template>
          <span class="rd-spacer"></span>
          <button v-for="kind in (waiting?['全部','研发需求','Bug','未挂需求的任务']:['全部','研发需求','Bug'])" :key="kind" class="rd-btn small" :class="{primary:filter.kind===kind}" @click="filter.kind=kind">{{kind}} {{byKind(kind).length}}</button>
        </div>
        <p class="rd-muted" v-if="waiting">共 {{rows.length}} 项待发版。等待超过 3 天标红。{{grouped?'可发比例为该用户需求下已验收且已关联版本的项占尚未发布研发需求的比例。多处关联只导出一次。正式发版仍须通过版本校验。':''}}</p>
        <p class="rd-muted" v-else>近 {{filter.days}} 天共 {{rows.length}} 条发版记录，按北京时间分组。可选择范围内某一天查看详情。</p>
        <p class="rd-muted" v-if="regression.length">回归清单另含 {{regression.length}} 条关联迭代 Bug。</p>
        <p class="rd-muted" v-if="filter.kind==='未挂需求的任务'">仅列出未关联研发需求的历史已完成任务，供核对。</p>
        <details v-if="unplanned.length" class="rrl-waiting">
          <summary>{{unplanned.length}} 项已验收需求待关联版本，未计入发版清单</summary>
          <div class="rd-bar" v-for="s in unplanned" :key="s.id">
            <button class="rd-link" @click="open(s.id)">#{{s.id}} {{s.title}}</button>
            <button class="rd-link" @click="go('迭代与版本',s.it?.id||0)">前往迭代 · {{s.it?.title||'未排期'}}</button>
          </div>
        </details>
        <p v-if="notice" role="status">{{notice}}</p>
        <textarea v-if="copyText" readonly :value="copyText" class="rd-copy" aria-label="发版内容" @focus="$event.target.select()"></textarea>
        <div v-if="!rows.length && !unplanned.length" class="rd-empty">暂无符合条件的记录</div>
        <article v-for="g in (grouped?groups:waiting?[{items:rows}]:daily)" :key="g.day||g.id||0" class="rrl-group">
          <header class="rd-bar" v-if="grouped">
            <button v-if="g.u" class="rd-link" @click="open(g.id)">#{{g.id}} {{g.u.title}}</button>
            <b v-else>未关联用户需求</b>
            <span class="rd-tag" :class="g.complete?'ok':'warn'">{{g.status}}</span>
            <span class="rd-muted" v-if="g.u">跟进 {{person(g.u.assignee)}}</span>
            <span v-if="g.iterations.length">{{g.iterations.join('、')}}</span>
            <span v-if="g.u">预计 {{g.target||'待定'}}</span>
            <span class="rd-spacer"></span>
            <span v-if="g.wait!==null" class="rd-tag" :class="{bad:g.wait>3}">最久等待 {{g.wait}} 天</span>
          </header>
          <div v-if="grouped && g.other.length" class="rrl-waiting rd-bar rd-muted">
            <span>未计入发版清单</span>
            <button v-for="s in g.other" :key="s.id" class="rd-link" @click="open(s.id)">#{{s.id}} {{s.title}}（{{waitsForVersion(s)?'待关联版本':s.status}}）</button>
          </div>
          <header v-else-if="!waiting" class="rd-bar">
            <b>{{g.day}}</b>
            <span>研发需求 {{g.items.filter(isStory).length}} 项 · Bug {{g.items.filter(x=>!isStory(x)).length}} 项</span>
          </header>
          <div class="rrl-line" v-for="(x,n) in g.items" :key="x.id+'-'+n">
            <div>
              <div class="rd-bar">
                <span class="rd-tag">{{x.kind}}</span>
                <button class="rd-link" @click="open(x.id)">#{{x.id}} {{x.title}}</button>
                <span>{{x.status}}</span>
              </div>
              <div class="rd-bar rd-muted">
                <span>负责人 {{person(x.assignee)}}</span>
                <span v-if="x.it">{{x.it.title}}</span>
                <span v-if="waiting && x.target">预计 {{x.target}}</span>
                <span v-if="!waiting">{{x.ver||'版本未记录'}} · 发版人 {{person(x.by)}}</span>
                <template v-if="!grouped">
                  <button v-for="u in x.ur" :key="u.id" class="rd-link" @click="open(u.id)">#{{u.id}} {{u.title}}</button>
                </template>
              </div>
            </div>
            <span v-if="waiting" class="rd-tag" :class="{bad:x.wait>3}">{{x.wait===null?'等待时间未知':x.wait+' 天'}}</span>
            <button class="rd-link" @click="details(x)">前往{{isStory(x)?'研发需求':isTask(x)?'任务与测试':' Bug 管理'}}</button>
          </div>
        </article>
      </template>
    </section>
    `
  }
})()
