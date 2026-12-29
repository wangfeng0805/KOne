// Server-observed metadata only. A Symbol survives local object spreads but is
// never echoed in a JSON request, exported as business data, or saved in chat.
window.AiActivity = (() => {
  const {ref, computed, onBeforeUnmount, watch} = Vue
  const key = Symbol('ai-activity')
  function attach(body, header) {
    if(!header || !body || typeof body!=='object') return
    try {
      const data = JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(header), c=>c.charCodeAt(0))))
      if(data.events?.length && data.total>=data.events.length) body[key]=data
    } catch { /* A missing or damaged summary must never discard the answer. */ }
  }
  function duration(ms) {
    if(!Number.isFinite(ms)) return '耗时未上报'
    if(ms<1000) return ms+' 毫秒'
    if(ms<60000) return (ms/1000).toFixed(1)+' 秒'
    return Math.floor(ms/60000)+' 分 '+Math.floor(ms%60000/1000)+' 秒'
  }
  function usage(n) {
    return Number.isFinite(n) ? n.toLocaleString('zh-CN') : '未上报'
  }
  const stamp = new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false})
  const Receipt = {
    props:['result'],
    setup(p){return {data:computed(()=>p.result?.[key]),duration,usage}},
    template:`
      <details v-if="data" class="aia-receipt">
        <summary>AI 处理过程 · {{data.total}} 次模型调用</summary>
        <p v-if="data.total>data.events.length">仅列出最后 {{data.events.length}} 次，可在顶部「AI 处理过程」查看更早记录。</p>
        <ol>
          <li v-for="(e,i) in data.events" :key="i">
            <b>{{e.label}}</b> · {{e.route}} · {{e.model}} · {{e.status==='ok'?'成功':'失败'}} · {{duration(e.elapsed_ms)}}
            <span v-if="e.references"> · 关联资料 {{e.references}} 项</span>
            <div>Token　输入 {{usage(e.input_tokens)}}　输出 {{usage(e.output_tokens)}}</div>
          </li>
        </ol>
      </details>`
  }
  const Drawer = {
    props:['api'],
    setup(p){
      const open=ref(false), failed=ref(false), loading=ref(false), error=ref('')
      const recent=ref([]), active=ref([]), older=ref([]), next=ref(null)
      const rows=computed(()=>{
        const seen=new Set()
        return [...(failed.value?[]:active.value), ...recent.value, ...older.value].filter(r=>{
          if(seen.has(r.id))return false
          seen.add(r.id)
          return true
        })
      })
      let timer, request
      function stop(){
        clearTimeout(timer)
        request?.abort()
        request=null
        loading.value=false
      }
      async function load(more=false, auto=false){
        if(!open.value || (more && !next.value))return
        stop()
        if(!auto)loading.value=true
        const control=request=new AbortController()
        const query=new URLSearchParams({failed:failed.value})
        if(more)query.set('before',next.value)
        try{
          const response=await p.api('/api/platform/my-activity?'+query,{quiet:true,cache:'no-store',signal:control.signal})
          if(control.signal.aborted)return
          error.value=''
          if(more)older.value.push(...response.items)
          else {
            active.value=response.running
            recent.value=[...response.finishing,...response.items].sort((a,b)=>b.created_at.localeCompare(a.created_at))
            if(!auto)older.value=[]
          }
          next.value=response.next
        }catch(e){
          if(!control.signal.aborted)error.value='暂时无法读取调用记录，请刷新重试。'
        }finally{
          if(request===control){
            loading.value=false
            request=null
            if(open.value && !older.value.length && !error.value)timer=setTimeout(()=>load(false,true),3000)
          }
        }
      }
      function clear(){
        stop()
        recent.value=[];active.value=[];older.value=[];next.value=null;error.value=''
      }
      watch([open,failed],()=>{
        clear()
        if(open.value)load()
      })
      onBeforeUnmount(stop)
      return {open,loading,error,failed,rows,next,older,active,load,duration,usage,show(){failed.value=false;open.value=true},
        stamp:s=>stamp.format(new Date(s)),
        status:{running:'进行中',ok:'成功',error:'失败'}}
    },
    template:`
      <button type="button" title="AI 处理过程" aria-label="AI 处理过程" aria-haspopup="dialog" class="aia-trigger" @click="failed=false;open=true">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
          <path d="M2 12h5l3-9 4 18 3-9h5"/>
        </svg>
        <span>AI 处理过程</span>
      </button>
      <el-drawer v-model="open" class="aia-drawer" size="min(480px,100vw)" title="我的 AI 调用" append-to-body destroy-on-close>
        <p class="aia-intro">仅显示当前账号的调用。失败、重试和切换模型分别计次。查看记录不消耗 Token。</p>
        <div class="aia-controls">
          <button :aria-pressed="!failed" @click="failed=false">全部</button>
          <button :aria-pressed="failed" @click="failed=true">失败</button>
          <button class="aia-refresh" :disabled="loading" @click="load()">{{older.length?'返回最新':'刷新'}}</button>
        </div>
        <div class="aia-meta" role="status" v-if="!error">
          {{loading?'读取记录中…':older.length?'浏览历史时暂停自动刷新':'自动刷新 · '+active.length+' 次调用进行中'}}
        </div>
        <p role="alert" class="aia-problem" v-if="error">{{error}}</p>
        <div class="aia-feed">
          <ol>
            <li v-for="r in rows" :key="r.id" class="aia-item" :class="'aia-'+r.status">
              <div class="aia-heading"><b>{{r.label}}</b><span>{{status[r.status]}}</span></div>
              <div class="aia-when"><time :datetime="r.created_at">{{stamp(r.created_at)}}</time><span v-if="r.status!=='running'"> · {{duration(r.elapsed_ms)}}</span></div>
              <div class="aia-model">{{r.route}} · {{r.model}}<span v-if="r.references"> · 关联资料 {{r.references}} 项</span></div>
              <div class="aia-usage" v-if="r.status!=='running'">Token　输入 {{usage(r.input_tokens)}}　输出 {{usage(r.output_tokens)}}</div>
            </li>
          </ol>
          <p v-if="!rows.length&&!loading&&!error" class="aia-empty">{{failed?'暂无失败记录':'暂无模型调用记录'}}<br/>本地规则处理不会产生模型调用。</p>
          <button class="aia-more" v-if="next" @click="load(true)" :disabled="loading">加载更早记录</button>
        </div>
      </el-drawer>`
  }
  return {attach,Drawer,Receipt,receiptOf:body=>body?.[key] ? {[key]:body[key]} : null}
})()
