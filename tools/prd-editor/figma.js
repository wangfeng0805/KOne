// Match only a single Figma document URL. Keep prose and code on the normal paste path.
export function figmaLink(value){
  if(typeof value!=='string'||!/^https:\/\/(?:www\.)?figma\.com\/(?:design|file|proto)\/[\w-]+(?:[/?#][^\s<>"\\]*)?$/i.test(value))return null
  return new URL(value)
}

function linkNode(url,text){
  // Keep URL punctuation from breaking Markdown (including table cells).
  const href=url.href.replace(/[()|\[\]]/g,encode)
  function encode(char){return '%'+char.charCodeAt(0).toString(16).toUpperCase()}
  return {type:'text',text,marks:[{type:'link',attrs:{href}}]}
}

function label(value){
  return String(value||'').replace(/[\s\u0000-\u001f]+/g,' ').replace(/[\[\]\\|<>]/g,' ').trim().slice(0,300)
}

// Use the existing inline image and standard Markdown marks so undo, revisions,
// preview and knowledge publication all see the same caption and original link.
export function figmaContent(data,source,inTable){
  if(!data)return [linkNode(source,'Figma 原稿')]
  const title=label(data.title)||'Figma 设计稿'
  const version=label(data.version)||'未知'
  const date=new Date(data.fetched_at)
  if(!data.fetched_at||!Number.isFinite(date.getTime()))throw Error('未获取到快照时间，请重试')
  const stamp=date.toISOString().slice(0,16).replace('T',' ')+' UTC'
  const image={type:'image',attrs:{src:data.url,alt:title}}
  const caption=[{type:'text',text:title+' · '},linkNode(source,'Figma 原稿'),
    {type:'text',text:' · 版本 '+version+' · 读取于 '+stamp}]
  if(inTable)return [image,{type:'text',text:' '},...caption]
  return [{type:'paragraph',content:[image]},{type:'paragraph',content:caption}]
}

export const FigmaDialog={
  props:['initial','api','endpoint','insert'],
  emits:['close','busy'],
  setup(props,{emit}){
    const {ref,computed,onBeforeUnmount}=Vue
    const visible=ref(true),loading=ref(false),error=ref(''),url=ref(props.initial)
    const frames=ref([]),choice=ref(''),fileName=ref(''),field=ref(null)
    const link=computed(()=>figmaLink(url.value.trim()))
    const selectFile=computed(()=>link.value && !link.value.searchParams.get('node-id') && !frames.value.length)
    const controller=new AbortController()
    onBeforeUnmount(()=>controller.abort())
    function clear(){
      choice.value='';frames.value=[];fileName.value='';error.value=''
    }
    async function submit(onlyLink=false){
      if(loading.value)return
      error.value=''
      if(!link.value){error.value='请填写有效的 Figma 设计稿、文件或原型链接';return}
      const target=choice.value||url.value.trim()
      if(onlyLink){
        try{
          props.insert(null,figmaLink(target))
          visible.value=false
        }catch(e){error.value=e.message}
        return
      }
      if(frames.value.length&&!choice.value){error.value='请选择要插入的画框';return}
      const {signal}=controller
      loading.value=true;emit('busy',true)
      try{
        const data=await props.api(props.endpoint,{method:'POST',json:{url:target},quiet:true,signal})
        if(signal.aborted||!visible.value)return
        if(!data.node_id&&!data.url&&Array.isArray(data.frames)){
          clear()
          frames.value=data.frames.filter(f=>figmaLink(f?.url)?.searchParams.get('node-id'))
          if(!frames.value.length)throw Error('未找到可用画框，请在 Figma 中选中画框并复制链接')
          fileName.value=data.title
          return
        }
        const source=figmaLink(data.source_url)
        if(!source?.searchParams.get('node-id')||!data.url)throw Error('未获取到设计节点，请重新复制画框链接')
        props.insert(data,source)
        visible.value=false
      }catch(e){
        if(!signal.aborted)error.value=e.message||'读取 Figma 失败，请检查链接和访问权限后重试'
      }finally{
        loading.value=false;emit('busy',false)
      }
    }
    return {visible,loading,error,url,frames,choice,fileName,field,selectFile,clear,submit,
      cancel(){controller.abort();visible.value=false}}
  },
  template:`
    <el-dialog v-model="visible" title="插入 Figma 设计稿" append-to-body width="min(94vw,500px)"
      class="pd-figma-dialog" :close-on-click-modal="false" @open-auto-focus="field?.focus()"
      @close="cancel" @closed="$emit('close')">
      <label>Figma 链接
        <input ref="field" type="url" v-model="url" :disabled="loading" placeholder="https://www.figma.com/design/…"
          @input="clear" @keydown.enter.prevent="submit()">
      </label>
      <p>粘贴画框链接可直接插入。整份文件需先选择画框。快照保留本次版本，不会随原稿更新。</p>
      <label v-if="frames.length">画框
        <select v-model="choice" :disabled="loading" @change="error=''">
          <option disabled value="">请选择画框</option>
          <option v-for="f in frames" :key="f.url" :value="f.url">{{f.name}}</option>
        </select>
      </label>
      <p v-if="fileName">{{fileName}} · {{frames.length}} 个画框</p>
      <p v-if="loading" role="status">正在读取 Figma…</p>
      <div v-if="error" role="alert" class="pd-error">{{error}}</div>
      <template #footer>
        <el-button @click="cancel">取消</el-button>
        <el-button :disabled="loading" @click="submit(true)">仅插入链接</el-button>
        <el-button type="primary" :loading="loading" :disabled="!!frames.length&&!choice" @click="submit()">{{selectFile?'读取画框':'插入快照'}}</el-button>
      </template>
    </el-dialog>`
}
