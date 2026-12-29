// The matrix owns all choices. A group suggestion has no effect until the reviewer applies it.
;(() => {
const {ref,computed,watch,onMounted,inject} = Vue
window.SharedDecisions = {
  props:['api','card','dirty','busy'],emits:['decide'],
  setup(p,{emit}){
    const state=ref(null),loading=ref(false),index=ref(0),selected=ref([]),answer=ref(''),error=ref('')
    const active=computed(()=>state.value?.groups[index.value])
    const points=computed(()=>new Map(p.card.items.map(r=>[r.id,r.point])))
    const available=computed(()=>p.card.items.some(r=>!r.selected && !r.exclusion &&
      (r.unclear || r.action==='待确认' || p.card.pending_ids?.includes(r.id))))
    function reset(){selected.value=[];answer.value=''}
    function close(){state.value=null;error.value='';index.value=0;reset()}
    watch(index,reset)
    watch(()=>[p.card.job_id,p.card.revision],close)
    async function load(){
      if(state.value) return close()
      const {job_id,revision}=p.card
      loading.value=true;error.value=''
      try{
        const data=await p.api('/api/jobs/'+encodeURIComponent(job_id)+'/matrix/decisions',{quiet:true,cache:'no-store'})
        if(job_id!==p.card.job_id || revision!==p.card.revision)return
        if(data.revision!==revision)error.value='矩阵已变化，请重新打开任务'
        else state.value=data
      }catch(e){error.value=e.message}finally{loading.value=false}
    }
    function apply(){
      if(!p.busy && !p.dirty && active.value && answer.value.trim() && selected.value.length)
        emit('decide',{revision:state.value.revision,key:active.value.key,ids:[...selected.value],answer:answer.value.trim()})
    }
    return {state,active,available,loading,error,index,points,selected,answer,apply,load}
  },
  template:`<section class="ki-group" v-if="available || card.group_history?.length">
    <div class="ki-flex">
      <button v-if="available" class="ki-link" :aria-expanded="!!state" @click="load" :disabled="busy || loading || (dirty&&!state)">{{state?'收起归并澄清':'归并澄清'}}</button>
      <small v-if="available">{{dirty?'请先保存并重新匹配当前改动':'同一业务问题可一次补充多个测试点的依据'}}</small>
      <details v-if="card.group_history?.length"><summary>已归并 {{card.group_history.length}} 次</summary>
        <div v-for="h in card.group_history" :key="h.revision">{{h.actor}} · {{h.scope}} · {{h.topic}} · {{h.ids.join('、')}}</div>
      </details>
    </div>
    <p v-if="error" role="alert">{{error}}</p>
    <div v-else-if="state && !active" class="ki-note">暂无可归并项。同范围、同主题至少需要两个待确认项，冲突和需核对原图的项请单独处理。</div>
    <div v-else-if="active" class="ki-answer">
      <select v-model="index" aria-label="适用范围与主题" :disabled="busy">
        <option v-for="(g,i) in state.groups" :key="g.key" :value="i">{{g.scope}} · {{g.topic}}（{{g.ids.length}} 项）</option>
      </select>
      <p>只勾选适用同一结论的测试点。重新匹配会更新这些项的建议和勾选状态，仍需核对测试范围。</p>
      <div class="ki-members">
        <label v-for="id in active.ids" :key="id"><input type="checkbox" :value="id" v-model="selected" :disabled="busy || dirty || (selected.length>=100 && !selected.includes(id))">{{id}} · {{points.get(id)}}</label>
      </div>
      <textarea v-model="answer" rows="2" maxlength="2000" :disabled="busy || dirty" aria-label="共同澄清结果及依据" placeholder="填写共同的澄清结果及依据，例如评审纪要中的业务结论"></textarea>
      <div class="ki-flex"><button class="ki-link" :disabled="busy || dirty" @click="selected=selected.length?[]:active.ids.slice(0,100)">{{selected.length?'取消选择':active.ids.length>100?'选择前 100 项':'全选本组'}}</button>
        <small>已选 {{selected.length}} / {{active.ids.length}}</small>
        <button class="ki-primary" :disabled="busy || dirty || !selected.length || !answer.trim()" @click="apply">应用并重新匹配</button></div>
    </div>
  </section>`
}

const rate=(n,d)=>d?(n*100/d).toFixed(1)+'%':'—'
const money=v=>v==null?'—':v>0 && v<0.000001?'低于 ¥0.000001':'¥'+v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:6})
const priced=r=>r.calls>r.unpriced ? money(r.cost) : '—'
const fraction=(n,d)=>d?rate(n,d)+' · '+n+'/'+d:'—'
const names={missed:'漏测',p0_missed:'P0 漏测',wrong_reuse:'错误复用'}
const sceneLabels={kasiqa:'测试',product:'产品',generate:'生成用例',analyze:'需求分析',coverage:'测试点',review:'用例自检',resolve:'规则澄清',answer:'知识问答',chat:'对话',repair:'草稿修复',vision:'附件图片',embedding:'向量检索',guide:'操作指引',platform:'平台'}
const scene=s=>s.split('.').map(k=>sceneLabels[k]||k).join(' · ')
const SampleCheck={
  props:['api'],
  setup(p){
    const history=ref([]),result=ref(null),name=ref(''),files=ref({}),busy=ref(false),error=ref('')
    const verdict=r=>r.regressed===null?'未设基线':r.regressed?'发现回退':'未发现回退'
    const meter=m=>fraction(m.count,m.total)
    async function refresh(){
      try{history.value=await p.api('/api/insights/evaluate',{cache:'no-store',quiet:true})}
      catch(e){error.value='无法读取评测历史。'+e.message}
    }
    onMounted(refresh)
    async function evaluate(){
      if(busy.value)return
      busy.value=true;error.value='';result.value=null
      try{
        const json={name:name.value.trim()}
        for(const [k,f] of Object.entries(files.value)){
          if(!f)continue
          if(f.size>12000000)throw Error('文件过大，请拆分评测样本。')
          json[k]=await f.text()
        }
        result.value=await p.api('/api/insights/evaluate',{method:'POST',json,quiet:true})
        await refresh()
      }catch(e){error.value=e.message}finally{busy.value=false}
    }
    function reason(issue){
      const text={stale_case:'历史用例已失效',missing_case:'未提供用例编号',unexpected_case:'用例不在允许清单',
        pending:'待确认',excluded:'已排除',stale:'依据或用例已失效',wrong_reuse:'错误复用',unselected:'未勾选'}
      if(issue.reason)return text[issue.reason]
      return Object.entries(issue.points).map(([id,msg])=>id+' '+text[msg]).join('、') || '无关联测试点'
    }
    return {history,result,name,files,busy,error,evaluate,verdict,names,meter,reason}
  },
  template:`<section class="ki-panel ki-sample">
    <h2>矩阵样本评测</h2>
    <p>用相同的人工标注检查不同版本的矩阵。上传脱敏 JSON，只保存评测名称和汇总，不调用模型。</p>
    <details><summary>文件格式与评测口径</summary>
      <p>三个文件用相同的样本编号。标注每条必测规则和可复用的历史用例，再在矩阵中标出覆盖规则的测试点。完整样例见 docs/qa/examples/refund-*.json。</p>
      <p>漏测率按必测规则计，P0 单独统计。错误复用率按复用建议计。新增问题或任一可比错误率上升都会标为回退。</p>
    </details>
    <div class="ki-inputs">
      <label>评测名称<input v-model="name" :disabled="busy" maxlength="80" placeholder="例如 退款规则 · V3"></label>
      <label v-for="(label,k) in {labels:'标注规则',current:'当前矩阵',baseline:'基线矩阵（可选）'}" :key="k">{{label}}
        <input type="file" accept=".json" :disabled="busy" @change="files[k]=$event.target.files[0];result=null">
      </label>
    </div>
    <button class="ki-primary" :disabled="busy || !name.trim() || !files.labels || !files.current" @click="evaluate">{{busy?'评测中…':'开始评测'}}</button>
    <p role="alert" v-if="error">{{error}}</p>
    <div v-if="result" aria-live="polite">
      <h3 :class="result.regressed?'ki-red':''">{{verdict(result)}} · {{result.samples}} 个样本</h3>
      <table><thead><tr><th>检查项</th><th>当前</th><th>基线</th></tr></thead><tbody>
        <tr v-for="(label,k) in names" :key="k"><td>{{label}}</td><td>{{meter(result.current[k])}}</td><td>{{result.baseline?meter(result.baseline[k]):'—'}}</td></tr>
      </tbody></table>
      <details v-for="(name,k) in (result.baseline?{new:'新增问题',resolved:'已修复',issues:'当前问题'}:{issues:'当前问题'})" :key="k">
        <summary>{{name}}（{{result[k].length}}）</summary>
        <div class="ki-scroll"><div v-for="(i,j) in result[k]" :key="j">{{i.sample_id}} · {{i.rule_id}} · {{names[i.kind]}} {{i.point_id||''}} {{i.case_ids?.map(id=>'#'+id).join('、')}} {{i.priority||''}} {{reason(i)}}</div></div>
      </details>
    </div>
    <details v-if="history.length"><summary>最近评测（{{history.length}}）</summary><div class="ki-scroll">
      <table><thead><tr><th>名称 / 评测人</th><th>样本</th><th v-for="n in names">{{n}}</th><th>较基线</th></tr></thead>
      <tbody><tr v-for="r in history" :key="r.id"><td>{{r.name}}<small>{{r.actor}} · {{r.at.slice(0,10)}}</small></td><td>{{r.samples}}</td>
        <td v-for="(n,k) in names">{{meter(r.current[k])}}</td><td>{{verdict(r)}}<small v-if="r.baseline">新增 {{r.new_count}} · 修复 {{r.fixed_count}}</small></td></tr></tbody></table>
    </div></details>
  </section>`
}


function indicators(a,d){
  const automatic=a.auto_points+a.auto_questions,manual=a.pending_points+a.pending_questions
  const intake=d.product_reviews+d.technical_reviews
  return [
    ['草稿前自主完成率',fraction(a.autonomous,a.autonomous+a.assisted),'进入自检的委派任务中，生成草稿前无需人工介入的比例'],
    ['用例采纳率',fraction(a.adopted,a.decided),'直接及修改后采纳 / 已处理的草稿'],
    ['评审退回率',fraction(d.returns+d.technical_returns,intake),'可见团队 · 产品及技术评审按轮次统计'],
    ['需求交付中位耗时',d.hours==null?'—':d.hours+' 小时','可见团队 · 建立研发需求至期内最后验收'],
    ['双审自动入队',a.dispatched,'成功入队的自动委派任务'],
    ['自主处理 / 待人工',automatic+' / '+manual,'首次决策记录，含问题与测试点'],
    ['自主处理占比',fraction(automatic,automatic+manual),'按决策项统计，独立于任务完成率'],
    ['归并澄清',a.groups+' 次 · '+a.combined+' 项','本期人工补充共同依据的次数及测试点数'],
    ['生成 / 历史复用',a.generated+' / '+a.reused,'委派任务 · 草稿条数 / 历史用例数'],
    ['自检 / 修正',a.checked+' / '+a.fixed,'委派任务 · 自检覆盖及修正条数'],
    ['自检提示 / 不可用',a.issues+' 条 / '+a.unchecked+' 次','需关注的问题和模型自检未完整执行的次数'],
    ['修改采纳 / 丢弃',a.edited+' / '+(a.decided-a.adopted),'所有已处理用例，采纳不代表没有漏测'],
    ['产品问答有据作答率',fraction(a.answered,a.answered+a.empty),'有答案的次数 / 记录的问答次数，未核对正确性'],
    ['新增需求 / 已验收',d.opened+' / '+d.accepted,'可见团队 · 分别按创建与验收时间计数'],
    ['新增迭代 / 非生产 / 线上缺陷',d.iteration+' / '+d.nonproduction+' / '+d.production,'可见团队 · 按登记时间，未归因到某次 AI 任务'],
    ['模型调用 / 失败',a.calls+' / '+a.errors,'已记录的调用与非成功次数'],
    ['已计价调用估算',priced(a),'未计价 '+a.unpriced+' 次，不按零成本折算'],
    ['每个验收需求的模型费',money(d.cost_per_story),'覆盖 '+d.priced_stories+' 个期内验收需求，按仍关联的委派累计至期末，仅计完整计价样本']
  ]
}

window.TeamInsights={
  components:{SampleCheck},
  props:['mode','api','user','busy'],emits:['open-team','open-job'],
  setup(p,{emit}){
    const story=inject('storyDesk',null)
    const cockpit=p.mode==='cockpit'
    const days=ref(30),project=ref(0),report=ref(null),mine=ref(null),error=ref(''),waiting=ref(false),taskError=ref(false)
    const filter=ref('全部'),limit=ref(10)
    const teams=computed(()=>(report.value?.projects||[]).filter(t=>!project.value || t.id===project.value))
    const missed=computed(()=>(report.value?.projects||[]).filter(t=>t.missed))
    const decisions=computed(()=>teams.value.flatMap(t=>t.decisions.map(d=>({...d,t}))))
    const versions=computed(()=>{
      const priority={受阻:0,关注:1,就绪:2}
      return teams.value.flatMap(t=>t.versions.map(v=>({...v,t}))).sort((a,b)=>priority[a.level]-priority[b.level]||a.date.localeCompare(b.date))
    })
    const filtered=computed(()=>versions.value.filter(v=>filter.value==='全部'||v.level===filter.value))
    watch([project,filter],()=>limit.value=10)
    const score=computed(()=>{
      const add=(key,k)=>teams.value.reduce((n,t)=>n+(t[key]?.[k]||0),0)
      return [
        ['待我决策',decisions.value.length,'巡检提出的待决事项'],
        ['发布受阻',versions.value.filter(v=>v.level==='受阻').length,'共 '+versions.value.length+' 个计划版本'],
        ['验收依据缺口',add('evidence','missing')+add('evidence','stale'),'缺失 '+add('evidence','missing')+' · 失效 '+add('evidence','stale')],
        ['严重缺陷',add('metrics','critical'),'未关闭缺陷 '+add('metrics','bugs')+' · 逾期任务 '+add('metrics','late_tasks')]
      ]
    })
    const measures=computed(()=>{
      const {current,previous,delivery,prior_delivery}=report.value
      const before=indicators(previous,prior_delivery)
      return indicators(current,delivery).map((a,i)=>[...a,before[i][1]])
    })
    const actions=(t,page,focus=0)=>emit('open-team',{project_id:t.id,page,focus})
    const work=t=>emit('open-job',{job_id:t.id,worker_id:t.worker_id})
    const evidence=(t,id)=>story.show({project_id:t.id,story_id:id},'criteria')
    async function refresh(){
      if(waiting.value)return
      waiting.value=true;error.value='';taskError.value=false
      const opts={cache:'no-store',quiet:true}
      try{
        const [data,work]=await Promise.all([
          p.api('/api/insights/'+(cockpit?'cockpit':'efficiency?days='+days.value),opts),
          cockpit && p.user.agents?.kasiqa?p.api('/api/platform/work-report',opts).catch(()=>{taskError.value=true}):null])
        report.value=data;mine.value=work?.delegated
        if(cockpit && project.value && !teams.value.length)project.value=0
      }catch(e){report.value=null;mine.value=null;error.value=e.message}finally{waiting.value=false}
    }
    onMounted(refresh)
    return {cockpit,days,project,report,mine,error,waiting,taskError,filter,limit,teams,missed,decisions,versions,filtered,
            score,measures,actions,work,evidence,story,refresh,scene,priced}
  },
  template:`<div class="ki" :aria-busy="waiting">
    <div class="ki-flex ki-title">
      <h1>{{cockpit?'研发决策驾驶舱':'AI 效能评估'}}</h1>
      <select v-if="cockpit" v-model="project" aria-label="团队筛选">
        <option :value="0">全部可见团队</option>
        <option v-for="t in report?.projects" :key="t.id" :value="t.id">{{t.name}} · #{{t.id}}</option>
      </select>
      <select v-else aria-label="统计周期" v-model="days" :disabled="waiting" @change="refresh"><option v-for="n in [7,30,90]" :value="n">近 {{n}} 天</option></select>
      <button class="ki-link" @click="refresh" :disabled="waiting">{{waiting?'读取中…':'刷新'}}</button>
    </div>
    <p v-if="error" role="alert">{{error}}</p>
    <template v-if="report && cockpit">
      <p>北京 {{report.checked_at.replace('T',' ')}} · {{teams.length}} 个团队 · 风险按当前记录计算，发布仍需发版人确认。</p>
      <div class="ki-grid">
        <div class="ki-stat" v-for="[name,n,hint] in score" :key="name"><span>{{name}}</span><strong :class="n?'ki-red':''">{{n}}</strong><small>{{hint}}</small></div>
      </div>
      <div class="ki-grid ki-split">
        <section class="ki-panel"><h2>待我决策 <span>{{decisions.length}}</span></h2>
          <div class="ki-scroll">
            <div v-for="d in decisions" :key="d.t.id+'-'+d.key" class="ki-item">
              <b>{{d.t.name}} · {{d.title}}</b><p>{{d.reason}}</p><small>{{d.advice}}</small>
              <button class="ki-link" @click="actions(d.t,'数字员工巡检',d.key)">数字员工巡检 →</button>
            </div>
            <p v-if="!decisions.length">所选范围暂无需要你决策的巡检问题。</p>
          </div>
        </section>
        <section class="ki-panel"><h2>小卡个人待办 <span>{{mine?mine.tasks.length+missed.reduce((s,t)=>s+t.missed,0):'—'}}</span></h2>
          <small>仅本人委派，不随团队筛选变化。</small>
          <p v-if="taskError" role="alert">个人待办暂时无法读取，请刷新。</p>
          <p v-else-if="!mine">当前账号未启用测试数字员工。</p>
          <template v-else>
            <button v-for="t in missed" :key="t.id" class="ki-link" @click="actions(t,'研发需求')">{{t.name}} · 双审未入队 {{t.missed}} 项，去补派 →</button>
            <p>排队 {{mine.queued.length}} · 处理中 {{mine.running.length}} · 今日完成 {{mine.completed.length}}</p>
            <div class="ki-scroll">
              <div v-for="t in mine.tasks" :key="t.id" class="ki-item">
                <b>{{t.worker_name||'小卡'}} · {{t.title}}</b><p>{{t.reason||'打开任务查看需要确认的内容'}}</p>
                <button class="ki-link" :disabled="busy" @click="work(t)">{{t.reviews?'审核 '+t.reviews+' 条草稿':t.clarifications?'澄清 '+t.clarifications+' 项':'查看任务'}} →</button>
              </div>
              <p v-if="!mine.tasks.length && !missed.length">暂无待澄清或待审核的委派任务。</p>
            </div>
          </template>
        </section>
      </div>
      <section class="ki-panel">
        <div class="ki-flex"><h2>版本风险与验收依据</h2>
          <select v-model="filter" aria-label="版本风险筛选"><option v-for="k in ['全部','受阻','关注','就绪']">{{k}}</option></select>
        </div>
        <p v-if="!filtered.length">{{teams.length?'当前范围暂无匹配的计划版本。':'暂无可见团队，请在研发管理中核对团队与成员。'}}</p>
        <div v-for="v in filtered.slice(0,limit)" :key="v.id" class="ki-item">
          <div class="ki-flex"><span class="ki-badge" :class="'ki-'+v.level">{{v.level}}</span><b>{{v.t.name}} · {{v.title}}</b>
            <small>目标 {{v.date}}</small><button class="ki-link" @click="actions(v.t,'发布风险评估',v.id)">发布风险评估 →</button></div>
          <p>已验收 {{v.accepted}} / {{v.stories}} · 已完成任务 {{v.done}} / {{v.tasks}} · 未关闭缺陷 {{v.bugs}}
            <template v-if="v.evidence"> · 有效依据 {{v.evidence.verified}} / {{v.evidence.total}} · 缺失 {{v.evidence.missing}} · 失效 {{v.evidence.stale}}</template></p>
          <details v-if="v.issues.length">
            <summary>{{v.issues[0].title}} · 共 {{v.issues.length}} 类风险</summary>
            <div v-for="i in v.issues" :key="i.code" class="ki-reason">
              <b :class="i.bad?'ki-red':''">{{i.title}}（{{i.ids.length}}）</b>{{i.advice}}
              <div v-if="story?.enabled && i.kind==='stories'" class="ki-flex">
                <button class="ki-link" v-for="id in i.ids" :key="id" @click="evidence(v.t,id)">SR-{{id}} 验收依据 →</button>
              </div>
            </div>
          </details>
        </div>
        <button v-if="limit<filtered.length" class="ki-link" @click="limit+=20">查看更多版本</button>
      </section>
      <section v-if="teams.length" class="ki-panel"><h2>团队交付</h2>
        <div class="ki-scroll"><table><thead><tr><th>团队</th><th>需求已验收</th><th>有效依据</th><th>严重缺陷</th><th>查看明细</th></tr></thead>
        <tbody><tr v-for="t in teams" :key="t.id"><td>{{t.name}} · #{{t.id}}</td><td>{{t.metrics.accepted}} / {{t.metrics.stories}}</td>
          <td>{{t.evidence.verified}} / {{t.evidence.total}}</td><td>{{t.metrics.critical}}</td>
          <td><button v-for="page in ['需求跟踪矩阵','Bug 管理','数字员工巡检']" class="ki-link" @click="actions(t,page)">{{page}}</button></td>
        </tr></tbody></table></div>
      </section>
    </template>
    <template v-else-if="report">
      <p>{{report.scope}} · {{report.start}} 至 {{report.end}}（北京时间，含今日）。上期从 {{report.baseline}} 起，天数相同。交付数据按可见团队统计。</p>
      <div class="ki-grid">
        <div v-for="[name,n,hint,last] in measures.slice(0,4)" :key="name" class="ki-stat">
          <span>{{name}}</span><strong>{{String(n).split(' · ')[0]}}</strong><small>上期 {{String(last).split(' · ')[0]}}</small>
        </div>
      </div>
      <section class="ki-panel">
        <h2>实际业务记录</h2>
        <p>「—」代表没有可计算的样本。新增指标从启用后开始记录，历史未采集的计数显示为 0。团队交付变化还受需求规模和人员安排影响。</p>
        <div class="ki-scroll ki-measure"><table><thead><tr><th>指标</th><th>本期</th><th>上期</th><th>范围与口径</th></tr></thead>
          <tbody><tr v-for="[name,n,hint,last] in measures" :key="name"><td>{{name}}</td><td><b>{{n}}</b></td><td>{{last}}</td><td>{{hint}}</td></tr></tbody>
        </table></div>
        <details><summary>模型调用明细 · {{report.current.scenes.length}} 个场景</summary>
          <div class="ki-scroll"><table><thead><tr><th>场景</th><th>调用</th><th>失败</th><th>平均耗时</th><th>已计价费用</th><th>未计价</th></tr></thead>
            <tbody><tr v-for="r in report.current.scenes" :key="r.name"><td>{{scene(r.name)}}</td><td>{{r.calls}}</td><td>{{r.errors}}</td>
              <td>{{Math.round(r.latency/r.calls)}} ms</td><td>{{priced(r)}}</td><td>{{r.unpriced}}</td></tr></tbody>
          </table></div>
        </details>
      </section>
      <sample-check v-if="user.role==='admin'" :api="api"/>
    </template>
  </div>`
}
})()
