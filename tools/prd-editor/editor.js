import { Editor, Extension } from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import { Table, TableKit } from '@tiptap/extension-table'
import { TaskList,TaskItem } from '@tiptap/extension-list'
import Placeholder from '@tiptap/extension-placeholder'
import {diffLines} from 'diff'
import {createElement, Undo2,Redo2,Heading1,Heading2,Heading3,Bold,Italic,Strikethrough,List,
  ListOrdered,ListChecks,Quote,Code2,Link2,Table2,ImagePlus,Workflow,History,Maximize2,
  Minimize2,Rows3,Columns3,Trash2,PanelLeft,Pilcrow,Frame,Minus,Sparkles,ThumbsUp,
  MessageSquare,Plus,GripVertical,SlidersHorizontal,Copy,Send,Share2,
  AlignLeft,AlignCenter,AlignRight} from 'lucide'
import { Marked } from 'marked'
import DOMPurify from 'dompurify'
import {createCodeBlock,documentImage,imagePattern,markdown,pastedHTML,isLink} from './nodes.js'
import {FigmaDialog,figmaContent,figmaLink} from './figma.js'
import {DiagramEditor} from './diagram-editor.js'

// Render PRD template Markdown into the same visual table layout used in the editor.
const previewMarked = new Marked({gfm:true,breaks:true,tokenizer:{html(){},tag(){}}})
export function renderTemplatePreview(source){
  const raw = previewMarked.parse(String(source || ''))
  const clean = DOMPurify.sanitize(raw, {
    ALLOWED_TAGS:['p','b','i','strong','em','s','h1','h2','h3','h4','h5','h6','br','hr','pre','code',
      'ul','ol','li','blockquote','a','table','thead','tbody','tr','th','td','span'],
    ALLOWED_ATTR:['href','title'], ALLOW_DATA_ATTR:false
  })
  const box = document.createElement('div')
  box.innerHTML = clean
  box.querySelectorAll('table').forEach(table=>{
    const headRow = table.querySelector('thead tr')
    if(!headRow)return
    const ths = Array.from(headRow.children)
    const title = ths[0]?.textContent.trim() || ''
    const info = title==='文档信息' && ths.length===4
    const log = title==='修订信息' && ths.length===5
    if(!(info || log) || ths.slice(1).some(c=>c.textContent.trim()))return
    table.setAttribute('data-prd-table', info ? 'info' : 'log')
    const colgroup = document.createElement('colgroup')
    for(let i=0;i<ths.length;i++)colgroup.appendChild(document.createElement('col'))
    table.prepend(colgroup)
    ths[0].setAttribute('colspan', String(ths.length))
    ths.slice(1).forEach(c=>c.remove())
    if(info){
      table.querySelectorAll('tbody tr').forEach(tr=>{
        const tds = Array.from(tr.children)
        if(tds.length===4 && ['禅道迭代链接','设计链接','参考交互链接'].includes(tds[0].textContent.trim())
          && tds.slice(2).every(c=>!c.textContent.trim())){
          tds[1].setAttribute('colspan','3')
          tds.slice(2).forEach(c=>c.remove())
        }
      })
    }
  })
  const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT)
  const nodes = []
  let cur
  while((cur = walker.nextNode())){
    if(cur.nodeValue && cur.nodeValue.includes('{{'))nodes.push(cur)
  }
  nodes.forEach(node=>{
    const parts = node.nodeValue.split(/(\{\{[^}]+\}\})/g)
    if(parts.length<=1)return
    const frag = document.createDocumentFragment()
    parts.forEach(part=>{
      if(/^\{\{[^}]+\}\}$/.test(part)){
        const span = document.createElement('span')
        span.className = 'pt-var-chip'
        span.textContent = part
        frag.appendChild(span)
      } else if(part){
        frag.appendChild(document.createTextNode(part))
      }
    })
    node.replaceWith(frag)
  })
  return box.innerHTML
}

const {ref,computed,watch,onMounted,onBeforeUnmount,nextTick} = Vue
const {ElMessage,ElMessageBox}=ElementPlus
const icons={Undo2,Redo2,Heading1,Heading2,Heading3,Bold,Italic,Strikethrough,List,ListOrdered,
  ListChecks,Quote,Code2,Link2,Table2,ImagePlus,Workflow,History,Maximize2,Minimize2,
  Rows3,Columns3,Trash2,PanelLeft,Pilcrow,Frame,Minus,Sparkles,ThumbsUp,MessageSquare,
  Plus,GripVertical,SlidersHorizontal,Copy,Send,Share2,AlignLeft,AlignCenter,AlignRight}

// Block-level alignment, text color, and background highlight (Feishu-style)
const BlockStyle = Extension.create({
  name: 'blockStyle',
  addGlobalAttributes() {
    return [{
      types: ['paragraph', 'heading'],
      attributes: {
        textAlign: { default: null, renderHTML: a => a.textAlign ? { style: `text-align:${a.textAlign}` } : {} },
        textColor: { default: null, renderHTML: a => a.textColor ? { style: `color:${a.textColor}` } : {} },
        bgColor: { default: null, renderHTML: a => a.bgColor ? { style: `background-color:${a.bgColor};border-radius:4px;padding:2px 6px` } : {} },
      },
    }]
  },
})

const TEXT_COLORS = ['#1e293b','#64748b','#dc2626','#ea580c','#ca8a04','#16a34a','#2563eb','#7c3aed']
const BG_COLORS = ['','#f8fafc','#fee2e2','#ffedd5','#fef9c3','#dcfce7','#dbeafe','#f3e8ff','#e2e8f0','#fecaca','#fde68a','#bbf7d0']

// Keep the saved source a regular Markdown table. Only collapse empty cells in
// the two PRD header layouts, never hide a populated cell from the author.
const PrdTable = Table.extend({
  addAttributes(){
    return {
      ...this.parent?.(),
      layout: { default:null, renderHTML:attrs => attrs.layout ? {'data-prd-table':attrs.layout} : {} },
      tableWidth: { default:null, renderHTML:attrs => attrs.tableWidth ? {'data-table-width':attrs.tableWidth} : {} },
      tableSize: { default:null, renderHTML:attrs => attrs.tableSize ? {'data-table-size':attrs.tableSize} : {} }
    }
  },
  parseMarkdown(token,h){
    const result = Table.config.parseMarkdown(token,h)
    const title = token.header?.[0]?.text.trim()
    const info = title==='文档信息' && token.header.length===4
    const log = title==='修订信息' && token.header.length===5
    if(!(info || log) || token.header.slice(1).some(cell=>cell.text.trim()))return result
    result.attrs={layout:info?'info':'log'}
    function span(row,index){
      const cell=row.content[index]
      cell.attrs={...cell.attrs,colspan:row.content.length-index}
      row.content.splice(index+1)
    }
    span(result.content[0],0)
    if(info)token.rows.forEach((cells,i)=>{
      if(cells.length===4 && ['禅道迭代链接','设计链接','参考交互链接'].includes(cells[0].text.trim())
        && cells.slice(2).every(cell=>!cell.text.trim()))span(result.content[i+1],1)
    })
    return result
  }
})

const Icon={props:['name'],template:'<span class="pd-icon" v-html="icon"></span>',
  setup:props=>({icon:computed(()=>createElement(icons[props.name],{width:16,height:16,'aria-hidden':'true'}).outerHTML)})}
const diagramExample='flowchart LR\n  A[提交申请] --> B{审核通过?}\n  B -->|是| C[生效]\n  B -->|否| D[退回修改]'

export default {
  name:'PrdEditor', components:{Icon,FigmaDialog,DiagramEditor},
  props:['modelValue','api','library','feature','dirty','saving','title','isFile'],
  emits:['update:modelValue','busy','save'],
  setup(props,{emit}){
    const host=ref(null),picker=ref(null),raw=ref(null),shell=ref(null),scrollBox=ref(null),commentPicker=ref(null)
    const mode=ref('编辑'),full=ref(false),outline=ref(false),uploading=ref(false),showToolbar=ref(false)
    const error=ref(''),menu=ref(null),menuIndex=ref(0),selected=ref({}),headings=ref([])
    const history=ref(false),versions=ref([]),record=ref(null),reading=ref(false)
    const rawDiff=ref(false),historyView=ref('render'),historyHtml=ref(''),figma=ref(null),diagramEdit=ref(null)
    const historyBlobUrls=[]
    const lastAutoSaved=ref('')

    // Feishu-style hover gutter handle (+ / ⋮⋮) and floating block menu + text selection bubble
    const gutter=ref(null)       // {top, left, pos, empty, blockKind, text, size}
    const blockMenu=ref(null)    // {top, left, kind, pos, text, size}
    const blockSub=ref('')       // '' | 'align' | 'color'
    const blockMenuRef=ref(null)
    const bubble=ref(null)       // {top, left, text}

    // Feishu-style right slide-out "问问小卡" AI drawer
    const aiOpen=ref(false), aiQuote=ref(''), aiInput=ref(''), aiLoading=ref(false), aiMessages=ref([])
    const aiQuickPrompts=[
      '检查这段需求与公司现行规则是否有冲突',
      '帮我补充这段功能的异常边界与容错场景',
      '基于这段描述提炼核心测试点',
      '帮我润色这段需求描述，使其更清晰无歧义',
    ]

    // Feishu-style bottom Likes & Comments (with image support)
    const likesCount=ref(0), liked=ref(false), likers=ref([]), comments=ref([])
    const commentText=ref(''), commentImages=ref([]), commentPosting=ref(false)
    const commentBlobUrls=new Map()
    const commentImgSrc=ref({})

    const endpoint='/api/enterprise/features/'+props.feature
    const query='?library_id='+props.library
    let editor, current, disposed=false, revisionRequest=0, autoSaveTimer=null

    const changes=computed(()=>{
      if(!record.value)return []
      let before=record.value.current_prd, after=props.modelValue
      if(!rawDiff.value && before!==after){
        try{
          const normalize=text=>editor.markdown.serialize(editor.markdown.parse(text))
          before=normalize(before)
          after=normalize(after)
        }catch{
          before=record.value.current_prd
          after=props.modelValue
        }
      }
      return diffLines(before,after,{timeout:100,maxEditLength:1500,ignoreNewlineAtEof:!rawDiff.value}) ||
        [{removed:true,value:before},{added:true,value:after}]
    })

    const groupedVersions=computed(()=>{
      const todayKey=new Date().toLocaleDateString('zh-CN')
      const today=[], earlier=[]
      for(const v of versions.value){
        const d=new Date(/[Zz]|[+-]\d\d:\d\d$/.test(v.created_at)?v.created_at:v.created_at+'Z')
        if(d.toLocaleDateString('zh-CN')===todayKey)today.push(v)
        else earlier.push(v)
      }
      const out=[]
      if(today.length)out.push({label:'今天',items:today})
      if(earlier.length)out.push({label:'更早',items:earlier})
      return out
    })

    const groups=[
      [['Undo2','撤销','undo'],['Redo2','重做','redo']],
      [['Pilcrow','正文','setParagraph'],['Heading1','一级标题','toggleHeading',1],
       ['Heading2','二级标题','toggleHeading',2],['Heading3','三级标题','toggleHeading',3]],
      [['Bold','加粗','toggleBold'],['Italic','斜体','toggleItalic'],['Strikethrough','删除线','toggleStrike'],
       ['Link2','链接','link']],
      [['List','无序列表','toggleBulletList'],['ListOrdered','有序列表','toggleOrderedList'],
       ['ListChecks','任务列表','toggleTaskList'],['Quote','引用','toggleBlockquote']],
      [['Table2','表格','table'],['ImagePlus','图片','image'],['Frame','插入 Figma 设计稿','figma'],['Workflow','流程图','diagram'],
       ['Code2','代码块','toggleCodeBlock'],['Minus','分隔线','setHorizontalRule']]
    ]
    const basicInsert=[
      ['Heading1','H1','toggleHeading',1],['Heading2','H2','toggleHeading',2],['Heading3','H3','toggleHeading',3],
      ['ListOrdered','有序','toggleOrderedList'],['List','无序','toggleBulletList'],['ListChecks','任务','toggleTaskList'],
      ['Code2','代码','toggleCodeBlock'],['Quote','引用','toggleBlockquote'],['Minus','分隔线','setHorizontalRule'],
      ['Link2','链接','link'],
    ]
    const tableTools=[['Rows3','添加一行','addRowAfter'],['Columns3','添加一列','addColumnAfter'],
      ['Rows3','删除行','deleteRow'],['Columns3','删除列','deleteColumn'],['Trash2','删除表格','deleteTable']]
    const tableWidths=[['70','窄 70%'],['85','适中 85%'],['100','宽 100%']]
    const tableSizes=[['sm','紧凑'],['md','标准'],['lg','宽松']]
    const tableState=ref({width:'100',size:'md'})
    const slash=[...groups[1].slice(1),...groups[4].slice(0,3),...groups[3],...groups[4].slice(3)]

    function state(){
      selected.value={
        ...Object.fromEntries(Object.entries({Pilcrow:'paragraph',Bold:'bold',Italic:'italic',Strikethrough:'strike',
          List:'bulletList',ListOrdered:'orderedList',ListChecks:'taskList',Quote:'blockquote',Link2:'link',Code2:'codeBlock',
          Table2:'table',ImagePlus:'image'}).map(([k,v])=>[k,editor.isActive(v)])),
        ...Object.fromEntries([1,2,3].map(level=>['Heading'+level,editor.isActive('heading',{level})])),
        Undo2:editor.can().undo(),Redo2:editor.can().redo()
      }
      if(editor.isActive('table')){
        const attrs=editor.getAttributes('table')
        tableState.value={width:attrs.tableWidth || '100', size:attrs.tableSize || 'md'}
      }
      updateBubble()
    }

    function updateBubble(){
      if(!editor || mode.value!=='编辑' || uploading.value){bubble.value=null;return}
      const {empty,from,to}=editor.state.selection
      if(empty || editor.isActive('codeBlock')){bubble.value=null;return}
      const text=editor.state.doc.textBetween(from,to,' ').trim()
      if(!text){bubble.value=null;return}
      try{
        const start=editor.view.coordsAtPos(from), end=editor.view.coordsAtPos(to)
        const box=shell.value.getBoundingClientRect()
        const mid=(start.left+end.right)/2 - box.left
        const top=Math.max(8, start.top - box.top - 44)
        const left=Math.max(12, Math.min(mid - 150, box.width - 330))
        bubble.value={top:top+'px', left:left+'px', text:text.slice(0,1500)}
      }catch{bubble.value=null}
    }

    function _updateCurrentTable(mutate){
      const {$from}=editor.state.selection
      for(let d=$from.depth;d>0;d--){
        const node=$from.node(d)
        if(node.type.name==='table'){
          const pos=$from.before(d)
          const tr=editor.state.tr
          mutate(tr, node, pos)
          editor.view.dispatch(tr)
          editor.commands.focus()
          return
        }
      }
    }
    function setTableWidth(w){
      _updateCurrentTable((tr, node, pos)=>{
        tr.setNodeMarkup(pos, undefined, {...node.attrs, tableWidth:w==='100'?null:w})
        node.descendants((child,offset)=>{
          if((child.type.name==='tableCell'||child.type.name==='tableHeader') && child.attrs.colwidth){
            tr.setNodeMarkup(pos+1+offset, undefined, {...child.attrs, colwidth:null})
          }
        })
      })
    }
    function setTableSize(s){
      editor.chain().focus().updateAttributes('table',{tableSize:s==='md'?null:s}).run()
    }
    function resetTableLayout(){
      _updateCurrentTable((tr, node, pos)=>{
        tr.setNodeMarkup(pos, undefined, {...node.attrs, tableWidth:null, tableSize:null})
        node.descendants((child,offset)=>{
          if((child.type.name==='tableCell'||child.type.name==='tableHeader') && child.attrs.colwidth){
            tr.setNodeMarkup(pos+1+offset, undefined, {...child.attrs, colwidth:null})
          }
        })
      })
    }

    function index(){
      const items=[]
      editor.state.doc.descendants((node,pos)=>{
        if(node.type.name==='heading' && node.textContent)items.push({pos,title:node.textContent,level:node.attrs.level})
      })
      headings.value=items
    }
    function jump(pos){
      editor.view.nodeDOM(pos)?.scrollIntoView({block:'center'})
      if(mode.value==='编辑')editor.chain().focus().setTextSelection(pos+1).run()
    }
    function save(opts){
      if(!props.saving && !uploading.value)emit('save', opts)
    }

    // Debounced auto-save (4.5s after idle edit)
    function scheduleAutoSave(){
      clearTimeout(autoSaveTimer)
      if(!props.dirty || props.saving || uploading.value || mode.value==='预览')return
      autoSaveTimer=setTimeout(()=>{
        if(!disposed && props.dirty && !props.saving && !uploading.value){
          emit('save', {silent:true})
        }
      }, 4500)
    }
    watch(()=>props.dirty, (d, prev)=>{
      if(d) scheduleAutoSave()
      else if(prev && !d){
        clearTimeout(autoSaveTimer)
        lastAutoSaved.value=new Date().toLocaleTimeString('zh-CN',{hour12:false,hour:'2-digit',minute:'2-digit'})
      }
    })

    // Hover gutter tracking (+ on empty line, ⋮⋮ on content block — supports nested lists & paragraphs)
    function onEditorMouseMove(e){
      if(!editor || mode.value!=='编辑' || blockMenu.value)return
      const pm=host.value?.querySelector('.ProseMirror')
      if(!pm || !pm.contains(e.target))return
      const BLOCK_TAGS=new Set(['P','H1','H2','H3','H4','H5','H6','LI','BLOCKQUOTE','TABLE','HR'])
      let el=e.target.nodeType===1 ? e.target : e.target.parentElement
      while(el && el!==pm && !BLOCK_TAGS.has(el.tagName) && !el.classList?.contains('pd-code')){
        el=el.parentElement
      }
      if(!el || el===pm)return
      // If inside a table cell, snap to the whole table element
      if(el.closest && el.closest('table') && pm.contains(el.closest('table'))){
        el=el.closest('table')
      }
      // If inside a flowchart/code block, snap to .pd-code wrapper
      if(el.closest && el.closest('.pd-code') && pm.contains(el.closest('.pd-code'))){
        el=el.closest('.pd-code')
      }
      try{
        const pos=editor.view.posAtDOM(el, 0)
        const $pos=editor.state.doc.resolve(pos)
        let blockPos=$pos.depth>=1 ? $pos.before(1) : 0
        let node=editor.state.doc.nodeAt(blockPos)
        // Prefer the innermost paragraph / heading / codeBlock / table so nested list items each get their own handle
        for(let d=$pos.depth; d>=1; d--){
          const cand=$pos.node(d)
          if(['paragraph','heading','codeBlock','table'].includes(cand.type.name)){
            blockPos=$pos.before(d)
            node=cand
            break
          }
        }
        if(!node)return
        const er=el.getBoundingClientRect(), sr=scrollBox.value.getBoundingClientRect(), pmr=pm.getBoundingClientRect()
        const top=er.top - sr.top + scrollBox.value.scrollTop + 1
        const left=Math.max(6, Math.min(er.left, pmr.left + 44) - sr.left - 34)
        const empty=node.type.name==='paragraph' && node.content.size===0
        let blockKind='text'
        if(empty) blockKind='plus'
        else if(node.type.name==='codeBlock' && node.attrs.language==='mermaid') blockKind='diagram'
        else if(node.type.name==='table') blockKind='table'
        else if(node.type.name==='paragraph' && node.childCount===1 && node.firstChild.type.name==='image') blockKind='image'
        gutter.value={top:top+'px', left:left+'px', pos:blockPos, size:node.nodeSize, empty, blockKind, text:node.textContent.trim()}
      }catch{}
    }
    function openGutterMenu(e){
      if(!gutter.value)return
      const g=gutter.value
      const btnRect=e?.currentTarget?.getBoundingClientRect()
      const initLeft=btnRect ? Math.min(btnRect.right + 6, window.innerWidth - 240) : 60
      const initTop=btnRect ? btnRect.top : 100
      blockSub.value=''
      blockMenu.value={
        top:Math.max(12, initTop)+'px',
        left:Math.max(12, initLeft)+'px',
        kind:g.blockKind,
        pos:g.pos, size:g.size, text:g.text
      }
      if(editor && g.blockKind!=='diagram' && g.blockKind!=='image'){
        editor.chain().focus().setTextSelection(Math.min(g.pos+1, editor.state.doc.content.size)).run()
      }
      nextTick(()=>{
        const el=blockMenuRef.value
        if(!el || !blockMenu.value || !btnRect)return
        const h=el.offsetHeight || 300
        let top=btnRect.top
        if(top + h > window.innerHeight - 14){
          // Flip upwards when near the bottom of viewport
          top=Math.max(12, btnRect.bottom - h)
        }
        blockMenu.value={...blockMenu.value, top:top+'px'}
      })
    }
    function closePopovers(){menu.value=null;blockMenu.value=null;blockSub.value=''}
    function shareDocumentLink(){
      const url=window.location.origin+'/?prd='+props.feature+'&lib='+props.library
      if(navigator.clipboard?.writeText){
        navigator.clipboard.writeText(url).then(()=>ElMessage.success('已复制文档分享链接，同事登录系统后即可打开'))
          .catch(()=>ElMessage.info('文档链接：'+url))
      }else{
        ElMessage.info('文档链接：'+url)
      }
    }
    function applyBlockStyle(patch){
      if(!editor)return
      const type=editor.isActive('heading')?'heading':'paragraph'
      editor.chain().focus().updateAttributes(type, patch).run()
    }
    function resetBlockStyle(){
      applyBlockStyle({textAlign:null, textColor:null, bgColor:null})
    }

    function runBlockAction(kind, cmd, level){
      const bm=blockMenu.value
      blockMenu.value=null
      if(!bm || !editor)return
      if(kind==='ask'){openAskXiaoka(bm.text);return}
      if(kind==='editDiagram'){
        const n=editor.state.doc.nodeAt(bm.pos)
        if(n)openDiagramEditor(bm.pos, n.textContent, false)
        return
      }
      if(kind==='switchDiagramTemplate'){
        const n=editor.state.doc.nodeAt(bm.pos)
        if(n)openDiagramEditor(bm.pos, n.textContent, true)
        return
      }
      if(kind==='editImageCaption'){
        editor.chain().focus().setNodeSelection(bm.pos+1).run()
        caption()
        return
      }
      if(kind==='copy'){
        navigator.clipboard?.writeText(bm.text || '')
        ElMessage.success('已复制内容')
        return
      }
      if(kind==='delete'){
        editor.view.dispatch(editor.state.tr.delete(bm.pos, bm.pos+bm.size))
        editor.commands.focus()
        return
      }
      if(kind==='insertAfter'){
        const endPos=bm.pos+bm.size
        editor.chain().focus().insertContentAt(endPos, {type:'paragraph'}).setTextSelection(endPos+1).run()
        return
      }
      if(kind==='diagramGallery'){
        const endPos=bm.kind==='plus' ? bm.pos : bm.pos+bm.size
        editor.chain().focus().insertContentAt(endPos, {type:'codeBlock',attrs:{language:'mermaid'},content:[{type:'text',text:diagramExample}]}).run()
        nextTick(()=>{
          let targetPos=null
          editor.state.doc.descendants((n,p)=>{if(n.type.name==='codeBlock'&&n.attrs.language==='mermaid')targetPos=p})
          if(targetPos!==null)diagramEdit.value={pos:targetPos, source:diagramExample, openGallery:true}
        })
        return
      }
      run(['', '', cmd, level])
    }

    // "问问小卡" right-side AI drawer
    function openAskXiaoka(quoteText){
      aiQuote.value=(quoteText || '').trim().slice(0,1500)
      aiOpen.value=true
      bubble.value=null
      blockMenu.value=null
    }
    async function sendAskXiaoka(customPrompt){
      const q=(customPrompt || aiInput.value).trim()
      if(!q || aiLoading.value)return
      if(!customPrompt)aiInput.value=''
      aiMessages.value.push({role:'user', content:q})
      aiLoading.value=true
      try{
        const res=await props.api(endpoint+'/ask'+query, {
          method:'POST',
          json:{
            question:q,
            excerpt:aiQuote.value,
            current_prd:props.modelValue || '',
            history:aiMessages.value.slice(-7,-1).map(m=>({role:m.role,content:m.content})),
          },
          quiet:true,
        })
        aiMessages.value.push({
          role:'assistant',
          content:res.answer || '',
          memories_used:res.memories_used || 0,
          receipt:window.AiActivity.receiptOf(res),
          sources:(res.sources||[]).map(s=>({kind:'knowledge',title:s.title,location:s.product,
            usage:window.AiActivity.receiptOf(res)?'context':'match'})),
        })
      }catch(e){
        aiMessages.value.push({role:'assistant', content:'小卡暂时无法回答：'+(e.message||'请稍后重试')})
      }finally{aiLoading.value=false}
    }
    function insertAiAnswer(text){
      if(!editor || !text)return
      editor.chain().focus().insertContent('\n\n'+text).run()
      ElMessage.success('已插入到 PRD 正文')
    }

    // Bottom Likes & Comments (with image upload & paste)
    async function loadEngagement(){
      if(!props.feature)return
      try{
        const data=await props.api(endpoint+'/engagement'+query, {quiet:true})
        likesCount.value=data.likes_count || 0
        liked.value=Boolean(data.liked)
        likers.value=data.likers || []
        comments.value=data.comments || []
        hydrateCommentImages()
      }catch{}
    }
    function hydrateCommentImages(){
      const allUrls=[
        ...commentImages.value,
        ...comments.value.flatMap(c=>(c.images||[]).map(i=>i.url))
      ]
      allUrls.forEach(url=>{
        if(commentBlobUrls.has(url))return
        commentBlobUrls.set(url, '')
        props.api(url,{quiet:true}).then(r=>r.blob()).then(blob=>{
          if(disposed)return
          const obj=URL.createObjectURL(blob)
          commentBlobUrls.set(url, obj)
          commentImgSrc.value={...commentImgSrc.value, [url]:obj}
        }).catch(()=>{})
      })
    }
    async function onToggleLike(){
      try{
        const res=await props.api(endpoint+'/like'+query, {method:'POST', quiet:true})
        likesCount.value=res.likes_count || 0
        liked.value=Boolean(res.liked)
        likers.value=res.likers || []
      }catch(e){ElMessage.error(e.message||'点赞失败')}
    }
    async function uploadCommentFiles(list){
      const files=Array.from(list || [])
      if(!files.length)return
      for(const file of files){
        if(!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>5*1024*1024){
          ElMessage.warning('评论图片仅支持 PNG、JPEG、WebP，单张不超过 5 MB');continue
        }
        if(commentImages.value.length>=6){ElMessage.warning('单条评论最多附带 6 张图片');break}
        const fd=new FormData()
        fd.append('file',file)
        try{
          const {url}=await props.api(endpoint+'/images'+query,{method:'POST',body:fd,quiet:true})
          commentImages.value.push(url)
          hydrateCommentImages()
        }catch(e){ElMessage.error(e.message||'图片上传失败')}
      }
    }
    function onCommentFile(e){uploadCommentFiles(e.target.files);e.target.value=''}
    function onCommentPaste(e){
      const files=e.clipboardData?.files
      if(files && files.length){e.preventDefault();uploadCommentFiles(files)}
    }
    async function postComment(){
      if(commentPosting.value)return
      if(!commentText.value.trim() && !commentImages.value.length)return
      commentPosting.value=true
      try{
        const item=await props.api(endpoint+'/comments'+query, {
          method:'POST',
          json:{content:commentText.value.trim(), image_urls:commentImages.value},
          quiet:true,
        })
        comments.value.push(item)
        commentText.value=''
        commentImages.value=[]
        hydrateCommentImages()
      }catch(e){ElMessage.error(e.message||'发送评论失败')}
      finally{commentPosting.value=false}
    }
    async function removeComment(c){
      try{
        await props.api(endpoint+'/comments/'+c.id+query, {method:'DELETE', quiet:true})
        comments.value=comments.value.filter(x=>x.id!==c.id)
      }catch(e){ElMessage.error(e.message||'删除失败')}
    }

    async function link(){
      const old=editor.getAttributes('link').href || ''
      try{
        const {value}=await ElMessageBox.prompt('输入 http 或 https 地址，留空可移除链接。','插入链接',{
          inputValue:old,inputPlaceholder:'https://',confirmButtonText:'确定',cancelButtonText:'取消',
          inputValidator:v=>!v || isLink(v.trim()) || '请填写有效的网页地址'
        })
        if(disposed)return
        const href=value?.trim(), chain=editor.chain().focus().extendMarkRange('link')
        if(!href)chain.unsetLink().run()
        else if(!old && editor.state.selection.empty)
          chain.insertContent({type:'text',text:href,marks:[{type:'link',attrs:{href}}]}).run()
        else chain.setLink({href}).run()
      }catch{}
    }
    async function caption(){
      try{
        const {value}=await ElMessageBox.prompt('填写图片中的关键规则，供同步知识库时引用。','图片说明',{
          inputValue:editor.getAttributes('image').alt||'',confirmButtonText:'确定',cancelButtonText:'取消',
          inputValidator:v=> !v || (!/[\[\]\\\n]/.test(v) && v.length<=300) || '最多 300 字，请勿使用方括号、反斜线和换行'
        })
        if(!disposed)editor.chain().focus().updateAttributes('image',{alt:value||''}).run()
      }catch{}
    }
    function run([icon,label,cmd,level]){
      menu.value=null
      blockMenu.value=null
      if(cmd==='link')return link()
      if(cmd==='image')return picker.value.click()
      if(cmd==='figma'){figma.value='';return}
      const chain=editor.chain().focus()
      if(cmd==='table')chain.insertTable({rows:3,cols:3,withHeaderRow:true}).run()
      else if(cmd==='diagram')chain.insertContent({type:'codeBlock',attrs:{language:'mermaid'},content:[{type:'text',text:diagramExample}]}).run()
      else if(level)chain.toggleHeading({level}).run()
      else chain[cmd]().run()
    }
    function closeMenu(){menu.value=null}
    function keys(view,e){
      if(mode.value!=='编辑' || uploading.value) return (e.ctrlKey||e.metaKey)&&['z','y'].includes(e.key.toLowerCase())
      if(e.isComposing)return false
      if(menu.value){
        if(e.key==='Enter'){run(slash[menuIndex.value]);return true}
        if(['ArrowDown','ArrowUp'].includes(e.key)){
          menuIndex.value=(menuIndex.value+(e.key==='ArrowDown'?1:-1)+slash.length)%slash.length
          nextTick(()=>shell.value?.querySelector('.prd-slash .active')?.scrollIntoView({block:'nearest'}))
          return true
        }
        closeMenu()
        if(e.key==='Escape'){e.stopPropagation();return true}
        editor.commands.insertContent('/')
      }
      const {empty,$from}=view.state.selection
      if(e.key==='/' && empty && $from.parent.type.name==='paragraph' && !$from.parent.content.size){
        const {left,bottom,top}=view.coordsAtPos($from.pos), box=shell.value.getBoundingClientRect()
        menuIndex.value=0
        menu.value={left:Math.max(0,Math.min(left-box.left,box.width-196))+'px',
          top:(bottom+250>innerHeight ? top-box.top-248 : bottom-box.top+4)+'px'}
        return true
      }
      return false
    }
    function shortcut(e){
      if(e.key==='Escape' && !history.value){
        if(menu.value || blockMenu.value)closePopovers()
        else if(full.value)full.value=false
      }
      if(!e.isComposing && (e.ctrlKey||e.metaKey)){
        if(e.key.toLowerCase()==='s'){e.preventDefault();save()}
        if(e.key.toLowerCase()==='k' && mode.value==='编辑'){e.preventDefault();link()}
      }
    }
    function busy(value){
      if(disposed)return
      uploading.value=value
      emit('busy',value)
      editor.setEditable(!value,false)
    }
    function insertFigma(data,source){
      if(disposed)return
      if(data&&!imagePattern(props.feature,props.library).test(data.url))throw Error('快照地址无效，请重新读取画框')
      const content=figmaContent(data,source,editor.isActive('table'))
      if(!editor.commands.insertContent(content))throw Error('请在正文段落内插入设计稿')
    }
    function closeFigma(){
      figma.value=null
      if(!disposed)editor.commands.focus()
    }
    function openDiagramEditor(pos, source, openGallery=false){
      if(disposed || mode.value!=='编辑' || uploading.value)return
      diagramEdit.value={pos, source, openGallery}
    }
    function applyDiagram(nextSource){
      if(disposed || !diagramEdit.value || !editor)return
      const {pos}=diagramEdit.value
      const node=editor.state.doc.nodeAt(pos)
      if(node && node.type.name==='codeBlock'){
        const tr=editor.state.tr.replaceWith(pos+1, pos+1+node.content.size, editor.schema.text(nextSource))
        editor.view.dispatch(tr)
      }
      diagramEdit.value=null
    }
    function closeDiagram(){
      diagramEdit.value=null
      if(!disposed)editor?.commands.focus()
    }
    async function upload(list,pos){
      if(!list.length||uploading.value||mode.value!=='编辑'||disposed)return
      const files=Array.from(list)
      if(files.some(f=>!['image/png','image/jpeg','image/webp'].includes(f.type)||f.size>32*1024*1024)){
        ElMessage.warning('仅支持 PNG、JPEG、WebP 图片，单张不超过 32 MB 且受系统上传限制');return
      }
      busy(true)
      try{
        if(typeof pos==='number')editor.commands.setTextSelection(pos)
        for(const file of files){
          const body=new FormData()
          body.append('file',file)
          const {url}=await props.api(endpoint+'/images'+query+'&diagram=true',{method:'POST',body,quiet:true})
          if(disposed)return
          if(!editor.commands.setImage({src:url,alt:'插图'}))throw Error('请在正文段落内插入图片')
        }
      }catch(e){ElMessage.error(e.message||'上传失败，请重试')}
      finally{
        if(!disposed){
          busy(false)
          editor.commands.focus()
        }
      }
    }
    function onFile(e){upload(e.target.files);e.target.value=''}
    function init(){
      editor=new Editor({
        element:host.value,injectCSS:false,
        extensions:[
          StarterKit.configure({codeBlock:false,underline:false,link:{openOnClick:false,autolink:false,isAllowedUri:isLink}}),
          TaskList, TaskItem.configure({nested:true}),TableKit.configure({table:false}),
          PrdTable.configure({resizable:true,handleWidth:6,cellMinWidth:48,lastColumnResizable:true}),
          BlockStyle,
          createCodeBlock(openDiagramEditor),
          documentImage(props.api,props.feature,props.library),markdown(),
          Placeholder.configure({placeholder:'输入正文，悬停左侧点 + 或键入 / 插入块级内容…',showOnlyCurrent:true})
        ],
        editorProps:{
          attributes:{'aria-label':'现行 PRD 正文',role:'textbox',spellcheck:'false'},
          handleKeyDown:keys,transformPastedHTML:pastedHTML,
          handlePaste(view,e){
            const data=e.clipboardData
            if(data.files.length){upload(data.files);return true}
            const text=data.getData('text/plain').trim()
            if(!figmaLink(text)||editor.isActive('codeBlock')||editor.isActive('code'))return false
            figma.value=text
            return true
          },
          handleDrop(view,e){
            if(!e.dataTransfer.files.length)return false
            upload(e.dataTransfer.files,view.posAtCoords({left:e.clientX,top:e.clientY})?.pos);return true
          }
        },
        onBlur:closeMenu,
        onTransaction(){if(editor)state()},
        onUpdate(){
          if(!editor)return
          current=editor.getMarkdown()
          emit('update:modelValue',current)
          index()
          scheduleAutoSave()
        }
      })
      reload()
    }
    function reload(){
      if(!editor || mode.value==='Markdown'||current===props.modelValue)return
      try{
        const chain=editor.chain()
        if(current===undefined)chain.setMeta('addToHistory',false)
        chain.setContent(props.modelValue||'',{contentType:'markdown',emitUpdate:false}).setTextSelection(1).run()
        current=props.modelValue
        index();state();error.value=''
      }catch{
        error.value='无法解析这篇文档，已保留原文。请在 Markdown 中编辑。'
        mode.value='Markdown'
      }
    }
    function switchMode(key){
      if(uploading.value)return
      closePopovers();bubble.value=null;gutter.value=null;mode.value=key
      if(key==='Markdown'){outline.value=false;return}
      reload()
      editor.setEditable(key==='编辑',false)
    }
    function input(e){emit('update:modelValue',e.target.value)}
    async function buildHistoryPreview(md){
      while(historyBlobUrls.length) URL.revokeObjectURL(historyBlobUrls.pop())
      const html=renderTemplatePreview(md || '')
      const box=document.createElement('div')
      box.innerHTML=html
      const mermaidBlocks=Array.from(box.querySelectorAll('pre code.language-mermaid'))
      if(mermaidBlocks.length){
        try{
          const {diagram}=await import('./prd-diagram.js')
          for(const codeEl of mermaidBlocks){
            const pre=codeEl.parentElement
            try{
              const u=diagram(codeEl.textContent || '')
              historyBlobUrls.push(u)
              const wrap=document.createElement('div')
              wrap.className='pd-hist-diagram'
              const img=document.createElement('img')
              img.alt='流程图'
              img.src=u
              wrap.append(img)
              pre.replaceWith(wrap)
            }catch{}
          }
        }catch{}
      }
      historyHtml.value=box.innerHTML
    }
    async function readRevision(item){
      const id=++revisionRequest
      reading.value=true;record.value=null;historyHtml.value=''
      try{
        const r=await props.api(endpoint+'/revisions/'+item.id+query)
        if(id===revisionRequest){
          record.value=r
          await buildHistoryPreview(r.current_prd)
        }
      }catch{}finally{if(id===revisionRequest)reading.value=false}
    }
    async function showHistory(){
      history.value=true;versions.value=[];record.value=null;reading.value=true
      try{
        const {items}=await props.api(endpoint+'/revisions'+query)
        versions.value=items
        if(items.length)await readRevision(items[0])
      }catch{}finally{reading.value=false}
    }
    async function restore(){
      try{
        await ElMessageBox.confirm('用此历史版本覆盖编辑区正文？','还原历史记录',
          {confirmButtonText:'确认恢复',cancelButtonText:'取消'})
      }catch{return}
      emit('update:modelValue',record.value.current_prd)
      history.value=false
      await nextTick()
      switchMode('编辑')
    }
    function time(value){return new Date(/[Zz]|[+-]\d\d:\d\d$/.test(value)?value:value+'Z').toLocaleString('zh-CN',{hour12:false})}
    watch(()=>props.modelValue,reload)
    onMounted(()=>{init();loadEngagement()})
    onBeforeUnmount(()=>{
      disposed=true
      clearTimeout(autoSaveTimer)
      while(historyBlobUrls.length) URL.revokeObjectURL(historyBlobUrls.pop())
      commentBlobUrls.forEach(u=>{if(u)URL.revokeObjectURL(u)})
      editor?.destroy()
    })

    return {host,raw,picker,shell,scrollBox,commentPicker,mode,full,outline,uploading,showToolbar,selected,headings,
      groups,basicInsert,tableTools,tableWidths,tableSizes,tableState,setTableWidth,setTableSize,resetTableLayout,
      figma,figmaEndpoint:endpoint+'/figma'+query,insertFigma,closeFigma,busy,
      diagramEdit,applyDiagram,closeDiagram,lastAutoSaved,
      gutter,blockMenu,blockSub,blockMenuRef,bubble,onEditorMouseMove,openGutterMenu,closePopovers,runBlockAction,
      TEXT_COLORS,BG_COLORS,shareDocumentLink,applyBlockStyle,resetBlockStyle,
      aiOpen,aiQuote,aiInput,aiLoading,aiMessages,aiQuickPrompts,openAskXiaoka,sendAskXiaoka,insertAiAnswer,
      likesCount,liked,likers,comments,commentText,commentImages,commentPosting,commentImgSrc,
      onToggleLike,onCommentFile,onCommentPaste,postComment,removeComment,
      menu,menuIndex,slash,error,shortcut,jump,closeMenu,save,caption,run,input,onFile,switchMode,
      history,versions,groupedVersions,record,changes,rawDiff,historyView,historyHtml,reading,readRevision,showHistory,restore,time}
  },
  template:`
  <section ref="shell" class="prd-editor" :class="{'pd-full':full,'pd-preview':mode==='预览'}" @paste.stop @drop.stop @dragover.stop
    @keydown.stop="shortcut" @mousedown="closePopovers" aria-label="现行 PRD 编辑器">
    <header class="pd-head">
      <strong>{{full?title:isFile?'PRD 文档':'现行 PRD'}}</strong>
      <slot name="templates"/>
      <span class="pd-status" :class="{pending:dirty||uploading||saving}" role="status">
        {{uploading?(figma!==null?'正在读取 Figma…':'上传图片中…'):saving?'自动保存中…':dirty?'有未保存更改（将自动保存）':lastAutoSaved?'已自动保存 '+lastAutoSaved:'已保存'}}
      </span>
      <span class="pd-spacer"></span>
      <visual-reading v-if="feature" :api="api" :library="library" :feature="feature" :disabled="dirty||uploading||saving"></visual-reading>
      <button v-if="mode==='编辑'" type="button" class="pd-ai-btn" @click="openAskXiaoka('')"><Icon name="Sparkles"/>问问小卡</button>
      <button type="button" class="pd-share-btn" title="复制文档链接分享给同事（需登录访问）" aria-label="分享链接" @click="shareDocumentLink"><Icon name="Share2"/>分享</button>
      <button v-if="mode!=='Markdown'" type="button" title="文档目录" aria-label="文档目录" :aria-pressed="outline" @click="outline=!outline"><Icon name="PanelLeft"/></button>
      <button v-if="mode==='编辑'" type="button" title="展开/收起格式工具栏" aria-label="格式工具栏" :aria-pressed="showToolbar" @click="showToolbar=!showToolbar"><Icon name="SlidersHorizontal"/></button>
      <div class="pd-modes">
        <button type="button" v-for="key in ['编辑','Markdown','预览']" :key="key" :aria-pressed="mode===key" :disabled="uploading" @click="switchMode(key)">{{key}}</button>
      </div>
      <button class="pd-hist" type="button" :disabled="uploading" @click="showHistory"><Icon name="History"/>版本历史</button>
      <button type="button" :title="full?'退出专注':'专注模式'" :aria-label="full?'退出专注':'专注模式'" @click="full=!full"><Icon :name="full?'Minimize2':'Maximize2'"/></button>
      <button v-if="full" class="pd-save" type="button" :disabled="saving||uploading" @click="save">{{isFile?'保存 PRD':'保存现行口径'}}</button>
    </header>
    <input ref="picker" hidden type="file" accept="image/png,image/jpeg,image/webp" multiple @change="onFile">
    <div v-if="error" class="pd-error">{{error}}</div>
    <div class="pd-tools" v-if="mode==='编辑' && showToolbar">
      <div class="pd-group" v-for="(group,i) in groups" :key="i">
        <button type="button" v-for="tool in group" :key="tool[0]" :title="tool[1]" :aria-label="tool[1]"
          :aria-pressed="!i?undefined:selected[tool[0]]" :disabled="uploading||(!i&&!selected[tool[0]])||(tool[2]==='figma'&&selected.Code2)"
          :class="{'pd-figma-tool':tool[2]==='figma'}"
          @mousedown.prevent @click="run(tool)"><Icon :name="tool[0]"/><span v-if="tool[2]==='figma'">Figma</span></button>
      </div>
    </div>
    <div class="pd-context" v-if="mode==='编辑' && selected.Table2">
      <button type="button" v-for="t in tableTools" :key="t[1]" @mousedown.prevent @click="run(t)">{{t[1]}}</button>
      <span class="pd-ctx-sep" aria-hidden="true"></span>
      <span class="pd-ctx-label">宽度</span>
      <button type="button" v-for="w in tableWidths" :key="w[0]" :aria-pressed="tableState.width===w[0]" @mousedown.prevent @click="setTableWidth(w[0])">{{w[1]}}</button>
      <span class="pd-ctx-sep" aria-hidden="true"></span>
      <span class="pd-ctx-label">大小</span>
      <button type="button" v-for="s in tableSizes" :key="s[0]" :aria-pressed="tableState.size===s[0]" @mousedown.prevent @click="setTableSize(s[0])">{{s[1]}}</button>
      <span class="pd-ctx-sep" aria-hidden="true"></span>
      <button type="button" @mousedown.prevent @click="resetTableLayout" title="恢复默认列宽与表格尺寸">重置列宽</button>
      <span class="pd-ctx-tip">提示：可拖拽列边框调整列宽</span>
    </div>
    <div class="pd-context" v-if="mode==='编辑' && selected.ImagePlus">
      <button type="button" @mousedown.prevent @click="caption">图片说明</button>
    </div>
    <div class="pd-sheet">
      <nav v-if="outline" aria-label="文档目录">
        <strong>文档目录</strong>
        <p v-if="!headings.length">添加标题后显示目录</p>
        <button type="button" v-for="h in headings" :key="h.pos" :style="{paddingLeft:8+12*(h.level-1)+'px'}" @click="jump(h.pos)">{{h.title}}</button>
      </nav>
      <div ref="scrollBox" class="pd-scroll" @scroll="closePopovers();bubble=null" @mousemove="onEditorMouseMove"
        @mouseleave="!blockMenu && (gutter=null)" v-show="mode!=='Markdown'">
        <div class="pd-canvas-inner">
          <button v-if="mode==='编辑' && gutter" type="button" class="pd-gutter-btn"
            :style="{top:gutter.top,left:gutter.left}" :title="gutter.empty?'点击插入内容':'点击编辑本段或问问小卡'"
            :aria-label="gutter.empty?'插入内容':'块操作'" @mousedown.stop.prevent="openGutterMenu($event)">
            <Icon :name="gutter.empty?'Plus':'GripVertical'"/>
          </button>

          <div ref="host"></div>
        </div>
      </div>

      <textarea ref="raw" v-if="mode==='Markdown'" aria-label="Markdown 正文" :value="modelValue" @input="input" placeholder="在此输入 Markdown…"></textarea>

      <!-- Feishu-style right slide-out "问问小卡" AI Drawer -->
      <aside v-if="aiOpen" class="pd-ai-panel" aria-label="问问小卡">
        <div class="pd-ai-head">
          <strong><Icon name="Sparkles"/> 问问小卡</strong>
          <button type="button" @click="aiOpen=false" aria-label="关闭小卡">✕</button>
        </div>
        <div v-if="aiQuote" class="pd-ai-quote">
          <small>已引用段落</small>
          <p>{{ aiQuote }}</p>
        </div>
        <div class="pd-ai-quick">
          <button v-for="p in aiQuickPrompts" :key="p" type="button" :disabled="aiLoading" @click="sendAskXiaoka(p)">{{ p }}</button>
        </div>
        <div class="pd-ai-msgs">
          <div v-if="!aiMessages.length" class="pd-ai-empty">选中任意段落点「问问小卡」，或直接提问。小卡会结合本篇 PRD、AI 知识库与你的个人长期记忆为你解答。</div>
          <div v-for="(m,i) in aiMessages" :key="i" class="pd-ai-msg" :class="m.role">
            <ai-receipt v-if="m.role==='assistant'" :result="m.receipt" :sources="m.sources"></ai-receipt>
            <div class="pd-ai-bubble">{{ m.content }}</div>
            <div v-if="m.role==='assistant'" class="pd-ai-meta">
              <span v-if="m.memories_used">已关联 {{ m.memories_used }} 条个人记忆</span>
              <button type="button" @click="insertAiAnswer(m.content)">插入到文档</button>
            </div>
          </div>
          <div v-if="aiLoading" class="pd-ai-loading">小卡正在处理…</div>
        </div>
        <div class="pd-ai-input">
          <textarea v-model="aiInput" rows="2" placeholder="向小卡提问，Enter 发送…" @keydown.enter.exact.prevent="sendAskXiaoka()"></textarea>
          <button type="button" :disabled="aiLoading||!aiInput.trim()" @click="sendAskXiaoka()"><Icon name="Send"/></button>
        </div>
      </aside>
    </div>

    <!-- Feishu-style fixed-position context-aware block popover (auto-flips up when near bottom) -->
    <div v-if="blockMenu" ref="blockMenuRef" class="pd-feishu-menu" :style="{top:blockMenu.top,left:blockMenu.left}" @mousedown.stop>
      <template v-if="blockMenu.kind==='diagram'">
        <div class="pd-fm-title">画板 / 流程图</div>
        <div class="pd-fm-list">
          <button type="button" class="pd-fm-ai" @click="runBlockAction('editDiagram')"><Icon name="Workflow"/>可视化编辑（拖拉拽）</button>
          <button type="button" @click="runBlockAction('switchDiagramTemplate')"><Icon name="Sparkles"/>切换研发制图模板</button>
          <button type="button" @click="runBlockAction('ask')"><Icon name="MessageSquare"/>问问小卡（解读此图）</button>
        </div>
        <div class="pd-fm-sep"></div>
        <div class="pd-fm-list">
          <button type="button" @click="runBlockAction('copy')"><Icon name="Copy"/>复制图表代码</button>
          <button type="button" @click="runBlockAction('insertAfter')"><Icon name="Plus"/>在下方添加段落</button>
          <button type="button" class="danger" @click="runBlockAction('delete')"><Icon name="Trash2"/>删除图表</button>
        </div>
      </template>
      <template v-else-if="blockMenu.kind==='image'">
        <div class="pd-fm-title">图片操作</div>
        <div class="pd-fm-list">
          <button type="button" @click="runBlockAction('editImageCaption')"><Icon name="ImagePlus"/>编辑图片说明</button>
          <button type="button" class="pd-fm-ai" @click="runBlockAction('ask')"><Icon name="Sparkles"/>问问小卡（解读此图）</button>
          <button type="button" @click="runBlockAction('insertAfter')"><Icon name="Plus"/>在下方添加段落</button>
          <button type="button" class="danger" @click="runBlockAction('delete')"><Icon name="Trash2"/>删除图片</button>
        </div>
      </template>
      <template v-else-if="blockMenu.kind==='table'">
        <div class="pd-fm-title">表格操作</div>
        <div class="pd-fm-list">
          <button type="button" class="pd-fm-ai" @click="runBlockAction('ask')"><Icon name="Sparkles"/>问问小卡（分析此表）</button>
          <button type="button" @click="runBlockAction('insertAfter')"><Icon name="Plus"/>在下方添加段落</button>
          <button type="button" class="danger" @click="runBlockAction('delete')"><Icon name="Trash2"/>删除表格</button>
        </div>
      </template>
      <template v-else-if="blockMenu.kind==='text'">
        <button type="button" class="pd-fm-ai" @click="runBlockAction('ask')"><Icon name="Sparkles"/>问问小卡</button>
        <div class="pd-fm-sep"></div>
        <div class="pd-fm-grid">
          <button type="button" title="正文" @click="runBlockAction('cmd','setParagraph')"><Icon name="Pilcrow"/></button>
          <button v-for="b in basicInsert.slice(0,9)" :key="b[1]" type="button" :title="b[1]" @click="runBlockAction('cmd',b[2],b[3])"><Icon :name="b[0]"/></button>
        </div>
        <div class="pd-fm-sep"></div>
        <div class="pd-fm-list">
          <div class="pd-fm-subwrap" @mouseenter="blockSub='align'" @mouseleave="blockSub==='align' && (blockSub='')">
            <button type="button" class="pd-fm-subtrigger" @click="blockSub=blockSub==='align'?'':'align'">
              <Icon name="AlignLeft"/><span>缩进和对齐</span><span class="pd-fm-arrow">›</span>
            </button>
            <div v-if="blockSub==='align'" class="pd-fm-subpanel pd-fm-sub-align" @mousedown.stop>
              <button type="button" @click="applyBlockStyle({textAlign:'left'});closePopovers()"><Icon name="AlignLeft"/>左对齐</button>
              <button type="button" @click="applyBlockStyle({textAlign:'center'});closePopovers()"><Icon name="AlignCenter"/>居中对齐</button>
              <button type="button" @click="applyBlockStyle({textAlign:'right'});closePopovers()"><Icon name="AlignRight"/>右对齐</button>
            </div>
          </div>
          <div class="pd-fm-subwrap" @mouseenter="blockSub='color'" @mouseleave="blockSub==='color' && (blockSub='')">
            <button type="button" class="pd-fm-subtrigger" @click="blockSub=blockSub==='color'?'':'color'">
              <Icon name="Sparkles"/><span>颜色</span><span class="pd-fm-arrow">›</span>
            </button>
            <div v-if="blockSub==='color'" class="pd-fm-subpanel pd-fm-sub-color" @mousedown.stop>
              <div class="pd-fm-title">字体颜色</div>
              <div class="pd-fm-colors">
                <button v-for="c in TEXT_COLORS" :key="c" type="button" class="pd-fm-tc" :style="{color:c}" @click="applyBlockStyle({textColor:c})">A</button>
              </div>
              <div class="pd-fm-title">背景颜色</div>
              <div class="pd-fm-colors">
                <button v-for="(bg,idx) in BG_COLORS" :key="idx" type="button" class="pd-fm-bg"
                  :style="{background:bg||'white'}" :title="bg||'无背景'" @click="applyBlockStyle({bgColor:bg||null})">{{ bg?'':'/' }}</button>
              </div>
              <button type="button" class="pd-fm-reset" @click="resetBlockStyle">恢复默认</button>
            </div>
          </div>
        </div>
        <div class="pd-fm-sep"></div>
        <div class="pd-fm-list">
          <button type="button" @click="runBlockAction('copy')"><Icon name="Copy"/>复制</button>
          <button type="button" @click="runBlockAction('insertAfter')"><Icon name="Plus"/>在下方添加</button>
          <button type="button" class="danger" @click="runBlockAction('delete')"><Icon name="Trash2"/>删除</button>
        </div>
      </template>
      <template v-else>
        <div class="pd-fm-title">基础</div>
        <div class="pd-fm-grid">
          <button v-for="b in basicInsert" :key="b[1]" type="button" :title="b[1]" @click="runBlockAction('cmd',b[2],b[3])"><Icon :name="b[0]"/></button>
        </div>
        <div class="pd-fm-title">常用</div>
        <div class="pd-fm-list">
          <button type="button" @click="runBlockAction('cmd','image')"><Icon name="ImagePlus"/>图片</button>
          <button type="button" @click="runBlockAction('cmd','table')"><Icon name="Table2"/>表格</button>
          <button type="button" @click="runBlockAction('cmd','diagram')"><Icon name="Workflow"/>流程图 / 画板</button>
          <button type="button" @click="runBlockAction('diagramGallery')"><Icon name="Sparkles"/>研发制图模板库（8套）</button>
          <button type="button" @click="runBlockAction('cmd','figma')"><Icon name="Frame"/>Figma 设计稿</button>
        </div>
      </template>
    </div>

    <!-- Floating text-selection bubble menu -->
    <div v-if="bubble && mode==='编辑'" class="pd-bubble" :style="{top:bubble.top,left:bubble.left}" @mousedown.stop.prevent>
      <button type="button" class="pd-bubble-ai" @click="openAskXiaoka(bubble.text)"><Icon name="Sparkles"/>问问小卡</button>
      <span class="pd-ctx-sep"></span>
      <button type="button" :aria-pressed="selected.Bold" @click="run(['Bold','加粗','toggleBold'])"><Icon name="Bold"/></button>
      <button type="button" :aria-pressed="selected.Italic" @click="run(['Italic','斜体','toggleItalic'])"><Icon name="Italic"/></button>
      <button type="button" :aria-pressed="selected.Strikethrough" @click="run(['Strikethrough','删除线','toggleStrike'])"><Icon name="Strikethrough"/></button>
      <button type="button" :aria-pressed="selected.Link2" @click="run(['Link2','链接','link'])"><Icon name="Link2"/></button>
      <button type="button" :aria-pressed="selected.Heading2" @click="run(['Heading2','二级标题','toggleHeading',2])"><Icon name="Heading2"/></button>
    </div>

    <!-- Feishu-style bottom Likes & Comments -->
    <section v-if="!full && mode!=='Markdown'" class="pd-engage" aria-label="文档点赞与评论">
      <div class="pd-like-wrap">
        <button type="button" class="pd-like-btn" :class="{liked}" @click="onToggleLike" :title="likers.length?'已赞：'+likers.join('、'):'为这篇文档点赞'">
          <Icon name="ThumbsUp"/>
        </button>
        <div class="pd-like-caption">
          <span>真诚点赞，手留余香</span>
          <strong v-if="likesCount>0">· {{ likesCount }} 人已赞</strong>
        </div>
      </div>
      <div class="pd-comments">
        <div v-if="comments.length" class="pd-comment-list">
          <article v-for="c in comments" :key="c.id" class="pd-comment-item">
            <div class="pd-comment-head">
              <strong>{{ c.actor_name }}</strong>
              <small>{{ time(c.created_at) }}</small>
              <button type="button" class="pd-comment-del" @click="removeComment(c)">删除</button>
            </div>
            <p v-if="c.content" class="pd-comment-body">{{ c.content }}</p>
            <div v-if="c.images && c.images.length" class="pd-comment-imgs">
              <img v-for="img in c.images" :key="img.id" :src="commentImgSrc[img.url]||''" alt="评论插图">
            </div>
          </article>
        </div>
        <div class="pd-comment-box" @paste.stop="onCommentPaste">
          <input ref="commentPicker" hidden type="file" accept="image/png,image/jpeg,image/webp" multiple @change="onCommentFile">
          <div v-if="commentImages.length" class="pd-comment-previews">
            <div v-for="(u,idx) in commentImages" :key="u" class="pd-comment-thumb">
              <img :src="commentImgSrc[u]||''" alt="待发图片">
              <button type="button" @click="commentImages.splice(idx,1)">✕</button>
            </div>
          </div>
          <div class="pd-comment-input-row">
            <input v-model="commentText" type="text" placeholder="输入评论（支持粘贴或上传图片）…" maxlength="4000"
              @keydown.enter.prevent="postComment">
            <button type="button" title="上传评论图片" aria-label="上传评论图片" @click="commentPicker.click()"><Icon name="ImagePlus"/></button>
            <button type="button" class="pd-comment-send" :disabled="commentPosting||(!commentText.trim()&&!commentImages.length)" @click="postComment">发送</button>
          </div>
        </div>
      </div>
    </section>
    <div class="prd-slash" v-if="menu" :style="menu" @mousedown.stop.prevent>
      <button v-for="(t,i) in slash" type="button" :key="t[0]" :class="{active:i===menuIndex}" @click="run(t)"><Icon :name="t[0]"/>{{t[1]}}</button>
    </div>
    <figma-dialog v-if="figma!==null" :initial="figma" :api="api" :endpoint="figmaEndpoint"
      :insert="insertFigma" @busy="busy" @close="closeFigma"/>
    <diagram-editor v-if="diagramEdit!==null" :source="diagramEdit.source" :open-gallery="diagramEdit.openGallery"
      @apply="applyDiagram" @close="closeDiagram"/>
    <el-dialog v-model="history" title="历史记录" append-to-body width="min(95vw, 1020px)" class="pd-history">
      <div class="pd-hist-topbar" v-if="record">
        <span>历史版本 R{{ record.id }}（{{ time(record.created_at) }} · {{ record.actor }}）</span>
        <div class="pd-hist-tabs">
          <button type="button" :aria-pressed="historyView==='render'" @click="historyView='render'">图文预览</button>
          <button type="button" :aria-pressed="historyView==='diff'" @click="historyView='diff'">差异对比</button>
        </div>
        <el-button type="primary" size="small" :disabled="!record||reading||record.current_prd===modelValue" @click="restore">还原此历史记录</el-button>
        <label v-if="historyView==='diff'" class="pd-hist-raw"><input type="checkbox" v-model="rawDiff">对比 Markdown 原文</label>
      </div>
      <div class="pd-revisions pd-revisions-feishu" v-loading="reading">
        <div class="pd-diff" v-if="record">
          <div v-if="historyView==='render'" class="pt-preview-doc pd-hist-preview" v-html="historyHtml"></div>
          <template v-else>
            <p v-if="!rawDiff && record.current_prd!==modelValue && !changes.some(p=>p.added||p.removed)">排版统一后正文相同，勾选原文对比可查看源文件差异。</p>
            <pre><span v-for="(p,i) in changes" :key="i" :class="{minus:p.removed,plus:p.added}">{{p.value}}</span></pre>
          </template>
        </div>
        <div v-else class="pd-diff"><p>请选择右侧历史版本查看差异。</p></div>
        <div class="pd-list pd-list-right">
          <template v-for="grp in groupedVersions" :key="grp.label">
            <div class="pd-list-grp">{{ grp.label }}</div>
            <button v-for="v in grp.items" :key="v.id" :class="{chosen:v.id===record?.id}" type="button" @click="readRevision(v)">
              <strong>{{time(v.created_at)}}</strong><small>R{{ v.id }} · {{v.actor}} · {{v.chars}} 字符</small>
              <slot name="revision" :revision="v"/>
            </button>
          </template>
          <p v-if="!reading&&!versions.length">暂无历史，编辑后自动保存即可在此查看。</p>
        </div>
      </div>
      <template #footer>
        <el-button @click="history=false">返回文档</el-button>
        <el-button type="primary" :disabled="!record||reading||record.current_prd===modelValue" @click="restore">恢复至编辑区</el-button>
      </template>
    </el-dialog>
  </section>`
}
