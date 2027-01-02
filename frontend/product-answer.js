// 首页讨论仅预览服务端脱敏的段落。产品知识答案与原文仍等最终校验。
window.ProductAnswer=(()=>{
  const {ref,reactive,computed,onBeforeUnmount,watch,nextTick}=Vue
  function start(q){
    return reactive({q,started:Date.now(),steps:[],pending:true,failed:false})
  }
  async function ask(api,turn,json,control,learning=false,home=false){
    turn.stop=()=>{turn.stopped=true;control.abort()}
    const path=home?'/api/home/assistant':'/api/platform/product'+(learning?'/learn':'')
    let idle,reader,timedOut=false
    const timeout=()=>{timedOut=true;control.abort()}
    const limit=setTimeout(timeout,130000)
    function alive(){clearTimeout(idle);idle=setTimeout(timeout,45000)}
    function finish(result,receipt){
      if(!result || !(home?'mode' in result:'answer' in result || 'text' in result))throw Error('未收到完整回答，请重新提问。')
      if(receipt)window.AiActivity.attach(result,receipt)
      if(control.signal.aborted)throw new DOMException("Stopped","AbortError")
      if(!home)Object.assign(turn,result)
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
          if(control.signal.aborted)throw new DOMException('Stopped','AbortError')
          if(home && ev.type==='delta')turn.preview=(turn.preview||'')+ev.text
          if(ev.type==='step'){
            const step={stage:ev.stage,label:ev.label,elapsed:ev.elapsed_ms}
            if(step.stage==='writing'&&turn.steps.at(-1)?.stage==='writing')turn.steps.pop()
            turn.steps.push(step)
          }
          if(ev.type==='error')throw Object.assign(Error(ev.message),{status:ev.status})
          if(ev.type==='done')return finish(ev.result,ev.receipt)
        }
      }
    }catch(e){
      turn.failed=true
      turn.preview=''
      turn.retryable=turn.stopped||timedOut||!e.status||e.status>=500
      if(timedOut)throw Error('等待超时，已保留原问题。')
      if(turn.stopped)throw Error('已停止生成，原问题已保留。')
      if(e instanceof SyntaxError || e instanceof TypeError)throw Error('连接中断，请重新提问。')
      throw e
    }finally{
      clearTimeout(idle)
      clearTimeout(limit)
      if(turn.failed&&!control.signal.aborted)control.abort()
      reader?.releaseLock()
      turn.stop=null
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
  // 禅道链接由服务端从本次授权的版本中提取。不能从需求编号或归档文件名推断地址。
  function zentaoLinks(s){
    if(s.summary_only || !Array.isArray(s.zentao_links))return []
    return s.zentao_links.filter(link=>{
      try{
        const u=new URL(link.url)
        return u.protocol==='https:' && !u.username && !u.password && !u.port &&
          (u.hostname.endsWith('.chandao.net') || u.hostname===link.host)
      }catch{return false}
    }).map(z=>({url:z.url,label:'禅道原链接'+(z.title?' · '+z.title.replace(/^禅道/,''):'')}))
  }
  const View={
    components:{ProductDocument:window.ProductDocument},
    props:['turn','api'],
    setup(p){
      const doc=ref(null),opened=ref(false),error=ref(''),reader=ref(null),now=ref(Date.now())
      const raw=ref(false)
      const expanded=ref(p.turn.pending)
      const last=computed(()=>p.turn.steps.at(-1)?.label||'正在连接服务')
      const elapsedText=ms=>ms<1000?(ms<1?'不到 1 毫秒':ms+' 毫秒'):(ms/1000).toFixed(1)+' 秒'
      const duration=computed(()=>elapsedText(p.turn.elapsed??Math.max(now.value-p.turn.started,p.turn.steps.at(-1)?.elapsed||0)))
      const rows=computed(()=>(p.turn.sources||[]).map(s=>({...s,external:external(s),links:zentaoLinks(s)})))
      const excerpts=[]
      const sources=computed(()=>{
        const cited=new Set([...String(p.turn.answer||'').matchAll(/\[(\d+)\]/g)].map(m=>Number(m[1])))
        return rows.value.map((s,i)=>({
          index:i,title:'['+(i+1)+'] '+s.title,revision:s.revision,location:s.location,
          kind:s.id?.startsWith?.('br:')?'rule':s.knowledge_type==='PRD'?'prd':'knowledge',
          usage:p.turn.mode!=='model'?'match':cited.has(i+1)?'cite':'context'
        }))
      })
      function locateSource(s){
        const el=excerpts[s.index]
        if(!el)return
        el.open=true
        el.querySelector('summary')?.focus({preventScroll:true})
        el.scrollIntoView({block:'nearest'})
      }
      let clock,request
      watch(()=>p.turn.pending,running=>{
        clearInterval(clock)
        if(running)clock=setInterval(()=>{now.value=Date.now()},1000)
      },{immediate:true})
      function close(){
        request?.abort()
        doc.value?.media.close()
        doc.value=null
        opened.value=false
      }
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
          raw.value=false
          const line=Math.max(1,Math.min(data.body_text.split('\n').length,Number(data.line)||1))
          const media=window.ProductMedia.open(p.api,s.local_url,data.images)
          doc.value={...data,line,links:zentaoLinks(data),media}
          await nextTick()
          locate()
        }catch(e){if(!ctl.signal.aborted)error.value=e.message||'本地资料暂时不可用，请重新提问。'}
      }
      function locate(){
        const target=reader.value?.querySelector('.pq-hit')
        if(!target)return
        const cell=target.querySelector('.pq-cell-hit')
        const block=target.offsetHeight>reader.value.clientHeight?'start':'center'
        const anchor=cell||target
        anchor.scrollIntoView({block,inline:cell?'center':'nearest'})
      }
      watch(raw,()=>nextTick(locate))
      return {doc,opened,reader,raw,error,expanded,last,duration,now,elapsedText,rows,read,close,locate,sources,excerpts,locateSource}
    },
    template:`
      <details v-if="turn.pending||turn.steps.length||turn.failed||sources.length" :open="turn.pending" @toggle="expanded=$event.target.open" class="pq-progress" :class="{running:turn.pending}">
        <summary><span>{{turn.pending?(expanded?'正在处理':last):turn.failed?'处理未完成':'处理过程'}}</span>
          <small><template v-if="turn.steps.length">{{turn.steps.length}} 步 · </template>{{duration}}<template v-if="sources.length"> · {{sources.length}} 项来源</template></small>
        </summary>
        <ol v-if="turn.steps.length">
          <li v-for="(s,i) in turn.steps" :key="i"><span>{{s.label}}</span><small>{{elapsedText(s.elapsed)}}</small></li>
        </ol>
        <small v-else-if="turn.pending">已提交问题，等待服务响应</small>
        <ai-sources v-if="sources.length" :sources="sources" :locate="locateSource"></ai-sources>
        <ai-receipt v-if="expanded" :result="turn"></ai-receipt>
      </details>
      <div v-if="turn.pending" class="hc-live">
        <span v-if="now-turn.started>=10000">{{now-turn.started>=30000?'可继续等待，或停止后重试。':'仍在处理中，无需重复提交。'}}</span>
        <button type="button" v-if="turn.stop" @click="turn.stop()">停止生成</button>
      </div>
      <div v-if="turn.pending && turn.preview" class="hc-live-text" aria-live="off">{{turn.preview}}</div>
      <template v-if="!turn.pending&&!turn.failed">
        <div class="ap-answer pq-preview"><product-document :text="turn.answer||turn.text||''"></product-document></div>
        <ai-receipt v-if="!turn.steps.length&&!sources.length" :result="turn"></ai-receipt>
        <small v-if="turn.mode==='model'">AI 归纳，请核对引用原文</small>
        <details v-for="(s,j) in rows" :key="s.id" :ref="el=>excerpts[j]=el" :open="j===0 && turn.mode==='extract'" class="pq-source">
          <summary>[{{j+1}}] {{s.title}} · {{[s.project,s.product,s.module,s.version,s.environment].filter(Boolean).join(' / ') || '通用'}} · R{{s.revision}}</summary>
          <small v-if="s.summary_only">仅可查看已授权摘要</small>
          <div v-else class="pq-links">
            <button v-if="s.local_url" type="button" @click="read(s)">查看本地原文<span v-if="s.location"> · {{s.location}}</span></button>
            <span v-else>{{s.location}}</span>
            <a v-for="z in s.links" :key="z.url" :href="z.url" :title="z.url" target="_blank" rel="noopener noreferrer">{{z.label}} ↗</a>
            <a v-if="s.external" :href="s.external.url" target="_blank" rel="noopener noreferrer">{{s.external.label}} ↗</a>
          </div>
          <div class="ap-answer pq-preview"><product-document :text="s.text||''"></product-document></div>
        </details>
      </template>
      <el-dialog v-if="opened" :model-value="true" :title="doc?.title || '本地原文'" width="min(94vw,1140px)"
        class="pq-local" append-to-body align-center @opened="locate" @close="close">
        <div v-if="doc">
          <header>
            <b>{{doc.storage}} · R{{doc.revision}}</b><span>{{doc.location}}</span>
            <div class="pq-controls">
              <div role="group" aria-label="文档视图">
                <button type="button" :aria-pressed="!raw" @click="raw=false">排版预览</button>
                <button type="button" :aria-pressed="raw" @click="raw=true">原文</button>
              </div>
              <button type="button" @click="locate">定位引用</button>
            </div>
          </header>
          <div v-if="doc.links.length" class="pq-links">
            <a v-for="z in doc.links" :key="z.url" :href="z.url" :title="z.url" target="_blank" rel="noopener noreferrer">{{z.label}} ↗</a>
          </div>
          <div class="pq-text pq-preview" ref="reader" tabindex="0" aria-label="文档内容">
            <product-document :text="doc.body_text" :line="doc.line" :raw="raw" :media="doc.media"></product-document>
          </div>
        </div>
        <p v-else-if="error" role="alert">{{error}}</p>
        <p v-else role="status">正在读取本地原文…</p>
      </el-dialog>`
  }
  return {start,ask,View}
})()
