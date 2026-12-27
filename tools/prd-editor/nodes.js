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
        let scale=100, currentSvgUrl=''
        const bar=document.createElement('div')
        bar.className='pd-flow-float'
        bar.contentEditable='false'

        const mkBtn=(text, title, cls, onClick)=>{
          const b=document.createElement('button')
          b.type='button'
          b.className=cls||''
          b.textContent=text
          if(title){b.title=title;b.setAttribute('aria-label',title)}
          b.addEventListener('mousedown',e=>{e.preventDefault();e.stopPropagation()})
          b.addEventListener('click',e=>{e.stopPropagation();onClick(b)})
          return b
        }

        const editBtn=mkBtn('✎ 编辑','可视化编辑（拖拉拽）','pd-ff-primary',()=>{
          if(typeof onEditDiagram==='function' && typeof getPos==='function'){
            onEditDiagram(getPos(), node.textContent, false)
          }
        })
        const tplBtn=mkBtn('模板','切换研发制图模板','',()=>{
          if(typeof onEditDiagram==='function' && typeof getPos==='function'){
            onEditDiagram(getPos(), node.textContent, true)
          }
        })
        const dlBtn=mkBtn('下载','下载流程图 SVG','',()=>{
          if(!currentSvgUrl)return
          const a=document.createElement('a')
          a.href=currentSvgUrl
          a.download='flowchart.svg'
          a.click()
        })
        const sep1=document.createElement('span');sep1.className='pd-ff-sep'
        const zoomLbl=document.createElement('span');zoomLbl.className='pd-ff-zoom';zoomLbl.textContent='100%'
        const applyScale=()=>{
          zoomLbl.textContent=scale+'%'
          const img=chart.querySelector('img')
          if(img)img.style.width=scale===100?'':scale+'%'
        }
        const zoomOut=mkBtn('−','缩小','',()=>{scale=Math.max(50,scale-15);applyScale()})
        const zoomIn=mkBtn('+','放大','',()=>{scale=Math.min(150,scale+15);applyScale()})
        const sep2=document.createElement('span');sep2.className='pd-ff-sep'
        dom.classList.add('pd-flow-hide-code')
        const toggleBtn=mkBtn('源码','显示/隐藏源码','',b=>{
          const hidden=dom.classList.toggle('pd-flow-hide-code')
          b.textContent=hidden?'源码':'隐藏源码'
        })

        bar.append(editBtn, dlBtn, tplBtn, sep1, zoomOut, zoomLbl, zoomIn, sep2, toggleBtn)
        pre.append(contentDOM)
        const chart=document.createElement('div')
        chart.contentEditable='false'
        chart.className='pd-diagram'
        chart.title='双击进入可视化画板编辑'
        chart.addEventListener('dblclick',e=>{
          e.preventDefault();e.stopPropagation()
          if(typeof onEditDiagram==='function' && typeof getPos==='function'){
            onEditDiagram(getPos(), node.textContent, false)
          }
        })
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
              image.src=url=currentSvgUrl=diagram(text)
              if(scale!==100)image.style.width=scale+'%'
              chart.replaceChildren(image)
              dom.classList.add('pd-rendered')
            }catch{
              chart.textContent='无法预览此流程图。请检查 Mermaid 语法，或双击进入画板重新绘制。'
              dom.classList.remove('pd-rendered')
            }
          },220)
        }
        draw(node.textContent)
        return {dom,contentDOM,
          stopEvent:e=>bar.contains(e.target) || (e.type==='dblclick' && chart.contains(e.target)),
          ignoreMutation:m=>m.type!=='selection' && !contentDOM.contains(m.target),
          update(next){
            if(next.type!==node.type||next.attrs.language!=='mermaid')return false
            if(next.textContent!==node.textContent) draw(next.textContent)
            node=next
            return true
          },
          destroy(){seq++;clearTimeout(timer);if(url)URL.revokeObjectURL(url)}
        }
      }
    }
  })
}

