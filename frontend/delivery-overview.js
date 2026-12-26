// Portfolio summaries are scoped by the server. Linked products describe a team,
// they never multiply that team's work or grant access to its patrol results.
;(() => {
const time=t=>t?.replace('T',' ').slice(0,19)
const hours=n=>Math.round(n*100)/100
const severity={受阻:0,关注:1,就绪:2}
const filters={
  全部:()=>true,
  有逾期:r=>r.late,
  发布受阻:r=>r.blocked,
  严重缺陷:r=>r.m.critical>0,
  待我决策:r=>r.decisions.length
}
const totals=['stories','accepted','tasks','done','spent','remaining','late_tasks','iterations','late_iterations','bugs','critical','testing']
window.DeliveryOverview={
  props:['d','busy'],
  emits:['enter','inspect'],
  setup(props,{emit}){
    const {computed,ref,watch}=Vue
    const q=ref(''),kind=ref(''),filter=ref('全部'),limit=ref(30),more=ref(false)
    const patrol=computed(()=>props.d.patrol)
    const teams=computed(()=>{
      const reports=new Map((patrol.value?.projects||[]).map(r=>[r.id,r]))
      const rows=[]
      for(const p of props.d.projects){
        const report=reports.get(p.id)
        if(!report?.metrics)continue
        const m=report.metrics
        const versions=[...report.versions].sort((a,b)=>severity[a.level]-severity[b.level]||a.date.localeCompare(b.date))
        const decisions=report.decisions.filter(d=>d.owner===props.d.me)
        const title=p.kind==='product'?p.product:p.title
        const search=[title,p.customer,...(p.products||[p.product]),...versions.map(v=>v.title)].join(' ').toLowerCase()
        const late=p.overdue_days>0||m.late_iterations>0||m.late_tasks>0||versions.some(v=>v.days<0)
        const blocked=versions.filter(v=>v.level==='受阻').length
        rows.push({p,m,title,search,late,blocked,versions,decisions})
      }
      return rows.sort((a,b)=>b.decisions.length-a.decisions.length||b.blocked-a.blocked||
        b.m.critical-a.m.critical||b.late-a.late||a.p.id-b.p.id)
    })
    const scope=computed(()=>{
      const text=q.value.trim().toLowerCase()
      return teams.value.filter(r=>(!kind.value||kind.value===r.p.kind)&&r.search.includes(text))
    })
    const choices=computed(()=>Object.entries(filters).map(([name,f])=>({name,count:scope.value.filter(f).length})))
    const rows=computed(()=>scope.value.filter(filters[filter.value]))
    const decisions=computed(()=>rows.value.flatMap(r=>r.decisions.map(item=>({r,item}))))
    const sum=computed(()=>{
      const s={versions:0,blocked:0,products:0}
      for(const key of totals)s[key]=0
      for(const row of rows.value){
        for(const key of totals)s[key]+=row.m[key]
        if(row.p.kind==='product')s.products++
        s.versions+=row.versions.length
        s.blocked+=row.blocked
      }
      return s
    })
    const active=computed(()=>filter.value!=='全部'||kind.value||q.value)
    function reset(){filter.value='全部';kind.value='';q.value=''}
    watch([filter,kind,q],()=>{limit.value=30;more.value=false})
    // Keep a version matched by search visible even when its team has many releases.
    function preview(versions){
      const term=q.value.trim().toLowerCase()
      if(!term||versions.length<=2)return versions.slice(0,2)
      const hits=versions.filter(v=>v.title.toLowerCase().includes(term))
      return hits.length?hits.slice(0,2):versions.slice(0,2)
    }
    function enter(r,page,focus=0){emit('enter',r.p.id,page,focus)}
    return {q,kind,filter,patrol,limit,more,choices,teams,rows,decisions,sum,active,reset,enter,preview,time,hours}
  },
  template:`
    <section class="rdov" aria-label="跨项目研发大盘">
      <header class="rd-bar">
        <strong>数字员工巡检</strong>
        <span class="rd-muted" v-if="patrol?.checked_at">实时核对 {{time(patrol.checked_at)}}</span>
        <span class="rd-muted" v-if="patrol?.last_auto_at">上次自动巡检 {{time(patrol.last_auto_at)}}</span>
        <span class="rd-spacer"></span>
        <button class="rd-btn primary" :disabled="busy" @click="$emit('inspect')" title="重新核对所有可见团队">立即巡检</button>
      </header>
      <div v-if="!d.projects.length" class="rd-panel rd-empty">暂无可见的产品或交付项目。</div>
      <div v-else-if="!teams.length" class="rd-panel rd-empty">暂无巡检数据，点击「立即巡检」重新核对。</div>
      <template v-else>
        <p v-if="teams.length<d.projects.length" class="rd-muted" role="status">
          {{d.projects.length-teams.length}} 个团队暂无巡检数据，未计入大盘。
        </p>
        <div class="rd-bar rdp-tools rdov-tools">
          <div class="rd-bar rdp-filters" role="group" aria-label="筛选关注团队">
            <span class="rd-muted">筛查团队</span>
            <button v-for="c in choices" :key="c.name" :title="c.name+' · '+c.count+' 个团队'" :aria-label="c.name" :aria-pressed="filter===c.name"
              @click="filter=c.name">{{c.name}} <span>{{c.count}}</span></button>
          </div>
          <span class="rd-spacer"></span>
          <button v-if="active" class="rd-link" @click="reset">重置筛选</button>
          <select v-model="kind" aria-label="筛选团队类型">
            <option value="">全部团队</option><option value="product">产品</option><option value="delivery">交付项目</option>
          </select>
          <input type="search" v-model="q" aria-label="搜索研发团队" placeholder="搜索产品、项目、客户或版本">
        </div>
        <div v-if="!rows.length" class="rd-panel rd-empty">没有符合筛选条件的团队。</div>
        <template v-else>
          <dl class="rd-panel rdov-stats">
            <div><dt>已验收需求 / 总数</dt><dd>{{sum.accepted}} <small>/ {{sum.stories}}</small></dd><span>含已发布的需求</span></div>
            <div><dt>已完成任务 / 总数</dt><dd>{{sum.done}} <small>/ {{sum.tasks}}</small></dd><span :class="{late:sum.late_tasks}">逾期 {{sum.late_tasks}} 项</span></div>
            <div><dt>已用工时</dt><dd>{{hours(sum.spent)}} <small>h</small></dd><span>剩余 {{hours(sum.remaining)}} h</span></div>
            <div><dt>迭代总数</dt><dd>{{sum.iterations}}</dd><span :class="{late:sum.late_iterations}">逾期 {{sum.late_iterations}} 个</span></div>
            <div><dt>未关闭 Bug</dt><dd>{{sum.bugs}}</dd><span :class="{late:sum.critical}">严重或致命 {{sum.critical}} 个</span></div>
            <div><dt>计划版本</dt><dd>{{sum.versions}}</dd><span :class="{late:sum.blocked}">发布受阻 {{sum.blocked}} 个</span></div>
          </dl>
          <section class="rd-panel rdov-inbox" aria-label="我的巡检待办">
            <header class="rd-bar">
              <h3>我的巡检待办</h3><span class="rd-tag" :class="{warn:decisions.length}">{{decisions.length}}</span>
              <span class="rd-muted" v-if="!decisions.length">当前范围暂无需要你决策的问题</span>
              <span class="rd-spacer"></span>
              <button v-if="decisions.length>3" class="rd-link" @click="more=!more">{{more?'收起':'展开全部'}}</button>
            </header>
            <article v-for="{r,item} in (more?decisions:decisions.slice(0,3))" :key="r.p.id+':'+item.key">
              <span>{{r.title}}</span>
              <div><strong>{{item.title}}</strong><div class="rd-muted">{{item.reason}}</div></div>
              <button class="rd-btn small" :disabled="busy" @click="enter(r,'数字员工巡检',item.key)">去决策</button>
            </article>
          </section>
          <section class="rd-panel rdov-teams">
            <header class="rd-bar">
              <h3>团队进展</h3>
              <span class="rd-muted" role="status">{{sum.products}} 个产品 · {{rows.length-sum.products}} 个交付项目</span>
              <span class="rd-spacer"></span>
              <span class="rd-muted">待完成测试 {{sum.testing}} 项 · 按当前筛选团队汇总，跨产品项目只计一次</span>
            </header>
            <table class="rd-table">
              <thead>
                <tr><th>产品 / 交付项目</th><th>任务完成</th><th>预计 / 已用 / 剩余 (h)</th><th>质量进展</th><th>版本发布风险</th><th>巡检</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in rows.slice(0,limit)" :key="r.p.id">
                  <td>
                    <button class="rd-link" :disabled="busy" @click="enter(r,'执行总览')">{{r.title}}</button>
                    <div class="rd-muted">{{r.p.kind==='product'?'产品':('交付项目'+(r.p.customer?' · '+r.p.customer:''))}}</div>
                    <div v-if="r.p.overdue_days>0" class="late">项目逾期 {{r.p.overdue_days}} 天</div>
                    <div v-if="r.m.late_iterations" class="late">{{r.m.late_iterations}} 个迭代逾期</div>
                  </td>
                  <td data-title="任务完成">
                    <div>{{r.m.done}} / {{r.m.tasks}}</div>
                    <progress v-if="r.m.tasks" :aria-label="r.title+'任务完成'" :value="r.m.done" :max="r.m.tasks"></progress>
                    <span v-if="r.m.late_tasks" class="late">{{r.m.late_tasks}} 项逾期</span>
                  </td>
                  <td data-title="预计 / 已用 / 剩余 (h)">
                    <div>{{hours(r.m.estimate)}} / {{hours(r.m.spent)}} / {{hours(r.m.remaining)}}</div>
                    <button class="rd-link" :disabled="busy" @click="enter(r,'需求跟踪矩阵')">需求已验收 {{r.m.accepted}} / {{r.m.stories}}</button>
                  </td>
                  <td data-title="质量进展">
                    <button class="rd-link" :disabled="busy" @click="enter(r,'测试总览')">待完成测试 {{r.m.testing}}</button>
                    <div>未关闭 Bug {{r.m.bugs}}</div>
                    <div v-if="r.m.critical" class="late">严重或致命 {{r.m.critical}}</div>
                  </td>
                  <td data-title="版本发布风险">
                    <span v-if="!r.versions.length" class="rd-muted">暂无计划版本</span>
                    <button v-for="v in preview(r.versions)" :key="v.id" :disabled="busy" class="rd-link rdov-risk" @click="enter(r,'发布风险评估',v.id)">
                      <span class="rd-tag" :class="{bad:v.level==='受阻',warn:v.level==='关注',ok:v.level==='就绪'}">{{v.level}}</span>
                      <span>{{v.title}} <small :class="{late:v.days<0}">{{v.days<0?'逾期 '+(-v.days)+' 天':v.date}}</small></span>
                    </button>
                    <button v-if="r.versions.length>2" class="rd-link" :disabled="busy" @click="enter(r,'发布风险评估')">查看全部 {{r.versions.length}} 个版本</button>
                  </td>
                  <td data-title="巡检">
                    <button class="rd-link" :disabled="busy" @click="enter(r,'数字员工巡检')">查看巡检</button>
                    <div class="rd-muted" v-if="r.decisions.length">待决策 {{r.decisions.length}}</div>
                  </td>
                </tr>
              </tbody>
            </table>
            <button v-if="rows.length>limit" class="rd-btn rdov-more" @click="limit+=30">加载更多团队</button>
          </section>
        </template>
      </template>
    </section>`
}
})()
