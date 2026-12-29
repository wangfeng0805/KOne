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
      const now=ref(Date.now())
      const list=ref(null)
      const items=computed(()=>{
        if(m.value.process?.length)return m.value.process
        const labels=m.value.steps||[]
        return labels.map((label,i)=>({id:i,label,status:i===labels.length-1&&live.value?'running':'legacy'}))
      })
      const calls=computed(()=>items.value.filter(e=>e.kind==='model'))
      const last=computed(()=>items.value.at(-1))
      const omitted=computed(()=>items.value.some(e=>e.omitted))
      const state=computed(()=>{
        if(live.value)return 'running'
        if(m.value.processState)return m.value.processState
        return last.value?.status==='stopped'?'stopped':last.value?.status==='error'?'error':last.value?.status==='warning'?'warning':'ok'
      })
      const phase=computed(()=>{
        if(live.value)return last.value?(expanded.value?'进行中':last.value.label):'正在连接'
        return {ok:'已结束',error:'处理失败',warning:'请核对',interrupted:'连接中断',stopped:'已中断',queued:'已排队'}[state.value]
      })
      const totalTime=computed(()=>{
        if(live.value&&m.value.startedAt)return now.value-m.value.startedAt<1000?'不足 1 秒':elapsed(now.value-m.value.startedAt)
        const results=items.value.filter(e=>e.kind==='result'&&number(e.elapsed_ms))
        if(results.length&&!omitted.value)return elapsed(results.reduce((a,e)=>a+e.elapsed_ms,0))
        return number(m.value.duration)?elapsed(m.value.duration):''
      })
      const status=e=>e.status==='running'&&!live.value?'未收到结果':states[e.status]
      watch(m,()=>{expanded.value=live.value})
      watch(live,running=>{expanded.value=running})
      watch(()=>live.value&&m.value.startedAt,(active,_,cleanup)=>{
        if(!active)return
        now.value=Date.now()
        const timer=setInterval(()=>now.value=Date.now(),1000)
        cleanup(()=>clearInterval(timer))
      },{immediate:true})
      // Follow the newest event while the reader is at the bottom. Do not interrupt scrolling up.
      watch([items,()=>items.value.length,last,expanded],()=>{
        if(!expanded.value)return
        const el=list.value
        if(!el&&!live.value)return
        if(el&&el.scrollHeight-el.clientHeight-el.scrollTop>36)return
        nextTick(()=>{if(list.value)list.value.scrollTop=list.value.scrollHeight})
      },{immediate:true})
      return {expanded,items,live,calls,state,phase,list,status,elapsed,totalTime,tally,number,omitted}
    },
    template:
    `<section class="jp-timeline" :class="'jp-'+state">
      <button type="button" class="jp-toggle" :aria-expanded="expanded" @click="expanded=!expanded">
        <i aria-hidden="true" class="jp-chevron"></i>
        <span class="jp-title"><i class="jp-indicator" aria-hidden="true"></i>AI 处理过程</span>
        <span class="jp-phase" role="status">{{phase}}</span>
        <span class="jp-metrics">
          <span v-if="items.length">{{omitted?'仅显示最近记录':items.length+' 条记录'}}</span>
          <template v-if="calls.length">
            <span>{{omitted?'已显示 ':''}}{{calls.length}} 次模型调用</span>
            <span>{{tally(calls)}}</span>
          </template>
          <span v-if="totalTime">{{totalTime}}</span>
        </span>
      </button>
      <div v-if="expanded" class="jp-body">
        <ol v-if="items.length" ref="list" aria-label="处理步骤" tabindex="0">
          <li v-for="e in items" :key="e.id" :class="'jp-'+(e.status==='running'&&!live?'legacy':e.status)">
            <span class="jp-label">{{e.label}}</span>
            <span class="jp-state">{{status(e)}}<span v-if="number(e.elapsed_ms)"> · {{elapsed(e.elapsed_ms)}}</span></span>
            <small v-if="e.detail">{{e.detail}}</small>
            <small v-if="e.kind==='model'" class="jp-model">
              <span v-if="e.route||e.model">{{[e.route,e.model].filter(Boolean).join(' · ')}}</span>
              <span v-if="number(e.references)&&e.references>0">引用 {{e.references}} 项</span>
              <span v-if="e.status!=='running'">输入 {{number(e.input_tokens)?e.input_tokens:'未提供'}} · 输出 {{number(e.output_tokens)?e.output_tokens:'未提供'}} Token</span>
            </small>
          </li>
        </ol>
        <p v-else>{{live?'正在等待首条进度信息…':'本次未收到步骤记录，请查看下方消息。'}}</p>
      </div>
    </section>`
  }
  return {Timeline,update}
})()
