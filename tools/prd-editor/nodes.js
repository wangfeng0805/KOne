import Image from '@tiptap/extension-image'
import CodeBlock from '@tiptap/extension-code-block'
import { Marked } from 'marked'
import { Markdown } from '@tiptap/markdown'
import DOMPurify from 'dompurify'

// PRDs are Markdown, not arbitrary HTML. Never fetch document-supplied HTML resources.
export function markdown() {
  const parser = new Marked({tokenizer:{html(){},tag(){}}})
  return Markdown.configure({marked:parser,markedOptions:{breaks:true,gfm:true}})
}

export function pastedHTML(value){
  return DOMPurify.sanitize(value,{
    ALLOWED_TAGS:['p','b','i','strong','em','s','h1','h2','h3','h4','h5','h6','br','hr','pre','code',
      'ul','ol','li','blockquote','a','table','thead','tbody','tr','th','td','span','div'],
    ALLOWED_ATTR:['href','title'], ALLOW_DATA_ATTR:false
  })
}

export const isLink = href => /^https?:\/\/[^\s<>]+$/i.test(href)

export function imagePattern(feature,library){
  return new RegExp('^/api/enterprise/features/'+feature+'/images/[0-9a-f]{32}\\?library_id='+library+'$')
}

export function documentImage(api,feature,library) {
  const local=imagePattern(feature,library)
  return Image.extend({
    // Keep URLs out of the DOM, clipboard and browser request logs when serializing nodes.
    renderHTML({node}) { return ['span',{},node.attrs.alt || '图片'] },
    addNodeView(){
      return ({node})=>{
        const {src,alt}=node.attrs
        const dom=document.createElement('span')
        dom.className='pd-picture'
        const image=document.createElement('img')
        image.alt=alt || 'PRD 插图'
        dom.contentEditable='false'
        let destroyed=false, url
        if(local.test(src)){
          dom.textContent='正在读取图片…'
          api(src,{quiet:true}).then(r=>r.blob()).then(blob=>{
            if(destroyed) return
            if(!/^image\/(png|jpeg|webp)$/.test(blob.type)) throw Error()
            image.src=url=URL.createObjectURL(blob)
            dom.replaceChildren(image)
          }).catch(()=>{dom.textContent='图片读取失败，请重新打开文档或检查权限'})
        } else {
          dom.textContent='外部图片 · '+(alt || '请上传原图')
        }
        return {dom,destroy(){destroyed=true;if(url)URL.revokeObjectURL(url)}}
      }
    }
  }).configure({inline:true})
}

export function createCodeBlock(onEditDiagram) {
  return CodeBlock.extend({
    addNodeView(){
      return ({node, getPos})=>{
        const dom=document.createElement('div'),pre=document.createElement('pre')
        const contentDOM=document.createElement('code')
        dom.className='pd-code'
        if(node.attrs.language!=='mermaid'){
          pre.append(contentDOM)
          dom.append(pre)
          return {dom,contentDOM}
        }
        const bar=document.createElement('div')
        bar.className='pd-flow-bar'
        bar.contentEditable='false'
        const label=document.createElement('span')
        label.className='pd-flow-title'
        label.textContent='流程图'
        const editBtn=document.createElement('button')
        editBtn.type='button'
        editBtn.className='pd-flow-edit'
        editBtn.textContent='可视化编辑（拖拉拽）'
        editBtn.addEventListener('mousedown',e=>{e.preventDefault();e.stopPropagation()})
        editBtn.addEventListener('click',e=>{
          e.stopPropagation()
          if(typeof onEditDiagram==='function' && typeof getPos==='function'){
            onEditDiagram(getPos(), node.textContent)
          }
        })
        const toggleBtn=document.createElement('button')
        toggleBtn.type='button'
        toggleBtn.className='pd-flow-toggle'
        const isVisualInit=node.textContent.includes('%% @kone-diagram ')
        if(isVisualInit)dom.classList.add('pd-flow-hide-code')
        toggleBtn.textContent=isVisualInit?'显示源码':'隐藏源码'
        toggleBtn.addEventListener('mousedown',e=>{e.preventDefault();e.stopPropagation()})
        toggleBtn.addEventListener('click',e=>{
          e.stopPropagation()
          const hidden=dom.classList.toggle('pd-flow-hide-code')
          toggleBtn.textContent=hidden?'显示源码':'隐藏源码'
        })
        bar.append(label, editBtn, toggleBtn)
        pre.append(contentDOM)
        const chart=document.createElement('div')
        chart.contentEditable='false'
        chart.className='pd-diagram'
        dom.classList.add('pd-flow')
        dom.append(bar, pre, chart)
        let timer, url, seq=0
        function draw(text){
          clearTimeout(timer)
          const run=++seq
          timer=setTimeout(async()=>{
            try{
              const {diagram}=await import('./prd-diagram.js')
              if(run!==seq)return
              const image=new window.Image()
              image.alt='流程图'
              if(url)URL.revokeObjectURL(url)
              image.src=url=diagram(text)
              chart.replaceChildren(image)
              dom.classList.add('pd-rendered')
            }catch{
              chart.textContent='无法预览此流程图。请检查 Mermaid 语法，或点击「可视化编辑」重新绘制。'
              dom.classList.remove('pd-rendered')
            }
          },220)
        }
        draw(node.textContent)
        return {dom,contentDOM,
          stopEvent:e=>bar.contains(e.target),
          ignoreMutation:m=>m.type!=='selection' && !contentDOM.contains(m.target),
          update(next){
            if(next.type!==node.type||next.attrs.language!=='mermaid')return false
            if(next.textContent!==node.textContent){
              draw(next.textContent)
              if(next.textContent.includes('%% @kone-diagram ') && !dom.classList.contains('pd-flow-hide-code')){
                dom.classList.add('pd-flow-hide-code')
                toggleBtn.textContent='显示源码'
              }
            }
            node=next
            return true
          },
          destroy(){seq++;clearTimeout(timer);if(url)URL.revokeObjectURL(url)}
        }
      }
    }
  })
}

