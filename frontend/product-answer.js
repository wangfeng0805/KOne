// 两处问答使用同一事件流。只展示服务端发布的进度，原文和答案在最终校验通过后才出现。
window.ProductAnswer=(()=>{
  const {ref,reactive,computed,onBeforeUnmount,watch,nextTick}=Vue
  function start(q){
    return reactive({q,started:Date.now(),steps:[],pending:true,failed:false})
  }
  async function ask(api,turn,json,control,learning=false){
    const path='/api/platform/product'+(learning?'/learn':'')
    let idle,reader,timedOut=false
    const timeout=()=>{timedOut=true;control.abort()}
    const limit=setTimeout(timeout,300000)
    function alive(){clearTimeout(idle);idle=setTimeout(timeout,45000)}
    function finish(result,receipt){
      if(!result || !('answer' in result || 'text' in result))throw Error('未收到完整回答，请重新提问。')
      if(receipt)window.AiActivity.attach(result,receipt)
      Object.assign(turn,result)
      return result
    }
    alive()
    try{
      const response=await api(path,{method:'POST',headers:{Accept:'text/event-stream'},json,signal:control.signal,quiet:true})
      // 兼容尚未升级的服务端。不能因为断流而自动重复调用模型。
      if(!response?.body?.getReader)return finish(response)
      reader=response.body.getReader()
      const decoder=new TextDecoder()
      let buffer=''
      while(true){
        const {value,done}=await reader.read()
        if(done)throw Error('连接中断，请重新提问。')
        alive()
        buffer+=decoder.decode(value,{stream:true})
        const frames=buffer.split(/\r?\n\r?\n/)
        buffer=frames.pop()
        for(const frame of frames){
          if(!frame.startsWith('data:'))continue
          const ev=JSON.parse(frame.slice(5))
          if(ev.type==='step')turn.steps.push({label:ev.label,elapsed:ev.elapsed_ms})
          if(ev.type==='error')throw Object.assign(Error(ev.message),{status:ev.status})
          if(ev.type==='done')return finish(ev.result,ev.receipt)
        }
      }
    }catch(e){
      turn.failed=true
      if(timedOut)throw Error('问答等待超时，请重新提问。')
      if(e instanceof SyntaxError || e instanceof TypeError)throw Error('连接中断，请重新提问。')
      throw e
    }finally{
      clearTimeout(idle)
      clearTimeout(limit)
      reader?.releaseLock()
      turn.elapsed=Date.now()-turn.started
      turn.pending=false
    }
  }
  function external(s){
    if(s.summary_only)return null
    try{
      const u=new URL(s.reference_url??s.url)
      if(u.protocol!=='https:' || u.username || u.password || /^\/(archive\/doc|feature-spec)\//i.test(u.pathname))return null
      const host=u.hostname
      if(/(^|\.)yuque\.com$/i.test(host))return {url:u.href,label:'语雀参考'}
      if(/(^|\.)(feishu\.cn|larksuite\.com)$/i.test(host))return {url:u.href,label:'飞书参考'}
    }catch{/* 无真实原址的归档只在站内阅读。 */}
    return null
  }
  const View={
    props:['turn','api'],
    setup(p){
      const doc=ref(null),opened=ref(false),error=ref(''),mark=ref(null),now=ref(Date.now())
      const expanded=ref(p.turn.pending)
      const last=computed(()=>p.turn.steps.at(-1)?.label||'正在连接知识库')
      const elapsedText=ms=>ms<1000?(ms<1?'不到 1 毫秒':ms+' 毫秒'):(ms/1000).toFixed(1)+' 秒'
      const duration=computed(()=>elapsedText(p.turn.elapsed??Math.max(now.value-p.turn.started,p.turn.steps.at(-1)?.elapsed||0)))
      const rows=computed(()=>(p.turn.sources||[]).map(s=>({...s,external:external(s)})))
      let clock,request
      watch(()=>p.turn.pending,running=>{
        clearInterval(clock)
        if(running)clock=setInterval(()=>{now.value=Date.now()},1000)
      },{immediate:true})
      function close(){request?.abort();doc.value=null;opened.value=false}
      onBeforeUnmount(()=>{clearInterval(clock);close()})
      async function read(s){
        if(!/^\/api\/enterprise\/product-citations\/ek:[0-9]+:[0-9]+:[0-9]+(?:\?learn=true)?$/.test(s.local_url))return
        close()
        opened.value=true
        error.value=''
        const ctl=request=new AbortController()
        try{
          const data=await p.api(s.local_url,{signal:ctl.signal,quiet:true,cache:'no-store'})
          if(ctl.signal.aborted)return
          const lines=data.body_text.split('\n')
          const i=Math.max(0,Math.min(lines.length-1,data.line-1))
          // 只渲染文字，避免加载文档内的外部 URL，长文也只需三个文本节点。
          doc.value={...data,before:lines.slice(0,i).join('\n'),hit:lines[i],after:lines.slice(i+1).join('\n')}
          await nextTick()
          locate()
        }catch(e){if(!ctl.signal.aborted)error.value=e.message||'本地资料暂时不可用，请重新提问。'}
      }
      function locate(){mark.value?.scrollIntoView({block:'center'})}
      return {doc,opened,mark,error,expanded,last,duration,elapsedText,rows,read,close,locate}
    },
    template:`
      <details v-if="turn.pending||turn.steps.length||turn.failed" :open="turn.pending" @toggle="expanded=$event.target.open" class="pq-progress" :class="{running:turn.pending}">
        <summary><span>{{turn.pending?(expanded?'正在处理':last):turn.failed?'处理未完成':'处理过程'}}</span>
          <small><template v-if="turn.steps.length">{{turn.steps.length}} 步 · </template>{{duration}}</small>
        </summary>
        <ol v-if="turn.steps.length">
          <li v-for="(s,i) in turn.steps" :key="i"><span>{{s.label}}</span><small>{{elapsedText(s.elapsed)}}</small></li>
        </ol>
        <small v-else-if="turn.pending">已提交问题，等待服务响应</small>
        <ai-receipt :result="turn"></ai-receipt>
      </details>
      <template v-if="!turn.pending&&!turn.failed">
        <div class="ap-answer">{{turn.answer||turn.text}}</div>
        <ai-receipt v-if="!turn.steps.length" :result="turn"></ai-receipt>
        <small v-if="turn.mode==='model'">AI 归纳，请核对引用原文</small>
        <details v-for="(s,j) in rows" :key="s.id" :open="j===0 && turn.mode==='extract'" class="pq-source">
          <summary>[{{j+1}}] {{s.title}} · {{[s.project,s.product,s.module,s.version,s.environment].filter(Boolean).join(' / ') || '通用'}} · R{{s.revision}}</summary>
          <small v-if="s.summary_only">仅可查看已授权摘要</small>
          <div v-else class="pq-links">
            <button v-if="s.local_url" type="button" @click="read(s)">查看本地原文<span v-if="s.location"> · {{s.location}}</span></button>
            <span v-else>{{s.location}}</span>
            <a v-if="s.external" :href="s.external.url" target="_blank" rel="noopener noreferrer">{{s.external.label}} ↗</a>
          </div>
          <div class="ap-answer">{{s.text}}</div>
        </details>
      </template>
      <el-dialog v-if="opened" :model-value="true" :title="doc?.title || '本地原文'" width="min(94vw,850px)"
        class="pq-local" append-to-body align-center @opened="locate" @close="close">
        <div v-if="doc">
          <header><b>{{doc.storage}} · R{{doc.revision}}</b> {{doc.location}} <button type="button" @click="locate">定位引用</button></header>
          <div class="pq-text"><div v-if="doc.before">{{doc.before}}</div><mark ref="mark">{{doc.hit}}</mark><div>{{doc.after}}</div></div>
        </div>
        <p v-else-if="error" role="alert">{{error}}</p>
        <p v-else role="status">正在读取本地原文…</p>
      </el-dialog>`
  }
  return {start,ask,View}
})()
