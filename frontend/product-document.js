// 只用 Vue 文本节点及受控预览图，不执行原文 HTML，不直接访问文档中的图片地址。
;(function(){
  const divider=/^:?-+:?$/
  const cells=line=>line.trim().replace(/^\||(?<!\\)\|$/g,'').split(/(?<!\\)\|/).map(s=>s.trim().replace(/\\\|/g,'|'))
  const sheetRow=/^\s*\|\s*\d+\s*\|/
  const endPipe=/(?<!\\)\|\s*$/
  const pipes=line=>(line.match(/(?<!\\)\|/g)||[]).length
  function tableAt(lines,i,line){
    if(!lines[i].includes('|') || !lines[i+1]?.includes('|'))return
    const header=cells(lines[i])
    const sheet=header[0]==='' && header[1]==='A' && (header.length===2 || header[2]==='B')
    const rule=cells(lines[i+1])
    const divided=rule.length===header.length && rule.every(c=>divider.test(c))
    // 检索片段有时只带工作表的列名，没有 Markdown 分隔行。
    if(!divided && !(sheet && sheetRow.test(lines[i+1])))return
    const table={type:'table',start:i+1,header,sheet,rows:[]}
    i+=divided?2:1
    table.end=i
    while(i<lines.length){
      const first=lines[i]
      if(!first.includes('|') || (sheet && !sheetRow.test(first)))break
      if(lines[i+1]?.includes('|') && cells(lines[i+1]).every(c=>divider.test(c)))break
      const start=i
      // 老版语雀 Excel 导出把换行直接写进单元格，包括空行。按未转义的列界累积，
      // 同时保留物理行号。不能按空行截断，也不能把下一条记录或下一节当成续行。
      let count=pipes(first)
      if(first.trimStart().startsWith('|') && count<=header.length && (sheet || !endPipe.test(first))){
        for(let j=i+1;j<lines.length;j++){
          const next=lines[j]
          if((sheet?sheetRow:/^\s*\|/).test(next) || /^\s*(?:#{1,6}\s|~~~|```)/.test(next))break
          count+=pipes(next)
          if(count>=header.length+1){
            if(count===header.length+1 && endPipe.test(next))i=j
            break
          }
        }
      }
      const row={start:start+1,end:i+1,cells:cells(lines.slice(start,i+1).join('\n'))}
      // 一条记录里可能有多格都换了行。续行前的分隔符数决定引用落在哪一列。
      if(line>row.start && line<=row.end)row.column=pipes(lines.slice(start,line-1).join('\n'))-1
      table.rows.push(row)
      table.end=++i
    }
    return table
  }

  const diagramHead=/^(?:(?:graph|flowchart)\s+(?:TD|TB|LR|RL|BT)\b|stateDiagram(?:-v2)?\s*$|%% @kone-diagram )/i
  function parse(text,location){
    const lines=text.replace(/\r\n?/g,'\n').split('\n'),blocks=[]
    // 检索片段若恰好从长链接中间截断，首行会出现残缺的 URL 尾巴（如 html#/mainrouter?...）），展示时跳过。
    let i=0
    if(lines.length>1 && !/[\u4e00-\u9fa5]/.test(lines[0]) && /^[^(\s]*[?&#][^\s]+\)\s*$/.test(lines[0].trim())) i=1
    let fence=''
    for(;i<lines.length;){
      const line=lines[i]
      const delimiter=line.trimStart().match(/^(```|~~~)/)?.[0]
      // 先识别完整图块，避免把分支标注里的竖线当成表格。保留围栏在内的引用行范围。
      const mermaid=!fence && line.trim().match(/^(`{3,}|~{3,})\s*mermaid$/i)
      if(mermaid){
        const start=++i
        while(i<lines.length && lines[i].trim()!==mermaid[1])i++
        const text=lines.slice(start,i).join('\n')
        if(i<lines.length)i++
        blocks.push({type:'diagram',start,end:i,text})
        continue
      }
      if(fence || delimiter){
        if(!fence)fence=delimiter
        else if(delimiter===fence)fence=''
        blocks.push({type:'code',text:delimiter?'':line,start:++i})
        continue
      }
      if(diagramHead.test(line.trim())){
        const start=i++
        while(i<lines.length && lines[i].trim() && !/^\s*(?:#|```|~~~)/.test(lines[i]))i++
        blocks.push({type:'diagram',start:start+1,end:i,text:lines.slice(start,i).join('\n')})
        continue
      }
      const table=tableAt(lines,i,location)
      if(table){blocks.push(table);i=table.end;continue}
      if(pipes(line)>=2){
        const start=i, rows=[]
        while(i<lines.length && pipes(lines[i])>=2 && !/^\s*(?:#{1,6}\s|~~~|```)/.test(lines[i])){
          rows.push({start:i+1,end:i+1,cells:cells(lines[i])})
          i++
        }
        blocks.push({type:'table',start:start+1,end:i,header:null,sheet:false,rows})
        continue
      }
      const h=line.match(/^(#{1,6})\s+(.+)/)
      const bullet=line.match(/^\s*[-*•]\s+(.+)/)
      const type=h?'h'+h[1].length:bullet?'bullet':line.trim()?'p':'space'
      blocks.push({type,text:h?h[2]:bullet?bullet[1]:line,start:++i})
    }
    return blocks
  }

  function imageParts(text){
    // 行内代码里的图片语法只是示例。HTML 标签只提取 src 和 alt，不透传属性。
    const token=/`[^`\n]+`|!\[((?:\\.|\[[^\[\]\n]*\]|[^\[\]\\\n])*)\]\(\s*<?([^\s)>]+)>?(?:\s+["'][^"'\n]*["'])?\s*\)|<img\b[^>\n]*>/gi
    const parts=[]
    let offset=0
    for(const m of text.matchAll(token)){
      const ref=m[2]||m[0].match(/\ssrc\s*=\s*["']([^"']+)["']/i)?.[1]
      if(!ref || m[0].startsWith('`'))continue
      if(m.index>offset)parts.push({text:text.slice(offset,m.index)})
      const alt=m[1]??m[0].match(/\salt\s*=\s*["']([^"']*)["']/i)?.[1]??''
      parts.push({ref:ref.trim(),alt:alt.trim()})
      offset=m.index+m[0].length
    }
    if(offset<text.length)parts.push({text:text.slice(offset)})
    return parts
  }

  if(typeof module!=='undefined'){module.exports={parse,imageParts};return}
  const {h,computed}=Vue
  function formatted(text){
    // 富文本仅支持安全的文本格式。外部跳转由问答的已校验来源链接统一提供。
    return text.replace(/<br\s*\/?>/gi,'\n').replace(/<\/?font\b[^>]*>/gi,'').split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/).map((s,i)=>
      i%2===0?s:s[0]==='*'?h('strong',s.slice(2,-2)):h('code',s.slice(1,-1)))
  }

  function inline(text,media){
    if(!media || !/!\[|<img\b/i.test(text))return formatted(text)
    return imageParts(text).flatMap(part=>{
      if(!part.ref)return formatted(part.text)
      const picture=media.index.get(part.ref)
      const label=(part.alt||picture?.alt||'图片').replace(/^['"]+|['"]+$/g,'') || '图片'
      const external=/^(?:https?:)?\/\//i.test(part.ref)
      if(!picture||external)return h('span',{class:'pq-unavailable'},label+(external?' · 外链图片未加载':' · 暂不可用'))
      return h(window.ProductMedia.Figure,{session:media,picture,label})
    })
  }

  function grid(t,line,media){
    // 裁剪工作表末尾全空列，以及无表头片段中整列全空的列，避免空表格撑破卡片。
    const width=Math.max(t.header?.length||0,...t.rows.map(r=>r.cells.length))
    let keep=Array.from({length:width},(_,j)=>j)
    if(t.sheet){
      let maxCol=0
      for(const r of t.rows){
        for(let j=r.cells.length-1;j>=0;j--){
          if(r.cells[j]){ if(j+1>maxCol) maxCol=j+1; break }
        }
      }
      if(maxCol>0) keep=keep.slice(0,Math.max(maxCol,2))
    } else if(!t.header){
      const nonEmpty=keep.filter(j=>t.rows.some(r=>(r.cells[j]||'').trim()))
      if(nonEmpty.length) keep=nonEmpty
    }
    function row(r,heading){
      const hit=line>=r.start && line<=r.end
      const children=keep.map(j=>{
        const value=r.cells[j]||''
        const label=heading || (t.sheet && j===0)
        const size=value.length>90?'pq-long':value.length>12?'pq-medium':value.length>3?'pq-short':value?'pq-tiny':''
        return h(label?'th':'td',{scope:label?(heading?'col':'row'):undefined,class:{'pq-cell-hit':j===r.column}},
          h('div',{class:size},heading&&t.sheet&&j===0?'行':inline(value,media)))
      })
      return h('tr',hit?{class:'pq-hit','aria-current':'location'}:null,children)
    }
    // 列名只有 A、B、C 的工作表，滚动时一并保留较短的首行，便于核对列的含义。
    const first=t.rows[0]
    const pin=t.sheet && first?.cells[0]==='1' && first.cells.every(v=>v.length<=12 && !v.includes('\n'))
    const parts=[]
    if(t.header)parts.push(h('thead',row({cells:t.header,start:t.start,end:first?first.start-1:t.end},true)))
    parts.push(h('tbody',t.rows.map(r=>row(r,false))))
    return h('div',{class:'pq-table-wrap'},[
      h('table',{class:['pq-grid',{'pq-sheet':t.sheet,'pq-pin':pin}]},parts)
    ])
  }

  window.ProductDocument={
    props:['text','line','raw','media'],
    setup(p){
      const blocks=computed(()=>parse(p.text,p.line))
      return ()=>{
        if(p.raw){
          const lines=p.text.split('\n'),i=p.line-1
          return h('div',{class:'pq-raw'},[lines.slice(0,i).join('\n')+(i?'\n':''),
            h('mark',{class:'pq-hit'},lines[i]),i<lines.length-1?'\n'+lines.slice(i+1).join('\n'):''])
        }
        return blocks.value.map(b=>{
          if(b.type==='table')return grid(b,p.line,p.media)
          const hit=p.line>=b.start && p.line<=(b.end??b.start)
          if(b.type==='diagram'){
            if(!p.media || !b.text.trim())return h('pre',b.text)
            return h('div',{class:['pq-diagram',{'pq-hit':hit}]},
              h(window.ProductMedia.Figure,{session:p.media,code:b.text,label:'流程图'}))
          }
          if(b.type==='space' && !hit)return null
          const content=b.type==='code'?b.text:inline(b.text,p.media)
          const tag=b.type==='bullet' || b.type==='space'?'p':b.type==='code'?'pre':b.type
          return h(tag,{class:'pq-'+b.type},hit?h('mark',{class:'pq-hit'},content):content)
        })
      }
    }
  }
})()
