import {
  SHAPE_DEFS, STICKY_COLORS, COLOR_PRESETS, EDGE_COLORS, DIAGRAM_THEMES,
  parseDiagramSource, serializeDiagramSource, autoLayout, applyThemeToModel,
  edgePathData, getPortPoint, nodeShapeSvg, isContainerType, renderDiagramSVG,
} from './diagram-model.js'
import { PRESET_TEMPLATES } from './diagram-templates.js'

const { ref, computed, reactive, watch, onMounted, onBeforeUnmount, nextTick } = Vue

const snap = v => Math.round(v / 10) * 10
const clone = obj => JSON.parse(JSON.stringify(obj))

export const DiagramEditor = {
  name: 'DiagramEditor',
  props: { source: String, openGallery: Boolean },
  emits: ['apply', 'close'],
  setup(props, { emit }) {
    const visible = ref(true)
    const model = reactive(parseDiagramSource(props.source || ''))
    const selectedNodeIds = ref([])
    const selectedNodeId = computed({
      get: () => selectedNodeIds.value.length === 1 ? selectedNodeIds.value[0] : null,
      set: v => { selectedNodeIds.value = v ? [v] : [] },
    })
    const isNodeSelected = id => selectedNodeIds.value.includes(id)
    const selectedEdgeId = ref(null)
    const hoveredNodeId = ref(null)
    const connectMode = ref(false)
    const connectRoute = ref('elbow')
    const connectArrow = ref('end')
    const connectFrom = ref(null)
    const zoom = ref(1)
    const canvasRef = ref(null)
    const inlineEdit = ref(null)
    const inlineInput = ref(null)
    const railPanel = ref('') // '' | 'shapes' | 'sticky' | 'line' | 'zone' | 'theme'
    const showAllShapes = ref(false)
    const galleryOpen = ref(Boolean(props.openGallery))
    const activeTheme = ref('default')

    const undoStack = ref([])
    const redoStack = ref([])
    function snapshot() {
      undoStack.value.push(clone({ dir: model.dir, nodes: model.nodes, edges: model.edges }))
      if (undoStack.value.length > 40) undoStack.value.shift()
      redoStack.value = []
    }
    function applyState(st) {
      model.dir = st.dir
      model.nodes.splice(0, model.nodes.length, ...st.nodes)
      model.edges.splice(0, model.edges.length, ...st.edges)
      selectedNodeIds.value = selectedNodeIds.value.filter(id => model.nodes.some(n => n.id === id))
      if (selectedEdgeId.value && !model.edges.some(e => e.id === selectedEdgeId.value)) selectedEdgeId.value = null
    }
    function undo() {
      if (!undoStack.value.length) return
      redoStack.value.push(clone({ dir: model.dir, nodes: model.nodes, edges: model.edges }))
      applyState(undoStack.value.pop())
    }
    function redo() {
      if (!redoStack.value.length) return
      undoStack.value.push(clone({ dir: model.dir, nodes: model.nodes, edges: model.edges }))
      applyState(redoStack.value.pop())
    }

    const selectedNode = computed(() => selectedNodeIds.value.length === 1 ? (model.nodes.find(n => n.id === selectedNodeIds.value[0]) || null) : null)
    const selectedEdge = computed(() => model.edges.find(e => e.id === selectedEdgeId.value) || null)
    const containerNodes = computed(() => model.nodes.filter(n => isContainerType(n.type)))
    const regularNodes = computed(() => model.nodes.filter(n => !isContainerType(n.type)))
    const orderedNodes = computed(() => [...containerNodes.value, ...regularNodes.value])
    const nodeById = computed(() => new Map(model.nodes.map(n => [n.id, n])))
    const renderedEdges = computed(() => {
      const map = nodeById.value
      return model.edges.map(e => {
        const a = map.get(e.from), b = map.get(e.to)
        if (!a || !b) return null
        return { ...e, geom: edgePathData(a, b, e.route) }
      }).filter(Boolean)
    })
    const markerColors = computed(() => [...new Set(['#3b82f6', '#2563eb', ...model.edges.map(e => e.color)])])
    const canvasSize = computed(() => {
      let w = 1040, h = 620
      for (const n of model.nodes) {
        w = Math.max(w, n.x + n.w + 160)
        h = Math.max(h, n.y + n.h + 140)
      }
      return { w, h }
    })

    const templateThumbs = computed(() =>
      PRESET_TEMPLATES.map(t => ({
        ...t,
        svgUrl: 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(renderDiagramSVG(t.model)),
      }))
    )
    const basicShapes = SHAPE_DEFS.filter(s => s.group === '基础')
    const shapeGroups = ['基础', '泳道', '研发'].map(g => ({
      name: g,
      items: SHAPE_DEFS.filter(s => s.group === g),
    }))

    function nextId(prefix, list) {
      let i = list.length + 1
      while (list.some(x => x.id === prefix + i)) i++
      return prefix + i
    }

    function addShape(type, pos, extra = {}) {
      const def = SHAPE_DEFS.find(s => s.type === type) || SHAPE_DEFS[0]
      snapshot()
      const id = nextId(isContainerType(type) ? 'G' : 'N', model.nodes)
      const offset = (model.nodes.length % 6) * 24
      const w = extra.w || def.w
      const h = extra.h || def.h
      const x = pos ? Math.max(20, snap(pos.x - w / 2)) : snap(120 + offset)
      const y = pos ? Math.max(20, snap(pos.y - h / 2)) : snap(90 + offset)
      const isGroup = type === 'group'
      const isNote = type === 'note'
      const node = {
        id, type, x, y, w, h,
        text: extra.text ?? (type === 'state_start' || type === 'state_end' ? '' : def.label),
        fill: extra.fill || (isGroup ? '#f8fafc' : isNote ? '#fef3c7' : type === 'stadium' ? '#eef4ff' : '#ffffff'),
        stroke: extra.stroke || (isContainerType(type) ? '#64748b' : isNote ? '#f59e0b' : type === 'stadium' ? '#3b82f6' : '#60a5fa'),
        color: extra.color || (isNote ? '#78350f' : '#1e293b'),
        fontSize: 13,
        dashed: isGroup,
      }
      model.nodes.push(node)
      selectedNodeId.value = id
      selectedEdgeId.value = null
      railPanel.value = ''
      return node
    }

    function addSticky(c) {
      addShape('note', null, { text: '便签备注', fill: c.fill, stroke: c.stroke, color: c.color })
    }

    function pickLineTool(route, arrow) {
      connectRoute.value = route
      connectArrow.value = arrow
      connectMode.value = true
      connectFrom.value = null
      railPanel.value = ''
    }

    function pickTheme(id) {
      snapshot()
      activeTheme.value = id
      applyThemeToModel(model, id)
    }

    function createEdge(fromId, toId) {
      if (!fromId || !toId || fromId === toId) return
      if (model.edges.some(e => e.from === fromId && e.to === toId)) return
      snapshot()
      const id = nextId('E', model.edges)
      model.edges.push({
        id, from: fromId, to: toId, label: '', style: 'solid',
        route: connectRoute.value, arrow: connectArrow.value, color: '#334155',
      })
      selectedEdgeId.value = id
      selectedNodeId.value = null
    }

    function svgPoint(e) {
      const el = canvasRef.value
      const svgEl = el.querySelector('.dg-svg')
      const rect = svgEl ? svgEl.getBoundingClientRect() : el.getBoundingClientRect()
      return {
        x: (e.clientX - rect.left) / zoom.value,
        y: (e.clientY - rect.top) / zoom.value,
      }
    }

    const drag = ref(null)
    function selectAllNodes() {
      selectedNodeIds.value = model.nodes.map(n => n.id)
      selectedEdgeId.value = null
    }
    function startMove(n, e) {
      if (e.button !== 0) return
      e.stopPropagation()
      railPanel.value = ''
      if (connectMode.value) {
        if (!connectFrom.value) {
          connectFrom.value = n.id
          selectedNodeIds.value = [n.id]
          selectedEdgeId.value = null
        } else if (connectFrom.value === n.id) {
          connectFrom.value = null
        } else {
          createEdge(connectFrom.value, n.id)
          connectFrom.value = null
        }
        return
      }
      if (e.shiftKey) {
        if (selectedNodeIds.value.includes(n.id)) {
          selectedNodeIds.value = selectedNodeIds.value.filter(id => id !== n.id)
        } else {
          selectedNodeIds.value = [...selectedNodeIds.value, n.id]
        }
        selectedEdgeId.value = null
        return
      }
      if (!selectedNodeIds.value.includes(n.id)) {
        selectedNodeIds.value = [n.id]
      }
      selectedEdgeId.value = null
      const pt = svgPoint(e)
      const movingIds = selectedNodeIds.value.slice()
      const origins = new Map(movingIds.map(id => {
        const node = nodeById.value.get(id)
        return [id, node ? { x: node.x, y: node.y } : { x: 0, y: 0 }]
      }))
      drag.value = { kind: 'move', ids: movingIds, origins, startX: pt.x, startY: pt.y, moved: false }
    }

    function startResize(n, corner, e) {
      if (e.button !== 0) return
      e.stopPropagation()
      const pt = svgPoint(e)
      drag.value = {
        kind: 'resize', id: n.id, corner, startX: pt.x, startY: pt.y,
        origX: n.x, origY: n.y, origW: n.w, origH: n.h, moved: false,
      }
    }

    function startConnect(n, side, e) {
      if (e.button !== 0) return
      e.stopPropagation()
      const p = getPortPoint(n, side)
      drag.value = { kind: 'connect', from: n.id, x1: p.x, y1: p.y, x2: p.x, y2: p.y }
    }

    function onWindowMove(e) {
      const d = drag.value
      if (!d) return
      const pt = svgPoint(e)
      if (d.kind === 'move') {
        const dx = pt.x - d.startX, dy = pt.y - d.startY
        if (!d.moved && Math.hypot(dx, dy) > 3) { snapshot(); d.moved = true }
        if (d.moved) {
          const sdx = snap(dx), sdy = snap(dy)
          for (const id of d.ids) {
            const n = nodeById.value.get(id)
            const orig = d.origins.get(id)
            if (n && orig) {
              n.x = Math.max(10, orig.x + sdx)
              n.y = Math.max(10, orig.y + sdy)
            }
          }
        }
      } else if (d.kind === 'marquee') {
        d.x2 = pt.x
        d.y2 = pt.y
      } else if (d.kind === 'resize') {
        const n = nodeById.value.get(d.id)
        if (!n) return
        const dx = pt.x - d.startX, dy = pt.y - d.startY
        if (!d.moved && Math.hypot(dx, dy) > 2) { snapshot(); d.moved = true }
        if (d.moved) {
          const minW = 28, minH = 28
          if (d.corner.includes('e')) n.w = Math.max(minW, snap(d.origW + dx))
          if (d.corner.includes('s')) n.h = Math.max(minH, snap(d.origH + dy))
          if (d.corner.includes('w')) {
            const nw = Math.max(minW, snap(d.origW - dx))
            n.x = Math.max(10, d.origX + (d.origW - nw))
            n.w = nw
          }
          if (d.corner.includes('n')) {
            const nh = Math.max(minH, snap(d.origH - dy))
            n.y = Math.max(10, d.origY + (d.origH - nh))
            n.h = nh
          }
        }
      } else if (d.kind === 'connect') {
        d.x2 = pt.x
        d.y2 = pt.y
      }
    }

    function onWindowUp(e) {
      const d = drag.value
      if (!d) return
      if (d.kind === 'connect') {
        const pt = svgPoint(e)
        const hit = [...model.nodes].reverse().find(n =>
          n.id !== d.from && pt.x >= n.x - 6 && pt.x <= n.x + n.w + 6 && pt.y >= n.y - 6 && pt.y <= n.y + n.h + 6
        )
        if (hit) createEdge(d.from, hit.id)
      } else if (d.kind === 'marquee') {
        const x1 = Math.min(d.x1, d.x2), x2 = Math.max(d.x1, d.x2)
        const y1 = Math.min(d.y1, d.y2), y2 = Math.max(d.y1, d.y2)
        if (x2 - x1 > 6 || y2 - y1 > 6) {
          selectedNodeIds.value = model.nodes
            .filter(n => n.x + n.w >= x1 && n.x <= x2 && n.y + n.h >= y1 && n.y <= y2)
            .map(n => n.id)
        }
      }
      drag.value = null
    }

    function onPaletteDragStart(type, e) {
      e.dataTransfer.setData('text/plain', 'shape:' + type)
      e.dataTransfer.effectAllowed = 'copy'
    }
    function onCanvasDrop(e) {
      const raw = e.dataTransfer.getData('text/plain')
      if (!raw.startsWith('shape:')) return
      addShape(raw.slice(6), svgPoint(e))
    }

    function selectCanvas(e) {
      selectedNodeIds.value = []
      selectedEdgeId.value = null
      connectFrom.value = null
      railPanel.value = ''
      commitInline()
      if (e && e.button === 0) {
        const pt = svgPoint(e)
        drag.value = { kind: 'marquee', x1: pt.x, y1: pt.y, x2: pt.x, y2: pt.y }
      }
    }
    function selectEdge(e, ev) {
      ev.stopPropagation()
      railPanel.value = ''
      selectedEdgeId.value = e.id
      selectedNodeId.value = null
      connectFrom.value = null
    }

    function openInlineNode(n, ev) {
      ev.stopPropagation()
      if (n.type === 'state_start' || n.type === 'state_end') return
      inlineEdit.value = { kind: 'node', id: n.id, x: n.x, y: n.y, w: n.w, h: n.h, value: n.text }
      nextTick(() => inlineInput.value?.focus())
    }
    function openInlineEdge(e, ev) {
      ev.stopPropagation()
      inlineEdit.value = { kind: 'edge', id: e.id, x: e.geom.mx - 65, y: e.geom.my - 16, w: 130, h: 32, value: e.label }
      nextTick(() => inlineInput.value?.focus())
    }
    function commitInline() {
      if (!inlineEdit.value) return
      const ed = inlineEdit.value
      inlineEdit.value = null
      if (ed.kind === 'node') {
        const n = nodeById.value.get(ed.id)
        if (n && n.text !== ed.value) { snapshot(); n.text = ed.value }
      } else {
        const edge = model.edges.find(x => x.id === ed.id)
        if (edge && edge.label !== ed.value) { snapshot(); edge.label = ed.value }
      }
    }

    function duplicateSelected() {
      const n = selectedNode.value
      if (!n) return
      snapshot()
      const id = nextId(isContainerType(n.type) ? 'G' : 'N', model.nodes)
      model.nodes.push({ ...clone(n), id, x: n.x + 30, y: n.y + 30 })
      selectedNodeId.value = id
    }
    function deleteSelected() {
      if (selectedNodeIds.value.length) {
        snapshot()
        const idSet = new Set(selectedNodeIds.value)
        for (let i = model.nodes.length - 1; i >= 0; i--) {
          if (idSet.has(model.nodes[i].id)) model.nodes.splice(i, 1)
        }
        for (let i = model.edges.length - 1; i >= 0; i--) {
          if (idSet.has(model.edges[i].from) || idSet.has(model.edges[i].to)) model.edges.splice(i, 1)
        }
        selectedNodeIds.value = []
      } else if (selectedEdgeId.value) {
        snapshot()
        const idx = model.edges.findIndex(e => e.id === selectedEdgeId.value)
        if (idx >= 0) model.edges.splice(idx, 1)
        selectedEdgeId.value = null
      }
    }
    function applyColorPreset(p) {
      if (!selectedNode.value) return
      snapshot()
      selectedNode.value.fill = p.fill
      selectedNode.value.stroke = p.stroke
      selectedNode.value.color = p.color
    }
    function reverseEdge() {
      if (!selectedEdge.value) return
      snapshot()
      const tmp = selectedEdge.value.from
      selectedEdge.value.from = selectedEdge.value.to
      selectedEdge.value.to = tmp
    }
    function runAutoLayout(dir) {
      snapshot()
      autoLayout(model, dir)
    }
    function usePresetTemplate(tpl) {
      snapshot()
      applyState(clone(tpl.model))
      galleryOpen.value = false
      railPanel.value = ''
    }
    function toggleRail(name) {
      railPanel.value = railPanel.value === name ? '' : name
    }

    function onKeyDown(e) {
      const tag = (e.target?.tagName || '').toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'a') {
        e.preventDefault()
        selectAllNodes()
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault()
        if (e.shiftKey) redo()
        else undo()
      } else if (e.key === 'Delete' || e.key === 'Backspace') {
        if (selectedNodeIds.value.length || selectedEdgeId.value) {
          e.preventDefault()
          deleteSelected()
        }
      } else if (e.key === 'Escape') {
        connectMode.value = false
        connectFrom.value = null
        railPanel.value = ''
      }
    }

    function saveDiagram() {
      commitInline()
      emit('apply', serializeDiagramSource(model))
      visible.value = false
    }
    function closeDialog() { visible.value = false }
    watch(visible, v => { if (!v) emit('close') })

    onMounted(() => {
      window.addEventListener('mousemove', onWindowMove)
      window.addEventListener('mouseup', onWindowUp)
      window.addEventListener('keydown', onKeyDown)
    })
    onBeforeUnmount(() => {
      window.removeEventListener('mousemove', onWindowMove)
      window.removeEventListener('mouseup', onWindowUp)
      window.removeEventListener('keydown', onKeyDown)
    })

    const nodeLines = n => String(n.text || '').split('\n').slice(0, 4)
    const ports = ['top', 'right', 'bottom', 'left']
    const corners = ['nw', 'ne', 'sw', 'se']
    const cornerPos = (n, c) => ({
      x: c.includes('w') ? n.x - 4 : n.x + n.w - 4,
      y: c.includes('n') ? n.y - 4 : n.y + n.h - 4,
    })
    const shapeIcon = type => {
      const dummy = { type, x: 4, y: 4, w: 28, h: 18, fill: '#f8fafc', stroke: '#334155', dashed: type === 'group' }
      return `<svg viewBox="0 0 36 26" width="28" height="20">${nodeShapeSvg(dummy)}</svg>`
    }

    return {
      visible, model, SHAPE_DEFS, STICKY_COLORS, COLOR_PRESETS, EDGE_COLORS, DIAGRAM_THEMES,
      basicShapes, shapeGroups, templateThumbs, galleryOpen, railPanel, showAllShapes, activeTheme,
      selectedNodeId, selectedNodeIds, isNodeSelected, selectedEdgeId, selectedNode, selectedEdge, hoveredNodeId,
      connectMode, connectFrom, zoom, canvasRef, canvasSize, drag, selectAllNodes,
      containerNodes, regularNodes, orderedNodes, renderedEdges, markerColors, undoStack, redoStack,
      inlineEdit, inlineInput, ports, corners,
      addShape, addSticky, pickLineTool, pickTheme, toggleRail, usePresetTemplate,
      startMove, startResize, startConnect, onPaletteDragStart, onCanvasDrop,
      selectCanvas, selectEdge, openInlineNode, openInlineEdge, commitInline,
      duplicateSelected, deleteSelected, applyColorPreset, reverseEdge,
      runAutoLayout, undo, redo, saveDiagram, closeDialog,
      nodeShapeSvg, getPortPoint, nodeLines, cornerPos, shapeIcon, snapshot,
    }
  },
  template: `
  <el-dialog v-model="visible" append-to-body title="可视化画板（支持拖拉拽）" width="min(96vw, 1220px)"
    top="3vh" class="dg-dialog" :close-on-click-modal="false" destroy-on-close>
    <div class="dg-stage-shell">
      <!-- Feishu-style floating compact vertical rail -->
      <div class="dg-rail" @mousedown.stop>
        <button type="button" class="dg-rail-btn" title="模板库" aria-label="模板库" @click="galleryOpen=true;railPanel=''">
          <svg width="19" height="19" viewBox="0 0 24 24" fill="none"><circle cx="8" cy="14" r="4" stroke="#6366f1" stroke-width="1.8"/><rect x="11" y="4" width="8" height="8" rx="1.5" stroke="#f59e0b" stroke-width="1.8"/><polygon points="15,12 21,20 9,20" stroke="#ef4444" stroke-width="1.8" fill="white"/></svg>
        </button>
        <div class="dg-rail-sep"></div>
        <button type="button" class="dg-rail-btn" :aria-pressed="railPanel==='shapes'" title="图形" aria-label="图形" @click="toggleRail('shapes')">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="6" width="18" height="12" rx="3"/></svg>
        </button>
        <button type="button" class="dg-rail-btn" title="文本" aria-label="文本" @click="addShape('text',null,{text:'双击编辑文本'})">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M5 6h14M12 6v13M9 19h6"/></svg>
        </button>
        <button type="button" class="dg-rail-btn" :aria-pressed="railPanel==='sticky'" title="便签" aria-label="便签" @click="toggleRail('sticky')">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M5 4h14v11l-5 5H5z"/><path d="M14 15v5"/></svg>
        </button>
        <button type="button" class="dg-rail-btn" :aria-pressed="railPanel==='line'||connectMode" title="连线" aria-label="连线" @click="toggleRail('line')">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M5 19h5v-7h9"/><path d="M16 9l3 3-3 3"/></svg>
        </button>
        <button type="button" class="dg-rail-btn" :aria-pressed="railPanel==='zone'" title="分区与泳道" aria-label="分区与泳道" @click="toggleRail('zone')">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18M9 10v9"/></svg>
        </button>
        <div class="dg-rail-sep"></div>
        <button type="button" class="dg-rail-btn" :aria-pressed="railPanel==='theme'" title="主题配色" aria-label="主题配色" @click="toggleRail('theme')">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><circle cx="9" cy="10" r="1.2" fill="currentColor"/><circle cx="13" cy="8" r="1.2" fill="currentColor"/><circle cx="16" cy="11" r="1.2" fill="currentColor"/><path d="M13 16.5a2 2 0 1 0 3 0"/></svg>
        </button>
      </div>

      <!-- Rail Popovers -->
      <div v-if="railPanel==='shapes'" class="dg-pop dg-pop-shapes" @mousedown.stop>
        <div v-if="!showAllShapes">
          <div class="dg-pop-grid">
            <button v-for="s in basicShapes" :key="s.type" type="button" class="dg-pop-shape" :title="s.label"
              draggable="true" @dragstart="onPaletteDragStart(s.type,$event)" @click="addShape(s.type)">
              <span v-html="shapeIcon(s.type)"></span>
            </button>
          </div>
          <button type="button" class="dg-more-btn" @click="showAllShapes=true">更多研发图例（泳道/UML/时序/状态/用例）</button>
        </div>
        <div v-else class="dg-all-shapes">
          <div class="dg-pop-head"><strong>全部图例（点击或拖入画布）</strong><button type="button" @click="showAllShapes=false">收起</button></div>
          <div v-for="g in shapeGroups" :key="g.name" class="dg-pop-group">
            <div class="dg-sec-title">{{ g.name }}</div>
            <div class="dg-shape-grid">
              <button v-for="s in g.items" :key="s.type" type="button" class="dg-shape-btn"
                draggable="true" @dragstart="onPaletteDragStart(s.type,$event)" @click="addShape(s.type)">
                <span class="dg-shape-ico" v-html="shapeIcon(s.type)"></span>
                <span>{{ s.label }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-if="railPanel==='sticky'" class="dg-pop dg-pop-sticky" @mousedown.stop>
        <div class="dg-sec-title">便签</div>
        <div class="dg-sticky-grid">
          <button v-for="(c,idx) in STICKY_COLORS" :key="idx" type="button" class="dg-sticky-swatch"
            :style="{background:c.fill,borderColor:c.stroke}" @click="addSticky(c)"></button>
        </div>
      </div>

      <div v-if="railPanel==='line'" class="dg-pop dg-pop-line" @mousedown.stop>
        <button type="button" @click="pickLineTool('straight','none')">直线（无箭头）</button>
        <button type="button" @click="pickLineTool('straight','end')">直线箭头</button>
        <button type="button" @click="pickLineTool('elbow','end')">折线箭头（推荐）</button>
        <button type="button" @click="pickLineTool('curve','end')">曲线箭头</button>
        <button v-if="connectMode" type="button" class="dg-danger-link" @click="connectMode=false;connectFrom=null;railPanel=''">退出连线模式</button>
      </div>

      <div v-if="railPanel==='zone'" class="dg-pop dg-pop-zone" @mousedown.stop>
        <div class="dg-sec-title">分区与泳道</div>
        <div class="dg-zone-grid">
          <button type="button" @click="addShape('group',null,{text:'模块分区',w:340,h:200})">自定义分区</button>
          <button type="button" @click="addShape('lane_h',null,{text:'角色泳道',w:680,h:120})">水平泳道</button>
          <button type="button" @click="addShape('lane_v',null,{text:'角色泳道',w:220,h:440})">垂直泳道</button>
          <button type="button" @click="addShape('group',null,{text:'16:9 画框',w:640,h:360})">16 : 9 画框</button>
        </div>
      </div>

      <div v-if="railPanel==='theme'" class="dg-pop dg-pop-theme" @mousedown.stop>
        <div class="dg-pop-head"><strong>主题配色</strong><button type="button" @click="railPanel=''">✕</button></div>
        <div class="dg-theme-grid">
          <button v-for="t in DIAGRAM_THEMES" :key="t.id" type="button" class="dg-theme-card"
            :class="{active:activeTheme===t.id}" @click="pickTheme(t.id)">
            <div class="dg-theme-preview">
              <span class="dg-tp-pill" :style="{background:t.start.fill,borderColor:t.start.stroke}"></span>
              <span class="dg-tp-line" :style="{background:t.edge}"></span>
              <span class="dg-tp-box" :style="{background:t.step.fill,borderColor:t.step.stroke}"></span>
              <span class="dg-tp-line" :style="{background:t.edge}"></span>
              <span class="dg-tp-dia" :style="{background:t.decision.fill,borderColor:t.decision.stroke}"></span>
            </div>
            <span>{{ t.name }}</span>
          </button>
        </div>
      </div>

      <!-- Top subtle bar on canvas -->
      <div class="dg-float-top" @mousedown.stop>
        <button type="button" @click="selectAllNodes" title="全选所有图形整体拖动 (Ctrl/Cmd+A)">全选</button>
        <button type="button" @click="runAutoLayout('LR')">横向自动排版</button>
        <button type="button" @click="runAutoLayout('TD')">纵向自动排版</button>
        <span v-if="connectMode" class="dg-conn-badge">连线模式：依次点击起点和终点节点（Esc 退出）</span>
        <span v-else-if="selectedNodeIds.length > 1" class="dg-conn-badge">已选 {{ selectedNodeIds.length }} 项 · 拖拽任意节点可整体移动</span>
        <template v-if="selectedNode">
          <button type="button" @click="duplicateSelected">复制节点</button>
          <button type="button" class="dg-danger" @click="deleteSelected">删除</button>
        </template>
        <button v-else-if="selectedNodeIds.length > 1" type="button" class="dg-danger" @click="deleteSelected">删除所选 ({{ selectedNodeIds.length }})</button>
        <button v-else-if="selectedEdge" type="button" class="dg-danger" @click="deleteSelected">删除连线</button>
      </div>

      <!-- Canvas -->
      <div ref="canvasRef" class="dg-canvas-wrap" @dragover.prevent @drop.prevent="onCanvasDrop" @mousedown="selectCanvas($event)">
        <div class="dg-stage" :style="{width:canvasSize.w*zoom+'px',height:canvasSize.h*zoom+'px'}">
          <svg :width="canvasSize.w" :height="canvasSize.h" :viewBox="'0 0 '+canvasSize.w+' '+canvasSize.h"
            :style="{transform:'scale('+zoom+')',transformOrigin:'0 0'}" class="dg-svg">
            <defs>
              <marker v-for="c in markerColors" :key="c" :id="'dg_arr_'+c.slice(1)" viewBox="0 0 10 10" refX="9" refY="5"
                markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M 0 1 L 10 5 L 0 9 z" :fill="c"/>
              </marker>
            </defs>
            <!-- Layer 1: Swimlanes & Groups (bottom layer so edges remain visible on top) -->
            <g v-for="n in containerNodes" :key="n.id" class="dg-node"
              :class="{selected:isNodeSelected(n.id), connecting:connectFrom===n.id}"
              @mouseenter="hoveredNodeId=n.id" @mouseleave="hoveredNodeId===n.id && (hoveredNodeId=null)"
              @mousedown="startMove(n,$event)" @dblclick="openInlineNode(n,$event)">
              <g v-html="nodeShapeSvg(n)"></g>
              <text v-if="n.type==='group'" :x="n.x+12" :y="n.y+20" :fill="n.color" :font-size="n.fontSize" font-weight="600">{{ n.text }}</text>
              <text v-else-if="n.type==='lane_h'" :x="n.x+Math.min(54,Math.max(36,Math.round(n.w*0.08)))/2" :y="n.y+n.h/2+4" text-anchor="middle" :fill="n.color" :font-size="n.fontSize" font-weight="600">{{ n.text }}</text>
              <text v-else-if="n.type==='lane_v'" :x="n.x+n.w/2" :y="n.y+Math.min(40,Math.max(30,Math.round(n.h*0.1)))/2+5" text-anchor="middle" :fill="n.color" :font-size="n.fontSize" font-weight="600">{{ n.text }}</text>
              <rect v-if="isNodeSelected(n.id) || connectFrom===n.id" :x="n.x-3" :y="n.y-3" :width="n.w+6" :height="n.h+6"
                rx="4" fill="none" stroke="#2563eb" stroke-width="1.4" stroke-dasharray="4 3" pointer-events="none"/>
              <template v-if="selectedNodeId===n.id">
                <rect v-for="c in corners" :key="c" :x="cornerPos(n,c).x" :y="cornerPos(n,c).y" width="8" height="8"
                  class="dg-handle" :class="'dg-c-'+c" @mousedown="startResize(n,c,$event)"/>
              </template>
            </g>
            <!-- Layer 2: Edges & Labels (always above swimlanes!) -->
            <g v-for="e in renderedEdges" :key="e.id" class="dg-edge" :class="{selected:selectedEdgeId===e.id}"
              @mousedown="selectEdge(e,$event)" @dblclick="openInlineEdge(e,$event)">
              <path :d="e.geom.d" fill="none" stroke="transparent" stroke-width="14"/>
              <path :d="e.geom.d" fill="none" :stroke="selectedEdgeId===e.id?'#2563eb':e.color"
                :stroke-width="e.style==='bold'?3:selectedEdgeId===e.id?2.4:1.6"
                :stroke-dasharray="e.style==='dashed'?'6 4':undefined"
                :marker-end="(e.arrow==='end'||e.arrow==='both')?'url(#dg_arr_'+(selectedEdgeId===e.id?'2563eb':e.color.slice(1))+')':undefined"
                :marker-start="e.arrow==='both'?'url(#dg_arr_'+(selectedEdgeId===e.id?'2563eb':e.color.slice(1))+')':undefined"/>
              <g v-if="e.label">
                <rect :x="e.geom.mx - Math.max(26, e.label.length*10+14)/2" :y="e.geom.my - 10"
                  :width="Math.max(26, e.label.length*10+14)" height="20" rx="4" fill="#ffffff"
                  :stroke="selectedEdgeId===e.id?'#2563eb':'#cbd5e1'"/>
                <text :x="e.geom.mx" :y="e.geom.my + 4" text-anchor="middle" font-size="11.5" fill="#334155">{{ e.label }}</text>
              </g>
            </g>
            <!-- Layer 3: Regular Nodes -->
            <g v-for="n in regularNodes" :key="n.id" class="dg-node"
              :class="{selected:isNodeSelected(n.id), connecting:connectFrom===n.id}"
              @mouseenter="hoveredNodeId=n.id" @mouseleave="hoveredNodeId===n.id && (hoveredNodeId=null)"
              @mousedown="startMove(n,$event)" @dblclick="openInlineNode(n,$event)">
              <g v-html="nodeShapeSvg(n)"></g>
              <template v-if="n.type!=='state_start' && n.type!=='state_end'">
                <text v-if="n.type==='lifeline'" :x="n.x+n.w/2" :y="n.y+23" text-anchor="middle" :fill="n.color" :font-size="n.fontSize" font-weight="600">{{ n.text }}</text>
                <text v-else-if="n.type==='actor'" :x="n.x+n.w/2" :y="n.y+n.h-1" text-anchor="middle" :fill="n.color" font-size="12">{{ n.text }}</text>
                <text v-else v-for="(line,i) in nodeLines(n)" :key="i"
                  :x="n.x + n.w/2"
                  :y="n.y + (n.type==='cylinder'?n.h*0.56:n.h/2) - ((nodeLines(n).length-1)*n.fontSize*1.35)/2 + i*n.fontSize*1.35 + n.fontSize*0.35"
                  text-anchor="middle" :fill="n.color" :font-size="n.fontSize">{{ line }}</text>
              </template>
              <rect v-if="isNodeSelected(n.id) || connectFrom===n.id" :x="n.x-3" :y="n.y-3" :width="n.w+6" :height="n.h+6"
                rx="4" fill="none" stroke="#2563eb" stroke-width="1.4" stroke-dasharray="4 3" pointer-events="none"/>
              <template v-if="selectedNodeId===n.id">
                <rect v-for="c in corners" :key="c" :x="cornerPos(n,c).x" :y="cornerPos(n,c).y" width="8" height="8"
                  class="dg-handle" :class="'dg-c-'+c" @mousedown="startResize(n,c,$event)"/>
              </template>
              <template v-if="selectedNodeId===n.id || hoveredNodeId===n.id">
                <circle v-for="p in ports" :key="p" :cx="getPortPoint(n,p).x" :cy="getPortPoint(n,p).y" r="5"
                  class="dg-port" @mousedown="startConnect(n,p,$event)"/>
              </template>
            </g>
            <line v-if="drag && drag.kind==='connect'" :x1="drag.x1" :y1="drag.y1" :x2="drag.x2" :y2="drag.y2"
              stroke="#2563eb" stroke-width="2" stroke-dasharray="5 4" marker-end="url(#dg_arr_3b82f6)"/>
            <rect v-if="drag && drag.kind==='marquee'"
              :x="Math.min(drag.x1,drag.x2)" :y="Math.min(drag.y1,drag.y2)"
              :width="Math.abs(drag.x2-drag.x1)" :height="Math.abs(drag.y2-drag.y1)" class="dg-marquee"/>
          </svg>
          <textarea v-if="inlineEdit" ref="inlineInput" v-model="inlineEdit.value" class="dg-inline-input"
            :style="{left:inlineEdit.x*zoom+'px',top:inlineEdit.y*zoom+'px',width:Math.max(100,inlineEdit.w*zoom)+'px',height:Math.max(32,inlineEdit.h*zoom)+'px'}"
            @blur="commitInline" @keydown.enter.exact.prevent="commitInline" @keydown.esc.stop="inlineEdit=null"></textarea>
        </div>
      </div>

      <!-- Right Inspector only slides out when node/edge is selected -->
      <aside v-if="selectedNode || selectedEdge" class="dg-inspector-float" @mousedown.stop aria-label="属性面板">
        <template v-if="selectedNode">
          <div class="dg-pop-head"><strong>节点属性</strong><button type="button" @click="selectedNodeId=null">✕</button></div>
          <label class="dg-field">文案
            <textarea v-model="selectedNode.text" rows="2" @focus="snapshot"></textarea>
          </label>
          <label class="dg-field">图形
            <select v-model="selectedNode.type" @change="snapshot">
              <option v-for="s in SHAPE_DEFS" :key="s.type" :value="s.type">{{ s.label }}</option>
            </select>
          </label>
          <div class="dg-field">配色
            <div class="dg-swatches">
              <button v-for="p in COLOR_PRESETS" :key="p.name" type="button" :title="p.name"
                class="dg-swatch" :style="{background:p.fill,borderColor:p.stroke}" @click="applyColorPreset(p)"></button>
            </div>
          </div>
          <div class="dg-color-row">
            <label>填充<input type="color" v-model="selectedNode.fill" @change="snapshot"></label>
            <label>边框<input type="color" v-model="selectedNode.stroke" @change="snapshot"></label>
            <label>文字<input type="color" v-model="selectedNode.color" @change="snapshot"></label>
          </div>
          <div class="dg-num-row">
            <label>宽<input type="number" min="24" max="1600" step="10" v-model.number="selectedNode.w"></label>
            <label>高<input type="number" min="24" max="1200" step="10" v-model.number="selectedNode.h"></label>
            <label>字号<input type="number" min="10" max="22" v-model.number="selectedNode.fontSize"></label>
          </div>
          <label class="dg-check"><input type="checkbox" v-model="selectedNode.dashed" @change="snapshot">虚线边框</label>
        </template>
        <template v-else-if="selectedEdge">
          <div class="dg-pop-head"><strong>线段属性</strong><button type="button" @click="selectedEdgeId=null">✕</button></div>
          <label class="dg-field">线段标签
            <input type="text" v-model="selectedEdge.label" placeholder="如：是 / 否 / 超时" @focus="snapshot">
          </label>
          <div class="dg-field">线型
            <div class="dg-seg">
              <button type="button" :aria-pressed="selectedEdge.route==='elbow'" @click="snapshot();selectedEdge.route='elbow'">折线</button>
              <button type="button" :aria-pressed="selectedEdge.route==='straight'" @click="snapshot();selectedEdge.route='straight'">直线</button>
              <button type="button" :aria-pressed="selectedEdge.route==='curve'" @click="snapshot();selectedEdge.route='curve'">曲线</button>
            </div>
          </div>
          <div class="dg-field">样式
            <div class="dg-seg">
              <button type="button" :aria-pressed="selectedEdge.style==='solid'" @click="snapshot();selectedEdge.style='solid'">实线</button>
              <button type="button" :aria-pressed="selectedEdge.style==='dashed'" @click="snapshot();selectedEdge.style='dashed'">虚线</button>
              <button type="button" :aria-pressed="selectedEdge.style==='bold'" @click="snapshot();selectedEdge.style='bold'">加粗</button>
            </div>
          </div>
          <div class="dg-field">箭头
            <div class="dg-seg">
              <button type="button" :aria-pressed="selectedEdge.arrow==='end'" @click="snapshot();selectedEdge.arrow='end'">单向</button>
              <button type="button" :aria-pressed="selectedEdge.arrow==='both'" @click="snapshot();selectedEdge.arrow='both'">双向</button>
              <button type="button" :aria-pressed="selectedEdge.arrow==='none'" @click="snapshot();selectedEdge.arrow='none'">无箭头</button>
            </div>
          </div>
          <div class="dg-field">颜色
            <div class="dg-swatches">
              <button v-for="c in EDGE_COLORS" :key="c" type="button" class="dg-swatch"
                :style="{background:c,borderColor:c}" @click="snapshot();selectedEdge.color=c"></button>
              <input type="color" v-model="selectedEdge.color" class="dg-color-mini" @change="snapshot">
            </div>
          </div>
          <button type="button" class="dg-full-btn" @click="reverseEdge">反转箭头方向</button>
        </template>
      </aside>

      <!-- Bottom-right Feishu floating Undo/Redo & Zoom controls -->
      <div class="dg-float-bottom" @mousedown.stop>
        <div class="dg-pill-grp">
          <button type="button" :disabled="!undoStack.length" @click="undo" title="撤销">↶</button>
          <button type="button" :disabled="!redoStack.length" @click="redo" title="重做">↷</button>
        </div>
        <div class="dg-pill-grp">
          <button type="button" @click="zoom=Math.max(0.5,+(zoom-0.1).toFixed(1))">−</button>
          <span class="dg-zoom" @click="zoom=1" title="点击复位 100%">{{ Math.round(zoom*100) }}%</span>
          <button type="button" @click="zoom=Math.min(1.8,+(zoom+0.1).toFixed(1))">+</button>
        </div>
      </div>

      <!-- Curated 8 Preset Templates Gallery Overlay -->
      <div v-if="galleryOpen" class="dg-gallery-mask" @mousedown.stop>
        <div class="dg-gallery">
          <div class="dg-gallery-head">
            <strong>研发制图模板库</strong>
            <span>选择一套模板直接开始编辑</span>
            <button type="button" @click="galleryOpen=false">✕</button>
          </div>
          <div class="dg-gallery-grid">
            <div v-for="tpl in templateThumbs" :key="tpl.id" class="dg-tpl-card" @click="usePresetTemplate(tpl)">
              <div class="dg-tpl-thumb"><img :src="tpl.svgUrl" :alt="tpl.name"></div>
              <div class="dg-tpl-meta">
                <strong>{{ tpl.name }}</strong>
                <small>{{ tpl.desc }}</small>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
    <template #footer>
      <span class="dg-footer-tip">双击改文字 · 拖蓝色圆点连线 · 自动同步为 AI 可读的 Mermaid 拓扑</span>
      <el-button @click="closeDialog">取消</el-button>
      <el-button type="primary" @click="saveDiagram">应用到 PRD</el-button>
    </template>
  </el-dialog>`
}
