// The job card is the checkpoint. A view owns at most one bounded HTTP request.
// Leaving the conversation detaches the poller, never the server-side read.
window.ZentaoTaskRead = (() => {
  const {computed,ref,reactive,watch,nextTick}=Vue
  const endpoint='/api/zentao/tasks'
  const resumable=item=>['error','stopped'].includes(item.status)

  function use({api,currentStory,activeJob,jobId,token,busy,missingYuque,pickedFiles,zentaoFiles,confirmWrite,msgBox}){
    const target=computed(()=>{
      const card=currentStory.value
      return token.value && activeJob.value?.status==='tasks' && (card?.job_id||jobId.value)===jobId.value ? card : null
    })
    const changing=ref(''), error=ref('')
    const reading=computed(()=>target.value?._phase==='reading')
    let request,timer
    function detach(){
      clearTimeout(timer)
      request?.abort()
      request=null
      changing.value=''
      error.value=''
    }
    watch([target,token],([card],_,cleanup)=>{
      cleanup(detach)
      if(card?._phase==='reading')sync(card)
    },{immediate:true})

    function reveal(card){
      nextTick(()=>{
        if(card===target.value)msgBox.value?.querySelector('.task-materials .task-read')?.scrollIntoView({block:'nearest'})
      })
    }
    function applyReview(card,review){
      // Refresh saved sources, never overwrite local notes, upload drafts or file choices.
      const selected=new Set(pickedFiles(card).map(f=>f.key))
      for(const key of ['sources','taskSources','attachment_ids','meta','_taskChecked']){
        if(review[key]!=null)card[key]=review[key]
      }
      for(const file of zentaoFiles(card))file.checked=selected.has(file.key)&&!file.blocked
    }
    async function sync(card,action='',ids){
      if(!card || target.value!==card || changing.value)return
      const id=jobId.value
      const path=endpoint+'/'+encodeURIComponent(id)
      const cancel=action==='cancel', start=action==='start'||action==='retry'
      const json=start?{
        job_id:id,base_url:card.base_url,story_id:card.story.id,task_ids:ids,background:true,
        ...(action==='retry'?{retry:true,run_id:card.task_read.run_id}:{})
      }:cancel?{run_id:card.task_read.run_id}:undefined
      detach()
      const control=request=new AbortController()
      const deadline=setTimeout(()=>control.abort(),12000)
      changing.value=action
      card._phase='reading'
      if(start)reveal(card)
      const stale=()=>request!==control || card!==target.value || id!==jobId.value
      let delay=1000
      try{
        const result=await api(start?endpoint:cancel?path+'/cancel':path,{
          method:action?'POST':'GET',json,signal:control.signal,quiet:true,cache:'no-store'
        })
        if(stale())return
        const read=result.task_read
        if(!read && start && Array.isArray(result.sources) && Array.isArray(result.attachment_ids)){
          // Pre-background API (including older offline demos).
          card.taskSources=result.sources
          card.attachment_ids=[...new Set([...card.attachment_ids,...result.attachment_ids])]
          card.meta={...card.meta,...result.meta}
          card._phase='done'
          return
        }
        if(!read?.run_id || !Array.isArray(read.items))throw new Error('无效的任务进度')
        card.task_read=read
        if(read.status!=='running' && result.review){
          applyReview(card,result.review)
          card._phase='done'
        }
        if(start)reveal(card)
      }catch(e){
        if(stale())return
        // A lost POST response may already have committed. Only GET can resolve
        // that ambiguity. Never repeat a start/cancel automatically.
        if([400,403,404,422].includes(e.status) || (start && e.status===429)){
          card._phase=card.task_read && card.task_read.status!=='running'?'done':'confirm'
          if(card._phase==='confirm')delete card.task_read
          error.value=e.status===422?'请核对关联任务，每次最多读取 20 项。':e.message||'请重新确认关联任务。'
        }else{
          delay=action?300:2000
          error.value=(cancel?'取消结果尚未确认。':'')+'进度同步暂时中断，将自动重试。'
        }
      }finally{
        clearTimeout(deadline)
        if(!stale()){
          request=null
          changing.value=''
          if(card._phase==='reading')timer=setTimeout(()=>sync(card),delay)
        }
      }
    }
    function canChoose(card){
      return !!card && card===target.value && !busy.value && !missingYuque(card) && card._phase==='confirm'
    }
    async function confirmZentaoTasks(card){
      if(!canChoose(card) || !card._taskChecked.length)return
      const ids=[...card._taskChecked]
      if(ids.length>20){error.value='每次最多读取 20 项，请取消勾选部分任务。';return}
      if(!await confirmWrite('读取并关联 '+ids.length+' 个研发任务，然后确认分析资料？'))return
      if(canChoose(card) && ids.join()===card._taskChecked.join())return sync(card,'start',ids)
    }
    function retry(card,ids){
      if(card!==target.value || busy.value || card._phase!=='done' || !ids.length)return
      const available=card.task_read?.items.filter(resumable).map(i=>i.id)||[]
      if(ids.every(id=>available.includes(id)))return sync(card,'retry',ids)
    }
    function cancel(card){
      if(card?._phase==='reading' && card.task_read?.status==='running')return sync(card,'cancel')
    }
    // Failed task rows are already represented in the process. Keep document
    // warnings and all legacy records, including tasks without structured status.
    const visibleSources=card=>card.task_read
      ? card.taskSources.filter(s=>s.source_type!=='zentao_task'||s.status!=='failed'||!s.task_id)
      : card.taskSources
    const unread=card=>card.task_read?.items.filter(resumable).length||0
    return {changing,error,target,reading,confirmZentaoTasks,canChoose,retry,cancel,visibleSources,unread,
      refresh:()=>sync(target.value)}
  }

  const Panel={
    components:{JobProcess:window.JobProcess.Timeline},
    props:['read','editable','changing','error','disabled','storyId'],
    emits:['retry','cancel','refresh'],
    setup(props){
      // Keep the timeline identity stable across polls so a collapsed list stays collapsed.
      const message=reactive({})
      watch(()=>props.read,r=>{
        message.loading=r?.status==='running'
        message.process=r?.process||[]
        message.processState=r?.status==='done'?'ok':r?.status==='partial'?'warning':'stopped'
      },{immediate:true})
      const items=computed(()=>props.read?.items||[])
      const active=computed(()=>items.value.filter(i=>i.status==='running').map(i=>'#'+i.id).join('、'))
      const failures=computed(()=>items.value.filter(resumable))
      const failed=computed(()=>failures.value.filter(i=>i.status==='error').map(i=>i.id))
      const common=computed(()=>{
        const list=failures.value
        return list.length>1 && list.every(i=>i.detail===list[0].detail) ? list[0].detail : ''
      })
      const stopped=computed(()=>failures.value.filter(i=>i.status==='stopped').map(i=>i.id))
      const label=computed(()=>({
        cancelled:'已取消',timeout:'读取超时',interrupted:'读取中断',
        running:active.value?'正在读取 '+active.value:props.read?.detail?'':'等待读取'
      })[props.read?.status])
      return {message,failed,failures,common,stopped,label}
    },
    template:`
      <section class="task-read" aria-label="关联任务读取进度">
        <div class="task-read-bar" role="status">
          <strong v-if="storyId">需求 #{{storyId}} · 关联任务</strong>
          <span v-if="changing==='start'||changing==='retry'">正在提交读取请求…</span>
          <template v-else-if="read">
            <strong>已完成 {{read.completed}} / {{read.total}}</strong>
            <span v-if="failed.length">成功 {{read.completed-failed.length}} 项，失败 {{failed.length}} 项</span>
            <span v-if="label">{{label}}</span>
            <span v-if="read.status==='running' && read.detail">{{read.detail}}</span>
            <el-button v-if="editable && read.status==='running'" size="small" :disabled="disabled" :loading="changing==='cancel'"
              @click="$emit('cancel')">取消读取</el-button>
            <el-button v-else-if="editable && stopped.length" type="primary" plain size="small" :disabled="disabled"
              @click="$emit('retry',stopped)">继续读取</el-button>
            <el-button v-if="editable && read.status!=='running' && failed.length>1" type="primary" plain size="small"
              :disabled="disabled" @click="$emit('retry',failed)">重试失败项</el-button>
          </template>
          <span v-else-if="!error">正在同步关联任务…</span>
        </div>
        <div v-if="error" class="task-read-notice" role="alert">
          <span>{{error}}</span>
          <el-button v-if="editable" link type="primary" :disabled="!!changing" @click="$emit('refresh')">刷新进度</el-button>
        </div>
        <job-process v-if="read" :key="read.run_id" :message="message" heading="AI 处理过程"></job-process>
        <component v-if="failures.length" :is="failures.length>1?'details':'div'" :key="'issues-'+read.run_id" class="task-read-issues">
          <summary v-if="failures.length>1">
            <strong>查看未读取的 {{failures.length}} 项</strong>{{common?' · '+common:''}}
          </summary>
          <div class="task-read-list">
            <div class="task-read-notice" v-for="item in failures" :key="item.id">
              <strong>#{{item.id}}</strong>
              <span>{{item.status==='error'?'失败':'未完成'}}{{!common&&item.detail?' · '+item.detail:''}}</span>
              <el-button v-if="editable && read.status!=='running'" type="primary" link size="small"
                :disabled="disabled||!!changing" :title="'重试任务 #'+item.id" @click="$emit('retry',[item.id])">重试</el-button>
            </div>
          </div>
        </component>
      </section>`
  }
  return {use,Panel}
})()
