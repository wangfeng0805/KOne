// 快捷入口复用现有的业务助手。打开选择器只读，确认上传后才建立个人任务。
window.homeEntries = (allowed,canQa) => {
  const actions=[
      ['knowledge','产品知识问答','查规则，读原文','M3 4h18v13H9l-5 4v-4H3z M7 9h10M7 13h6'],
      ['cases','写用例','禅道需求或 PRD','M8 4H4v17h16V4h-4M8 2h8v5H8zM8 13l3 3 5-6'],
      ['prd','写 PRD','从用户需求起草','M14 3H4v18h16V11M10 15l1-4 8-8 3 3-8 8z'],
      ['versions','查版本状态','看进度与发布风险','M3 3v18h18M8 16v-5m5 5V5m5 11V8']
    ]
  return actions.filter(([key])=>key==='cases'?canQa:
      key==='prd'?allowed.some(a=>a.intent==='prd'):
      key==='versions'?allowed.some(a=>a.intent==='readiness'):true)
};
window.HomeActions = {
  props:['api','desk','libraryId','canQa','parseStory','state','menuOnly'],
  emits:['knowledge','story','uploaded'],
  setup(p,{emit}){
    const {ref,computed,onBeforeUnmount,watch}=Vue
    const available=computed(()=>window.homeEntries(p.desk.actions,p.canQa))
    const panel=ref(''), query=ref(''), problem=ref(''), story=ref(''), file=ref(null)
    const list=ref([]), total=ref(0), loading=ref(false), submitting=ref(false)
    const title=computed(()=>({cases:'写用例',prd:'写 PRD · 选择用户需求',versions:'查版本状态'})[panel.value])
    const visible=computed(()=>{
      if(panel.value!=='versions')return list.value
      const term=query.value.trim().toLowerCase()
      return list.value.filter(v=>[v.title,v.project,v.product].join(' ').toLowerCase().includes(term))
    })
    let turn=0, timer, request
    function stop(){
      ++turn
      clearTimeout(timer)
      request?.abort()
      loading.value=false
    }
    onBeforeUnmount(stop)
    watch(()=>p.libraryId,()=>{stop();panel.value=''})
    function open(key){
      if(key==='knowledge')return emit('knowledge')
      stop()
      panel.value=key
      problem.value=query.value=story.value=''
      file.value=null
      list.value=[]
      total.value=0
      if(key!=='cases')load()
    }
    async function load(more=false){
      stop()
      const id=turn
      loading.value=true
      problem.value=''
      request=new AbortController()
      const opts={quiet:true,cache:'no-store',signal:request.signal}
      try{
        if(panel.value==='versions'){
          // 巡检按团队权限汇总所有计划中版本，无周数限制。选择时研发工作区还会复核。
          const data=await p.api('/api/delivery?overview=true',opts)
          if(id!==turn)return
          const teams=new Map(data.projects.filter(t=>t.project_status!=='已关闭').map(t=>[t.id,t]))
          list.value=data.patrol.projects.flatMap(group=>{
            const team=teams.get(group.id)
            return team?group.versions.map(v=>({...v,kind:'versions',project_id:team.id,product:team.product,
              project:team.kind==='product'?'':team.title})):[]
          }).sort((a,b)=>a.date.localeCompare(b.date)||a.id-b.id)
        }else{
          const params=new URLSearchParams({q:query.value.trim(),offset:more?list.value.length:0})
          const data=await p.api('/api/home/requests?'+params,opts)
          if(id!==turn)return
          total.value=data.total
          list.value=more?[...list.value,...data.items]:data.items
        }
      }catch(e){if(id===turn)problem.value=e.message}
      finally{if(id===turn)loading.value=false}
    }
    function search(){
      if(panel.value!=='prd')return
      stop()
      list.value=[]
      total.value=0
      loading.value=true
      timer=setTimeout(load,220)
    }
    async function select(row){
      if(submitting.value)return
      const id=turn, library=p.libraryId, prd=panel.value==='prd'
      problem.value=''
      submitting.value=true
      try{
        if(prd && row){
          const data=await p.api('/api/home/requests?request_id='+row.id,{quiet:true,cache:'no-store'})
          if(id!==turn)return
          if(data.items[0]?.project_id!==row.project_id)throw Error('需求已变更或不再可见，请刷新后重新选择。')
          row=data.items[0]
        }
        panel.value=''
        await p.desk.open({library,intent:prd?'prd':'readiness'},row,prd?'new_prd':'')
      }catch(e){if(id===turn)problem.value=e.message}
      finally{submitting.value=false}
    }
    function useStory(){
      const text=story.value.trim(), source=p.parseStory(text)
      if(source?.kind!=='story'){problem.value='请输入有效的禅道研发需求号或需求链接。';return}
      panel.value=''
      emit('story',text,source)
    }
    async function upload(){
      if(!file.value||submitting.value)return
      const f=file.value, id=turn
      if(!/\.(pdf|docx|txt|md)$/i.test(f.name)||!f.size||f.size>10485760){
        problem.value='请选择非空的 DOCX、文本型 PDF、MD 或 TXT 文件，最大 10 MB。';return
      }
      const body=new FormData()
      body.append('file',f)
      body.append('library_id',p.libraryId)
      if(p.state.skillIds?.length)body.append('skill_ids',JSON.stringify(p.state.skillIds))
      submitting.value=true
      problem.value=''
      try{
        const job=await p.api('/api/home/documents/test-job',{method:'POST',body,quiet:true})
        if(id!==turn)return
        panel.value=''
        emit('uploaded',job.job_id)
      }catch(e){if(id===turn)problem.value=e.message}
      finally{submitting.value=false}
    }
    return {available,panel,title,query,visible,total,problem,loading,submitting,story,file,
      open,close:()=>{stop();panel.value=''},load,select,search,useStory,upload}
  },
  template:`
    <nav v-if="!menuOnly" aria-label="快捷操作" class="home-actions">
      <button v-for="[key,name,desc,icon] in available" type="button" :key="key" :aria-label="name"
        :disabled="key!=='knowledge' && (desk.busy||state.reuseSaving||state.optionsOpen||submitting)" @click="open(key)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icon"/></svg>
        <span><b>{{name}}</b><small>{{desc}}</small></span>
      </button>
    </nav>
    <el-dialog :model-value="!!panel" :title="title" width="min(94vw,600px)" class="home-picker"
      append-to-body align-center destroy-on-close :show-close="!submitting" @close="close"
      :close-on-press-escape="!submitting" :close-on-click-modal="!submitting">
      <template v-if="panel==='cases'">
        <form @submit.prevent="useStory">
          <label for="quick-story">禅道需求号或链接</label>
          <div class="quick-line">
            <input id="quick-story" v-model="story" maxlength="4000" placeholder="例如 4482、#4482 或需求链接" autofocus
              :disabled="submitting" @input="problem=''">
            <el-button native-type="submit" type="primary" :disabled="submitting||!story.trim()">下一步</el-button>
          </div>
          <small>下一步选择自己测试或交给小卡。</small>
        </form>
        <div class="quick-divider">或上传 PRD</div>
        <div class="quick-line">
          <label class="quick-file"><input type="file" aria-label="上传 PRD" accept=".docx,.pdf,.txt,.md" :disabled="submitting"
            @change="file=$event.target.files[0];problem=''">
            <span>{{file?file.name:'选择 PRD 文件'}}</span>
          </label>
          <el-button type="primary" plain :disabled="!file" :loading="submitting" @click="upload">上传并核对</el-button>
        </div>
        <small>支持 DOCX、文本型 PDF、MD、TXT，最大 10 MB。上传后在小卡助手核对资料，确认后开始分析。</small>
      </template>
      <template v-else-if="panel">
        <p>{{panel==='prd'?'选择需求后，产品助手会带入标题和摘要。核对后再创建文档。':'按目标发布日期排列，显示可见团队中尚未发布的版本。选择版本查看风险和进度。'}}</p>
        <input type="search" v-model="query" :disabled="submitting" maxlength="160" @input="search" aria-label="搜索"
          :placeholder="panel==='prd'?'搜索需求标题或 #编号':'搜索产品、项目或版本'">
        <div class="quick-list" :aria-busy="loading">
          <button v-for="row in visible" :key="row.id" :disabled="submitting||loading" @click="select(row)">
            <span><small>{{[row.product,row.project].filter(Boolean).join(' · ')}}</small>
              <b><em v-if="panel==='prd'">#{{row.id}} </em><span>{{row.title}}</span></b>
              <small v-if="panel==='versions'">目标 {{row.date}}　任务完成 {{row.done}}/{{row.tasks}}　需求验收 {{row.accepted}}/{{row.stories}}</small>
            </span>
            <span :data-risk="row.level">{{row.level||row.status}} →</span>
          </button>
          <p v-if="loading" role="status">正在读取…</p>
          <p v-else-if="!visible.length&&!problem">{{query?'没有匹配结果':panel==='prd'?'暂无可见的用户需求':'暂无进行中的版本'}}</p>
          <el-button v-else-if="panel==='prd'&&visible.length<total" link @click="load(true)" :disabled="submitting">加载更多 · {{visible.length}} / {{total}}</el-button>
        </div>
        <el-button v-if="panel==='prd'" plain @click="select(null)" :disabled="submitting">新建空白 PRD</el-button>
      </template>
      <p v-if="problem" role="alert">{{problem}} <el-button v-if="panel!=='cases'" link @click="load()">刷新</el-button></p>
    </el-dialog>`
}
