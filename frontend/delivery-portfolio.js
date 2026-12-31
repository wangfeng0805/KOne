;(() => {
const openStates=['未开始','进行中','已挂起']
const states=[...openStates,'已关闭']
const statusOf=p=>p.project_status||'未设置'
const matches=(p,status)=>{
  if(status==='全部')return true
  if(status==='未完成')return openStates.includes(p.project_status)
  if(status==='逾期')return p.overdue_days>0
  return statusOf(p)===status
}
const period=p=>p.plan_start&&p.plan_end?p.plan_start+' 至 '+p.plan_end
  :p.plan_start?'从 '+p.plan_start+' 开始':p.plan_end?'至 '+p.plan_end:'未排期'

// The portfolio and product detail share exactly the same filter semantics. Search
// and team membership scope all counts, including the overlapping overdue subset.
function useProjects(source,query){
  const {reactive,computed}=Vue
  const filter=reactive({state:'全部',mine:false})
  const base=computed(()=>{
    const text=query.value.trim().toLowerCase()
    return source.value.filter(p=>(!filter.mine||p.participating)&&
      [p.title,p.customer,...(p.products||[p.product])].join(' ').toLowerCase().includes(text))
  })
  const counts=computed(()=>['全部','未完成',...states,'未设置','逾期'].map(name=>({
    name,total:base.value.filter(p=>matches(p,name)).length
  })))
  const visible=computed(()=>base.value.filter(p=>matches(p,filter.state)))
  const active=computed(()=>!!query.value.trim()||filter.mine||filter.state!=='全部')
  function reset(){filter.state='全部';filter.mine=false;query.value=''}
  return reactive({filter,counts,visible,active,reset})
}

const ProjectFilters={
  props:['list'],
  template:`
    <div class="rd-bar rdp-filters" role="group" aria-label="按项目状态筛选">
      <button v-for="{name,total} in list.counts" :key="name" type="button"
        :aria-pressed="name===list.filter.state" :aria-label="name" :title="name+' '+total+' 个项目'"
        :class="{late:name==='逾期'&&total>0}" @click="list.filter.state=name">{{name}} <span>{{total}}</span></button>
      <label><input type="checkbox" v-model="list.filter.mine">我参与的</label>
      <button v-if="list.active" type="button" class="rd-link" @click="list.reset">重置筛选</button>
    </div>`
}
const ProjectStatus={
  props:['p'],
  setup:()=>({statusOf}),
  template:`
    <span class="rd-tag" :class="{ok:p.project_status==='进行中',warn:p.project_status==='已挂起'}">{{statusOf(p)}}</span>
    <span v-if="p.overdue_days>0" class="rd-tag bad">逾期 {{p.overdue_days}} 天</span>`
}

window.DeliveryProjectFields={
  props:['draft'],
  setup:()=>({states}),
  template:`
    <label>项目状态
      <select aria-label="项目状态" :value="draft.project_status||''" @change="draft.project_status=$event.target.value">
        <option v-if="!draft.project_status" value="" disabled>未设置</option>
        <option v-for="name in states" :key="name">{{name}}</option>
      </select>
    </label>
    <label>计划开始<input type="date" v-model="draft.plan_start" :max="draft.plan_end||'9999-12-31'"></label>
    <label>计划结束<input type="date" v-model="draft.plan_end" :min="draft.plan_start||null" max="9999-12-31"></label>`
}

window.DeliveryLinkedProjects={
  props:['projects','busy'],
  emits:['enter'],
  components:{ProjectFilters,ProjectStatus},
  setup(props){
    const query=Vue.ref('')
    return {query,list:useProjects(Vue.computed(()=>props.projects),query),period}
  },
  template:`
    <div class="rdp-linked">
      <div class="rd-bar rdp-tools">
        <strong>关联交付项目</strong>
        <span class="rd-muted" role="status">共 {{list.visible.length}} 个</span>
        <span class="rd-spacer"></span>
        <input v-if="projects.length" v-model="query" type="search" aria-label="搜索关联项目" placeholder="搜索项目、客户或产品">
      </div>
      <project-filters v-if="projects.length" :list="list"/>
      <p class="rd-muted" v-if="!list.visible.length">{{projects.length?'暂无符合筛选条件的项目':'暂无可见项目'}}</p>
      <div v-else class="rd-scroll">
        <table class="rd-table">
          <thead><tr><th>项目名称 / 客户</th><th>项目状态</th><th>计划周期</th><th>关联产品</th><th>团队</th><th>未关闭 Bug</th></tr></thead>
          <tbody><tr v-for="p in list.visible" :key="p.id">
            <td><button class="rd-link" :disabled="busy" @click="$emit('enter',p.id)">{{p.title}}</button>
              <div v-if="p.customer" class="rd-muted">{{p.customer}}</div></td>
            <td><div class="rd-bar"><project-status :p="p"/></div></td>
            <td>{{period(p)}}</td>
            <td>{{(p.products||[p.product]).join('、')}}</td>
            <td>{{p.stats?.members||0}} 人</td>
            <td>{{p.stats?.bugs||0}}</td>
          </tr></tbody>
        </table>
      </div>
    </div>`
}

// The overview receives only summaries of workspaces visible to this account.
const tabs={
  我的产品:'集中查看产品进展，安排下一轮迭代或规划版本。',
  跨项目研发大盘:'按团队跟进研发进展、发布风险和巡检待办。',
  迭代看板:'按结束时间查看进行中的迭代，打开看板跟进需求和任务。',
  版本发布:'按目标发布日期查看计划中的版本，进入对应团队跟进发布。',
  项目交付:'为客户交付单独管理范围、团队、里程碑和验收记录。',
  团队管理:'查看各产品和交付项目的团队，按权限调整岗位和模块分工。'
}
window.DeliveryPortfolio = {
  tabs,
  components:{ProjectFilters,ProjectStatus,DeliveryOverview:window.DeliveryOverview},
  props: ['d','tab','busy','catalog'],
  emits: ['tab','enter','refresh','guide','product','delivery','inspect'],
  setup(props,{emit}) {
    const {ref,computed,watch}=Vue
    const query=ref('')
    const contains=value=>value.toLowerCase().includes(query.value.trim().toLowerCase())
    const title=p=>p.kind==='product'?p.product:p.title
    const products=computed(()=>props.d.projects.filter(p=>p.kind==='product'))
    const projects=computed(()=>props.d.projects.filter(p=>p.kind!=='product'))
    const list=useProjects(projects,query)
    watch(()=>props.tab,list.reset)
    const cards=computed(()=>props.tab==='我的产品'||props.tab==='项目交付')
    const source=computed(()=>props.tab==='我的产品'?products.value:props.tab==='项目交付'?projects.value:props.d.projects)
    const rows=computed(()=>{
      if(props.tab==='项目交付')return list.visible.map(p=>({p}))
      const sprint=props.tab==='迭代看板', version=props.tab==='版本发布'
      const items=source.value.flatMap(p=>{
        const items=sprint?p.stats?.active_iterations:version?p.stats?.planned_versions:[{}]
        return (items||[]).map(item=>({p,item,date:item.date||item.end||''}))
      })
      return items.filter(({p,item})=>contains([title(p),...(p.products||[p.product]),p.customer,item.title].join(' ')))
        .sort((a,b)=>a.date.localeCompare(b.date,'en'))
    })
    const suggestions=computed(()=>Object.values(props.catalog).flat().slice(0,6))
    const state=s=>s.iterations?'迭代中':s.planned?'已规划':s.pending||s.testing?'研发中':s.current_version?'已发布':'待规划'
    return {pw:Vue.inject('productWorkspace',null),tabs,list,period,query,rows,cards,source,projects,suggestions,title,state,enter:(...args)=>emit('enter',...args)}
  },
  template:`
    <div class="rdp-home" :aria-busy="busy">
      <header class="rd-bar">
        <h1>研发管理</h1>
        <span class="rd-spacer"></span>
        <button class="rd-link" @click="$emit('guide')">流程与规范</button>
        <button class="rd-btn small" :disabled="busy" @click="$emit('refresh')">刷新</button>
      </header>
      <nav class="rdp-tabs" aria-label="研发工作区">
        <button v-for="(_,name) in tabs" :key="name" :aria-current="tab===name?'page':null" @click="$emit('tab',name)">{{name}}</button>
      </nav>
      <delivery-overview v-if="tab==='跨项目研发大盘'" :d="d" :busy="busy"
        @enter="enter" @inspect="$emit('inspect')"/>
      <template v-else>
      <div class="rd-bar rdp-tools">
        <span class="rd-muted">{{tabs[tab]}}</span>
        <span class="rd-spacer"></span>
        <input v-if="source.length" v-model="query" type="search" aria-label="搜索当前列表" :placeholder="tab==='我的产品'?'搜索产品':tab==='项目交付'?'搜索项目、客户或产品':'搜索名称或产品'">
        <button v-if="d.admin && tab==='我的产品'" class="rd-btn primary rdp-add" @click="$emit('product')">新建产品</button>
        <button v-if="d.admin && tab==='项目交付'" class="rd-btn primary rdp-add" @click="$emit('delivery')">新建交付项目</button>
      </div>
      <project-filters v-if="tab==='项目交付'&&projects.length" :list="list"/>
      <section v-if="!rows.length" class="rd-panel rdp-empty">
        <h2 v-if="tab==='项目交付'&&projects.length">暂无符合筛选条件的项目</h2>
        <template v-else-if="query.trim()">
          <h2>未找到匹配的记录</h2>
          <button class="rd-link" @click="query=''">清空搜索</button>
        </template>
        <template v-else-if="tab==='我的产品'">
          <div class="rdp-symbol" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M3 7.5 12 3l9 4.5-9 4.6zM3 12l9 4.5 9-4.5M3 16.5l9 4.5 9-4.5"/></svg>
          </div>
          <h2>{{d.admin?'从产品开始研发':'暂未加入产品团队'}}</h2>
          <p v-if="d.admin">选择已有产品或新建产品，指定负责人就可以收集需求、安排迭代。版本可以稍后再定。</p>
          <p v-else>请联系团队管理员，在「产品团队」中添加你的账号并分配岗位。</p>
          <div class="rdp-suggest" v-if="d.admin && suggestions.length">
            <div class="rd-muted">从产品目录快速开始</div>
            <button v-for="name in suggestions" :key="name" class="rd-btn" @click="$emit('product',name)">{{name}}</button>
            <button class="rd-link" @click="$emit('product')">查看全部产品</button>
          </div>
          <button class="rd-link" v-if="projects.length" @click="$emit('tab','项目交付')">查看已有交付项目（{{projects.length}}）</button>
        </template>
        <template v-else>
          <h2>{{({'迭代看板':'暂无进行中的迭代','版本发布':'暂无计划中的版本','项目交付':'暂无可见的交付项目','团队管理':'暂未加入团队'})[tab]}}</h2>
          <p v-if="tab==='项目交付'">{{d.admin?'有独立客户、团队或验收约定时，可在这里新建交付项目。':'请联系项目管理员添加你的账号。'}}</p>
          <button class="rd-link" @click="$emit('tab','我的产品')">返回我的产品</button>
        </template>
      </section>
      <div v-else-if="cards" class="rdp-grid">
        <article class="rd-panel rdp-card" v-for="{p} in rows" :key="p.id">
          <header class="rd-bar">
            <h2>{{title(p)}}</h2>
            <project-status v-if="p.kind!=='product'" :p="p"/>
            <span class="rd-tag" v-else-if="p.stats" :class="{ok:p.stats.iterations}">{{state(p.stats)}}</span>
          </header>
          <template v-if="p.kind==='product'">
            <dl class="rdp-versions">
              <dt>当前版本</dt><dd>{{p.stats.current_version||'未发布'}}</dd>
              <dt>计划版本</dt><dd>{{p.stats.planned_version||'未规划'}} <small>{{p.stats.planned_date}}</small></dd>
              <dt>当前迭代</dt><dd>
                <button v-if="p.stats.iteration" class="rd-link" @click="$emit('enter',p.id,'协同看板',p.stats.active_iterations[0].id)">{{p.stats.iteration}}</button>
                <span v-else>暂无</span> <small v-if="p.stats.iteration_end">至 {{p.stats.iteration_end}}</small>
              </dd>
            </dl>
          </template>
          <dl class="rdp-versions" v-else>
            <dt>计划周期</dt><dd>{{period(p)}}</dd>
            <dt>客户</dt><dd>{{p.customer||'未填写'}}</dd>
            <dt>关联产品</dt><dd>{{(p.products||[p.product]).join('、')}}</dd>
            <dt>团队</dt><dd>{{p.stats?.members||0}} 人</dd>
          </dl>
          <div class="rdp-metrics" v-if="p.stats">
            <span>待开发<b>{{p.stats.pending}}</b></span>
            <span>测试中<b>{{p.stats.testing}}</b></span>
            <span>未关闭 Bug<b :class="{hot:p.stats.bugs}">{{p.stats.bugs}}</b></span>
          </div>
          <footer class="rd-bar">
            <button class="rd-link" @click="$emit('enter',p.id)">{{p.kind==='product'?'进入产品':'进入项目'}}</button>
            <button v-if="pw && p.kind==='product'" type="button" class="rd-link" @click="pw.open(p.id)">工作空间</button>
            <span class="rd-spacer"></span>
            <button class="rd-btn small" v-if="p.can_iteration" @click="$emit('enter',p.id,'迭代与版本',0,'iteration_create')">新建迭代</button>
            <button class="rd-btn small" v-if="p.can_version" @click="$emit('enter',p.id,'迭代与版本',0,'version_create')">规划版本</button>
          </footer>
        </article>
      </div>
      <div class="rd-panel rdp-rows" v-else>
        <article class="rd-bar" v-for="{p,item} in rows" :key="p.id+'-'+item.id">
          <span class="rd-tag" :class="{ok:p.kind==='product'}">{{p.kind==='product'?'产品':'项目'}}</span>
          <strong>{{title(p)}}</strong>
          <template v-if="tab==='团队管理'">
            <span>{{p.stats?.members}} 人</span><span class="rd-spacer"></span>
            <span class="rd-muted">{{p.can_manage?'可管理':'仅查看'}}</span>
            <button class="rd-btn" @click="$emit('enter',p.id,p.kind==='product'?'产品团队':'项目设置')">查看团队</button>
          </template>
          <template v-else-if="tab==='迭代看板'">
            <button class="rd-link" @click="$emit('enter',p.id,'协同看板',item.id)">{{item.title}}</button>
            <span class="rd-spacer"></span><span class="rd-muted">{{item.start}} 至 {{item.end}}</span>
            <button class="rd-btn" @click="$emit('enter',p.id,'协同看板',item.id)">查看看板</button>
          </template>
          <template v-else>
            <button class="rd-link" @click="$emit('enter',p.id,'迭代与版本',item.id)">{{item.title}}</button>
            <span class="rd-spacer"></span><span class="rd-muted">计划发布 {{item.date}}</span>
            <button class="rd-btn" :disabled="busy" @click="$emit('enter',p.id,'发布风险评估',item.id)">风险评估</button>
            <button class="rd-btn" @click="$emit('enter',p.id,'待发版')">查看待发版</button>
          </template>
        </article>
      </div>
      </template>
    </div>`
}

})()
