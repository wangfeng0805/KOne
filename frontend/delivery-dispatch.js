;(() => {
  const labels={stories:'研发需求',tasks:'任务',bugs:'Bug',requests:'用户需求',tickets:'工单'}
  const targets={stories:'研发需求',tasks:'任务与测试',bugs:'Bug 管理',requests:'需求与工单',tickets:'需求与工单'}
  const lanes=['UI','后端','前端B','前端C','测试','产品验收']
  const dev=lanes.slice(1,4)
  const dates=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'})
  const age=(v,today)=>v?Math.floor((Date.parse(today)-Date.parse(v.slice(0,10)))/86400000):null
  const byId=rows=>new Map(rows.map(x=>[x.id,x]))
  window.DeliveryDispatch={
    props:['d','page','go','open','act','busy','focusId'],
    setup(p){
      const {computed,ref}=Vue
      const overview=p.page==='分流总览'
      const kinds=Object.keys(labels).slice(0,overview?5:3)
      const bucket=ref(overview?'':kinds[p.focusId-1]||'stories'),lane=ref(''),assigned=ref(false)
      const owner=ref(0),iteration=ref(0),query=ref(''),later=ref(false),hidden=ref(false),sort=ref('最新')
      const manager=computed(()=>p.d.admin||p.d.project.roles[p.d.me]?.some(x=>['项目管理员','研发负责人'].includes(x)))
      const directory=computed(()=>byId(p.d.users))
      const name=id=>directory.value.get(id)?.name||(id?'成员 #'+id:'未指派')
      const rows=computed(()=>{
        const {project,stories,requests,tasks}=p.d
        const now=dates.format(new Date()),ur=byId(requests),sr=byId(stories),members=project.member_info||{}
        const splits=new Map()
        for(const task of tasks){
          if(!splits.has(task.story_id))splits.set(task.story_id,[])
          splits.get(task.story_id).push(task)
        }
        const data=[]
        for(const kind of kinds)for(const x of p.d[kind]){
          if(['已完成','已解决','已关闭','已发布','已拒绝','已验收','已拆分'].includes(x.status))continue
          const story=kind==='stories'?x:sr.get(x.story_id)
          const it=story?.iteration_id
          const flag=x.dispatch_mark
          if(flag==='暂不做'&&!later.value||flag==='不再跟'&&!hidden.value)continue
          const matrix={}
          let pending=true
          let due=x.expected_date||x.review_due||x.end
          if(kind==='stories'){
            if(!['开发中','待拆分'].includes(x.status)&&(!overview||it))continue
            const dates=[x.request_id,...(x.linked_request_ids||[])].map(i=>ur.get(i)?.expected_date).filter(Boolean).sort()
            due=dates[0]||due
            for(const l of lanes){
              const items=(splits.get(x.id)||[]).filter(t=>t.type===l)
              matrix[l]=items.length?[...new Set(items.map(t=>name(t.assignee)))].join('、'):
                (x.skip_lanes?.includes(l)||l==='UI'&&!x.ui?'不需要':'未拆')
            }
            pending=!it||[...dev,'测试'].some(l=>matrix[l]==='未拆')
          }
          if(kind==='tasks')pending=!x.assignee||x.assignee===project.lead||members[x.assignee]?.leader===true
          if(kind==='bugs')pending=['待分流','待产品澄清'].includes(x.status)
          if(pending===assigned.value)continue
          if(owner.value&&x.assignee!==owner.value||iteration.value&&it!==iteration.value)continue
          if(lane.value&&bucket.value==='stories'&&matrix[lane.value]!=='未拆')continue
          const state=kind==='bugs'&&x.status==='待分流'&&x.fixer?'待指派测试':x.status
          const text=[x.title,'#'+x.id,x.customer,name(x.assignee),state,x.module,story?.title].join(' ').toLowerCase()
          if(!text.includes(query.value.trim().toLowerCase()))continue
          data.push({...x,kind,it,matrix,state,due,days:age(x.created,now),late:age(due,now)})
        }
        const severity={致命:1,严重:2,一般:3,轻微:4}
        const rank=x=>sort.value==='优先级'?x.priority||5:sort.value==='严重程度'?severity[x.severity]||5:0
        const dueSort=(a,b)=>(a.due||'9999').localeCompare(b.due||'9999')
        return data.sort((a,b)=>{
          if(sort.value==='最久')return b.days-a.days||a.id-b.id
          if(sort.value==='最新')return a.days-b.days||dueSort(a,b)||(a.priority||5)-(b.priority||5)||b.id-a.id
          return rank(a)-rank(b)||dueSort(a,b)||b.days-a.days
        })
      })
      const list=computed(()=>rows.value.filter(x=>!bucket.value||x.kind===bucket.value))
      const counts=computed(()=>kinds.map(k=>[k,rows.value.filter(x=>x.kind===k).length]))
      function mark(x,value){p.act({op:'dispatch_mark',id:x.id,mark:value})}
      function toggle(x,l){p.act({op:'dispatch_lane',id:x.id,lane:l,skip:x.matrix[l]==='未拆'})}
      return {overview,assigned,kinds,bucket,labels,targets,lanes,dev,lane,owner,iteration,query,later,hidden,sort,name,manager,rows,list,counts,mark,toggle}
    },
    template:`
      <section class="rd-panel rdx">
        <div class="rd-bar">
          <template v-if="overview"><h3>分流跟进</h3><button class="rd-link" @click="go('待指派')">查看待指派 →</button><button class="rd-link" @click="go('成员负载')">查看成员负载 →</button></template>
          <template v-else><button class="rd-btn" :class="{primary:!assigned}" @click="assigned=false">待指派</button>
          <button class="rd-btn" :class="{primary:assigned}" @click="assigned=true;lane=''">已指派</button></template>
          <span class="rd-spacer"></span>
          <label><input type="checkbox" v-model="later">显示暂不做</label>
          <label><input type="checkbox" v-model="hidden">显示不再跟</label>
        </div>
        <p class="rd-muted">{{overview?'集中查看未拆用户需求、未结工单、待排期或漏拆的研发需求、负责人持有的任务和待分流问题。':'按后端、前端B、前端C和测试检查拆分，UI 和产品验收单独展示。任务仍在负责人名下时计入待指派。'}} 标记「暂不做」或「不再跟」也会暂停该项的协作交接和催办，原单和工时保持不变。</p>
        <div class="rd-bar">
          <button v-if="overview" class="rd-btn" :class="{primary:!bucket}" @click="bucket=''">全部 {{rows.length}}</button>
          <button v-for="[k,n] in counts" :key="k" class="rd-btn" :class="{primary:bucket===k}" @click="bucket=k">{{labels[k]}} {{n}}</button>
        </div>
        <div class="rd-bar rdx-filters">
          <input type="search" placeholder="搜索标题、负责人或编号" v-model="query">
          <select aria-label="当前指派" v-model="owner"><option :value="0">全部经办人</option><option v-for="u in d.users.filter(u=>d.project.roles[u.id])" :key="u.id" :value="u.id">{{u.name}}</option></select>
          <select aria-label="所属迭代" v-model="iteration"><option :value="0">全部迭代</option><option v-for="it in d.iterations" :key="it.id" :value="it.id">{{it.title}}</option></select>
          <select v-if="bucket==='stories'" aria-label="还没拆的岗位" v-model="lane"><option value="">还没拆的岗位</option><option v-for="l in lanes" :key="l">{{l}}</option></select>
          <select aria-label="排序" v-model="sort"><option v-for="k in ['最新','最久','关键日期','优先级','严重程度']" :key="k">{{k}}</option></select>
        </div>
        <div v-if="list.length" class="rd-scroll"><table class="rd-table">
          <thead><tr><th>编号与名称</th><th>状态 / 指派</th><th>关键日期</th><th>已等待</th>
            <template v-if="bucket==='stories'"><th v-for="l in lanes" :key="l">{{l}}</th></template>
            <th>操作</th></tr></thead>
          <tbody><tr v-for="x in list" :key="x.id">
            <td><small>{{labels[x.kind]}} {{x.priority?'· P'+x.priority:''}} {{x.severity||''}}</small><br><button class="rd-link" @click="open(x.id)">#{{x.id}} {{x.title}}</button></td>
            <td>{{x.state}}<br>{{name(x.assignee)}} <b v-if="x.dispatch_mark">{{x.dispatch_mark}}</b></td>
            <td><span v-if="x.due" class="rd-tag" :class="{bad:x.late>0,warn:x.late>=-7&&x.late<=0}">{{x.due}}</span><span v-else>—</span></td>
            <td>{{x.days==null?'—':x.days+' 天'}}</td>
            <template v-if="bucket==='stories'">
              <td v-for="l in lanes" :key="l">
                <span :class="{'rdx-missing':x.matrix[l]==='未拆'}">{{x.matrix[l]}}</span>
                <button v-if="manager&&dev.includes(l)&&['未拆','不需要'].includes(x.matrix[l])&&['开发中','待拆分'].includes(x.status)" class="rd-link" :aria-label="l+(x.matrix[l]==='未拆'?' 标为不需要':' 恢复')" :disabled="busy" @click="toggle(x,l)">{{x.matrix[l]==='未拆'?'标为不需要':'恢复'}}</button>
              </td>
            </template>
            <td><button class="rd-link" @click="go(targets[x.kind],x.id)">前往{{targets[x.kind]}} →</button>
              <div v-if="manager&&['bugs','tasks'].includes(x.kind)">
                <button v-if="x.dispatch_mark" class="rd-link" :disabled="busy" @click="mark(x,'')">恢复跟进</button>
                <template v-else><button class="rd-link" :disabled="busy" @click="mark(x,'暂不做')">暂不做</button> <button class="rd-link" :disabled="busy" @click="mark(x,'不再跟')">不再跟</button></template>
              </div>
            </td>
          </tr></tbody></table></div>
        <p class="rd-empty" v-else>当前范围暂无记录</p>
      </section>`
  }
})()
