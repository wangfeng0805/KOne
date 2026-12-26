// Shared visual diagram model, Mermaid conversion, Feishu themes, and static SVG renderer.
export const SHAPE_DEFS = [
  // 基础
  { type: 'rect', label: '矩形', group: '基础', w: 132, h: 50 },
  { type: 'round', label: '圆角矩形', group: '基础', w: 132, h: 50 },
  { type: 'stadium', label: '开始/结束', group: '基础', w: 124, h: 46 },
  { type: 'diamond', label: '条件判断', group: '基础', w: 136, h: 78 },
  { type: 'circle', label: '圆形/椭圆', group: '基础', w: 112, h: 54 },
  { type: 'parallelogram', label: '输入/输出', group: '基础', w: 140, h: 50 },
  { type: 'trapezoid', label: '梯形', group: '基础', w: 132, h: 50 },
  { type: 'hexagon', label: '准备/六边形', group: '基础', w: 136, h: 54 },
  { type: 'cylinder', label: '数据库', group: '基础', w: 108, h: 66 },
  { type: 'cloud', label: '云端/外部', group: '基础', w: 138, h: 68 },
  { type: 'note', label: '便签', group: '基础', w: 136, h: 86 },
  { type: 'text', label: '纯文本', group: '基础', w: 120, h: 34 },
  // 泳道与分区
  { type: 'group', label: '分区框', group: '泳道', w: 300, h: 180 },
  { type: 'lane_h', label: '水平泳道', group: '泳道', w: 660, h: 120 },
  { type: 'lane_v', label: '垂直泳道', group: '泳道', w: 220, h: 440 },
  // 研发专业图例
  { type: 'uml_class', label: '类图 / ER表', group: '研发', w: 164, h: 96 },
  { type: 'lifeline', label: '时序生命线', group: '研发', w: 116, h: 320 },
  { type: 'actor', label: '角色小人', group: '研发', w: 68, h: 88 },
  { type: 'state_start', label: '初始状态', group: '研发', w: 32, h: 32 },
  { type: 'state_end', label: '终止状态', group: '研发', w: 36, h: 36 },
]

export const STICKY_COLORS = [
  { fill: '#fef3c7', stroke: '#f59e0b', color: '#78350f' },
  { fill: '#fed7aa', stroke: '#ea580c', color: '#7c2d12' },
  { fill: '#d1fae5', stroke: '#10b981', color: '#065f46' },
  { fill: '#bbf7d0', stroke: '#22c55e', color: '#14532d' },
  { fill: '#cffafe', stroke: '#06b6d4', color: '#155e75' },
  { fill: '#dbeafe', stroke: '#3b82f6', color: '#1e3a8a' },
  { fill: '#e9d5ff', stroke: '#a855f7', color: '#581c87' },
  { fill: '#fbcfe8', stroke: '#ec4899', color: '#831843' },
  { fill: '#fecaca', stroke: '#ef4444', color: '#7f1d1d' },
]

export const COLOR_PRESETS = [
  { name: '默认蓝', fill: '#eef4ff', stroke: '#3b82f6', color: '#1e3a8a' },
  { name: '纯白蓝边', fill: '#ffffff', stroke: '#60a5fa', color: '#1e293b' },
  { name: '成功绿', fill: '#ecfdf5', stroke: '#10b981', color: '#065f46' },
  { name: '警告橙', fill: '#fffbeb', stroke: '#f59e0b', color: '#92400e' },
  { name: '风险红', fill: '#fef2f2', stroke: '#ef4444', color: '#991b1b' },
  { name: '紫罗兰', fill: '#f5f3ff', stroke: '#8b5cf6', color: '#4c1d95' },
  { name: '青色', fill: '#ecfeff', stroke: '#06b6d4', color: '#155e75' },
  { name: '中性灰', fill: '#f3f4f6', stroke: '#9ca3af', color: '#374151' },
]

export const EDGE_COLORS = ['#334155', '#2563eb', '#10b981', '#f59e0b', '#ef4444', '#7c3aed', '#64748b']

// Feishu-style 6 one-click canvas themes
export const DIAGRAM_THEMES = [
  {
    id: 'default', name: '默认',
    start: { fill: '#ede9fe', stroke: '#334155', color: '#1e293b' },
    step: { fill: '#eef4ff', stroke: '#334155', color: '#1e293b' },
    decision: { fill: '#fef3c7', stroke: '#334155', color: '#1e293b' },
    data: { fill: '#dcfce7', stroke: '#334155', color: '#1e293b' },
    lane: { fill: '#ffffff', stroke: '#334155', color: '#1e293b', headerFill: '#f1f5f9' },
    edge: '#334155',
  },
  {
    id: 'classic', name: '经典',
    start: { fill: '#e0f2fe', stroke: '#0284c7', color: '#0c4a6e' },
    step: { fill: '#ffffff', stroke: '#3b82f6', color: '#1e293b' },
    decision: { fill: '#ffedd5', stroke: '#f97316', color: '#7c2d12' },
    data: { fill: '#ccfbf1', stroke: '#14b8a6', color: '#115e59' },
    lane: { fill: '#ffffff', stroke: '#94a3b8', color: '#1e293b', headerFill: '#eff6ff' },
    edge: '#475569',
  },
  {
    id: 'retro', name: '复古',
    start: { fill: '#c2410c', stroke: '#9a3412', color: '#ffffff' },
    step: { fill: '#fef9c3', stroke: '#ca8a04', color: '#422006' },
    decision: { fill: '#5eead4', stroke: '#0f766e', color: '#134e4a' },
    data: { fill: '#fdba74', stroke: '#c2410c', color: '#431407' },
    lane: { fill: '#fafaf9', stroke: '#78716c', color: '#292524', headerFill: '#e7e5e4' },
    edge: '#57534e',
  },
  {
    id: 'slate', name: '简约灰',
    start: { fill: '#4d9b84', stroke: '#3b7f6b', color: '#ffffff' },
    step: { fill: '#3b3c58', stroke: '#2c2d45', color: '#ffffff' },
    decision: { fill: '#eab657', stroke: '#c9973b', color: '#1f2937' },
    data: { fill: '#64748b', stroke: '#475569', color: '#ffffff' },
    lane: { fill: '#ffffff', stroke: '#475569', color: '#1e293b', headerFill: '#cbd5e1' },
    edge: '#64748b',
  },
  {
    id: 'vivid', name: '炫彩',
    start: { fill: '#ea580c', stroke: '#c2410c', color: '#ffffff' },
    step: { fill: '#2563eb', stroke: '#1d4ed8', color: '#ffffff' },
    decision: { fill: '#facc15', stroke: '#ca8a04', color: '#422006' },
    data: { fill: '#10b981', stroke: '#059669', color: '#ffffff' },
    lane: { fill: '#ffffff', stroke: '#64748b', color: '#0f172a', headerFill: '#fee2e2' },
    edge: '#3b82f6',
  },
  {
    id: 'blue', name: '简约蓝',
    start: { fill: '#3b82f6', stroke: '#2563eb', color: '#ffffff' },
    step: { fill: '#eff6ff', stroke: '#60a5fa', color: '#1e3a8a' },
    decision: { fill: '#dbeafe', stroke: '#3b82f6', color: '#1e3a8a' },
    data: { fill: '#bfdbfe', stroke: '#2563eb', color: '#1e3a8a' },
    lane: { fill: '#ffffff', stroke: '#93c5fd', color: '#1e3a8a', headerFill: '#dbeafe' },
    edge: '#3b82f6',
  },
]

export function applyThemeToModel(model, themeId) {
  const th = DIAGRAM_THEMES.find(t => t.id === themeId)
  if (!th) return
  for (const n of model.nodes) {
    if (n.type === 'text' || n.type === 'state_start' || n.type === 'state_end' || n.type === 'note') continue
    if (n.type === 'group' || n.type === 'lane_h' || n.type === 'lane_v') {
      n.fill = th.lane.fill
      n.stroke = th.lane.stroke
      n.color = th.lane.color
    } else if (n.type === 'stadium' || n.type === 'circle') {
      n.fill = th.start.fill
      n.stroke = th.start.stroke
      n.color = th.start.color
    } else if (n.type === 'diamond') {
      n.fill = th.decision.fill
      n.stroke = th.decision.stroke
      n.color = th.decision.color
    } else if (n.type === 'cylinder' || n.type === 'uml_class') {
      n.fill = th.data.fill
      n.stroke = th.data.stroke
      n.color = th.data.color
    } else {
      n.fill = th.step.fill
      n.stroke = th.step.stroke
      n.color = th.step.color
    }
  }
  for (const e of model.edges) {
    e.color = th.edge
  }
}

const META_PREFIX = '%% @kone-diagram '
const HEX_RE = /^#[0-9a-fA-F]{3,8}$/
const SAFE_COLOR = (v, fb) => (typeof v === 'string' && HEX_RE.test(v.trim()) ? v.trim() : fb)
const clamp = (n, lo, hi, fb) => (Number.isFinite(Number(n)) ? Math.max(lo, Math.min(hi, Math.round(Number(n)))) : fb)

export function escXml(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

export function extractDiagramMeta(text) {
  if (!text) return null
  const lines = String(text).split('\n')
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i].trim()
    if (line.startsWith(META_PREFIX)) {
      try {
        const parsed = JSON.parse(line.slice(META_PREFIX.length))
        if (parsed && Array.isArray(parsed.nodes) && Array.isArray(parsed.edges)) {
          return normalizeModel(parsed)
        }
      } catch {
        return null
      }
    }
  }
  return null
}

export function isContainerType(type) {
  return type === 'group' || type === 'lane_h' || type === 'lane_v'
}

export function normalizeModel(raw) {
  const validTypes = new Set(SHAPE_DEFS.map(s => s.type))
  const dir = raw?.dir === 'TD' ? 'TD' : 'LR'
  const nodes = []
  const seen = new Set()
  for (const n of (raw?.nodes || []).slice(0, 120)) {
    const id = String(n?.id || '').replace(/[^A-Za-z0-9_]/g, '') || `N${nodes.length + 1}`
    if (seen.has(id)) continue
    seen.add(id)
    const type = validTypes.has(n?.type) ? n.type : 'rect'
    const def = SHAPE_DEFS.find(s => s.type === type) || SHAPE_DEFS[0]
    const defaultFill = type === 'group' ? '#f8fafc' : (type === 'lane_h' || type === 'lane_v') ? '#ffffff' : type === 'note' ? '#fef3c7' : '#ffffff'
    const defaultStroke = isContainerType(type) ? '#64748b' : type === 'note' ? '#f59e0b' : '#60a5fa'
    nodes.push({
      id,
      type,
      x: clamp(n?.x, 0, 3600, 60),
      y: clamp(n?.y, 0, 2600, 60),
      w: clamp(n?.w, 24, 1600, def.w),
      h: clamp(n?.h, 24, 1200, def.h),
      text: String(n?.text ?? '').slice(0, 240),
      fill: SAFE_COLOR(n?.fill, defaultFill),
      stroke: SAFE_COLOR(n?.stroke, defaultStroke),
      color: SAFE_COLOR(n?.color, '#1e293b'),
      fontSize: clamp(n?.fontSize, 10, 22, 13),
      dashed: Boolean(n?.dashed ?? type === 'group'),
    })
  }
  const edges = []
  for (const e of (raw?.edges || []).slice(0, 220)) {
    if (!seen.has(e?.from) || !seen.has(e?.to) || e.from === e.to) continue
    edges.push({
      id: String(e?.id || `E${edges.length + 1}`),
      from: e.from,
      to: e.to,
      label: String(e?.label ?? '').slice(0, 60),
      style: ['solid', 'dashed', 'bold'].includes(e?.style) ? e.style : 'solid',
      route: ['elbow', 'straight', 'curve'].includes(e?.route) ? e.route : 'elbow',
      arrow: ['end', 'both', 'none'].includes(e?.arrow) ? e.arrow : 'end',
      color: SAFE_COLOR(e?.color, '#4b6b99'),
    })
  }
  return { dir, nodes, edges }
}

function parseNodeToken(raw) {
  const s = raw.trim()
  const patterns = [
    [/^([A-Za-z0-9_]+)\(\[([\s\S]*?)\]\)$/, 'stadium'],
    [/^([A-Za-z0-9_]+)\[\(([\s\S]*?)\)\]$/, 'cylinder'],
    [/^([A-Za-z0-9_]+)\[\/([\s\S]*?)\/\]$/, 'parallelogram'],
    [/^([A-Za-z0-9_]+)\(\(([\s\S]*?)\)\)$/, 'circle'],
    [/^([A-Za-z0-9_]+)\{\{([\s\S]*?)\}\}$/, 'hexagon'],
    [/^([A-Za-z0-9_]+)\{([\s\S]*?)\}$/, 'diamond'],
    [/^([A-Za-z0-9_]+)\(([\s\S]*?)\)$/, 'round'],
    [/^([A-Za-z0-9_]+)\[([\s\S]*?)\]$/, 'rect'],
    [/^([A-Za-z0-9_]+)$/, null],
  ]
  for (const [re, type] of patterns) {
    const m = s.match(re)
    if (m) {
      const text = (m[2] ?? '').replace(/^["']|["']$/g, '').trim()
      return { id: m[1], type, text }
    }
  }
  return null
}

export function autoLayout(model, dir = model.dir) {
  const nextDir = dir === 'TD' ? 'TD' : 'LR'
  model.dir = nextDir
  const flowNodes = model.nodes.filter(n => !isContainerType(n.type))
  if (!flowNodes.length) return model
  const inDeg = new Map(flowNodes.map(n => [n.id, 0]))
  const adj = new Map(flowNodes.map(n => [n.id, []]))
  for (const e of model.edges) {
    if (adj.has(e.from) && inDeg.has(e.to)) {
      adj.get(e.from).push(e.to)
      inDeg.set(e.to, inDeg.get(e.to) + 1)
    }
  }
  const layer = new Map()
  const queue = flowNodes.filter(n => inDeg.get(n.id) === 0).map(n => n.id)
  if (!queue.length) queue.push(flowNodes[0].id)
  for (const id of queue) layer.set(id, 0)
  let head = 0
  while (head < queue.length) {
    const u = queue[head++]
    const lu = layer.get(u) || 0
    for (const v of adj.get(u) || []) {
      if (!layer.has(v)) {
        layer.set(v, lu + 1)
        queue.push(v)
      }
    }
  }
  for (const n of flowNodes) {
    if (!layer.has(n.id)) layer.set(n.id, 0)
  }
  const buckets = new Map()
  for (const n of flowNodes) {
    const l = layer.get(n.id)
    if (!buckets.has(l)) buckets.set(l, [])
    buckets.get(l).push(n)
  }
  const levels = [...buckets.keys()].sort((a, b) => a - b)
  if (nextDir === 'LR') {
    let x = 60
    for (const l of levels) {
      const list = buckets.get(l)
      const colW = Math.max(...list.map(n => n.w), 132)
      const totalH = list.reduce((s, n) => s + n.h, 0) + (list.length - 1) * 44
      let y = Math.max(50, Math.round(210 - totalH / 2))
      for (const n of list) {
        n.x = x + Math.round((colW - n.w) / 2)
        n.y = y
        y += n.h + 44
      }
      x += colW + 90
    }
  } else {
    let y = 50
    for (const l of levels) {
      const list = buckets.get(l)
      const rowH = Math.max(...list.map(n => n.h), 50)
      const totalW = list.reduce((s, n) => s + n.w, 0) + (list.length - 1) * 60
      let x = Math.max(60, Math.round(360 - totalW / 2))
      for (const n of list) {
        n.x = x
        n.y = y + Math.round((rowH - n.h) / 2)
        x += n.w + 60
      }
      y += rowH + 74
    }
  }
  return model
}

export function parseDiagramSource(text) {
  const existing = extractDiagramMeta(text)
  if (existing) return existing
  const lines = String(text || '').split('\n').map(l => l.trim()).filter(l => l && !l.startsWith('%%'))
  let dir = 'LR'
  const nodeMap = new Map()
  const edges = []
  const styleMap = new Map()
  const ensureNode = tok => {
    if (!tok) return null
    const prev = nodeMap.get(tok.id)
    if (!prev) {
      const type = tok.type || 'rect'
      const def = SHAPE_DEFS.find(s => s.type === type) || SHAPE_DEFS[0]
      nodeMap.set(tok.id, {
        id: tok.id, type, x: 60, y: 60, w: def.w, h: def.h,
        text: tok.text || tok.id, fill: '#ffffff', stroke: '#60a5fa', color: '#1e293b', fontSize: 13, dashed: false,
      })
    } else {
      if (tok.type) {
        prev.type = tok.type
        const def = SHAPE_DEFS.find(s => s.type === tok.type)
        if (def) { prev.w = def.w; prev.h = def.h }
      }
      if (tok.text) prev.text = tok.text
    }
    return tok.id
  }
  for (const line of lines) {
    const hdr = line.match(/^(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)\b/i)
    if (hdr) {
      dir = ['TD', 'TB', 'BT'].includes(hdr[1].toUpperCase()) ? 'TD' : 'LR'
      continue
    }
    const st = line.match(/^style\s+([A-Za-z0-9_]+)\s+(.+)$/)
    if (st) { styleMap.set(st[1], st[2]); continue }
    const edgeRe = /^(.+?)\s*(<-->|<-\.->|<==>|-->|-\.->|==>|---|-\.-)\s*(?:\|([^|]*)\|\s*)?(.+)$/
    const em = line.match(edgeRe)
    if (em) {
      const from = ensureNode(parseNodeToken(em[1]))
      const to = ensureNode(parseNodeToken(em[4]))
      if (from && to && from !== to) {
        const op = em[2]
        const style = op.includes('.') ? 'dashed' : op.includes('=') ? 'bold' : 'solid'
        const arrow = op.startsWith('<') ? 'both' : op.endsWith('>') ? 'end' : 'none'
        edges.push({
          id: `E${edges.length + 1}`, from, to, label: (em[3] || '').trim(),
          style, route: 'elbow', arrow, color: '#4b6b99',
        })
      }
      continue
    }
    const single = parseNodeToken(line)
    if (single && single.type) ensureNode(single)
  }
  for (const [id, css] of styleMap) {
    const n = nodeMap.get(id)
    if (!n) continue
    for (const part of css.split(',')) {
      const [k, v] = part.split(':').map(x => x?.trim())
      if (k === 'fill' && HEX_RE.test(v || '')) n.fill = v
      if (k === 'stroke' && HEX_RE.test(v || '')) n.stroke = v
      if (k === 'color' && HEX_RE.test(v || '')) n.color = v
    }
  }
  const nodes = [...nodeMap.values()]
  if (!nodes.length) {
    return autoLayout({
      dir: 'LR',
      nodes: [
        { id: 'A', type: 'stadium', x: 60, y: 120, w: 124, h: 46, text: '开始', fill: '#eef4ff', stroke: '#3b82f6', color: '#1e3a8a', fontSize: 13, dashed: false },
        { id: 'B', type: 'rect', x: 260, y: 118, w: 132, h: 50, text: '处理步骤', fill: '#ffffff', stroke: '#60a5fa', color: '#1e293b', fontSize: 13, dashed: false },
      ],
      edges: [{ id: 'E1', from: 'A', to: 'B', label: '', style: 'solid', route: 'elbow', arrow: 'end', color: '#4b6b99' }],
    }, 'LR')
  }
  return autoLayout({ dir, nodes, edges }, dir)
}

function cleanLabel(s) {
  return String(s || '').replace(/[\[\]{}()|<>"]/g, ' ').replace(/\s+/g, ' ').trim() || '节点'
}

function formatMermaidNode(n) {
  const t = cleanLabel(n.text)
  if (n.type === 'stadium') return `${n.id}(["${t}"])`
  if (n.type === 'round') return `${n.id}("${t}")`
  if (n.type === 'circle' || n.type === 'state_start' || n.type === 'state_end') return `${n.id}(("${t}"))`
  if (n.type === 'diamond') return `${n.id}{"${t}"}`
  if (n.type === 'hexagon') return `${n.id}{{"${t}"}}`
  if (n.type === 'parallelogram') return `${n.id}[/"${t}"/]`
  if (n.type === 'cylinder') return `${n.id}[("${t}")]`
  return `${n.id}["${t}"]`
}

export function serializeDiagramSource(model) {
  const norm = normalizeModel(model)
  const lines = [`flowchart ${norm.dir}`]
  for (const n of norm.nodes) lines.push(`  ${formatMermaidNode(n)}`)
  for (const e of norm.edges) {
    const op = e.arrow === 'both'
      ? (e.style === 'dashed' ? '<-.->' : e.style === 'bold' ? '<==>' : '<-->')
      : e.arrow === 'none'
        ? (e.style === 'dashed' ? '-.-' : '---')
        : (e.style === 'dashed' ? '-.->' : e.style === 'bold' ? '==>' : '-->')
    const lbl = e.label ? `|${e.label.replace(/\|/g, '/')}| ` : ''
    lines.push(`  ${e.from} ${op} ${lbl}${e.to}`)
  }
  for (const n of norm.nodes) {
    if (n.fill !== '#ffffff' || n.stroke !== '#60a5fa' || n.color !== '#1e293b') {
      lines.push(`  style ${n.id} fill:${n.fill},stroke:${n.stroke},color:${n.color}`)
    }
  }
  lines.push(`${META_PREFIX}${JSON.stringify(norm)}`)
  return lines.join('\n')
}

export function getPortPoint(n, side) {
  if (side === 'top') return { x: n.x + n.w / 2, y: n.y }
  if (side === 'bottom') return { x: n.x + n.w / 2, y: n.y + n.h }
  if (side === 'left') return { x: n.x, y: n.y + n.h / 2 }
  return { x: n.x + n.w, y: n.y + n.h / 2 }
}

export function bestEdgePorts(a, b) {
  const dx = (b.x + b.w / 2) - (a.x + a.w / 2)
  const dy = (b.y + b.h / 2) - (a.y + a.h / 2)
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? ['right', 'left'] : ['left', 'right']
  return dy >= 0 ? ['bottom', 'top'] : ['top', 'bottom']
}

export function edgePathData(a, b, route = 'elbow') {
  const [sSide, tSide] = bestEdgePorts(a, b)
  const p1 = getPortPoint(a, sSide)
  const p2 = getPortPoint(b, tSide)
  let d = ''
  let mx = (p1.x + p2.x) / 2
  let my = (p1.y + p2.y) / 2
  if (route === 'straight') {
    d = `M ${p1.x} ${p1.y} L ${p2.x} ${p2.y}`
  } else if (route === 'curve') {
    if (sSide === 'left' || sSide === 'right') {
      const c = Math.max(40, Math.abs(p2.x - p1.x) * 0.45)
      const c1x = sSide === 'right' ? p1.x + c : p1.x - c
      const c2x = tSide === 'left' ? p2.x - c : p2.x + c
      d = `M ${p1.x} ${p1.y} C ${c1x} ${p1.y}, ${c2x} ${p2.y}, ${p2.x} ${p2.y}`
    } else {
      const c = Math.max(40, Math.abs(p2.y - p1.y) * 0.45)
      const c1y = sSide === 'bottom' ? p1.y + c : p1.y - c
      const c2y = tSide === 'top' ? p2.y - c : p2.y + c
      d = `M ${p1.x} ${p1.y} C ${p1.x} ${c1y}, ${p2.x} ${c2y}, ${p2.x} ${p2.y}`
    }
  } else {
    if (sSide === 'left' || sSide === 'right') {
      const midX = Math.round((p1.x + p2.x) / 2)
      d = `M ${p1.x} ${p1.y} L ${midX} ${p1.y} L ${midX} ${p2.y} L ${p2.x} ${p2.y}`
      mx = midX
      my = Math.round((p1.y + p2.y) / 2)
    } else {
      const midY = Math.round((p1.y + p2.y) / 2)
      d = `M ${p1.x} ${p1.y} L ${p1.x} ${midY} L ${p2.x} ${midY} L ${p2.x} ${p2.y}`
      mx = Math.round((p1.x + p2.x) / 2)
      my = midY
    }
  }
  return { d, mx, my, p1, p2 }
}

export function nodeShapeSvg(n) {
  const { x, y, w, h, fill, stroke, dashed, type } = n
  const dash = dashed ? ' stroke-dasharray="6 4"' : ''
  const sw = isContainerType(type) ? 1.4 : 1.65
  if (type === 'text') {
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="4" fill="transparent" stroke="none"/>`
  }
  if (type === 'stadium') {
    const r = Math.round(h / 2)
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" ry="${r}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'round') {
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="10" ry="10" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'circle') {
    return `<ellipse cx="${x + w / 2}" cy="${y + h / 2}" rx="${w / 2}" ry="${h / 2}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'diamond') {
    const cx = x + w / 2, cy = y + h / 2
    return `<polygon points="${cx},${y} ${x + w},${cy} ${cx},${y + h} ${x},${cy}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'parallelogram') {
    const skew = Math.min(20, Math.round(w * 0.16))
    return `<polygon points="${x + skew},${y} ${x + w},${y} ${x + w - skew},${y + h} ${x},${y + h}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'trapezoid') {
    const inset = Math.min(18, Math.round(w * 0.15))
    return `<polygon points="${x + inset},${y} ${x + w - inset},${y} ${x + w},${y + h} ${x},${y + h}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'hexagon') {
    const dx = Math.min(18, Math.round(w * 0.15)), cy = y + h / 2
    return `<polygon points="${x + dx},${y} ${x + w - dx},${y} ${x + w},${cy} ${x + w - dx},${y + h} ${x + dx},${y + h} ${x},${cy}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'cylinder') {
    const ry = Math.min(11, Math.round(h * 0.18)), rx = w / 2
    return `<path d="M ${x} ${y + ry} A ${rx} ${ry} 0 0 1 ${x + w} ${y + ry} L ${x + w} ${y + h - ry} A ${rx} ${ry} 0 0 1 ${x} ${y + h - ry} Z" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
      + `<ellipse cx="${x + rx}" cy="${y + ry}" rx="${rx}" ry="${ry}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'cloud') {
    return `<path d="M ${x + w * 0.25} ${y + h * 0.8} C ${x + w * 0.05} ${y + h * 0.8} ${x + w * 0.04} ${y + h * 0.45} ${x + w * 0.22} ${y + h * 0.42} C ${x + w * 0.25} ${y + h * 0.14} ${x + w * 0.56} ${y + h * 0.12} ${x + w * 0.64} ${y + h * 0.34} C ${x + w * 0.84} ${y + h * 0.26} ${x + w * 0.98} ${y + h * 0.5} ${x + w * 0.88} ${y + h * 0.72} C ${x + w * 0.84} ${y + h * 0.82} ${x + w * 0.72} ${y + h * 0.82} ${x + w * 0.68} ${y + h * 0.8} Z" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'note') {
    const fold = 14
    return `<path d="M ${x} ${y} L ${x + w - fold} ${y} L ${x + w} ${y + fold} L ${x + w} ${y + h} L ${x} ${y + h} Z" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
      + `<path d="M ${x + w - fold} ${y} L ${x + w - fold} ${y + fold} L ${x + w} ${y + fold}" fill="none" stroke="${stroke}" stroke-width="${sw}"/>`
  }
  if (type === 'lane_h') {
    const hw = Math.min(54, Math.max(36, Math.round(w * 0.08)))
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<rect x="${x}" y="${y}" width="${hw}" height="${h}" fill="#f1f5f9" stroke="${stroke}" stroke-width="${sw}"/>`
  }
  if (type === 'lane_v') {
    const hh = Math.min(40, Math.max(30, Math.round(h * 0.1)))
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<rect x="${x}" y="${y}" width="${w}" height="${hh}" fill="#f1f5f9" stroke="${stroke}" stroke-width="${sw}"/>`
  }
  if (type === 'group') {
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="8" ry="8" fill="${fill}" fill-opacity="0.72" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
  }
  if (type === 'uml_class') {
    const hh = 28
    return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="4" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<rect x="${x}" y="${y}" width="${w}" height="${hh}" rx="4" fill="#eef4ff" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<line x1="${x}" y1="${y + hh}" x2="${x + w}" y2="${y + hh}" stroke="${stroke}" stroke-width="${sw}"/>`
  }
  if (type === 'lifeline') {
    const bh = 38, cx = x + w / 2
    return `<rect x="${x}" y="${y}" width="${w}" height="${bh}" rx="6" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<line x1="${cx}" y1="${y + bh}" x2="${cx}" y2="${y + h}" stroke="${stroke}" stroke-width="1.4" stroke-dasharray="5 4"/>`
  }
  if (type === 'actor') {
    const cx = x + w / 2, r = 10
    return `<circle cx="${cx}" cy="${y + r + 4}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<line x1="${cx}" y1="${y + r * 2 + 4}" x2="${cx}" y2="${y + h - 30}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<line x1="${cx - 16}" y1="${y + r * 2 + 14}" x2="${cx + 16}" y2="${y + r * 2 + 14}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<line x1="${cx}" y1="${y + h - 30}" x2="${cx - 14}" y2="${y + h - 14}" stroke="${stroke}" stroke-width="${sw}"/>`
      + `<line x1="${cx}" y1="${y + h - 30}" x2="${cx + 14}" y2="${y + h - 14}" stroke="${stroke}" stroke-width="${sw}"/>`
  }
  if (type === 'state_start') {
    const r = Math.min(w, h) / 2 - 2
    return `<circle cx="${x + w / 2}" cy="${y + h / 2}" r="${r}" fill="#111827" stroke="#111827" stroke-width="1.5"/>`
  }
  if (type === 'state_end') {
    const r = Math.min(w, h) / 2 - 2
    return `<circle cx="${x + w / 2}" cy="${y + h / 2}" r="${r}" fill="#ffffff" stroke="#111827" stroke-width="2"/>`
      + `<circle cx="${x + w / 2}" cy="${y + h / 2}" r="${Math.max(4, r - 5)}" fill="#111827"/>`
  }
  return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="4" ry="4" fill="${fill}" stroke="${stroke}" stroke-width="${sw}"${dash}/>`
}

function wrapLines(text, maxChars) {
  const out = []
  for (const raw of String(text || '').split('\n')) {
    if (!raw) { out.push(''); continue }
    let cur = ''
    for (const ch of raw) {
      cur += ch
      if (cur.length >= maxChars) { out.push(cur); cur = '' }
    }
    if (cur) out.push(cur)
  }
  return out.length ? out.slice(0, 5) : ['']
}

export function renderDiagramSVG(model) {
  const norm = normalizeModel(model)
  if (!norm.nodes.length) {
    return `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="80" viewBox="0 0 320 80"><rect width="320" height="80" fill="#f7faff"/><text x="160" y="45" text-anchor="middle" fill="#64748b" font-size="13" font-family="sans-serif">空白画板</text></svg>`
  }
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const n of norm.nodes) {
    minX = Math.min(minX, n.x)
    minY = Math.min(minY, n.y)
    maxX = Math.max(maxX, n.x + n.w)
    maxY = Math.max(maxY, n.y + n.h)
  }
  const pad = 26
  const vx = Math.floor(minX - pad)
  const vy = Math.floor(minY - pad)
  const vw = Math.max(260, Math.ceil(maxX - minX + pad * 2))
  const vh = Math.max(120, Math.ceil(maxY - minY + pad * 2))
  const byId = new Map(norm.nodes.map(n => [n.id, n]))
  const colorSet = new Set(norm.edges.map(e => e.color))
  const markerId = c => 'arr_' + c.replace('#', '')
  const defs = [...colorSet].map(c =>
    `<marker id="${markerId(c)}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${c}"/></marker>`
  ).join('')

  const containers = norm.nodes.filter(n => isContainerType(n.type))
  const regular = norm.nodes.filter(n => !isContainerType(n.type))

  const renderNode = n => {
    if (n.type === 'state_start' || n.type === 'state_end') return nodeShapeSvg(n)
    const maxChars = Math.max(6, Math.floor((n.w - 14) / (n.fontSize * 0.85)))
    const lines = wrapLines(n.text, maxChars)
    const lh = Math.round(n.fontSize * 1.35)
    let textEl = ''
    if (n.type === 'group') {
      textEl = `<text x="${n.x + 12}" y="${n.y + 20}" fill="${n.color}" font-size="${n.fontSize}" font-weight="600" font-family="sans-serif">${escXml(lines[0])}</text>`
    } else if (n.type === 'lane_h') {
      const hw = Math.min(54, Math.max(36, Math.round(n.w * 0.08)))
      textEl = `<text x="${n.x + hw / 2}" y="${n.y + n.h / 2 + 4}" text-anchor="middle" fill="${n.color}" font-size="${n.fontSize}" font-weight="600" font-family="sans-serif">${escXml(lines[0])}</text>`
    } else if (n.type === 'lane_v') {
      const hh = Math.min(40, Math.max(30, Math.round(n.h * 0.1)))
      textEl = `<text x="${n.x + n.w / 2}" y="${n.y + hh / 2 + 5}" text-anchor="middle" fill="${n.color}" font-size="${n.fontSize}" font-weight="600" font-family="sans-serif">${escXml(lines[0])}</text>`
    } else if (n.type === 'lifeline') {
      textEl = `<text x="${n.x + n.w / 2}" y="${n.y + 23}" text-anchor="middle" fill="${n.color}" font-size="${n.fontSize}" font-weight="600" font-family="sans-serif">${escXml(lines[0])}</text>`
    } else if (n.type === 'actor') {
      textEl = `<text x="${n.x + n.w / 2}" y="${n.y + n.h - 1}" text-anchor="middle" fill="${n.color}" font-size="12" font-family="sans-serif">${escXml(lines[0])}</text>`
    } else if (n.type === 'uml_class') {
      const rawLines = String(n.text || '').split('\n')
      textEl = `<text x="${n.x + n.w / 2}" y="${n.y + 18}" text-anchor="middle" fill="${n.color}" font-size="${n.fontSize}" font-weight="600" font-family="sans-serif">${escXml(rawLines[0] || '实体名')}</text>`
        + rawLines.slice(1, 5).map((l, i) =>
          `<text x="${n.x + 10}" y="${n.y + 44 + i * 16}" fill="${n.color}" font-size="11.5" font-family="sans-serif">${escXml(l)}</text>`
        ).join('')
    } else {
      const cy = n.y + (n.type === 'cylinder' ? n.h * 0.56 : n.h / 2)
      const startY = cy - ((lines.length - 1) * lh) / 2 + n.fontSize * 0.35
      textEl = lines.map((l, i) =>
        `<text x="${n.x + n.w / 2}" y="${Math.round(startY + i * lh)}" text-anchor="middle" fill="${n.color}" font-size="${n.fontSize}" font-family="sans-serif">${escXml(l)}</text>`
      ).join('')
    }
    return nodeShapeSvg(n) + textEl
  }

  const edgesSvg = norm.edges.map(e => {
    const a = byId.get(e.from), b = byId.get(e.to)
    if (!a || !b) return ''
    const { d, mx, my } = edgePathData(a, b, e.route)
    const sw = e.style === 'bold' ? 2.6 : 1.5
    const dash = e.style === 'dashed' ? ' stroke-dasharray="5 4"' : ''
    const mEnd = e.arrow === 'end' || e.arrow === 'both' ? ` marker-end="url(#${markerId(e.color)})"` : ''
    const mStart = e.arrow === 'both' ? ` marker-start="url(#${markerId(e.color)})"` : ''
    let lbl = ''
    if (e.label) {
      const lw = Math.max(28, e.label.length * 10 + 14)
      lbl = `<rect x="${mx - lw / 2}" y="${my - 10}" width="${lw}" height="20" rx="4" fill="#ffffff" stroke="#d6e2f0" stroke-width="1"/>`
        + `<text x="${mx}" y="${my + 4}" text-anchor="middle" fill="#334155" font-size="11.5" font-family="sans-serif">${escXml(e.label)}</text>`
    }
    return `<path d="${d}" fill="none" stroke="${e.color}" stroke-width="${sw}"${dash}${mStart}${mEnd}/>${lbl}`
  }).join('')

  return `<svg xmlns="http://www.w3.org/2000/svg" width="${vw}" height="${vh}" viewBox="${vx} ${vy} ${vw} ${vh}">`
    + `<defs>${defs}</defs>`
    + `<rect x="${vx}" y="${vy}" width="${vw}" height="${vh}" fill="#f8fbff"/>`
    + containers.map(renderNode).join('')
    + edgesSvg
    + regular.map(renderNode).join('')
    + `</svg>`
}
