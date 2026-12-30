import {renderMermaidSVG} from 'beautiful-mermaid'
import {extractDiagramMeta, renderDiagramSVG} from './diagram-model.js'

// A static image, never inserted as active markup into the application.
export function diagram(text){
  const meta = extractDiagramMeta(text)
  if(meta){
    return URL.createObjectURL(new Blob([renderDiagramSVG(meta)],{type:'image/svg+xml'}))
  }
  if(text.length>6000 || text.split('\n').length>160 ||
    !/^(?:(?:graph|flowchart)\s+(?:TD|TB|LR|RL|BT)|stateDiagram(?:-v2)?)\b/i.test(text.trim())) throw Error('暂不支持此图')
  const svg=renderMermaidSVG(text,{font:'sans-serif',bg:'#f7faff',fg:'#183057',
    accent:'#2156d4',border:'#98b8ed',surface:'#fff',padding:20})
    .replace(/@import[^;]*?display=swap'\);/g,'').replace(/@import\s+url\([^)]+\);/g,'')
  return URL.createObjectURL(new Blob([svg],{type:'image/svg+xml'}))
}
