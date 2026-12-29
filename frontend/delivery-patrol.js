// Reuse the server's release checks and assigned actions. The UI never infers
// permissions from the selected version or changes any delivery record.
window.DeliveryPatrol = {
  props:['d','page','focusId','open','go','busy','act'],
  setup(props){
    const {computed,ref,watch,inject}=Vue
    const {inspect,decide,preview,link}=inject('deliveryPatrol')
    const openFlow=inject('openRiskCollaboration',null)
    const plan=ref(null)
    const desk=inject('storyDesk',null)
    const evidence=id=>desk.show({project_id:props.d.project.id,id,kind:'stories'},'criteria')
    const flowLabel={active:'协作中',completed:'协作已完成',stopped:'协作已停止'}
    async function checkFlow(item){
      const project=props.d.project.id
      const response=await preview(item.decision_id)
      if(response && project===props.d.project?.id)plan.value={...response,item}
    }
    async function linkFlow(){
      if(!plan.value||props.busy)return
      await link(plan.value.item.decision_id,plan.value.token)
      plan.value=null
    }
    function showFlow(item){
      openFlow?.({id:item.flow_id,target_id:item.target_id})
    }
    const notifyScope=inject('deliveryScope',()=>{})
    function selectVersion(id){
      selected.value=id
      notifyScope(id)
    }
    const team=computed(()=>props.d.patrol?.projects.find(x=>x.id===props.d.project.id))
    const levels=['受阻','关注','就绪']
    const versions=computed(()=>[...(team.value?.versions||[])].sort((a,b)=>levels.indexOf(a.level)-levels.indexOf(b.level)||a.date.localeCompare(b.date)))
    const selected=ref(0)
    watch(()=>props.focusId,id=>{selected.value=id},{immediate:true})
    const current=computed(()=>selected.value?versions.value.find(v=>v.id===selected.value):versions.value[0])
    watch(current,(item,previous)=>{
      if(props.page==='发布风险评估' && !item && previous)notifyScope()
    })
    const findings=computed(()=>[...(team.value?.findings||[])].sort((a,b)=>{
      const rank=f=>f.key===props.focusId?0:f.token?1:f.status==='待决策'?2:3
      return rank(a)-rank(b)
    }))
    const pending=computed(()=>findings.value.filter(x=>x.status==='待决策').length)
    const review=computed(()=>findings.value.find(f=>f.kind==='versions'&&f.target_id===current.value?.id))
    const notices=computed(()=>{
      const assigned=new Set(findings.value.map(x=>x.key))
      return versions.value.filter(v=>v.issues.length&&!assigned.has('versions:'+v.id))
    })
    const rows=computed(()=>new Map(['iterations','versions','stories','tasks','bugs']
      .flatMap(k=>props.d[k].map(r=>[r.id,r]))))
    const name=id=>props.d.users.find(u=>u.id===id)?.name||'成员 #'+id
    const time=x=>x?.slice(0,16).replace('T',' ')||'等待首次巡检'
    const tone=level=>({'受阻':'bad','就绪':'ok','关注':'warn','已决策':'warn','风险已解除':'ok','风险再次出现':'bad','停止跟进':'muted','待决策':'bad'}[level]||'warn')
    const editor=ref(null),choice=ref(''),note=ref('')
    function edit(item){
      choice.value='';note.value='';editor.value=item
    }
    async function record(item,defer=false){
      if(!item.token||props.busy||(!defer&&(!choice.value||!note.value.trim())))return
      const ok=await decide({key:item.key,token:item.token,choice:defer?'明天提醒':choice.value,note:defer?'':note.value.trim()})
      if(ok)editor.value=null
    }
    return {team,plan,desk,evidence,flowLabel,checkFlow,linkFlow,showFlow,openFlow,versions,selected,selectVersion,current,findings,pending,review,notices,rows,name,time,tone,inspect,editor,choice,note,edit,record}
  },
  template:`
  <div v-if="!team" class="rd-panel rd-empty">暂无巡检结果，请刷新后重试。</div>
  <div v-else-if="page==='发布风险评估'" class="rd-risk">
    <header class="rd-panel">
      <div class="rd-bar">
        <h3>计划发布 · {{versions.length}} 个版本</h3>
        <span v-for="s in ['受阻','关注','就绪']" :key="s" class="rd-tag" :class="tone(s)">{{s}} {{versions.filter(v=>v.level===s).length}}</span>
        <span class="rd-spacer"></span><small>评估于 {{time(d.patrol.checked_at)}}</small>
      </div>
      <p>受阻项需先处理，关注项供排期参考。就绪后仍由发版人核对并登记发布。</p>
      <div class="rd-bar">
        <select v-if="versions.length" aria-label="评估版本" :value="current?.id||0" @change="selectVersion(Number($event.target.value))">
          <option v-if="!current" disabled value="0">请选择版本</option>
          <option v-for="v in versions" :key="v.id" :value="v.id">{{v.level}} · {{v.title}}　{{v.date}}</option>
        </select>
        <button class="rd-link" @click="go('迭代与版本',current?.id||0)">前往迭代与版本 →</button>
      </div>
    </header>
    <section v-if="current" class="rd-panel">
      <div class="rd-bar">
        <h3>{{current.title}}</h3>
        <span class="rd-tag" :class="tone(current.level)">{{current.level}}</span>
        <span>目标 {{current.date}} · {{current.days<0?'已过期 '+(-current.days)+' 天':current.days?'还剩 '+current.days+' 天':'目标日为今天'}}</span>
        <span class="rd-spacer"></span>
        <button v-if="review" class="rd-btn" @click="go('数字员工巡检',review.key)">巡检 · {{review.status}} →</button>
      </div>
      <dl class="rdi-stats">
        <div><dt>关联迭代</dt><dd>{{current.iterations}}</dd></div>
        <div><dt>需求已验收</dt><dd>{{current.accepted}} / {{current.stories}}</dd></div>
        <div><dt>任务已完成</dt><dd>{{current.done}} / {{current.tasks}}</dd></div>
        <div><dt>未关闭迭代 Bug</dt><dd>{{current.bugs}}</dd></div>
      </dl>
      <p v-if="current.evidence"><strong>验收依据 {{current.evidence.verified}} / {{current.evidence.total}}</strong>
        （含人工核验 {{current.evidence.manual}}） · 缺失 {{current.evidence.missing}} · 失效 {{current.evidence.stale}}
        <small>仅计算测试执行人已登记且仍有效的依据。</small></p>
      <div v-if="!current.issues.length" class="rdi-safe">当前检查项全部通过，请发版人确认实际发布窗口。</div>
      <article v-for="issue in current.issues" :key="issue.code" class="rdi-check">
        <span class="rd-tag" :class="issue.bad?'bad':'warn'">{{issue.bad?'受阻':'关注'}}</span>
        <div>
          <strong>{{issue.title}}</strong> <small>· {{issue.ids.length}} 项</small>
          <p>{{issue.advice}}</p>
          <div class="rd-bar">
            <button v-for="id in issue.ids" :key="id" class="rd-link" @click="desk?.enabled&&issue.code.startsWith('evidence_')?evidence(id):open(id)">#{{id}} {{rows.get(id)?.title}}</button>
          </div>
        </div>
      </article>
    </section>
    <div v-else-if="selected" class="rd-panel rd-empty">所选版本不在计划中，请重新选择或前往「迭代与版本」核对。</div>
    <div v-else class="rd-panel rd-empty">暂无计划中的版本。请在「迭代与版本」中安排发布。</div>
  </div>
  <div v-else class="rd-inspect">
    <header class="rd-panel">
      <div class="rd-bar">
        <img width="40" height="40" alt="" src="/static/xiaoka-ai.svg">
        <div><h3>测试数字员工 · 小卡</h3><small>每 15 分钟巡检一次 · {{d.patrol.last_auto_at?'上次自动巡检 '+time(d.patrol.last_auto_at):'等待首次自动巡检'}}</small></div>
        <span class="rd-spacer"></span>
        <button class="rd-btn" :disabled="busy" @click="inspect">立即巡检</button>
      </div>
      <div class="rd-bar rdi-summary">
        <strong>需要我决策 {{team.decisions.length}}</strong><span>团队待决策 {{pending}}</span>
        <span>已处理 {{findings.length-pending}}</span><span class="rd-spacer"></span>
        <small>当前结果 {{time(d.patrol.checked_at)}}</small>
      </div>
    </header>
    <section class="rd-panel">
      <h3>巡检发现 · {{findings.length}}</h3>
      <p v-if="!findings.length">当前工作区暂无需要人工决策的风险。</p>
      <article v-for="f in findings" :key="f.key" class="rdi-row" :class="{'rdi-active':f.key===focusId}">
        <div class="rd-bar"><span class="rd-tag" :class="tone(f.status)">{{f.status}}</span>
          <strong>{{f.title}}</strong><span class="rd-spacer"></span><small>负责人　{{name(f.owner)}}{{f.owner===d.me?'（我）':''}}</small>
        </div>
        <p>{{f.reason}}</p><p class="rdi-advice">小卡建议　{{f.advice}}</p>
        <div class="rd-bar">
          <button v-if="f.kind==='versions'" class="rd-link" @click="go('发布风险评估',f.target_id)">查看风险</button>
          <button v-else-if="f.kind==='iterations'" class="rd-link" @click="go('执行总览',f.target_id)">查看迭代</button>
          <button v-else-if="f.kind==='bugs'" class="rd-link" @click="open(f.target_id)">查看缺陷</button>
          <button v-else class="rd-link" @click="go('研发健康度')">查看项目</button>
          <span class="rd-spacer"></span>
          <template v-if="f.token">
            <button class="rd-btn" :disabled="busy" @click="record(f,true)">明天提醒</button>
            <button class="rd-btn primary" :disabled="busy" @click="edit(f)">记录决策</button>
          </template>
          <small v-else-if="f.remind_on">问题仍未解决时，{{f.remind_on}} 再提醒</small>
          <small v-else>等待负责人决策</small>
        </div>
      </article>
    </section>
    <section v-if="team.followups?.length" class="rd-panel rdi-followups">
      <div class="rd-bar"><h3>执行与复核</h3><small>按最新业务记录核对 · {{time(d.patrol.checked_at)}}</small></div>
      <p>每个风险跟进最近一次正式决策。关联协作可通知执行人，处理结果由原业务记录确认。</p>
      <article v-for="r in team.followups" :key="r.key" class="rdi-row rdi-followup">
        <div class="rd-bar">
          <span class="rd-tag" :class="tone(r.stage)">{{r.stage}}</span>
          <strong>{{r.title}}</strong>
          <small>{{name(r.actor)}} · {{r.choice}}</small>
          <span class="rd-spacer"></span>
          <button v-if="r.kind==='project'" class="rd-link" @click="go('项目设置')">核对项目排期</button>
          <button v-else-if="r.kind==='versions' && versions.some(v=>v.id===r.target_id)" class="rd-link"
            @click="go('发布风险评估',r.target_id)">核对发布条件</button>
          <button v-else-if="rows.has(r.target_id)" class="rd-link" @click="open(r.target_id)">查看原单</button>
          <button v-if="r.can_link" class="rd-btn" :disabled="busy" @click="checkFlow(r)">预览协作</button>
        </div>
        <p>{{r.evidence}}</p>
        <div class="rd-bar rdi-steps" v-if="r.flow_id">
          <b>协作 #{{r.flow_id}} · {{flowLabel[r.flow_status]}}</b>
          <button v-if="openFlow" class="rd-link" :disabled="busy" @click="showFlow(r)">查看协作</button>
          <small v-if="r.flow_status==='stopped'">停止协作不改变原风险，仍须核对处理结果。</small>
          <button v-for="s in r.steps" :key="s.id" class="rd-link" @click="open(s.id)">
            {{name(s.owner_id)}} · {{s.title}} · {{s.due||'未排期'}}
          </button>
          <small v-for="msg in r.issues" :key="msg">{{msg}}</small>
        </div>
        <details v-if="r.history.length">
          <summary>复核记录（{{r.history.length}}）</summary>
          <div v-for="event in [...r.history].reverse()" class="rdi-log">
            <small>{{time(event.at)}}　决策 #{{event.decision_id}}</small>
            <div><b>{{event.stage}}</b> · {{event.evidence}}</div>
          </div>
        </details>
      </article>
    </section>
    <section v-if="team.metrics.late_tasks||notices.length" class="rd-panel">
      <h3>普通提醒</h3>
      <p>这些事项暂不进入巡检待办。</p>
      <button v-if="team.metrics.late_tasks" class="rd-link" @click="go('执行总览')">逾期任务 {{team.metrics.late_tasks}} 项 →</button>
      <div v-for="v in notices" :key="v.id" class="rd-bar rdi-info">
        <span class="rd-tag" :class="tone(v.level)">{{v.level}}</span>
        <button class="rd-link" @click="go('发布风险评估',v.id)">{{v.title}} →</button><small>{{v.issues.map(x=>x.title).join('、')}}</small>
      </div>
    </section>
    <details class="rd-panel">
      <summary>处理记录（{{team.history.length}}）</summary>
      <p>最近 50 条 · 记录决策后仍需在原事项中更新排期、缺陷和发布状态。</p>
      <div v-for="h in team.history" :key="h.id" class="rdi-log">
        <div class="rd-bar"><strong>{{h.title}}</strong><span class="rd-tag">{{h.choice}}</span>
          <span class="rd-spacer"></span><small>{{name(h.actor)}} · {{time(h.action_at)}}</small></div>
        <p>{{h.reason}}</p><div v-if="h.note" class="rdi-note">{{h.note}}</div>
      </div>
    </details>
    <el-dialog v-if="plan" :model-value="true" title="核对巡检协作" width="min(570px,94vw)" append-to-body
      class="rd-dialog rdi-dialog" :show-close="!busy" :close-on-click-modal="false" :close-on-press-escape="!busy" @close="plan=null">
      <strong>{{plan.item.title}} · {{plan.item.choice}}</strong>
      <p v-if="plan.flow.id">已存在协作 #{{plan.flow.id}}，确认关联后沿用当前分工，不重复派发。</p>
      <p v-else>请核对当前全部步骤。启动后向执行人发送站内待办，自动跟进后续交接，每天 9 点起提醒当日到期和逾期事项。</p>
      <div style="max-height:42vh;overflow:auto">
        <div v-for="step in plan.flow.steps" :key="step.key" class="rdi-log">
          <b>{{step.role}} · {{step.owner}}</b>　{{step.due||'未设截止日期'}}
          <div>{{step.title}}</div>
        </div>
        <p v-for="msg in plan.flow.issues" :key="msg">{{msg}}</p>
      </div>
      <p v-if="!plan.flow.can_start&&!plan.flow.id">暂无可交接步骤，请先核对原事项及经办人。</p>
      <template #footer>
        <button class="rd-btn" :disabled="busy" @click="plan=null">取消</button>
        <button class="rd-btn primary" :disabled="busy||(!plan.flow.can_start&&!plan.flow.id)" @click="linkFlow">
          {{plan.flow.id?'确认关联':'确认启动'}}
        </button>
      </template>
    </el-dialog>
    <el-dialog v-if="editor" :model-value="true" title="记录决策" width="min(520px, 94vw)" class="rd-dialog rdi-dialog" append-to-body
      :show-close="!busy" :close-on-click-modal="false" :close-on-press-escape="!busy" @close="editor=null">
      <strong>{{editor.title}}</strong>
      <p>{{editor.reason}}</p>
      <div class="rd-fields">
        <label class="rd-wide">处理方案
          <select aria-label="处理方案" v-model="choice">
            <option disabled value="">请选择处理方案</option>
            <option v-for="option in editor.choices" :key="option">{{option}}</option>
          </select>
        </label>
        <label class="rd-wide">决策说明
          <textarea aria-label="决策说明" v-model="note" maxlength="500" rows="4" placeholder="请记录处理依据和下一步安排，团队成员可查看"></textarea>
        </label>
      </div>
      <p>记录后可在「执行与复核」跟进处理结果，暂不通知执行人。风险不变且未消除时，7 天后再次提醒。</p>
      <template #footer>
        <button class="rd-btn" :disabled="busy" @click="editor=null">取消</button>
        <button class="rd-btn primary" :disabled="busy||!choice||!note.trim()" @click="record(editor)">确认记录</button>
      </template>
    </el-dialog>
  </div>`
}
