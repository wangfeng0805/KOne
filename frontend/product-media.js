// 每次打开原文独享一个会话。正文只能匹配获准的引用，不能指定要访问的 URL。
window.ProductMedia=(()=>{
  const {ref,onMounted,onBeforeUnmount,markRaw}=Vue
  function open(api,path,images){
    const index=new Map(),pending=new Map(),objects=new Set()
    const control=new AbortController()
    for(const item of images||[]){
      if(typeof item?.url!=='string'||typeof item.ref!=='string')continue
      const match=item.url.match(/^(\/api\/enterprise\/product-citations\/ek:\d+:\d+:\d+)\/images\/[a-f0-9]{32}(\?learn=true)?$/)
      if(!match||match[1]+(match[2]||'')!==path)continue
      index.set(item.ref,item)
    }
    // 懒加载只覆盖当前阅读区域，复用表格或多个段落引用的同一张图。
    const loaders=new WeakMap()
    let observer
    function observe(el,load){
      if(!window.IntersectionObserver){load();return}
      observer??=new IntersectionObserver(entries=>{
        for(const entry of entries)if(entry.isIntersecting){
          observer.unobserve(entry.target)
          loaders.get(entry.target)?.()
          loaders.delete(entry.target)
        }
      },{root:el.closest('.pq-text'),rootMargin:'240px'})
      loaders.set(el,load)
      observer.observe(el)
      return ()=>{observer.unobserve(el);loaders.delete(el)}
    }
    async function create(url,code,retry=true){
      if(control.signal.aborted)return
      let src
      if(code){
        const {diagram}=await import('./prd-diagram.js')
        if(control.signal.aborted)return
        // 本地绘制为静态图，绝不把 SVG 片段插进业务页面。
        src=diagram(code)
      }else{
        let res
        try{
          res=await api(url,{quiet:true,cache:'no-store',redirect:'error',signal:control.signal})
        }catch(err){
          if(!retry||err.status!==503)throw err
          await new Promise(resolve=>setTimeout(resolve,1200))
          return create(url,code,false)
        }
        const blob=await res.blob()
        if(control.signal.aborted)return
        if(!/^image\/(jpeg|png)$/i.test(blob.type)||!blob.size)throw Error('无效的预览图')
        src=URL.createObjectURL(blob)
      }
      objects.add(src)
      return src
    }
    // 限制长文档同时发起的请求数，避免多张 SVG 一起占满转换进程。
    const queue=[]
    let active=0
    function next(){
      if(active>=2||!queue.length)return
      active++
      const {item,resolve,reject}=queue.shift()
      create(item.url).then(resolve,reject).finally(()=>{active--;next()})
    }
    function load(item,code){
      const key=code?'diagram:'+code:item.url
      if(!pending.has(key))pending.set(key,code?create(null,code):new Promise((resolve,reject)=>{
        queue.push({item,resolve,reject})
        next()
      }))
      return pending.get(key)
    }
    function close(){
      control.abort()
      queue.splice(0).forEach(task=>task.resolve())
      observer?.disconnect()
      objects.forEach(src=>URL.revokeObjectURL(src))
      objects.clear()
      pending.clear()
    }
    return markRaw({index,observe,load,close})
  }

  const Figure={
    props:['session','picture','code','label'],
    setup(p){
      const frame=ref(null),src=ref(''),failed=ref(false),show=ref(false)
      let stop
      onMounted(()=>{
        stop=p.session.observe(frame.value,async()=>{
          try{src.value=await p.session.load(p.picture,p.code)}
          catch{failed.value=true}
        })
      })
      onBeforeUnmount(()=>stop?.())
      return {frame,src,failed,show}
    },
    template:`
      <span ref="frame" class="pq-figure" :class="{'pq-broken':failed}">
        <template v-if="failed">
          <span v-if="!code">{{label}} · 暂不可用</span>
          <template v-else>无法绘制流程图，已保留源码。<code>{{code}}</code></template>
        </template>
        <button v-else-if="src" type="button" class="pq-picture" :aria-label="'放大查看'+label" @click="show=true">
          <img :src="src" :alt="label" @error="failed=true" draggable="false"/>
          <span class="pq-caption"><span>{{label}}</span><span>放大查看</span></span>
        </button>
        <span v-else class="pq-loading">正在加载{{label}}…</span>
        <teleport v-if="show" to="body">
          <div class="pq-zoom"><el-image-viewer :url-list="[src]" hide-on-click-modal @close="show=false"/></div>
        </teleport>
      </span>`
  }
  return {open,Figure}
})()
