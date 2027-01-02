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
  // Keep the same vocabulary for task events, answers and model calls. Only
  // render public fields, never URLs, markdown or arbitrary event payloads.
  const kinds={document:'文档',prd:'PRD',story:'需求',knowledge:'知识库',case:'用例',rule:'规则',archive:'归档',guide:'手册'}
  const uses={read:'已读取',match:'检索命中',context:'生成参考',cite:'已引用',reuse:'已复用'}
  const Sources={
    props:['sources','total','locate'],
    setup(p){
      const access=Vue.inject('activityAccess',null)
      const more=ref(false), selected=ref(null), preview=ref(null), message=ref('')
      const groups=computed(()=>{
        const map=new Map()
        for(const s of p.sources||[]){
          if(typeof s?.title!=='string' || !s.title.trim())continue
          const label=Object.hasOwn(uses,s.usage)?uses[s.usage]:'关联资料'
          if(!map.has(label))map.set(label,[])
          map.get(label).push(s)
        }
        return [...map]
      })
      const hidden=computed(()=>groups.value.reduce((n,[,rows])=>n+Math.max(0,rows.length-4),0))
      function name(s){
        const id=['case','story'].includes(s.kind)&&Number.isSafeInteger(s.id)?' #'+s.id:''
        const revision=s.revision?' · R'+s.revision:''
        const kind=Object.hasOwn(kinds,s.kind)?kinds[s.kind]:'资料'
        const label=s.kind==='story'&&s.title.includes('需求')?'':kind+id+' '
        return label+s.title+revision+(s.location?' · '+s.location:'')
      }
      const canView=s=>!!p.locate || (access?.canQA.value && s.kind==='case' &&
        Number.isSafeInteger(s.id) && s.id>0 && Number.isSafeInteger(s.revision) && s.revision>0)
      const box=ref(null)
      let request
      function close(){
        request?.abort()
        selected.value=null
        preview.value=null
        message.value=''
      }
      // Polling recreates every row. Retain a preview only while the same
      // authorized case and revision still appear in this step.
      watch(()=>p.sources,rows=>{
        if(!selected.value)return
        const current=rows?.find(s=>s.kind==='case' && s.id===selected.value.id &&
          s.revision===selected.value.revision && s.title===selected.value.title && s.usage===selected.value.usage)
        if(current)selected.value=current
        else close()
      })
      if(access)watch([access.canQA,access.libraryId],close)
      watch([()=>selected.value?.id,preview,message],()=>box.value?.[0]?.scrollIntoView({block:'nearest'}),{flush:'post'})
      onBeforeUnmount(close)
      async function view(s){
        if(p.locate)return p.locate(s)
        const previous=selected.value
        close()
        if(previous===s || !canView(s))return
        selected.value=s
        const ctl=request=new AbortController()
        const opts={quiet:true,cache:'no-store',signal:ctl.signal}
        const path='/api/cases/'+s.id
        try{
          // A changed revision, status or library invalidates the task's reference.
          const item=await access.api(path,opts)
          if(ctl.signal.aborted)return
          if(item?.id===s.id && item.revision===s.revision && item.library_id===access.libraryId.value
              && ['active','draft','investigate'].includes(item.status))preview.value=item
          else message.value='暂时无法查看此用例，请核对当前权限和版本。'
        }catch{
          if(!ctl.signal.aborted)message.value='暂时无法查看此用例，请核对当前权限和版本。'
        }
      }
      return {groups,more,hidden,name,canView,view,close,selected,preview,message,box}
    },
    template:`
      <div v-if="groups.length" class="aia-sources">
        <div v-for="[label,rows] in groups" :key="label" class="aia-source-group">
          <span class="aia-purpose">{{label}} · {{rows.length}} 项</span>
          <div class="aia-chips">
            <template v-for="(s,i) in (more?rows:rows.slice(0,4))" :key="i">
              <button v-if="canView(s)" type="button" class="aia-chip" :aria-expanded="locate?null:selected===s" @click="view(s)">
                {{name(s)}} <span aria-hidden="true">{{locate?'↓':selected===s?'−':'＋'}}</span>
              </button>
              <span v-else class="aia-chip">{{name(s)}}</span>
            </template>
          </div>
          <div ref="box" v-if="selected&&rows.includes(selected)" class="aia-preview">
            <button type="button" class="aia-link" @click="close">关闭预览</button>
            <b>用例 #{{selected.id}} · R{{selected.revision}}</b>
            <template v-if="preview">
              <div>{{preview.title}}</div>
              <div v-if="preview.precondition">前置条件　{{preview.precondition}}</div>
              <div v-for="(row,i) in preview.steps" :key="i" class="aia-case-step">
                {{i+1}}. {{row.step}} <span v-if="row.expected">{{row.expected}}</span>
              </div>
            </template>
            <div v-else role="status">{{message||'正在读取用例…'}}</div>
          </div>
        </div>
        <button v-if="hidden" type="button" class="aia-link" :aria-expanded="more" @click="close();more=!more">{{more?'收起更多':'再显示 '+hidden+' 项'}}</button>
        <span v-if="total>sources.length">另有 {{total-sources.length}} 项未列出</span>
      </div>`
  }
  // A receipt is not a lasting grant. Resolve on demand and clear on close.
  const Related={
    props:['event'],
    components:{Sources},
    setup(p){
      const api=Vue.inject('activityAccess',null)?.api
      const open=ref(false),data=ref(null),failed=ref(false)
      const enabled=computed(()=>!!api && /^[a-z0-9_-]{1,32}$/i.test(p.event.id||''))
      let request
      function clear(){
        request?.abort()
        open.value=false
        data.value=null
        failed.value=false
      }
      async function load(){
        clear()
        if(!enabled.value)return
        open.value=true
        const ctl=request=new AbortController()
        try{
          const response=await api('/api/platform/my-activity/'+p.event.id+'/sources',{quiet:true,cache:'no-store',signal:ctl.signal})
          if(!ctl.signal.aborted)data.value=response
        }catch{
          if(!ctl.signal.aborted)failed.value=true
        }
      }
      watch(()=>p.event.id,clear)
      onBeforeUnmount(clear)
      return {enabled,open,failed,data,load,clear}
    },
    template:`
      <div class="aia-related">
        <span v-if="!event.references">本次调用未登记关联资料</span>
        <span v-else-if="!enabled">关联资料 {{event.references}} 项 · 未登记明细</span>
        <template v-else>
          <button type="button" class="aia-link" :aria-expanded="open" @click="open?clear():load()">
            关联资料 {{event.references}} 项 <span aria-hidden="true">{{open?'▴':'▾'}}</span>
          </button>
          <div v-if="open">
            <div v-if="failed" role="alert">暂时无法读取资料。<button type="button" class="aia-link" @click="load">重试</button></div>
            <div v-else-if="!data" role="status">正在核对资料权限…</div>
            <template v-else>
              <sources :sources="data.sources"/>
              <span v-if="data.unavailable">{{data.unavailable}} 项资料暂不可查看</span>
              <span v-else-if="!data.sources?.length">未登记资料明细</span>
            </template>
          </div>
        </template>
      </div>`
  }
  const Receipt = {
    props:['result','progress','sources','locate','excerpts','archives'],
    components:{Related,Sources},
    setup(p){
      const data=computed(()=>p.result?.[key])
      const open=ref(false)
      const entries=computed(()=>{
        if(p.excerpts)return p.excerpts.map((title,i)=>({kind:'document',title:'['+(i+1)+'] '+title,
          usage:p.result.answer?.includes('['+(i+1)+']')?'cite':'context'}))
        if(p.archives){
          const rows=p.archives.map(s=>({kind:'archive',title:'[文档'+s.index+'] '+s.title,
            usage:'context',location:[s.doc_updated_at?.slice(0,10),s.status_label].filter(Boolean).join(' · ')}))
          if(p.result?.prior_prd)rows.push(p.result.prior_prd)
          return rows
        }
        return p.sources
      })
      return {data,duration,usage,open,entries}
    },
    template:`
      <details v-if="data||progress?.steps?.length||entries?.length" class="aia-receipt" @toggle="open=$event.target.open">
        <summary>AI 处理过程<template v-if="progress?.steps?.length"> · {{progress.steps.length}} 步 · {{duration(progress.elapsed)}}</template><template v-if="data"> · {{data.total}} 次模型调用</template><template v-if="entries?.length"> · {{entries.length}} 项资料</template></summary>
        <ol v-if="progress?.steps?.length">
          <li v-for="(step,i) in progress.steps" :key="i"><span>{{step.label}}</span> · {{duration(step.elapsed)}}</li>
        </ol>
        <sources v-if="open" :sources="entries" :locate="locate"/>
        <template v-if="data">
          <p v-if="data.total>data.events.length">仅列出最后 {{data.events.length}} 次，可在顶部「AI 处理过程」查看更早记录。</p>
          <ol>
            <li v-for="(e,i) in data.events" :key="e.id||i">
              <b>{{e.label}}</b> · {{e.route}} · {{e.model}} · {{e.status==='ok'?'成功':'失败'}} · {{duration(e.elapsed_ms)}}
              <div>Token　输入 {{usage(e.input_tokens)}}　输出 {{usage(e.output_tokens)}}</div>
              <related v-if="open&&(e.references||!entries?.length)" :event="e"/>
            </li>
          </ol>
        </template>
      </details>`
  }
  const Drawer = {
    props:['api'],
    components:{Related},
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
              <div class="aia-model">{{r.route}} · {{r.model}}</div>
              <div class="aia-usage" v-if="r.status!=='running'">Token　输入 {{usage(r.input_tokens)}}　输出 {{usage(r.output_tokens)}}</div>
              <related :event="r"/>
            </li>
          </ol>
          <p v-if="!rows.length&&!loading&&!error" class="aia-empty">{{failed?'暂无失败记录':'暂无模型调用记录'}}<br/>本地规则处理不会产生模型调用。</p>
          <button class="aia-more" v-if="next" @click="load(true)" :disabled="loading">加载更早记录</button>
        </div>
      </el-drawer>`
  }
  return {attach,Drawer,Receipt,Related,Sources,receiptOf:body=>body?.[key] ? {[key]:body[key]} : null}
})()
