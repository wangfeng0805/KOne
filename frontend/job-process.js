// One run belongs to a single assistant message. Only the public event projection is displayed.
window.JobProcess = (() => {
  const {ref, computed, watch, nextTick}=Vue
  const states={running:'进行中',ok:'完成',warning:'提示',error:'失败',stopped:'已中断'}
  const number=n=>Number.isFinite(n)&&n>=0
  function elapsed(ms){
    if(ms<1000)return Math.round(ms)+' 毫秒'
    if(ms<60000)return +(ms/1000).toFixed(1)+' 秒'
    return Math.floor(ms/60000)+' 分 '+Math.floor(ms%60000/1000)+' 秒'
  }
  // Keep the full accounting record in task usage. Here show work the tester can verify.
  const technical=/向量|embedding|\bbge[-_/]/i
  function plainLabel(label){
    return technical.test(label)?'查找相关资料':label?.replace(/知识库候选/g,'文档库中的相关资料').replace(/模型调用失败/g,'本次分析失败')
  }
  function visibleEvents(entries){
    return entries.filter(e=>!technical.test(e.label)||e.sources?.length||e.references||e.status!=='ok')
      .map(e=>({...e,label:plainLabel(e.label),detail:plainLabel(e.detail)}))
  }
  function detailParts(text){
    if(!text)return []
    return String(text).split(/(https?:\/\/[^\s)）]+)/g).filter(Boolean)
      .map(part=>/^https?:\/\//.test(part)?{href:part}:{text:part})
  }
  function update(m,event){
    if(!event?.id||!event.label||!Object.hasOwn(states,event.status))return
    const entries=m.process
    const index=entries.findIndex(x=>x.id===event.id)
    if(index<0)entries.push(event)
    else entries[index]=event
  }
  const Timeline={
    props:{message:{type:Object,required:true},embedded:Boolean,heading:String},
    setup(props){
      const m=computed(()=>props.message)
      const live=computed(()=>!!m.value.loading)
      const expanded=ref(live.value)
      const onlySources=ref(false)
      const now=ref(Date.now())
      const list=ref(null)
      const items=computed(()=>{
        if(m.value.process?.length)return visibleEvents(m.value.process)
        const labels=m.value.steps||[]
        return visibleEvents(labels.map((label,i)=>({id:i,label,status:i===labels.length-1&&live.value?'running':'legacy'})))
      })
      const hasAttempt=e=>e.kind==='model'&&e.references>0&&/^[0-9a-f]{32}$/.test(e.id)
      const sourced=e=>e.sources?.length||hasAttempt(e)
      const canFilter=computed(()=>items.value.some(sourced))
      const sourceCount=computed(()=>items.value.reduce((n,e)=>n+(e.sources?.length||0),0))
      const last=computed(()=>items.value.at(-1))
      const omitted=computed(()=>items.value.some(e=>e.omitted))
      const state=computed(()=>{
        if(live.value)return 'running'
        if(m.value.processState)return m.value.processState
        return last.value?.status==='stopped'?'stopped':last.value?.status==='error'?'error':last.value?.status==='warning'?'warning':'ok'
      })
      const businessTitle=computed(()=>{
        const names={zentao_story:'读取需求与关联任务',document_review:'核对需求资料',
          decision_card:'分析需求与确认归属',coverage:'提取测试点与审核范围',case_drafts:'生成并自检用例草稿'}
        return m.value.cards?.map(card=>names[card.type]).find(Boolean)
          || items.value.find(e=>e.kind==='step')?.label
          || items.value.find(e=>e.kind==='model')?.label || last.value?.label || '任务进度'
      })
      const phase=computed(()=>{
        if(live.value)return last.value?(expanded.value||props.heading?'进行中':last.value.label):'正在连接'
        return {ok:'✓ 本次处理完成',error:'处理失败',warning:'请核对',interrupted:'连接中断',stopped:'已中断',queued:'已排队'}[state.value]
      })
      const totalTime=computed(()=>{
        if(live.value&&m.value.startedAt)return now.value-m.value.startedAt<1000?'不足 1 秒':elapsed(now.value-m.value.startedAt)
        const results=items.value.filter(e=>e.kind==='result'&&number(e.elapsed_ms))
        if(results.length&&!omitted.value)return elapsed(results.reduce((a,e)=>a+e.elapsed_ms,0))
        return number(m.value.duration)?elapsed(m.value.duration):''
      })
      const status=e=>e.status==='running'&&!live.value?'未收到结果':states[e.status]
      watch(m,()=>{expanded.value=live.value;onlySources.value=false})
      watch(live,running=>{expanded.value=running})
      watch(canFilter,enabled=>{if(!enabled)onlySources.value=false})
      watch(onlySources,()=>{
        if(!list.value)return
        list.value.scrollTop=0
        list.value.closest('.jp-timeline')?.scrollIntoView({block:'nearest'})
      },{flush:'post'})
      watch(()=>live.value&&m.value.startedAt,(active,_,cleanup)=>{
        if(!active)return
        now.value=Date.now()
        const timer=setInterval(()=>now.value=Date.now(),1000)
        cleanup(()=>clearInterval(timer))
      },{immediate:true})
      // Follow the newest event while the reader is at the bottom. Do not interrupt scrolling up.
      watch([items,()=>items.value.length,last,expanded],()=>{
        if(!expanded.value||!live.value||onlySources.value)return
        const el=list.value
        if(el&&el.scrollHeight-el.clientHeight-el.scrollTop>36)return
        nextTick(()=>{if(list.value)list.value.scrollTop=list.value.scrollHeight})
      },{immediate:true})
      return {businessTitle,expanded,items,live,hasAttempt,sourceCount,canFilter,sourced,onlySources,
        state,phase,list,status,elapsed,totalTime,number,omitted,detailParts}
    },
    template:
    `<section class="jp-timeline" :class="'jp-'+state">
      <button type="button" class="jp-toggle" :aria-expanded="expanded" @click="expanded=!expanded">
        <i aria-hidden="true" class="jp-chevron"></i>
        <span class="jp-title"><i class="jp-indicator" aria-hidden="true"></i>{{heading||(embedded?'处理明细':businessTitle)}}</span>
        <span class="jp-phase" role="status">{{phase}}</span>
        <span class="jp-metrics">
          <span v-if="items.length">{{omitted?'仅显示最近记录':items.length+' 条记录'}}</span>
          <span v-if="sourceCount" title="同一资料在不同步骤中分别计数">{{sourceCount}} 条来源记录</span>
          <span v-if="totalTime">{{totalTime}}</span>
        </span>
      </button>
      <div v-if="expanded" class="jp-body" :class="{'jp-filtered':onlySources}">
        <div v-if="canFilter" class="jp-filter" role="group" aria-label="处理过程筛选">
          <button type="button" :aria-pressed="!onlySources" @click="onlySources=false">全部步骤</button>
          <button type="button" :aria-pressed="onlySources" @click="onlySources=true">只看来源</button>
        </div>
        <ol v-if="items.length" ref="list" :aria-label="onlySources?'包含来源的步骤':'处理步骤'" tabindex="0">
          <li v-for="e in items" v-show="!onlySources||sourced(e)" :key="e.id" :class="'jp-'+(e.status==='running'&&!live?'legacy':e.status)">
            <span class="jp-label">{{e.label}}</span>
            <span class="jp-state">{{status(e)}}<span v-if="number(e.elapsed_ms)"> · {{elapsed(e.elapsed_ms)}}</span></span>
            <small v-if="e.detail"><template v-for="(p,i) in detailParts(e.detail)" :key="i"><a v-if="p.href" class="jp-link" :href="p.href" target="_blank" rel="noopener noreferrer">{{p.href}}</a><template v-else>{{p.text}}</template></template></small>
            <small v-if="e.kind==='model'&&!hasAttempt(e)&&e.references>0">登记引用 {{e.references}} 项 · 未登记明细</small>
            <ai-related v-if="hasAttempt(e)" :event="e"/>
            <ai-sources v-if="e.sources?.length" :sources="e.sources" :total="e.source_count"/>
          </li>
        </ol>
        <p v-else>{{live?'正在等待首条进度信息…':'本次未收到步骤记录，请查看下方消息。'}}</p>
      </div>
    </section>`
  }

  const stages=[
    ['读取需求','输入禅道编号或提供 PRD，读取需求与关联任务'],
    ['确认资料','核对任务与附件，补充资料后开始分析'],
    ['分析与确认','确认产品、版本和范围，回答待澄清问题'],
    ['提取测试点','检查资料原文与提取结果，处理剩余段落'],
    ['审核范围','核对复用与新增项，勾选测试点并确认生成'],
    ['生成用例','按确认范围生成草稿并自检，审核后采纳入库']
  ]
  const stageOf={zentao_story:1,local_prd:1,document_review:2,decision_card:3,coverage:4,case_drafts:6,references:6}
  function stageNumber(message){
    if(message.role!=='bot'||message.followUpFor)return 0
    const card=message.cards?.find(c=>stageOf[c.type])
    if(card)return stageOf[card.type]
    return message.case_step||0
  }

  // Job status owns the workflow. A completed request, a follow-up or a saved draft
  // does not mean that the tester has confirmed the next decision.
  function plan(status,messages){
    const cards=messages.flatMap(m=>m.cards||[])
    const story=cards.findLast(c=>stageOf[c.type]===1)
    const decision=cards.findLast(c=>c.type==='decision_card')
    const coverage=cards.findLast(c=>c.type==='coverage')
    const drafts=cards.findLast(c=>c.type==='case_drafts')
    const latest=messages.findLast(m=>stageNumber(m))
    if(!status&&!latest)return null
    const live=latest?.loading && stageNumber(latest)
    const analysis=coverage?.analysis?.status
    const remaining=(coverage?.total_parts||0)-(coverage?.cursor||0)
    const pending=remaining>0||coverage?.recovery?.reason||['running','pausing','paused','failed'].includes(analysis)
    const inferred=coverage ? (coverage._submitted?6:pending?4:5) :
      decision ? (decision._submitted?4:3) : story?3:1
    const byStatus={reading:1,tasks:2,analysis:Math.max(3,inferred),decision:3,coverage:pending?4:5,
      generating:6,reviewing:6,partial:6,drafts:6,completed:6}
    const skipped=status==='completed'&&!coverage&&!drafts&&decision&&(
      decision.scope_options?.length&&decision.scope_options.every(s=>decision._ignoredScopes?.includes(s))||
      messages.some(m=>m.process?.some(e=>e.kind==='step'&&e.label==='跳过测试点提取')))
    const current=skipped?3:live||byStatus[status]||latest?.case_step||inferred
    // "partial" after manual review means some drafts remain to be reviewed.
    // An interrupted generation has a separate recovery checkpoint.
    const finished=['drafts','completed'].includes(status)||(status==='partial'&&drafts&&!drafts.recovery)
    const done=skipped?3:!live&&finished?6:current-1
    const rows=coverage?.items||[]
    const selected=rows.filter(p=>p.selected&&!p.exclusion&&p.action!=='待确认')
    const reused=selected.filter(p=>p.action==='复用').length
    const supplemental=selected.filter(p=>p.action==='补充').length
    const generated=drafts?.items||[]
    const accepted=generated.filter(d=>d._state==='accepted'||d.accepted_case_id).length
    const discarded=generated.filter(d=>d._state==='discarded'||d.discarded).length
    const todo=generated.length-accepted-discarded
    const joined=(...parts)=>parts.filter(Boolean).join(' · ')
    const read=entries=>entries?.filter(s=>s.status==='ok'&&!s.snapshot_missing&&!s.scan_error).length||0
    const readingTasks=status==='tasks' && story?._phase==='reading'
    const summary=[
      story?.story?joined('需求 #'+story.story.id,'关联任务 '+(story.tasks?.length||0)+' 项',
        story.sources?.length&&'已读取 '+read(story.sources)+'/'+story.sources.length+' 份资料'):story?.filename,
      story&&joined(readingTasks && story.task_read && '已完成 '+story.task_read.completed+'/'+story.task_read.total+' 项任务',
        story.taskSources?.length&&'已读取 '+read(story.taskSources)+'/'+story.taskSources.length+' 份任务资料',
        done>=2?'资料已确认':story._phase==='confirm'&&story.tasks?.length&&'已勾选 '+(story._taskChecked?.length||0)+' 项任务'),
      skipped?'已确认本次不测试':decision&&joined(decision.hierarchy?.product,decision.questions?.length&&'澄清问题 '+decision.questions.length+' 项',
        decision._submitted&&'已确认范围'),
      coverage&&joined(coverage.total_parts&&'已处理 '+(coverage.cursor||0)+'/'+coverage.total_parts+' 段',
        (coverage.point_count??rows.length)+' 个测试点',remaining>0&&coverage._submitted&&coverage.skipped_reason&&'已跳过剩余 '+remaining+' 段'),
      coverage&&joined((coverage._submitted?'已确认 ':'已勾选 ')+selected.length+' 项','复用 '+reused+' 项','新增 '+(selected.length-reused-supplemental)+' 项',supplemental&&'补充 '+supplemental+' 项'),
      drafts?joined('已生成 '+generated.length+' 条草稿',todo&&'待审核 '+todo+' 条',accepted&&'已采纳 '+accepted+' 条',
        discarded&&'已丢弃 '+discarded+' 条',drafts.recovery?.missing?.length&&'待补 '+drafts.recovery.missing.length+' 项'):
        done===6&&reused===selected.length&&reused?'已复用 '+reused+' 项，无需生成草稿':''
    ]
    const notice={queued:'排队中',failed:'失败，请重试',interrupted:'已中断',partial:finished?'部分草稿待审核':'部分完成，请检查剩余项',
      reviewing:'自检中',drafts:'草稿待审核',completed:'已完成',reading:'读取中',analysis:'分析中',generating:'生成中'}
    const activity={paused:'已暂停',pausing:'正在暂停',failed:'分析失败',running:'分析中'}
    const note=skipped?'已确认不测试':live?'进行中':readingTasks?'关联任务读取中':notice[status]||
      (latest?.processState==='error'?'处理失败':current===4?(activity[analysis]||'待核对资料'):'待确认')
    const steps=stages.map(([name,hint],i)=>{
      const n=i+1
      const state=n<=done?'done':skipped?'skipped':n===current?'current':'pending'
      const label=state==='done'?'已完成':state==='current'?'当前':state==='skipped'?'已跳过':'待处理'
      const info=state==='skipped'?'本次不测试，无需执行':state==='pending'?hint:
        summary[i]||(state==='done'?'此步骤已完成，未保存单独明细':hint)
      const review=n===6&&finished&&todo>0
      return {n,name,hint,state,label,info,review,caption:n===current?note:label}
    })
    function forMessage(m){
      // CoverageReview contains two independently collapsible steps.
      if(m.cards?.some(c=>c.type==='coverage'))return null
      const step=steps[stageNumber(m)-1]
      if(!step)return null
      const attempt=m.processState||m.process?.at(-1)?.status
      if(['error','interrupted','stopped'].includes(attempt) && !m.cards?.length){
        return {...step,caption:attempt==='error'?'本次失败':'本次中断',state:'error',
          info:m.process?.at(-1)?.detail?plainLabel(m.process.at(-1).detail):'请查看本次提示'}
      }
      return step
    }
    const stepFor=m=>m?.cards?.some(c=>c.type==='coverage')?steps[3]:forMessage(m)
    const foldsWithNext=i=>messages[i]?.role==='user'&&!!stepFor(messages[i+1])
    const promptFor=i=>i>0&&foldsWithNext(i-1)?messages[i-1]:null
    return {current,done,steps,active:steps[current-1],forMessage,foldsWithNext,promptFor}
  }
  const shouldOpenStep=step=>!step||step.state!=='done'||!!step.review
  const Step={
    props:['step'],
    setup(props){
      const open=ref(shouldOpenStep(props.step))
      watch(()=>props.step&&[props.step.n,props.step.state,!!props.step.review],(next,prev)=>{
        if(!next)return
        if(!prev||next[0]!==prev[0]||next[1]!==prev[1]||next[2]!==prev[2])
          open.value=next[1]!=='done'||next[2]
      })
      const onToggle=event=>{open.value=event.target.open}
      return {open,onToggle}
    },
    template:`<details v-if="step" :open="open" @toggle="onToggle" class="case-step" :data-case-step="step.n" :data-state="step.state">
      <summary>
        <strong>第 {{step.n}} 步 · {{step.name}}</strong>
        <span class="step-status" :class="{review:step.review}">{{step.caption}}</span>
        <span class="step-result">{{step.info}}</span>
      </summary>
      <div class="case-content"><slot/></div>
    </details><slot v-else/>`
  }
  function locate(box,n){
    const target=Array.from(box?.querySelectorAll('[data-case-step="'+n+'"]')||[]).at(-1)
    if(!target)return false
    target.open=true
    const header=target.querySelector('summary')
    header.focus({preventScroll:true})
    header.scrollIntoView({block:'start'})
    return true
  }
  return {Timeline,Step,update,plainLabel,plan,locate}
})()

window.CaseProgress={
  props:['flow','box'],
  setup(props){
    const details=Vue.ref(null)
    function jump(n){
      const menu=details.value
      menu.open=false
      if(window.JobProcess.locate(props.box,n))return
      // Future steps and old jobs without a card still have a description.
      menu.open=true
      menu.querySelectorAll('li button')[n-1].focus()
    }
    function dismiss(event){
      const menu=details.value
      if(menu?.open&&!menu.contains(event.target))menu.open=false
    }
    Vue.onMounted(()=>document.addEventListener('pointerdown',dismiss))
    Vue.onUnmounted(()=>document.removeEventListener('pointerdown',dismiss))
    return {jump,details}
  },
  template:`<nav class="case-progress" aria-label="用例生成进度">
    <div class="case-track">
      <button v-for="s in flow.steps" :key="s.n" type="button" :class="s.state"
        :aria-current="s.state==='current'?'step':null" :title="s.label+' · '+s.info"
        :aria-label="'第 '+s.n+' 步 · '+s.name+' · '+s.label" @click="jump(s.n)">
        <b>{{s.n}}</b><span>{{s.name}}</span>
      </button>
    </div>
    <div class="case-now" role="status">
      <strong>已完成 {{flow.done}} / {{flow.steps.length}} 步</strong>
      <span>第 {{flow.current}} 步 · {{flow.active.name}} · {{flow.active.caption}}</span>
    </div>
    <details ref="details" @keydown.esc.stop="details.open=false;details.querySelector('summary').focus()">
      <summary>查看全部步骤</summary>
      <ol>
        <li v-for="s in flow.steps" :key="s.n" :class="[s.state,{finished:s.state==='done'}]" :aria-current="s.state==='current'?'step':null">
          <button type="button" :class="s.state" @click="jump(s.n)">
            <strong>第 {{s.n}} 步 · {{s.name}}</strong><b>{{s.label}}</b>
            <span>{{s.info}}<template v-if="s.state==='current'&&s.info!==s.hint"> · {{s.hint}}</template></span>
          </button>
        </li>
      </ol>
    </details>
  </nav>`
}
