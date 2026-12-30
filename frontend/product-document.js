// 产品问答只能展示获准的文字。使用 Vue 文本节点，不执行原始 HTML，也不加载文档内的远程图片。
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

  function parse(text,location){
    const lines=text.replace(/\r\n?/g,'\n').split('\n'),blocks=[]
    let fence=''
    for(let i=0;i<lines.length;){
      const line=lines[i]
      const delimiter=line.trimStart().match(/^(```|~~~)/)?.[0]
      if(fence || delimiter){
        if(!fence)fence=delimiter
        else if(delimiter===fence)fence=''
        blocks.push({type:'code',text:delimiter?'':line,start:++i})
        continue
      }
      const table=tableAt(lines,i,location)
      if(table){blocks.push(table);i=table.end;continue}
      const h=line.match(/^(#{1,6})\s+(.+)/)
      const bullet=line.match(/^\s*[-*•]\s+(.+)/)
      const type=h?'h'+h[1].length:bullet?'bullet':line.trim()?'p':'space'
      blocks.push({type,text:h?h[2]:bullet?bullet[1]:line,start:++i})
    }
    return blocks
  }

  if(typeof module!=='undefined'){module.exports={parse};return}
  const {h,computed}=Vue
  function inline(text){
    // 富文本仅支持安全的文本格式。外部跳转由问答的已校验来源链接统一提供。
    return text.replace(/<br\s*\/?>/gi,'\n').split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/).map((s,i)=>
      i%2===0?s:s[0]==='*'?h('strong',s.slice(2,-2)):h('code',s.slice(1,-1)))
  }

  function grid(t,line){
    function row(r,heading){
      const hit=line>=r.start && line<=r.end
      const children=r.cells.map((value,j)=>{
        const label=heading || (t.sheet && j===0)
        const size=value.length>90?'pq-long':value.length>12?'pq-medium':value.length>3?'pq-short':value?'pq-tiny':''
        return h(label?'th':'td',{scope:label?(heading?'col':'row'):undefined,class:{'pq-cell-hit':j===r.column}},
          h('div',{class:size},heading&&t.sheet&&j===0?'行':inline(value)))
      })
      return h('tr',hit?{class:'pq-hit','aria-current':'location'}:null,children)
    }
    // 列名只有 A、B、C 的工作表，滚动时一并保留较短的首行，便于核对列的含义。
    const first=t.rows[0]
    const pin=t.sheet && first?.cells[0]==='1' && first.cells.every(v=>v.length<=12 && !v.includes('\n'))
    return h('table',{class:['pq-grid',{'pq-sheet':t.sheet,'pq-pin':pin}]},[
      h('thead',row({cells:t.header,start:t.start,end:first?first.start-1:t.end},true)),
      h('tbody',t.rows.map(r=>row(r,false)))
    ])
  }

  window.ProductDocument={
    props:['text','line','raw'],
    setup(p){
      const blocks=computed(()=>parse(p.text,p.line))
      return ()=>{
        if(p.raw){
          const lines=p.text.split('\n'),i=p.line-1
          return h('div',{class:'pq-raw'},[lines.slice(0,i).join('\n')+(i?'\n':''),
            h('mark',{class:'pq-hit'},lines[i]),i<lines.length-1?'\n'+lines.slice(i+1).join('\n'):''])
        }
        return blocks.value.map(b=>{
          if(b.type==='table')return grid(b,p.line)
          const hit=b.start===p.line
          if(b.type==='space' && !hit)return null
          const content=b.type==='code'?b.text:inline(b.text)
          const tag=b.type==='bullet' || b.type==='space'?'p':b.type==='code'?'pre':b.type
          return h(tag,{class:'pq-'+b.type},hit?h('mark',{class:'pq-hit'},content):content)
        })
      }
    }
  }
})()
