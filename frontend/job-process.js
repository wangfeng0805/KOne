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
  function tally(attempts){
    const counts = attempts.flatMap(e=>[e.input_tokens,e.output_tokens])
    const values = counts.filter(number)
    if(!values.length)return attempts.some(e=>e.status==='running')?'Token 待返回':'Token 未提供'
    const sum=values.reduce((a,b)=>a+b,0)
    return sum.toLocaleString('zh-CN')+' Token'+(values.length<counts.length?'（部分）':'')
  }
  function update(m,event){
    if(!event?.id||!event.label||!Object.hasOwn(states,event.status))return
    const entries=m.process
    const index=entries.findIndex(x=>x.id===event.id)
    if(index<0)entries.push(event)
    else entries[index]=event
  }
  const Timeline={
    props:{message:{type:Object,required:true}},
    setup(props){
      const m=computed(()=>props.message)
      const live=computed(()=>!!m.value.loading)
      const expanded=ref(live.value)
      const onlySources=ref(false)
      const now=ref(Date.now())
      const list=ref(null)
      const items=computed(()=>{
        if(m.value.process?.length)return m.value.process
        const labels=m.value.steps||[]
        return labels.map((label,i)=>({id:i,label,status:i===labels.length-1&&live.value?'running':'legacy'}))
      })
      const calls=computed(()=>items.value.filter(e=>e.kind==='model'))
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
        if(live.value)return last.value?(expanded.value?'进行中':last.value.label):'正在连接'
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
      return {businessTitle,expanded,items,live,calls,hasAttempt,sourceCount,canFilter,sourced,onlySources,
        state,phase,list,status,elapsed,totalTime,tally,number,omitted}
    },
    template:
    `<section class="jp-timeline" :class="'jp-'+state">
      <button type="button" class="jp-toggle" :aria-expanded="expanded" @click="expanded=!expanded">
        <i aria-hidden="true" class="jp-chevron"></i>
        <span class="jp-title"><i class="jp-indicator" aria-hidden="true"></i>AI 处理过程 · {{businessTitle}}</span>
        <span class="jp-phase" role="status">{{phase}}</span>
        <span class="jp-metrics">
          <span v-if="items.length">{{omitted?'仅显示最近记录':items.length+' 条记录'}}</span>
          <template v-if="calls.length">
            <span>{{omitted?'已显示 ':''}}{{calls.length}} 次模型调用</span>
            <span>{{tally(calls)}}</span>
          </template>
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
            <small v-if="e.detail">{{e.detail}}</small>
            <small v-if="e.kind==='model'" class="jp-model">
              <span v-if="e.route||e.model">{{[e.route,e.model].filter(Boolean).join(' · ')}}</span>
              <span v-if="!hasAttempt(e)&&number(e.references)&&e.references>0">登记引用 {{e.references}} 项 · 未登记明细</span>
              <span v-if="e.status!=='running'">输入 {{number(e.input_tokens)?e.input_tokens:'未提供'}} · 输出 {{number(e.output_tokens)?e.output_tokens:'未提供'}} Token</span>
            </small>
            <ai-related v-if="hasAttempt(e)" :event="e"/>
            <ai-sources v-if="e.sources?.length" :sources="e.sources" :total="e.source_count"/>
          </li>
        </ol>
        <p v-else>{{live?'正在等待首条进度信息…':'本次未收到步骤记录，请查看下方消息。'}}</p>
      </div>
    </section>`
  }
  return {Timeline,update}
})()

// A request can finish while the job still needs a human decision.
window.CaseProgress = {
  props:['status','coverage','messages'],
  setup(props){
    const steps=[
      ['读取需求','输入禅道编号或提供需求资料，读取正文和关联任务。'],
      ['确认资料','勾选相关任务，按需补充文档或截图，启动需求分析。'],
      ['分析与确认','核对产品归属、版本和业务规则，回答待澄清问题。'],
      ['提取测试点','检查分段原文，继续分析剩余资料或说明跳过原因。'],
      ['审核范围','核对复用和新增项，处理待确认问题，勾选后确认生成。'],
      ['生成用例','按确认范围生成草稿并自检，完成后人工审核入库。']
    ]
    const current=Vue.computed(()=>{
      const c=props.coverage
      const status=props.status
      const pending=c && c.cursor<c.total_parts
      const states={reading:0,tasks:1,analysis:2,decision:2,coverage:pending?3:4,generating:5,reviewing:5,partial:5,drafts:6,completed:6}
      if(['failed','interrupted','queued','analysis'].includes(status)){
        if(c)return c._submitted?5:pending?3:4
        const cards=props.messages.flatMap(m=>m.cards||[])
        const decision=cards.findLast(v=>v.type==='decision_card')
        if(decision)return decision._submitted?3:2
        if(status!=='analysis')return cards.some(v=>v.type==='zentao_story')?2:0
      }
      return states[status]??0
    })
    const note=Vue.computed(()=>({failed:'失败，请重试',interrupted:'已中断',queued:'排队中',partial:'部分完成，请检查剩余项',reviewing:'自检中',drafts:'草稿待审核',completed:'已完成'}[props.status] ||
      (current.value===3 && props.coverage ? '已处理 '+props.coverage.cursor+'/'+props.coverage.total_parts+' 段' : '')))
    return {steps,current,note}
  },
  template:`<details class="case-progress">
    <summary><strong>用例生成 · 已完成 {{current}} / {{steps.length}} 步</strong>
      {{steps[current]?.[0] || '用例已生成'}} {{note}} <span>查看全部步骤</span>
    </summary>
    <ol><li v-for="([name,desc],i) in steps" :key="name" :class="{finished:i<current}" :aria-current="current===i?'step':null">
      <b>{{i<current?'✓ 已完成':i===current?'当前':'待处理'}} · {{name}}</b> {{desc}}
    </li></ol>
  </details>`
}
