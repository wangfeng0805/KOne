// Resolve PRD text and private images on demand, always against the pinned revision.
;(() => {
  const {ref,computed,inject,onBeforeUnmount,onMounted,watch} = Vue
  const stamp = value => (value || '').replace('T',' ').slice(0,16)
  const link = value => /^https?:\/\/[^\s<>]+$/i.test(value)
  const Snapshot = {
    props:['design','doc'],
    setup(p) {
      const {api} = inject('deliveryReview')
      const src=ref(''), error=ref(''), busy=ref(false)
      const controller = new AbortController()
      async function toggle() {
        if (src.value) { URL.revokeObjectURL(src.value); src.value=''; return }
        const {url} = p.design
        const match = /^\/api\/enterprise\/features\/(\d+)\/images\/[0-9a-f]{32}\?library_id=(\d+)$/.exec(url)
        if (!match || +match[1]!==p.doc.feature_id || +match[2]!==p.doc.library_id) {
          error.value='快照与评审文档不匹配。'
          return
        }
        busy.value=true
        error.value=''
        try {
          const response=await api(url,{quiet:true,signal:controller.signal})
          const blob=await response.blob()
          if (!/^image\/(png|jpeg|webp)$/.test(blob.type)) throw Error('无法读取快照，请检查文档权限。')
          if (!controller.signal.aborted) src.value=URL.createObjectURL(blob)
        } catch(e) { error.value=e.message }
        finally { busy.value=false }
      }
      onBeforeUnmount(()=>{controller.abort(); if(src.value)URL.revokeObjectURL(src.value)})
      return {src,error,busy,toggle,link}
    },
    template:`
      <div class="rdr-design">
        <div class="rd-bar">
          <span>Figma · {{ design.title || '设计稿' }} · {{ design.version || '未标版本' }} · 节点 {{ design.node_id }}</span>
          <button type="button" class="rd-link" @click="toggle" :disabled="busy">{{ busy ? '读取中…' : src ? '收起快照' : '查看快照' }}</button>
          <a v-if="link(design.source_url)" class="rd-link" :href="design.source_url" target="_blank" rel="noopener noreferrer">Figma 原稿</a>
        </div>
        <img v-if="src" :src="src" :alt="design.title || 'Figma 设计快照'">
        <div v-if="error" class="rdr-error" role="alert">{{ error }}</div>
      </div>`
  }
  function useComparison(p) {
    const {api,projectId}=inject('deliveryReview')
    const diff=ref(null), comparing=ref(false), diffError=ref('')
    const query=computed(()=>{
      const {library_id,feature_id,revision_id}=p.doc
      const params={project_id:projectId.value,library_id,feature_id,revision_id}
      if(p.roundId)Object.assign(params,{story_id:p.storyId,round_id:p.roundId})
      return new URLSearchParams(params).toString()
    })
    let controller
    function close(){
      controller?.abort()
      diff.value=null
      diffError.value=''
      comparing.value=false
    }
    // Reopen against the current publication and permissions, including for old rounds.
    watch(query,close,{flush:'sync'})
    onBeforeUnmount(close)
    async function toggleDiff(){
      if(diff.value || comparing.value){close();return}
      controller=new AbortController()
      const {signal}=controller
      comparing.value=true
      diffError.value=''
      try {
        const result=await api('/api/delivery/review-diff?'+query.value,{quiet:true,signal})
        if(!signal.aborted)diff.value=result
      } catch(e) {if(!signal.aborted)diffError.value=e.message}
      finally {if(!signal.aborted)comparing.value=false}
    }
    return {diff,comparing,diffError,toggleDiff}
  }
  const Comparison = {
    props:['diff'],
    template:`
      <section class="rdr-diff" aria-label="PRD 版本对比" tabindex="0">
        <div v-if="!diff.available">{{ diff.reason }}</div>
        <template v-else>
          <div class="rd-bar">
            <b>生效版 R{{ diff.baseline }} → 所选版 R{{ diff.target }}</b>
            <span v-if="diff.same">正文一致</span>
            <span v-else-if="diff.coarse">仅展示变更区间，区间内可能包含未改动的行。</span>
            <span v-else>删除 {{ diff.removed }} 行 · 新增 {{ diff.added }} 行</span>
          </div>
          <p v-if="diff.target < diff.baseline" class="rdr-error">所选版本早于当前生效版。</p>
          <template v-if="!diff.same">
            <div v-for="d in diff.designs" class="rdr-change" :class="d.side">
              <b>{{ d.side==='before' ? '移除' : '新增' }} Figma</b>
              <span>{{ d.title }} · {{ d.version || '未标版本' }} · 节点 {{ d.node_id }}</span>
            </div>
            <div v-for="line in diff.lines" class="rdr-change" :class="line.side">
              <b>{{ line.side==='before' ? (diff.coarse?'原':'−') : (diff.coarse?'新':'+') }} {{ line.number }}</b>
              <span>{{ line.text || '（空行）' }}</span>
            </div>
            <p v-if="!diff.lines.length && !diff.designs.length">正文的配图引用或换行有变化，请查看正文核对。</p>
            <p v-if="diff.truncated || diff.coarse" class="rd-muted">对比已节选，请结合「查看正文」核对完整内容。</p>
          </template>
        </template>
      </section>`
  }
  const ReviewDocument = {
    props:['doc','storyId','roundId'], components:{Snapshot,Comparison,PrdPublication:window.PrdPublication},
    setup(p) {
      const {api} = inject('deliveryReview')
      const loaded=ref(null), busy=ref(false), error=ref(''), show=ref(false)
      const designs=computed(()=>p.doc.designs || loaded.value?.designs)
      async function toggle() {
        if (loaded.value) {show.value=!show.value; return}
        const {feature_id,revision_id,library_id}=p.doc
        busy.value=true
        error.value=''
        try {
          loaded.value=await api('/api/enterprise/features/'+feature_id+'/revisions/'+revision_id+'?library_id='+library_id,{quiet:true})
          show.value=true
        } catch(e) {error.value=e.message}
        finally {busy.value=false}
      }
      const body=computed(()=>(loaded.value?.current_prd || '').replace(
        /!\[([^\]\n]*)\]\(\/api\/enterprise\/features\/\d+\/images\/[0-9a-f]{32}\?library_id=\d+\)/g,
        (_,title)=>'【'+(title || 'PRD 插图')+'】'))
      return {busy,error,show,body,designs,toggle,...useComparison(p)}
    },
    template:`
      <div class="rdr-document">
        <div class="rd-bar">
          <span class="rd-tag">PRD · R{{ doc.revision_id }}</span>
          <b>{{ doc.name }}</b>
          <prd-publication v-if="doc.publication_status" :status="doc.publication_status"/>
          <span v-if="doc.updated" class="rd-tag warn">与现行 PRD 不同</span>
          <button type="button" class="rd-link" @click="toggle" :aria-expanded="show" :disabled="busy">{{ busy ? '读取中…' : show ? '收起正文' : '查看正文' }}</button>
          <button v-if="doc.published_revision_id || roundId" type="button" class="rd-link"
                  @click="toggleDiff" :aria-expanded="!!diff">{{ comparing ? '取消对比' : diff ? '收起对比' : diffError ? '重试对比' : '对比生效版' }}</button>
          <slot/>
        </div>
        <div class="rd-muted">{{ [doc.product,doc.module_name,doc.version].filter(Boolean).join(' / ') }}</div>
        <div v-if="error" class="rdr-error" role="alert">{{ error }}</div>
        <div v-if="comparing" role="status" class="rd-muted">正在对比生效版…</div>
        <div v-if="diffError" class="rdr-error" role="alert">{{ diffError }}</div>
        <comparison v-if="diff" :diff="diff"/>
        <div v-if="show" class="rdr-body" tabindex="0">{{ body }}</div>
        <snapshot v-for="design in designs" :key="design.url" :design="design" :doc="doc"/>
        <div v-if="designs && !designs.length" class="rd-muted">此版本未附 Figma 快照</div>
      </div>`
  }
  window.DeliveryRevisionPicker = {
    components:{ReviewDocument}, emits:['selection','pending'],
    setup(_, {emit}) {
      const {api,libraryId,projectId}=inject('deliveryReview')
      const options=ref(null), loading=ref(false), error=ref('')
      const feature=ref(0), revision=ref(0), chosen=ref([])
      const available=computed(()=>(options.value?.items || []).filter(doc=>!chosen.value.some(x=>x.feature_id===doc.feature_id)))
      const selected=computed(()=>available.value.find(x=>x.feature_id===feature.value))
      const outdated=(doc,id)=>id < (doc?.published_revision_id || 0)
      const changed=doc=>!options.value?.items.some(item=>item.feature_id===doc.feature_id &&
        item.updated_at===doc.updated_at && !outdated(item,doc.revision_id) && item.revisions.some(r=>r.id===doc.revision_id))
      async function load() {
        feature.value=0
        error.value=''
        loading.value=true
        try {
          const query=new URLSearchParams({project_id:projectId.value,library_id:libraryId.value || 0})
          options.value=await api('/api/delivery/review-options?'+query,{quiet:true})
        } catch(e) {error.value=e.message}
        finally {loading.value=false}
      }
      watch(feature,()=>{revision.value=0})
      watch(()=>loading.value || !!feature.value || chosen.value.some(changed),blocked=>emit('pending',blocked))
      function add() {
        if(!selected.value || !revision.value || outdated(selected.value,revision.value))return
        chosen.value.push({...selected.value,revision_id:revision.value,library_id:options.value.library_id})
        feature.value=0
      }
      watch(chosen,items=>emit('selection',items.map(({feature_id,revision_id,updated_at,library_id})=>
        ({feature_id,revision_id,expected_updated_at:updated_at,library_id}))),{deep:true})
      return {options,loading,error,feature,revision,chosen,available,selected,load,add,stamp,changed,outdated}
    },
    template:`
      <section class="rd-wide rdr-panel">
        <div class="rd-bar">
          <button v-if="!options" type="button" class="rd-btn" :disabled="loading" @click="load">{{ loading ? '加载中…' : '关联 PRD 评审版本' }}</button>
          <template v-else>
            <strong>关联 PRD 评审版本 · {{ chosen.length }} / 10</strong>
            <button type="button" class="rd-link" :disabled="loading" @click="load">{{ loading ? '加载中…' : '刷新版本' }}</button>
          </template>
        </div>
        <div v-if="error" role="alert" class="rdr-error">{{ error }}</div>
        <p>产品评审通过后，系统会将所选版本同步到 AI 知识库。仅手填的正文和链接不会同步。</p>
        <p class="rd-muted">添加版本后，点「查看正文」核对正文和 Figma 快照。技术评审通过后可委派小卡生成测试覆盖矩阵。</p>
        <template v-if="options">
          <p v-if="!options.items.length">暂无可选版本。请先在产品知识库保存相应产品的 PRD。</p>
          <div v-else-if="available.length && chosen.length<10" class="rdr-picker">
            <label>PRD 文档
              <select aria-label="PRD 文档" v-model="feature">
                <option :value="0">选择文档</option>
                <option v-for="doc in available" :key="doc.feature_id" :value="doc.feature_id">{{ [doc.name, doc.product, doc.module_name, doc.version, '#'+doc.feature_id].filter(Boolean).join(' · ') }}</option>
              </select>
            </label>
            <label>评审版本
              <select aria-label="评审版本" v-model="revision" :disabled="!feature">
                <option :value="0">选择版本</option>
                <option v-for="r in selected?.revisions" :key="r.id" :value="r.id" :disabled="outdated(selected,r.id)">R{{ r.id }} · {{ stamp(r.created_at) }} · {{ r.actor }} · {{ r.chars }} 字</option>
              </select>
            </label>
            <button class="rd-btn" type="button" :disabled="!revision" @click="add">添加版本</button>
          </div>
          <p v-if="selected?.published_revision_id" class="rd-muted">已发布 R{{ selected.published_revision_id }}，更早版本不能再送审。</p>
          <p v-if="feature" class="rd-muted">请选好版本后点「添加版本」，或将文档重置为「选择文档」。</p>
          <template v-for="(doc,index) in chosen" :key="doc.revision_id">
            <p v-if="changed(doc)" class="rdr-error" role="alert">《{{ doc.name }}》已更新或不可用，请移除后重新选择。<button type="button" class="rd-link" @click="chosen.splice(index,1)">移除</button></p>
            <review-document v-else :doc="doc">
              <button type="button" class="rd-link" @click="chosen.splice(index,1)">移除</button>
            </review-document>
          </template>
        </template>
      </section>`
  }
  const ReviewRound = {
    props:['item','storyId'],components:{ReviewDocument},
    setup(){return {stamp,link,personName:inject('deliveryReview').personName}},
    template:`
      <section class="rdr-round">
        <div class="rd-bar">
          <strong>评审 #{{ item.round_id }}</strong>
          <span class="rd-tag" :class="{ok:item.status==='已通过'}">{{ item.status }}</span>
          <span class="rd-muted">{{ personName(item.submitted_by) }} · {{ stamp(item.submitted_at) }}</span>
        </div>
        <p v-if="item.restricted" class="rdr-error" role="alert">无权查看本轮 PRD。请联系管理员核对文档权限，或退回产品修改。</p>
        <template v-else>
          <details v-if="item.criteria">
            <summary>提交时的需求与验收标准</summary>
            <b>{{ item.title }}</b>
            <p>{{ item.description }}</p>
            <p><b>验收标准　</b>{{ item.criteria }}</p>
          </details>
          <review-document v-for="doc in item.documents" :key="doc.revision_id" :doc="doc" :story-id="storyId" :round-id="item.round_id"/>
          <template v-for="[key,title] in [['prd','PRD 补充'],['prototype','原型链接'],['design','技术设计']]" :key="key">
            <p v-if="item[key]"><b>{{ title }}　</b><a v-if="link(item[key])" class="rd-link" :href="item[key]" target="_blank" rel="noopener noreferrer">{{ item[key] }}</a><template v-else>{{ item[key] }}</template></p>
          </template>
          <template v-for="[review,label] in [[item.product_review,'产品评审'],[item.technical_review,'技术评审']]" :key="label">
            <p v-if="review"><b>{{ label }} · {{ review.passed ? '通过' : '退回' }}</b>　{{ personName(review.by) }} · {{ stamp(review.at) }}<br>{{ review.note }}</p>
          </template>
        </template>
      </section>`
  }
  window.DeliveryReviewMaterials = {
    props:['story','history'],emits:['access'],components:{ReviewRound},
    setup(p,{emit}) {
      const {api,projectId}=inject('deliveryReview')
      const items=ref([]), busy=ref(false), error=ref('')
      const active=computed(()=>items.value.find(item=>item.round_id===p.story.review_round_id))
      const previous=computed(()=>items.value.filter(item=>item!==active.value))
      async function load() {
        busy.value=true
        error.value=''
        try {
          const query=new URLSearchParams({project_id:projectId.value,story_id:p.story.id})
          items.value=(await api('/api/delivery/reviews?'+query,{quiet:true})).items
          if(p.story.review_round_id && !active.value)throw Error('评审已变更，请刷新页面。')
          emit('access',!!active.value && !active.value.restricted)
        } catch(e) {error.value=e.message}
        finally {busy.value=false}
      }
      onMounted(load)
      return {load,busy,error,active,previous}
    },
    template:`
      <section class="rd-wide rdr-panel">
        <strong>评审资料</strong>
        <p v-if="busy" role="status">正在读取评审资料…</p>
        <p v-else-if="error" role="alert" class="rdr-error">{{ error }} <button type="button" class="rd-link" @click="load">重试</button></p>
        <template v-else>
          <review-round v-if="active" :item="active" :story-id="story.id"/>
          <details v-if="history && previous.length">
            <summary>历次评审 · {{ previous.length }}</summary>
            <review-round v-for="item in previous" :key="item.round_id" :item="item" :story-id="story.id"/>
          </details>
        </template>
      </section>`
  }
})()

// The table submits directly to the idempotent endpoint. Only an open drawer
// asks for current progress, avoiding one request per story on every refresh.
window.DeliveryDelegate = {
  props:['story','compact'],
  setup(p) {
    const {api,projectId,jobs,openJob,statusLabels}=Vue.inject('deliveryReview')
    const args={project_id:projectId.value,story_id:p.story.id,round_id:p.story.review_round_id}
    const key=new URLSearchParams(args).toString()
    if(!jobs.has(key))jobs.set(key,{job:null,busy:false,error:'',lookupFailed:false})
    const state=jobs.get(key)
    const status=Vue.computed(()=>statusLabels.value?.[state.job?.status] || state.job?.status)
    let mounted=true
    Vue.onBeforeUnmount(()=>{mounted=false})
    async function request(start) {
      if(state.busy)return
      if(start && state.job?.job_id) {openJob(state.job); return}
      state.error=''
      state.busy=true
      state.job=null
      state.lookupFailed=false
      try {
        const path='/api/delivery/delegate'
        state.job=start ? await api(path,{method:'POST',json:args,quiet:true}) : await api(path+'?'+key,{quiet:true})
        if(start && mounted && state.job.job_id)openJob(state.job)
      } catch(e) {
        state.error=e.message
        state.lookupFailed=!start
      }
      finally {state.busy=false}
    }
    Vue.onMounted(()=>{if(!p.compact)request(false)})
    return {state,status,request}
  },
  template:`
    <div :class="['rdr-job',{'rd-context':!compact}]">
      <div v-if="state.job?.job_id" role="status">{{ state.job.worker_name || '小卡' }} · {{ status }}</div>
      <p v-else-if="!compact">小卡会按当前模型设置分析本轮评审资料和设计快照中的文字。生成的用例需人工采纳才入库。</p>
      <button type="button" class="rd-btn" :class="{small:compact,primary:!compact}" :disabled="state.busy" @click="request(!state.lookupFailed)">
        {{ state.busy ? '正在连接小卡…' : state.lookupFailed ? '重新读取小卡任务' : state.job?.job_id ? '打开小卡任务' : '委派小卡分析测试点并生成覆盖矩阵' }}
      </button>
      <div v-if="state.error" class="rdr-error" role="alert">{{ state.error }}</div>
    </div>`
}

// The server exposes this control only to a team's eligible QA or platform administrator.
window.DeliveryAutomation = {
  props:['settings','project'],
  emits:['saved','open'],
  setup(p,{emit}){
    const {api} = Vue.inject('deliveryReview')
    const confirming=Vue.ref(false), busy=Vue.ref(false), error=Vue.ref('')
    const modes={local:'本地模式',hybrid:'混合模式',cloud:'云端模式',chatgpt:'ChatGPT 模式'}
    Vue.watch(()=>p.settings,()=>{confirming.value=false; error.value=''})
    async function save(){
      if(busy.value)return
      busy.value=true
      error.value=''
      try{
        const next=await api('/api/delivery/delegate/automation',{
          method:'PUT',json:{project_id:p.project.id,enabled:!p.settings.enabled,
            expected_mode:p.settings.enabled?null:p.settings.current_mode},quiet:true
        })
        emit('saved',next)
        confirming.value=false
      }catch(e){error.value=e.message || '未保存，请重新加载后重试'}
      finally{busy.value=false}
    }
    return {confirming,busy,error,modes,save}
  },
  template:`
    <section class="rdr-panel rdr-automation" aria-label="评审通过后自动委派">
      <div class="rd-bar">
        <strong>评审通过后自动委派</strong>
        <span v-if="settings.mine" class="rd-tag">已开启 · 我的小卡 · {{ modes[settings.mode] }}</span>
        <span v-else-if="settings.enabled" class="rd-muted">团队已有其他负责人开启</span>
        <span v-else class="rd-muted">未开启 · 可逐条手动委派</span>
        <span class="rd-spacer"></span>
        <button v-if="settings.can_change && !confirming" type="button" class="rd-link" @click="confirming=true">
          {{settings.enabled?'关闭自动委派':'开启自动委派'}}
        </button>
      </div>
      <template v-if="confirming">
        <p v-if="settings.enabled">关闭后不再自动委派新需求，已提交的任务仍会继续。其他测试成员可接手开启。</p>
        <template v-else>
          <p>本团队仅一人可开启。今后关联 PRD 版本的研发需求通过产品和技术评审后，将交给您的小卡。已通过的轮次不补派。</p>
          <p>授权按{{ modes[settings.current_mode] || '当前模型模式' }}处理本轮需求、验收标准、PRD、技术设计和快照文字。不读取禅道关联任务、历史用例库、公司知识库或个人长期记忆。</p>
          <p v-if="settings.current_mode!=='local'">所选模式可能调用云端模型并产生费用，请确认本轮资料允许使用该模式。</p>
          <p>小卡自动分析并生成草稿、自检，疑点和审核进入您的待办。只有人工采纳才会入库。</p>
        </template>
        <div class="rd-bar">
          <button type="button" class="rd-btn small primary" :disabled="busy" @click="save">{{settings.enabled?'确认关闭':'确认开启'}}</button>
          <button type="button" class="rd-link" :disabled="busy" @click="confirming=false;error=''">取消</button>
        </div>
        <p v-if="error" role="alert" class="rdr-error">{{error}}</p>
      </template>
      <details v-if="settings.missed?.length" open>
        <summary>未入队（{{settings.missed.length}}） · 请打开需求详情手动委派</summary>
        <p v-for="item in settings.missed" :key="item.story_id">
          <button type="button" class="rd-link" @click="$emit('open',item.story_id)">SR #{{item.story_id}} · 第 {{item.round_id}} 轮</button>
          {{item.reason}}
        </p>
      </details>
    </section>`
}
