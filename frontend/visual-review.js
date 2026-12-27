// Authenticated, document-scoped review. No public asset URL or remote diagram renderer.
(() => {
  const {ref,computed,onBeforeUnmount,watch,nextTick} = Vue
  const {ElMessage,ElMessageBox} = ElementPlus
  const states = {idle:'未解析',queued:'排队中',running:'解析中',ready:'待核对',failed:'未完成'}
  const copy = value => JSON.parse(JSON.stringify(value))
  const active = i => ['queued','running'].includes(i?.status)

  window.VisualReview = {
    props: ['api','library','feature','archive','disabled','ids'],
    emits:['reviewed'],
    setup(props,{emit}) {
      const open=ref(false), data=ref(null), busy=ref(false), error=ref(''), page=ref('picture')
      const budget=ref(0), src=ref(''), flowUrl=ref(''), outline=ref(''), zoom=ref(100)
      const selected=ref(''), edited=ref(false), form=ref({}), frame=ref(''), moduleName=ref('')
      const batch=ref(null), progress=ref(null), highlight=ref(null), inspected=ref(false), mark=ref(null)
      const doc=computed(()=>props.feature||props.archive)
      const endpoint=computed(()=>'/api/enterprise/'+(props.feature?'features/':'archive/')+doc.value+'/reading?library_id='+props.library)
      const current=computed(()=>data.value?.images.find(i=>i.key===selected.value))
      const frames=computed(()=>data.value?.design?.frames||[])
      const running=computed(()=>active(current.value))
      const live=computed(()=>data.value?.images.some(active))
      let generation=0, timer, drawTimer, changed=false, imageKey=''
      function dispose(url) {
        if(url.value)URL.revokeObjectURL(url.value)
        url.value=''
      }
      function stop(){
        generation++
        clearTimeout(timer);clearTimeout(drawTimer)
        dispose(src);dispose(flowUrl)
        imageKey=''
        highlight.value=null
        if(changed){emit('reviewed');changed=false}
      }
      onBeforeUnmount(stop)
      watch([doc,()=>props.library],()=>{open.value=false;batch.value=null;progress.value=null;stop()})
      function close(done){
        if(!edited.value)return done()
        ElMessageBox.confirm('修改尚未保存，关闭后将丢失。','关闭图文核对',{confirmButtonText:'放弃修改',cancelButtonText:'继续核对'}).then(done).catch(()=>{})
      }
      async function discard(){
        if(!edited.value)return true
        try{await ElMessageBox.confirm('当前修改尚未保存，仍要切换吗？','保留修改',{confirmButtonText:'放弃修改',cancelButtonText:'继续核对'});return true}
        catch{return false}
      }
      function setForm(useCandidate){
        const item=current.value
        const g=(!useCandidate && item?.approved)||item?.graph||{}
        form.value=copy({text:g.description??g.text??'',nodes:g.nodes||[],edges:g.edges||[]})
        inspected.value=!!(useCandidate && item?.approved)
        edited.value=false
        highlight.value=null
      }
      function chooseFrame(id) {
        frame.value=id
        moduleName.value=frames.value.find(f=>f.id===id)?.module||''
      }
      async function load(key='',params=null,silent=false){
        const token=++generation
        clearTimeout(timer)
        if(!silent)busy.value=true
        error.value=''
        try{
          const r=await props.api(endpoint.value+(params||!key?'':'&key='+key),
            params?{method:'POST',json:{key,...params},quiet:true}:{quiet:true})
          if(token!==generation)return
          const old=current.value
          data.value=r
          selected.value=r.selected
          if(!silent||old?.revision!==current.value?.revision){
            if(!edited.value || !silent)setForm(params?.action==='parse'||(silent && active(old)))
          }
          if(params?.action==='approve'||params?.action==='withdraw'){
            changed=true
            ElMessage.success('已保存。已发布的知识需由管理员重新同步。')
          }else if(params?.action==='bind')ElMessage.success('已更新模块关联')
          else if(r.outcome)ElMessage.success('已排队 '+r.outcome.queued+' 张，跳过 '+r.outcome.skipped+' 张')
          if(!silent)chooseFrame(frames.value.find(f=>f.id===frame.value)?.id||frames.value[0]?.id||'')
          if(!current.value)page.value=r.design?.summary?'design':'native'
          else if(page.value==='design' && !r.design?.summary)page.value='picture'
          if(!silent && !r.images.length)dispose(src)
          if(current.value && imageKey!==selected.value){
            dispose(src);zoom.value=100
            const resp=await props.api(current.value.url,{quiet:true})
            const blob=await resp.blob()
            if(token!==generation)return
            if(!/^image\/(jpeg|png|webp|bmp|gif)$/i.test(blob.type))throw Error('原图暂不支持预览')
            src.value=URL.createObjectURL(blob)
            imageKey=selected.value
          }
        }catch(e){if(token===generation)error.value=e.message||'图文读取失败'}
        finally{
          if(token===generation){
            busy.value=false
            if(live.value && !error.value)timer=setTimeout(()=>load(selected.value,null,true),2600)
          }
        }
      }
      async function select(key){
        if(await discard())await load(key)
      }
      async function start(whole=false){
        if(!await discard())return
        if(budget.value>0){
          try{await ElMessageBox.confirm('本批最多调用模型 '+budget.value+' 次，按当前模式处理，云端可能计费。请确认有权处理这些图片。','使用视觉模型',{confirmButtonText:'开始解析',cancelButtonText:'取消'})}
          catch{return}
        }
        if(!props.ids)return load(whole?'':selected.value,{action:'parse',budget:budget.value})
        const token=++generation
        busy.value=true
        try{
          const r=await props.api('/api/enterprise/archive/batch-reading',{method:'POST',
            json:{ids:props.ids,library_id:props.library,budget:budget.value}})
          if(token!==generation)return
          batch.value=r;progress.value=null
          if(r.batch)poll(r.batch)
        }catch(e){error.value=e.message}
        finally{busy.value=false}
      }
      async function poll(id){
        const token=generation
        try{
          const r=await props.api('/api/enterprise/archive/batch-reading/'+id,{quiet:true})
          if(token!==generation)return
          progress.value=r
          if(r.pending)timer=setTimeout(()=>poll(id),2500)
        }catch(e){error.value=e.message}
      }
      function show(){
        stop();open.value=true;edited.value=false;error.value='';busy.value=false;data.value=null;page.value='picture'
        if(!props.ids)load()
        else if(batch.value?.batch)poll(batch.value.batch)
      }
      function addNode(){
        let i=form.value.nodes.length+1
        while(form.value.nodes.some(n=>n.id==='N'+i))i++
        form.value.nodes.push({id:'N'+i,label:''});edited.value=true
      }
      function removeNode(id) {
        if(form.value.edges.some(e=>e.source===id||e.target===id))return ElMessage.warning('请先修改或移除相连的连线')
        form.value.nodes=form.value.nodes.filter(n=>n.id!==id)
        edited.value=true
      }
      function addEdge(){
        const [a,b]=form.value.nodes
        form.value.edges.push({source:a.id,target:b.id,condition:''});edited.value=true
      }
      function locate(box){
        const g=current.value?.graph
        if(box?.length!==4||!g.width||!g.height)return
        const [x,y,w,h]=box
        highlight.value={left:100*x/g.width+'%',top:100*y/g.height+'%',width:100*w/g.width+'%',height:100*h/g.height+'%'}
        nextTick(()=>mark.value?.scrollIntoView({block:'center',inline:'center'}))
      }
      const graph=computed(()=>page.value==='native'?data.value?.native:form.value)
      watch(graph,()=>{
        clearTimeout(drawTimer)
        dispose(flowUrl)
        drawTimer=setTimeout(async()=>{
          const ns=graph.value?.nodes||[], es=graph.value?.edges||[]
          const clean=s=>String(s||'').replace(/[^\p{L}\p{N}_. ，。％%：？-]/gu,' ').slice(0,90)
          const index=new Map(ns.map((n,i)=>[n.id,'N'+i]))
          outline.value=ns.length?['flowchart TD',...ns.map((n,i)=>'N'+i+'["'+clean(n.label)+'"]'),
            ...es.filter(e=>index.has(e.source)&&index.has(e.target)).map(e=>index.get(e.source)+' -->'+
            (e.condition?'|'+clean(e.condition)+'|':'')+' '+index.get(e.target))].join('\n'):''
          if(!outline.value||ns.length>55||es.length>60)return
          try{
            const m=await import('/static/prd-diagram.js')
            if(!open.value)return
            dispose(flowUrl);flowUrl.value=m.diagram(outline.value)
          }catch{dispose(flowUrl)}
        },260)
      },{deep:true})
      async function save(withdraw=false){
        if(withdraw){
          try{await ElMessageBox.confirm('撤回后，下一次同步将不再包含这份确认内容。','撤回确认')}
          catch{return}
        }
        await load(selected.value,{action:withdraw?'withdraw':'approve',revision:current.value.revision||0,
          ...(!withdraw?form.value:{})})
      }
      return {open,show,stop,close,page,data,current,selected,select,load,src,zoom,highlight,mark,locate,form,edited,setForm,inspected,
        addNode,removeNode,addEdge,busy,live,running,states,save,budget,start,error,batch,progress,flowUrl,outline,frames,
        frame,chooseFrame,moduleName,bind:()=>load(selected.value,{action:'bind',frame:frame.value,module:moduleName.value})}
    },
    template:`
      <button type="button" class="vr-open" :disabled="disabled" @click="show">{{ids?'批量解析':'图文与影响'}}</button>
      <el-dialog v-model="open" :title="ids?'批量解析配图':'图文与影响'" :width="ids?'min(520px,94vw)':'min(1290px,96vw)'"
        append-to-body destroy-on-close class="vr-modal" top="4vh" :close-on-click-modal="false" :before-close="close" @closed="stop">
        <div class="vr-body" @keydown.stop @paste.stop>
          <p v-if="error" class="vr-note" role="alert">{{error}} <button v-if="!ids" @click="select('')">刷新</button></p>
          <nav v-if="data" class="vr-tabs">
            <button v-for="t in [['picture','原图核对',data.images.length],['native','正文流程',data.native.edges.length],['design','Figma 影响',data.design.frames?.length]]"
              :disabled="t[0]==='picture'&&!current || t[0]==='design'&&!data.design.summary"
              :aria-pressed="page===t[0]" @click="page=t[0]">{{t[1]}} {{t[2]||0}}</button>
            <span>仅分析已保存内容</span>
          </nav>
          <p v-if="ids">已选 {{ids.length}} 篇文档。按图片增量处理，每批最多 500 张。跳过已确认、已完成所选解析及排队中的图片。</p>
          <div v-if="ids || page==='picture'&&current" class="vr-actions">
            <select v-if="current" aria-label="选择配图" :value="selected" :disabled="busy" @change="select($event.target.value);$event.target.value=selected">
              <option v-for="(i,k) in data.images" :value="i.key">{{k+1}}. {{i.label}} · {{i.confirmed||i.approved?'已确认':states[i.status]||'未解析'}}</option>
            </select>
            <label>模型调用上限 <el-input-number size="small" v-model="budget" :min="0" :max="200" :precision="0"/></label>
            <el-button :disabled="busy||running||progress?.pending>0" type="primary" @click="start(false)">开始解析</el-button>
            <el-button v-if="data?.images.length>1" :disabled="busy||live" @click="start(true)">补齐本文配图</el-button>
            <span>{{budget?'按当前模式处理，云端可能计费':'0 次 · 仅本机 OCR'}}</span>
          </div>
          <div v-if="ids && batch" class="vr-note" role="status">
            本批排队 {{batch.queued}} 张，跳过 {{batch.skipped}} 张。
            <template v-if="progress">剩余 {{progress.pending}} 张 · 已用或预留 {{progress.used}} / {{progress.budget}} 次。
              <p v-if="progress.failed.length">请打开这些归档检查失败的图片并重试：{{progress.failed.join('、')}}</p>
              <p v-else-if="!progress.pending">处理结束，请在各文档的「图文与影响」中核对。</p>
            </template>
          </div>
          <p v-if="busy" role="status">正在读取…</p>
          <div v-if="page==='picture'&&current" class="vr-grid">
            <section class="vr-original">
              <div class="vr-row"><b>原图</b><span>{{current.graph?.width?current.graph.width+' × '+current.graph.height:''}}</span>
                <button @click="zoom=Math.max(50,zoom-25)">缩小</button><button @click="zoom=100;highlight=null">{{zoom}}%</button>
                <button @click="zoom=Math.min(500,zoom+25)">放大</button></div>
              <div class="vr-canvas"><div :style="{position:'relative',width:zoom+'%'}">
                <img v-if="src"  :src="src" :alt="current.label"><i v-if="highlight" ref="mark" :style="highlight"></i>
              </div></div>
            </section>
            <section class="vr-check">
              <div class="vr-row"><b>{{running?states[current.status]:current.approved?'已确认 · '+current.approved.actor:states[current.status]||'可手工补充'}}</b>
                <span v-if="current.graph?.calls">本次使用 {{current.graph.calls}} 次调用</span>
                <button v-if="current.approved&&current.graph?.text" :disabled="edited" @click="setForm(!inspected)">{{inspected?'查看已确认内容':'查看解析候选'}}</button>
              </div>
              <p v-if="running" role="status">后台处理中，可以先关闭窗口。完成后请核对数字、否定词和箭头方向。</p>
              <p v-if="current.graph?.cached_visual" class="vr-note">已复用本批相同图片的视觉解析。</p>
              <p v-if="current.message&&!current.graph?.cached_visual" class="vr-note">{{current.message}}</p>
              <p v-for="w in current.graph?.warnings" class="vr-note">{{w}}</p>
              <details v-if="current.graph?.ocr?.length"><summary>识别文字 · 点击定位原图</summary>
                <button v-for="w in current.graph.ocr" @click="locate(w.box)">{{w.text}}</button></details>
              <fieldset :disabled="busy||running" @input="edited=true" @change="edited=true">
                <strong>图片说明与业务规则</strong>
                <textarea aria-label="图片说明与业务规则" maxlength="60000" v-model="form.text" rows="6" placeholder="补充文字、前置条件、异常处理。无法辨认的内容请标注待确认。"></textarea>
                <div class="vr-row"><b>节点 · {{form.nodes.length}}</b><button @click="addNode">＋ 添加节点</button></div>
                <div v-for="n in form.nodes" :key="n.id" class="vr-edit">
                  <button :disabled="!n.box" @click="locate(n.box)" title="定位节点">{{n.id}}</button>
                  <input :aria-label="'节点 '+n.id" v-model="n.label" maxlength="500"><button @click="removeNode(n.id)">移除</button>
                </div>
                <div class="vr-row"><b>分支与流向 · {{form.edges.length}}</b><button :disabled="form.nodes.length<2" @click="addEdge">＋ 添加连线</button></div>
                <div v-for="(e,i) in form.edges" class="vr-edit">
                  <select aria-label="起点" v-model="e.source"><option v-for="n in form.nodes" :value="n.id">{{n.id}} {{n.label}}</option></select>
                  <input aria-label="分支条件" placeholder="条件" v-model="e.condition" maxlength="500">→
                  <select aria-label="终点" v-model="e.target"><option v-for="n in form.nodes" :value="n.id">{{n.id}} {{n.label}}</option></select>
                  <button @click="form.edges.splice(i,1);edited=true">移除</button>
                </div>
              </fieldset>
              <details v-if="outline" open><summary>流程预览与 Mermaid</summary><img v-if="flowUrl" :src="flowUrl" alt="还原流程"><p v-else>未生成预览，可核对下方流程文本。</p><pre>{{outline}}</pre></details>
              <div class="vr-confirm"><span>确认后才可随文档发布。已发布内容需重新同步。</span>
                <button v-if="current.approved" :disabled="busy||running" @click="save(true)">撤回确认</button>
                <el-button type="primary" :disabled="busy||running||(!form.text?.trim()&&!form.nodes.length)" @click="save(false)">确认并保存</el-button>
              </div>
            </section>
          </div>
          <section v-else-if="data && page==='native'" class="vr-report">
            <h3>正文中的流程 · {{data.native.nodes.length}} 个节点，{{data.native.edges.length}} 条分支</h3>
            <p v-for="w in data.native.warnings" class="vr-note">{{w}}</p>
            <img v-if="flowUrl" :src="flowUrl" alt="正文流程预览">
            <pre>{{data.native.text||'未发现可识别的原生流程图。请在正文中插入流程图或 Mermaid，保存后再核对。'}}</pre>
          </section>
          <section v-else-if="data && page==='design'" class="vr-report">
            <h3>{{data.design.summary}}</h3>
            <p>当前版本 {{data.design.version}} · 对比版本 {{data.design.previous_version||'暂无'}}</p>
            <p class="vr-note" v-for="w in data.design.warnings">{{w}}</p>
            <div v-if="frames.length" class="vr-actions">
              <select aria-label="画框" :value="frame" @change="chooseFrame($event.target.value)">
                <option v-for="f in frames" :value="f.id">{{f.page}} / {{f.name}} · {{f.component_count}} 个组件</option>
              </select>
              <input aria-label="业务模块" v-model="moduleName" maxlength="128" placeholder="留空恢复默认模块">
              <el-button :disabled="busy||edited" type="primary" @click="bind">绑定模块</el-button>
            </div>
            <details open v-if="data.design.changes.length"><summary>设计差异</summary><p v-for="v in data.design.changes">{{v}}</p></details>
            <details><summary>原型交互 · {{data.design.edges.length}}</summary>
              <p v-for="e in data.design.edges">{{frames.find(f=>f.id===e.source)?.name||e.source}} → {{frames.find(f=>f.id===e.target)?.name||e.target}} · {{e.kind}} {{e.condition}}</p>
            </details>
            <h3>建议核对的模块</h3>
            <p v-if="!data.design.candidates.length">未找到明确关联，仍需核对业务规则与未连线的页面。</p>
            <article v-for="c in data.design.candidates"><b>{{c.module}} · {{c.point}}</b><p>{{c.reason}} · {{c.source}} <a v-if="c.url" :href="c.url" rel="noopener noreferrer" target="_blank">查看画框 ↗</a></p></article>
          </section>
        </div>
      </el-dialog>`
  }
})()
