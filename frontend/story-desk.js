// Read each source in the current account and library. Never keep review materials in conversation history.
window.StoryDesk = (() => {
  const {reactive,computed,watch,onBeforeUnmount,nextTick}=Vue
  const tabs={overview:'交付进度',changes:'变更与评审',criteria:'验收依据',checks:'协同复核'}
  const labels={requests:'用户需求',tasks:'任务',bugs:'迭代 Bug',iterations:'迭代',versions:'版本'}
  const views={project:'项目',development:'研发',product:'产品',kasiqa:'测试',devops:'发版'}
  const selection=()=>({ordinals:[],execution_id:null,reference:'',result:''})
  const sources={all:'全部来源',local:'本地',zentao:'禅道',linked:'已关联',ai:'AI 分析'}
  const kinds={all:'全部类型',UR:'用户需求',SR:'研发需求'}
  const shortcuts={all:'全部',mine:'我的',active:'进行中',pending:'待处理',released:'已发布'}
  const filters=()=>({project:0,q:'',offset:0,source:'all',kind:'all',quick:'all'})
  const blank=()=>({visible:false,busy:false,writing:false,error:'',notice:'',list:null,target:null,fromInbox:false,
    binding:selection(),...filters(),panorama:null,picker:null,tab:'overview',role:'',info:null,impact:null,ai:null,pending:null,keys:[],note:'',replies:{}})
  const url=item=>[item.project_id,item.story_id||item.id].join('/')
  const read={cache:'no-store',quiet:true}
  function useStoryDesk({user,api,libraryId,openItem,collab,onFocus}){
    const s=reactive(blank())
    const enabled=computed(()=>!!user.value?.workspace_actions?.some(a=>a.intent==='panorama'))
    const library=()=>Number(libraryId.value)||0
    const catalog=(path,params)=>api('/api/home/panorama'+path+'?'+new URLSearchParams({library_id:library(),...params}),read)
    let sequence=0
    function reset(){
      ++sequence
      Object.assign(s,blank())
    }
    watch([user,libraryId],reset,{flush:'sync'})
    onBeforeUnmount(reset)
    function close(){
      if(!s.writing&&!s.pending)reset()
    }
    function select(tab){
      s.picker=null
      s.tab=tab
      nextTick(()=>document.querySelector('.sp-dialog .sp-scroll')?.scrollTo(0,0))
    }
    async function load(item,tab){
      if(s.writing||s.pending)return
      const n=++sequence
      Object.assign(s,{target:item,info:null,impact:null,ai:null,busy:true,notice:'',error:'',pending:null,
        list:null,panorama:null,keys:[],note:'',replies:{},binding:selection()})
      select(tab)
      try{
        if(item){
          // Older entry points (agent cards and review inbox) only carry the project and local SR id.
          // Inbox rows also have a key, but that key identifies a review target (e.g. task:125).
          const key=item.story_id?'stories:'+item.project_id+':'+item.story_id:
            item.key||[item.kind==='requests'?'requests':'stories',item.project_id,item.id].join(':')
          const detail=catalog('/detail',{key})
          if(!key.startsWith('stories:')){
            // A teammate may have linked the external row since we opened this list.
            // Resolve the canonical identity before loading any team-specific resources.
            const resolved=await detail
            if(n!==sequence)return
            s.target=resolved.item
            if(!resolved.item.key.startsWith('stories:')){
              s.panorama=resolved
              return
            }
          }
          const id=url(s.target)
          const [info,impact,panorama]=await Promise.all([api('/api/home/stories/'+id,read),api('/api/story-impact/'+id,read),
            detail])
          if(n!==sequence)return
          s.info=info;s.impact=impact;s.panorama=panorama
          s.role=Object.hasOwn(info.views,s.role)?s.role:info.preferred
          onFocus(info.story)
        }else if(s.fromInbox){
          const inbox=await api('/api/story-impact/mine',read)
          if(n===sequence)s.list=inbox
        }else{
          const list=await catalog('',{project_id:s.project,q:s.q.trim(),offset:s.offset,
            quick:s.quick,kind:s.kind,source:s.source})
          if(n!==sequence)return
          if(s.offset>=list.total && s.offset>0)return search(Math.max(0,Math.ceil(list.total/30)-1)*30)
          s.list=list
        }
      }catch(e){
        if(n===sequence){
          s.error=e.message||'数据暂时不可用，请重试。'
          if(e.status===403)s.project=0
        }
      }finally{if(n===sequence)s.busy=false}
    }
    function show(item=null,tab='overview',role='',project=0,query={}){
      if(!enabled.value||s.writing||s.pending)return
      reset()
      Object.assign(s,{visible:true,role:views[role]||role,fromInbox:tab==='inbox',project})
      s.q=String(query?.q||'').slice(0,160)
      for(const [key,options] of Object.entries({quick:shortcuts,source:sources,kind:kinds})){
        if(Object.hasOwn(options,query?.[key]))s[key]=query[key]
      }
      return load(item,Object.hasOwn(tabs,tab)?tab:tab==='inbox'?'checks':'overview')
    }
    function search(offset=0){
      s.offset=offset
      return load(null,s.tab)
    }
    function clear(){
      Object.assign(s,filters())
      return search()
    }
    async function candidates(offset=0){
      const d=s.panorama
      if(!d?.can_link||d.link_key||s.pending||s.writing)return
      const q=s.picker?.q||''
      // A closed/replaced picker must never receive the previous search's results.
      s.picker={q,offset,busy:true,error:'',items:[],total:0}
      const current=s.picker
      try{
        const result=await catalog('/candidates',{key:d.item.key,q:q.trim(),offset})
        if(s.picker===current)Object.assign(current,result)
      }catch(e){
        if(s.picker!==current)return
        if(e.status===403||e.status===404){
          s.picker=s.panorama=null
          s.error='关联权限或需求已变更，请刷新。'
        }else current.error=e.message||'未能获取禅道需求，请重试。'
      }finally{if(s.picker===current)current.busy=false}
    }
    function prepareLink(record){
      const d=s.panorama
      if(!d?.can_link||s.writing||s.pending)return
      const unlink=!!d.link_key
      if(!unlink&&!s.picker?.items.includes(record))return
      const action=unlink?'unlink':'link'
      const body={action,library_id:library(),key:d.item.key,external_key:unlink?d.link_key:record.key}
      const external=unlink?d.item:record
      const name='本地 #'+d.item.id+'「'+d.item.title+'」'
      const pair=name+'与禅道 #'+external.external+'「'+(unlink?d.external_title:record.title)+'」'
      const message=d.stale_link?'解除'+name+'的失效关联？此操作仅移除已失效的关联记录。':unlink?'解除'+pair+'的关联？两条记录将分开展示，原始数据保留。':
        '确认'+pair+'是同一条需求？关联后在全景中合并展示，各自的编号和权限保持不变。'
      s.error=s.notice=''
      s.pending={action,body,message}
    }
    function prepare(action,entry=null,slot=null){
      if(s.writing||s.busy||!s.impact)return
      const body={revision:s.impact.revision}
      let message
      if(action==='request'){
        const targets=s.impact.impacts.filter(i=>s.keys.includes(i.key)&&i.owner_id)
        if(!targets.length||!s.note.trim())return
        Object.assign(body,{note:s.note.trim(),keys:targets.map(i=>i.key)})
        message='请 '+targets.map(i=>i.role+' · '+i.owner).join('、')+' 核对本次变化。确认后写入对应人员的复核待办，保留原评审和业务状态。'
      }else if(action==='reply'){
        const result=s.replies[entry.id+':'+slot.key]?.trim()
        if(!result)return
        Object.assign(body,{id:entry.id,key:slot.key,result})
        message='提交后将记录你的复核结论。正式评审、验收和发布仍在原业务页办理。'
      }else if(action==='evidence'){
        const {ordinals,execution_id,reference,result}=s.binding
        if(!s.impact.can_bind||!ordinals.length||execution_id===null)return
        Object.assign(body,{revision:s.impact.evidence_revision,ordinals:[...ordinals],execution_id,
          reference:execution_id?'':reference.trim(),result:result.trim()})
        const label=execution_id?'执行 #'+execution_id:'人工核验 '+reference
        message='确认 '+label+' 覆盖第 '+ordinals.join('、')+' 项标准？本次登记替代所选标准的原依据，保留历史记录。'
      }else if(action==='review'){
        message='将当前需求和授权 PRD 的文字摘录交给平台配置的模型，按当前模式可能发送至云端并消耗 Token。结果仅供本次核对。'
      }else return
      s.error=s.notice=''
      s.pending={action,body,message}
    }
    async function confirm(){
      if(!s.pending||s.writing)return
      const {action,body}=s.pending
      const n=++sequence
      s.writing=true
      try{
        if(action==='link'||action==='unlink'){
          await api('/api/home/panorama/link',{method:'POST',quiet:true,json:body})
          if(n!==sequence)return
          s.pending=null;s.writing=false
          const reload=load(s.target,s.tab)
          s.notice=action==='link'?'已关联禅道需求。':'已解除关联。'
          return reload
        }
        const out=await api('/api/story-impact/'+url(s.target)+'/'+action,{method:'POST',quiet:true,json:body})
        if(n!==sequence)return
        if(action==='review'){
          s.ai=out;s.notice='AI 建议仅供核对，不改变评审结论。'
        }else if(action==='evidence'){
          s.impact=out;s.binding=selection()
          s.notice='已登记验收依据。产品验收和发版仍需分别确认。'
          try{
            const updated=await api('/api/home/stories/'+url(s.target),read)
            if(n===sequence)s.info=updated
          }catch{if(n===sequence)s.error='请刷新查看最新交付进度。'}
        }else{
          s.impact=out
          if(action==='request'){s.keys=[];s.note=''}
          else delete s.replies[body.id+':'+body.key]
          s.notice=action==='reply'?'已记录复核结论。':'已发起复核，可在下方查看进展。'
        }
      }catch(e){
        if(n!==sequence)return
        s.error=e.message||'提交失败，请核对后重试。'
        if(e.status===403||e.status===404){
          s.info=s.impact=s.ai=s.panorama=s.picker=null;s.keys=[];s.note='';s.replies={}
        }
      }finally{
        if(n===sequence){s.pending=null;s.writing=false}
      }
    }
    return reactive({s,enabled,show,search,clear,load,candidates,prepareLink,prepare,confirm,close,select,
      jump(item){close();return openItem(item)},
      flow(){const item=s.info.story;close();return collab.show(item)}})
  }

  const stamp=value=>String(value||'').replace('T',' ').slice(0,16)
  const trackerStates={active:'激活',draft:'草稿',reviewing:'评审中',changing:'变更中',planned:'已计划',projected:'已立项',
    developing:'开发中',developed:'开发完毕',testing:'测试中',tested:'测试完毕',verified:'已验收',released:'已发布',
    closed:'已关闭',cancel:'已取消',canceled:'已取消',done:'已完成',doing:'进行中',wait:'未开始',pause:'已暂停'}
  const reference=r=>{
    const kind=kinds[r.kind]||'需求'
    if(r.id&&r.external)return kind+' · 本地 #'+r.id+' · 禅道 #'+r.external
    return r.id||r.external?kind+' #'+(r.id||r.external):kind
  }
  const originName=r=>[...new Set([r.project,r.product].filter(Boolean))].join(' · ')
  function safeUrl(value){
    if(!/^https?:\/\//i.test(value))return ''
    try{
      const url=new URL(value)
      return url.username||url.password?'':url.href
    }catch{return ''}
  }
  const Pager={
    props:['offset','total'],emits:['page'],
    template:`
    <div class="sp-flex sp-pages" v-if="offset||total>30">
      <button type="button" :disabled="!offset" @click="$emit('page',offset-30)">上一页</button>
      <span>{{offset/30+1}} / {{Math.ceil(total/30)}}</span>
      <button type="button" :disabled="offset+30>=total" @click="$emit('page',offset+30)">下一页</button>
    </div>`
  }

  const Center={
    props:['ctrl','statusLabels','jobBusy'],
    components:{Pager},
    emits:['open-job','open-case'],
    setup(props,{emit}){
      const {ctrl}=props
      const s=ctrl.s
      const info=computed(()=>s.info)
      const data=computed(()=>s.impact)
      const snapshot=computed(()=>data.value?.snapshot||{})
      const enrolled=key=>data.value.history.some(row=>!row.stale&&row.items.some(i=>i.key===key&&i.status==='待复核'))
      const detail=computed(()=>s.panorama)
      const item=computed(()=>s.panorama?.item||s.info?.story)
      const filtered=computed(()=>Object.entries(filters()).some(([k,v])=>v!==s[k]))
      return {s,info,data,snapshot,tabs,labels,enrolled,stamp,detail,item,sources,kinds,shortcuts,filtered,reference,originName,safeUrl,
        status(value){
          return String(value||'').split(' · ').map(code=>Object.hasOwn(trackerStates,code)?trackerStates[code]:
            Object.hasOwn(props.statusLabels||{},code)?props.statusLabels[code]:code).join(' · ')
        },
        openCase(id){
          if(s.writing||s.pending||!detail.value?.can_qa)return
          ctrl.close()
          emit('open-case',id)
        },
        openJob({job_id,worker_id}){
          if(s.writing||s.pending)return
          ctrl.close()
          emit('open-job',{job_id,worker_id})
        },
        confirmations:{link:'确认关联',unlink:'确认解除',evidence:'确认登记',reply:'确认提交',request:'确认发起',review:'确认调用'},
        toggle(){s.fromInbox=!s.fromInbox;ctrl.search()},
        selectTarget(row){ctrl.load(row,s.fromInbox?'checks':s.tab)}}
    },
    template:`
    <el-dialog :model-value="s.visible" class="sp-dialog" width="min(96vw, 960px)" top="5vh" append-to-body
      title="需求全景" destroy-on-close :show-close="false" :close-on-click-modal="false"
      :close-on-press-escape="!s.writing && !s.pending" @update:model-value="!$event && ctrl.close()">
      <template #header>
        <header class="sp-flex sp-head">
          <h2>需求全景</h2>
          <span v-if="info" class="sp-dim">{{info.story.project}} · #{{info.story.id}}</span>
          <i></i>
          <button v-if="s.target" :disabled="s.writing||!!s.pending" @click="ctrl.load(null,s.tab)">返回列表</button>
          <button v-else-if="s.fromInbox||s.list?.teams?.length" :disabled="s.busy" @click="toggle">{{s.fromInbox?'全部需求':'我的复核待办'}}</button>
          <button :disabled="s.busy||s.writing||!!s.pending" @click="ctrl.load(s.target,s.tab)">刷新</button>
          <button aria-label="关闭需求全景" class="sp-x" :disabled="s.writing||!!s.pending" @click="ctrl.close()">×</button>
        </header>
      </template>
      <div class="sp-body" :aria-busy="s.busy||s.writing">
        <div v-if="s.error" role="alert" class="sp-warn">{{s.error}}</div>
        <div v-if="s.busy" class="sp-empty">正在核对团队与需求资料…</div>
        <div v-else-if="!s.target" class="sp-scroll">
          <template v-if="!s.fromInbox">
            <form class="sp-query" @submit.prevent="ctrl.search()">
              <div class="sp-flex">
                <input placeholder="需求标题、禅道或本地编号" aria-label="搜索需求" maxlength="160" v-model="s.q" type="search"/>
                <button class="sp-primary" type="submit">查询</button>
              </div>
              <div class="sp-flex sp-filters">
                <div class="sp-quick" role="group" aria-label="快捷筛选">
                  <button type="button" v-for="(label,k) in shortcuts" :key="k" :aria-pressed="s.quick===k"
                    @click="s.quick=k;ctrl.search()">{{label}}</button>
                </div>
                <i></i>
                <select aria-label="需求来源" v-model="s.source" @change="ctrl.search()" v-if="s.list?.can_qa">
                  <option v-for="(label,k) in sources" :key="k" :value="k">{{label}}</option>
                </select>
                <select aria-label="需求类型" v-model="s.kind" @change="ctrl.search()">
                  <option v-for="(label,k) in kinds" :key="k" :value="k">{{label}}</option>
                </select>
                <select aria-label="团队" v-model="s.project" @change="ctrl.search()" v-if="s.list?.teams?.length||s.project">
                  <option :value="0">全部可见团队</option>
                  <option v-for="t in s.list?.teams" :key="t.id" :value="t.id">{{t.name}} · #{{t.id}}</option>
                </select>
              </div>
            </form>
            <button v-if="s.error&&filtered" @click="ctrl.clear()">清空筛选</button>
            <template v-if="s.list">
              <div class="sp-flex sp-count">
                <span>共 {{s.list.total}} 条需求</span>
                <span>{{s.list.can_qa?'本地与当前库 · 仅合并已关联的需求':'仅展示可见的本地需求'}}</span>
                <i></i><button v-if="filtered" @click="ctrl.clear()">清空筛选</button>
              </div>
              <button class="sp-result" v-for="r in s.list.items" :key="r.key" @click="selectTarget(r)">
                <span class="sp-flex sp-meta">
                  <span class="sp-source" :class="'sp-'+r.source">{{sources[r.source]}}</span>
                  <span>{{reference(r)}}</span>
                  <span>{{originName(r)}}</span>
                  <i></i>
                  <span v-if="r.status" class="sp-state" :class="{'sp-ready':r.source==='linked'?r.local_released:r.released}">{{status(r.status)}}</span>
                </span>
                <b>{{r.title}}</b>
                <span class="sp-flex sp-summary">
                  <span v-if="s.list.can_qa&&r.job_count">AI 分析 {{r.job_count}}</span>
                  <span v-if="r.doc_count">PRD / 设计 {{r.doc_count}}</span>
                  <span v-if="s.list.can_qa&&r.case_count">用例 {{r.case_count}}</span>
                  <span v-if="r.release">{{r.release.startsWith('任务 ')?r.release:'发版 · '+r.release}}</span>
                  <span v-if="r.source==='linked'&&r.external_released&&!r.local_released&&r.release!=='禅道已发布'">禅道已发布</span>
                  <span v-if="!r.release&&!r.doc_count&&!r.job_count&&!r.case_count&&r.detail">{{r.detail}}</span>
                  <i></i><span v-if="r.updated">{{stamp(r.updated).slice(0,10)}}</span><span aria-hidden="true">→</span>
                </span>
              </button>
              <p class="sp-empty" v-if="!s.list.items.length">{{filtered?'没有符合条件的需求，请调整筛选条件。':'当前范围暂无可见需求。'}}</p>
              <pager :offset="s.offset" :total="s.list.total" @page="ctrl.search"/>
            </template>
          </template>
          <template v-else-if="s.list">
            <h3>我的复核待办</h3>
            <p class="sp-dim">按当前分工核对，提交后可在需求记录中回查。</p>
            <button class="sp-record" v-for="(r,i) in s.list.items" :key="i" @click="selectTarget(r)">
              <span><small>{{r.project||'团队 #'+r.project_id}} · 研发需求 #{{r.story_id||r.id}}</small>
                <b>{{r.title}}</b></span><span>{{r.detail||r.role+' · '+stamp(r.created_at)}}　→</span>
            </button>
            <p class="sp-empty" v-if="!s.list.items.length">暂无待你复核的变更。</p>
          </template>
        </div>
        <template v-else-if="(info && data)||detail">
          <header class="sp-flex sp-title">
            <h3>{{item.title}}</h3><span v-if="item.status" class="sp-tag">{{status(item.status)}}</span><i></i>
            <button v-if="info" @click="ctrl.jump(info.story)" :disabled="s.writing||!!s.pending">查看研发需求</button>
            <button v-else-if="item.id&&item.project_id" @click="ctrl.jump({...item,kind:'requests'})" :disabled="s.writing||!!s.pending">查看用户需求</button>
            <button v-if="info" @click="ctrl.flow()" :disabled="s.writing||!!s.pending">任务协作</button>
          </header>
          <nav v-if="info" class="sp-flex sp-tabs" aria-label="需求资料">
            <button v-for="(name,tab) in tabs" :key="tab" :aria-pressed="s.tab===tab"
              :disabled="s.writing||!!s.pending" @click="s.notice='';ctrl.select(tab)">{{name}}</button>
          </nav>
          <p v-if="s.notice" class="sp-tip" role="status">{{s.notice}}</p>
          <section class="sp-confirm" v-if="s.pending">
            <p>{{s.pending.message}}</p><p v-if="s.pending.body.note||s.pending.body.result">{{s.pending.body.note||s.pending.body.result}}</p>
            <div class="sp-flex"><button :disabled="s.writing" @click="s.pending=null">取消</button>
              <button class="sp-primary" :disabled="s.writing" @click="ctrl.confirm()">{{s.writing?'正在处理…':confirmations[s.pending.action]}}</button>
            </div>
          </section>
          <div class="sp-scroll" v-else>
            <section v-if="!info||s.tab==='overview'">
              <div v-if="info" class="sp-metrics">
                <div><small>任务完成</small><strong>{{info.total?info.done+' / '+info.total:'未拆分'}}</strong></div>
                <div><small>未关迭代 Bug</small><strong>{{info.open_bugs}}</strong></div>
                <div><small>我的未完任务与缺陷</small><strong>{{info.mine}}</strong></div>
                <div><small>发布安排</small><strong>{{info.schedule}}</strong></div>
              </div>
              <div v-if="info" class="sp-flex sp-view">
                <select aria-label="岗位视角" v-model="s.role"><option v-for="(_,key) in info.views" :value="key" :key="key">{{key}}视角</option></select>
                <span>{{info.views[s.role]}}</span>
              </div>
              <section v-if="detail" class="sp-related" aria-label="关联资料">
                <div class="sp-flex sp-meta">
                  <span class="sp-source" :class="'sp-'+item.source">{{sources[item.source]}}</span>
                  <b>{{reference(item)}}</b>
                  <span>{{originName(item)}}</span>
                  <i></i>
                  <a v-if="safeUrl(detail.story_url)" :href="safeUrl(detail.story_url)" target="_blank" rel="noopener noreferrer">查看禅道原文 ↗</a>
                  <template v-if="detail.can_link">
                    <button v-if="detail.link_key" @click="ctrl.prepareLink()">{{detail.stale_link?'解除失效关联':'解除关联'}}</button>
                    <button v-else-if="!s.picker" @click="ctrl.candidates()">关联禅道</button>
                  </template>
                </div>
                <section class="sp-picker" v-if="s.picker">
                  <small>请选择同一条{{kinds[item.kind]}}，编号相同的需求也需要手动确认。</small>
                  <form class="sp-flex sp-query" @submit.prevent="ctrl.candidates()">
                    <input v-model="s.picker.q" placeholder="禅道需求标题或编号" maxlength="160"/>
                    <button type="submit" class="sp-primary">搜索</button>
                    <button type="button" @click="s.picker=null">取消</button>
                  </form>
                  <p v-if="s.picker.busy">正在查询…</p>
                  <p v-else-if="s.picker.error" role="alert">{{s.picker.error}}</p>
                  <p v-else-if="!s.picker.items.length">未找到可关联的同类需求，请更换关键词。</p>
                  <button v-for="r in s.picker.items" :key="r.key" class="sp-record" @click="ctrl.prepareLink(r)">
                    <span><small>禅道 #{{r.external}} · {{originName(r)}}</small><b>{{r.title}}</b></span>
                    <span>{{status(r.status)}}　选择 →</span>
                  </button>
                  <pager :offset="s.picker.offset" :total="s.picker.total" @page="ctrl.candidates"/>
                </section>
                <p v-if="detail.stale_link" class="sp-dim">原禅道需求已不可用。</p>
                <p v-else-if="item.source==='linked'&&(detail.external_title||item.external_status)">
                  <b>禅道需求</b>　{{[detail.external_title,status(item.external_status)].filter(Boolean).join(' · ')}}
                </p>
                <p v-if="detail.description"><b>需求说明</b>　{{detail.description}}</p>
                <p v-if="detail.external_description"><b>禅道说明</b>　{{detail.external_description}}</p>
                <p v-if="detail.acceptance"><b>验收标准</b>　{{detail.acceptance}}</p>
                <p v-if="detail.external_acceptance"><b>禅道验收标准</b>　{{detail.external_acceptance}}</p>
                <template v-if="detail.children?.length">
                  <h4>关联研发需求 · {{detail.children.length}}</h4>
                  <button class="sp-record" v-for="r in detail.children" :key="r.key" @click="ctrl.load(r,'overview')">
                    <span><small>{{reference(r)}}</small><b>{{r.title}}</b></span>
                    <span>{{status(r.status)}}　→</span>
                  </button>
                </template>
                <h4>关联资料</h4>
                <div class="sp-files">
                  <template v-if="detail.can_qa">
                    <button class="sp-record" v-for="r in detail.jobs" :key="'job'+r.id" :disabled="jobBusy"
                      @click="openJob({job_id:r.id,worker_id:r.worker_id})">
                      <span>AI 分析 #{{r.id}} · {{statusLabels?.[r.status]||status(r.status)}}</span><span>{{stamp(r.updated_at)}}　→</span>
                    </button>
                  </template>
                  <div v-for="(d,i) in detail.documents" :key="i">
                    <details v-if="d.text">
                      <summary>{{d.kind}} · {{d.title}}</summary>
                      <p>{{d.text}}</p>
                      <a v-if="safeUrl(d.url)" :href="safeUrl(d.url)" target="_blank" rel="noopener noreferrer">查看原文 ↗</a>
                    </details>
                    <p v-else><span class="sp-tag">{{d.kind}}</span>
                      <a v-if="safeUrl(d.url)" :href="safeUrl(d.url)" target="_blank" rel="noopener noreferrer">{{d.title}} ↗</a>
                      <span v-else>{{d.title}}</span>
                    </p>
                  </div>
                  <template v-if="detail.can_qa">
                    <button class="sp-record" v-for="r in detail.cases" :key="'case'+r.id" @click="openCase(r.id)">
                      <span>用例 #{{r.id}} · {{r.title}}</span><span>{{r.revision?'修订 '+r.revision:''}}　→</span>
                    </button>
                  </template>
                  <small v-if="!detail.documents?.length&&!(detail.can_qa&&(detail.jobs?.length||detail.cases?.length))">暂无可见的关联资料。</small>
                </div>
                <template v-if="detail.tasks?.length">
                  <h4>关联任务{{item.release?.startsWith('任务 ')?' · '+item.release:''}}</h4>
                  <p v-for="r in detail.tasks" :key="r.id"><span class="sp-tag">{{status(r.status)}}</span>
                    <a v-if="safeUrl(r.url)" :href="safeUrl(r.url)" target="_blank" rel="noopener noreferrer">{{r.name}} ↗</a>
                    <span v-else>{{r.name}}</span>
                  </p>
                </template>
                <template v-if="detail.releases?.length||(item.release&&!item.release.startsWith('任务 '))">
                  <h4>发版进度</h4>
                  <p v-if="detail.releases?.length&&item.external_released">禅道已发布，以下为本地版本进度。</p>
                  <p v-for="(r,i) in detail.releases" :key="i"><span class="sp-tag">{{status(r.status)}}</span>{{r.title}}　{{r.date}}</p>
                  <p v-if="!detail.releases?.length">{{item.release}}</p>
                </template>
              </section>
              <p v-else class="sp-dim">关联资料暂不可用，可刷新重试。</p>
              <template v-for="(label,kind) in info?labels:{}" :key="kind">
                <h4>{{label}}</h4>
                <button class="sp-record" v-for="r in info.links.filter(i=>i.kind===kind)" :key="r.id" @click="ctrl.jump(r)">
                  <span><small>#{{r.id}} {{r.mine?' · 我负责':''}}</small><b>{{r.title}}</b></span>
                  <span>{{r.detail}}　→</span>
                </button>
                <small v-if="!info.links.some(i=>i.kind===kind)">暂无关联记录</small>
              </template>
              <details v-if="info?.risk" :open="s.role==='发版'">
                <summary>整个版本 · {{info.risk.level}}（{{info.risk.issues.length}} 类提醒）</summary>
                <p v-for="i in info.risk.issues" :key="i.code">{{i.bad?'阻断':'关注'}} · {{i.title}}（{{i.ids.length}}）　{{i.advice}}</p>
              </details>
            </section>
            <section v-else-if="s.tab==='changes'">
              <div v-if="data.restricted" class="sp-warn">当前账号无权查看本轮完整资料，请联系团队负责人核实权限。</div>
              <div v-else>
                <div class="sp-flex">
                  <h4>{{data.round_id?'评审第 '+data.round_id+' 轮 · 对比现行 PRD':'本地需求 · 未关联评审版本'}}</h4>
                  <i></i><button v-if="data.can_model" @click="ctrl.prepare('review')">AI 评审</button>
                </div>
                <p class="sp-dim">本地检查不调用模型。现行文档的修改不会替换已评审的版本。</p>
                <article v-for="d in data.documents" :key="d.feature_id" class="sp-box">
                  <b>{{d.name}}</b> · 修订 #{{d.revision_id}} → #{{d.current_revision_id||'待核实'}}
                  <span class="sp-tag">{{d.changed?'有变化':'无变化'}}</span>
                  <small>{{d.previous_module && d.previous_module!==d.module ? d.previous_module+' → ':''}}{{d.module}} {{d.design_changes?' · 原型快照已变更':''}}</small>
                  <p v-for="(t,i) in d.removed" :key="'old'+i" class="sp-old">− {{t}}</p>
                  <p v-for="(t,i) in d.added" :key="'new'+i" class="sp-new">+ {{t}}</p>
                  <small v-if="d.truncated">仅列部分差异，请核对完整原文。</small>
                </article>
                <details v-if="snapshot.prd||snapshot.design||snapshot.prototype||snapshot.design_titles?.length||snapshot.product_review||snapshot.technical_review">
                  <summary>评审资料与技术设计</summary>
                  <template v-for="(label,key) in {prd:'PRD 补充',prototype:'原型',product_review:'产品评审',design:'技术设计',technical_review:'技术评审'}">
                    <p v-if="snapshot[key]"><b>{{label}}</b>　{{snapshot[key]}}</p>
                  </template>
                  <p v-for="t in snapshot.design_titles">关联设计 · {{t}}</p>
                </details>
                <ai-receipt v-if="s.ai" :result="s.ai"></ai-receipt>
                <template v-for="(rows,source) in {'AI 评审建议':s.ai?.findings,'本地核对':data.findings}">
                  <h4 v-if="rows">{{source}} · {{rows.length}}</h4>
                  <article v-for="f in rows" class="sp-box"><span class="sp-tag">{{f.level}}</span><b>{{f.title}}</b><p>{{f.detail}}</p></article>
                </template>
                <p v-if="s.ai?.truncated" class="sp-warn">模型仅核对了部分资料，请结合原文复查。</p>
                <h4>需核对的影响范围</h4>
                <p v-for="i in data.impacts" :key="i.key"><b>{{i.role}} · {{i.owner||'待指派'}}</b>　{{i.reason}}</p>
                <button v-if="data.impacts.length" @click="ctrl.select('checks')">选择复核人 →</button>
              </div>
            </section>
            <section v-else-if="s.tab==='criteria'">
              <div v-if="data.coverage" class="sp-tip">
                <b>有效依据 {{data.coverage.verified}} / {{data.coverage.total}}</b>（含人工核验 {{data.coverage.manual}} 项）
                · 缺失 {{data.coverage.missing}} · 失效 {{data.coverage.stale}}
                <small>{{data.round_id?'评审第 '+data.round_id+' 轮':'本地需求'}} · 文字匹配只提供线索。计划整体通过也需逐条核对。</small>
                <small v-if="data.can_bind">勾选同一次核验覆盖的标准，在下方登记。请勿填写密钥和个人信息。</small>
                <small v-else>由持有测试和评审资料权限的测试执行人从测试中到发布前登记。</small>
              </div>
              <article v-if="snapshot.analysis_job" class="sp-box">
                <div class="sp-flex">
                  <b>本轮小卡任务</b>
                  <span class="sp-tag">{{statusLabels?.[snapshot.analysis_job.status]||'待核对'}}</span>
                  <span>{{snapshot.analysis_job.point_count}} 个测试点 · {{snapshot.analysis_job.draft_count}} 条草稿</span>
                  <button :disabled="s.writing||!!s.pending||jobBusy" @click="openJob(snapshot.analysis_job)">打开小卡任务</button>
                </div>
                <details v-if="snapshot.analysis_job.accepted.length">
                  <summary>可追溯的采纳记录（{{snapshot.analysis_job.accepted.length}}）</summary>
                  <p v-for="link in snapshot.analysis_job.accepted" :key="link.case_id">
                    {{link.point_ids.join('、')}} → 用例 #{{link.case_id}}
                    <small v-if="link.revision!==1">已修订，请重新核对测试点</small>
                  </p>
                </details>
              </article>
              <article v-for="(c,i) in data.criteria" :key="i" class="sp-box">
                <label class="sp-flex">
                  <input v-if="data.can_bind" type="checkbox" v-model="s.binding.ordinals" :value="c.ordinal">
                  <span class="sp-tag">{{({verified:'有效',stale:'已失效',missing:'缺少依据'})[c.state]||c.status}}</span>
                  <b>{{i+1}}. {{c.text}}</b>
                </label>
                <p v-if="c.state==='stale'" class="sp-old">核对评审范围、用例修订和最新执行，再重新登记。</p>
                <div v-if="c.proof">
                  <p v-if="c.proof.case_id">测试任务 #{{c.proof.task_id}} → 计划 #{{c.proof.plan_id}} → 用例 #{{c.proof.case_id}} r{{c.proof.case_revision}} → 执行 #{{c.proof.execution_id}}
                    {{c.proof.title}} {{c.proof.executed_by}} {{stamp(c.proof.executed_at)}}</p>
                  <p v-else>测试任务 #{{c.proof.task_id}} → 人工核验 · {{c.proof.reference}}</p>
                  <p v-if="c.proof.point_ids?.length">原测试点 · {{c.proof.point_ids.join('、')}}</p>
                  <p v-if="c.proof.result">{{c.proof.result}}</p>
                  <small>依据 #{{c.proof.id}} · 成员 #{{c.proof.actor_id}} · {{stamp(c.proof.recorded_at)}}</small>
                </div>
                <details v-if="c.evidence.length"><summary>{{c.status}} · 查看匹配线索</summary><p v-for="e in c.evidence">{{e}}</p></details>
              </article>
              <form v-if="data.can_bind&&data.criteria.length" class="sp-box" @submit.prevent="ctrl.prepare('evidence')">
                <div class="sp-flex">
                  <b>已选 {{s.binding.ordinals.length}} 项</b>
                  <select v-model="s.binding.execution_id" aria-label="核验方式" required>
                    <option disabled :value="null">选择通过的执行记录或人工核验</option>
                    <option :value="0">人工核验</option>
                    <option v-for="run in data.executions" :key="run.execution_id" :value="run.execution_id">计划 #{{data.plan_id}} · 用例 #{{run.case_id}} r{{run.case_revision}} · {{run.title}} · 执行 #{{run.execution_id}} {{stamp(run.executed_at)}} {{run.executed_by}}</option>
                  </select>
                  <input v-if="s.binding.execution_id===0" v-model.trim="s.binding.reference" maxlength="200" required aria-label="人工记录编号" placeholder="人工记录编号或脱敏链接">
                </div>
                <small v-if="!data.executions.length">暂无可用执行。可先跟踪或绑定计划，按当前修订和计划环境执行通过后再刷新。</small>
                <textarea v-model.trim="s.binding.result" rows="2" maxlength="500" :required="s.binding.execution_id===0" aria-label="实际验证结果" placeholder="填写实际验证结果。人工核验时必填，至少 5 字"></textarea>
                <button class="sp-primary" type="submit" :disabled="!s.binding.ordinals.length||s.binding.ordinals.length>200||s.binding.execution_id===null||(s.binding.execution_id===0&&(!s.binding.reference||s.binding.result.length<5))">登记验收依据</button>
                <small v-if="s.binding.ordinals.length>200">每次最多登记 200 项。</small>
              </form>
              <p v-if="!data.criteria.length" class="sp-empty">{{data.restricted?'本轮资料受限。':'未找到可核对的验收标准。'}}</p>
              <p v-if="!snapshot.analysis_job&&snapshot.analysis_job_ids?.length">关联分析任务 · {{snapshot.analysis_job_ids.join('、')}}</p>
              <button @click="ctrl.select('checks')">查看协同复核 →</button>
            </section>
            <section v-else>
              <template v-if="data.can_request">
                <h4>选择复核人</h4>
                <label v-for="i in data.impacts" :key="i.key" class="sp-check">
                  <input type="checkbox" v-model="s.keys" :value="i.key" :disabled="!i.owner_id||enrolled(i.key)">
                  <span><b>{{i.role}} · {{i.owner||'待指派'}}</b>{{enrolled(i.key)?' · 复核中':''}}<small>{{i.reason}}</small></span>
                </label>
                <textarea aria-label="复核说明" v-model="s.note" rows="2" maxlength="500" placeholder="说明本次纳入范围及需要核实的内容"></textarea>
                <button class="sp-primary" :disabled="!s.note.trim()||!s.keys.length" @click="ctrl.prepare('request')">发起复核</button>
              </template>
              <p class="sp-tip" v-else>{{data.request_hint||'当前仅可查看有权访问的复核记录。'}}</p>
              <h4>复核记录 · {{data.history.length}}</h4>
              <article class="sp-box" v-for="h in data.history" :key="h.id">
                <small>{{stamp(h.created_at)}} · {{h.creator}} {{h.stale?' · 依据已变化，仅供追溯':''}}</small>
                <p><b>{{h.note}}</b></p>
                <div v-for="r in h.items" :key="r.key" class="sp-reply">
                  <b>{{r.role}} · {{r.owner}}</b>　{{status(r.status)}}
                  <p v-if="r.result">{{r.result}}</p>
                  <template v-if="r.can_reply">
                    <textarea aria-label="复核结论" maxlength="500" rows="2" placeholder="填写核实结果、依据或待解决的问题" v-model="s.replies[h.id+':'+r.key]"></textarea>
                    <button class="sp-primary" :disabled="!s.replies[h.id+':'+r.key]?.trim()" @click="ctrl.prepare('reply',h,r)">提交复核</button>
                  </template>
                </div>
              </article>
              <small v-if="!data.history.length">尚无复核记录。</small>
            </section>
          </div>
        </template>
      </div>
    </el-dialog>`
  }
  return {Center,useStoryDesk}
})()
