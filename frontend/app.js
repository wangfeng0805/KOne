const { createApp, ref, reactive, computed, watch, nextTick, onMounted } = Vue;
const { ElMessage, ElMessageBox } = ElementPlus;

function splitPath(path) {
  const parts = String(path || '').replace(/^\/+|\/+$/g, '').split('/').filter(Boolean);
  return [parts[0] || '', parts[1] || '', parts[2] || '', parts.slice(3).join('/') || ''];
}

const emptyCase = (libraryId, modulePath) => {
  const [product, module_name, menu_l1, menu_l2] = splitPath(modulePath);
  return {
    id: null, library_id: libraryId || 1, module_id: null,
    product, module_name, menu_l1, menu_l2,
    title: '', precondition: '',
    steps: [{ step: '', expected: '', level: 0 }],
    case_type: '功能测试', stage: '功能测试阶段', priority: 2,
    keywords: '', version: '', requirement_ids: '', prd_doc: '', design_doc: '', bug_ids: '',
    status: 'active', source: 'manual', attachments: [], attachment_ids: [], note: '',
  };
};

createApp({
  template: '#tpl',
  setup() {
    const workspace = ref('cases');
    const aiOpen = ref(false);
    watch(aiOpen, open => { if (open && !integrations.value) loadIntegrations(); });
    const showFilters = ref(false);
    const inputMode = ref('question');
    const treeOpen = ref(false);
    const taskBusy = ref(false);
    const accepting = ref(false);
    const jobs = ref([]);
    const jobId = ref(null);
    const activeJob = computed(() => jobs.value.find(job => job.id === jobId.value));
    const canRetry = ref(false);
    const statusLabels = {
      tasks: '确认任务', analysis: '分析中', decision: '确认信息', coverage: '确认测试点',
      generating: '生成中', drafts: '待审核', partial: '部分完成', completed: '已完成', failed: '失败',
    };
    const knowledge = reactive({ q: '', kind: 'all', file: null, busy: false, items: [], warnings: [], searched: false });
    const filePicker = ref(null);
    const knowledgeInput = ref(null);
    const searchKinds = { all: '全部', case: '用例', document: '文档', image: '图片' };

    const token = ref(localStorage.getItem('tc_token') || '');
    const user = ref(null);
    const loginForm = reactive({ username: '', password: '' });
    const meta = ref({ case_types: [], stages: [], statuses: {}, sources: {} });
    const libraryId = ref(1);
    const tree = ref([]);
    const treeRef = ref(null);
    const treeFilter = ref('');
    watch(treeFilter, val => treeRef.value?.filter(val));
    const filterTreeNode = (val, data) => !val || data.name.toLowerCase().includes(val.trim().toLowerCase());
    const moduleId = ref(null);

    const cases = ref([]); const total = ref(0); const page = ref(1); const pageSize = ref(20);
    const loading = ref(false); const selected = ref([]);
    const filters = reactive({
      status: 'active,draft,investigate', priority: null, case_type: null,
      stage: null, source: null, version: '', requirement_ids: '',
    });

    // ---------- 统一搜索状态（语义模糊 / 精确匹配，列表直出） ----------
    const searchMode = ref('fuzzy');
    const searchQ = ref('');
    const activeQuery = ref('');
    const searchHits = ref([]);
    const searchInput = ref(null);
    const inSearchMode = computed(() => Boolean(activeQuery.value));
    const pagedCases = computed(() => {
      if (!inSearchMode.value) return cases.value;
      const start = (page.value - 1) * pageSize.value;
      return searchHits.value.slice(start, start + pageSize.value);
    });

    const authHeader = computed(() => ({ Authorization: 'Bearer ' + token.value }));

    async function api(path, opts = {}) {
      const headers = { ...(opts.headers || {}), ...authHeader.value };
      if (opts.json !== undefined) { headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(opts.json); }
      const res = await fetch(path, { ...opts, headers });
      if (res.status === 401) { logout(); throw new Error('请重新登录'); }
      if (!res.ok) {
        let msg = res.statusText;
        try { const j = await res.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch (e) {}
        ElMessage.error(msg); throw new Error(msg);
      }
      const ct = res.headers.get('content-type') || '';
      return ct.includes('application/json') ? res.json() : res;
    }

    // ---------- 登录与初始化 ----------
    async function login() {
      const r = await api('/api/auth/login', { method: 'POST', json: loginForm });
      token.value = r.token; localStorage.setItem('tc_token', r.token); user.value = r.user; await init();
    }
    function logout() {
      token.value = ''; user.value = null; localStorage.removeItem('tc_token');
      aiOpen.value = false;
      workspace.value = 'cases';
      resetChat();
      jobs.value = [];
      editorOpen.value = false;
      Object.assign(knowledge, { q: '', file: null, items: [], warnings: [], searched: false });
      loginForm.password = '';
    }
    function switchWorkspace(view) {
      workspace.value = view;
      inputMode.value = view === 'analysis' && !jobId.value ? 'analysis' : 'question';
      aiOpen.value = false;
      treeOpen.value = false;
      if (view === 'analysis') {
        loadIntegrations();
        loadJobs();
      }
      if (view === 'knowledge') nextTick(() => knowledgeInput.value?.focus());
    }

    function pickKnowledge(file) {
      if (knowledge.busy || !file) return;
      knowledge.file = file;
      knowledge.searched = false;
    }
    async function searchKnowledge() {
      if (knowledge.busy) return;
      if (!knowledge.q.trim() && !knowledge.file) return ElMessage.warning('请输入关键词或选择文件');
      const data = new FormData();
      data.append('kind', knowledge.kind);
      data.append('library_id', libraryId.value);
      data.append('q', knowledge.q.trim());
      data.append('limit', '30');
      if (knowledge.file) data.append('file', knowledge.file);
      knowledge.busy = true;
      knowledge.searched = false;
      knowledge.items = [];
      knowledge.warnings = [];
      try {
        const result = await api('/api/knowledge/search', { method: 'POST', body: data });
        knowledge.items = result.items || [];
        knowledge.warnings = result.warnings || [];
        knowledge.searched = true;
      } catch (error) {
        knowledge.warnings = [error.message];
      } finally { knowledge.busy = false; }
    }

    let jobsRequest = 0;
    let pollingTimer;
    async function loadJobs() {
      const requestId = ++jobsRequest;
      const list = await api('/api/jobs');
      if (requestId === jobsRequest && user.value) jobs.value = list;
    }
    function watchRunningJob(id) {
      clearTimeout(pollingTimer);
      if (jobId.value !== id || !['analysis', 'generating'].includes(activeJob.value?.status)) return;
      pollingTimer = setTimeout(async () => {
        if (jobId.value !== id || !user.value) return;
        try {
          await loadJobs();
          if (jobId.value !== id) return;
          if (['analysis', 'generating'].includes(activeJob.value?.status)) watchRunningJob(id);
          else if (!busy.value) await resumeJob(id);
        } catch (e) {
          if (user.value) ElMessage.warning('暂时无法刷新任务，请稍后从任务历史重新打开');
        }
      }, 3500);
    }
    async function resumeJob(id) {
      if (busy.value) return;
      taskBusy.value = true;
      try {
        const job = await api('/api/jobs/' + encodeURIComponent(id));
        resetChat();
        jobId.value = job.id;
        inputMode.value = 'question';
        canRetry.value = !!job.retryable;
        const entry = jobs.value.find(j => j.id === job.id);
        if (entry) entry.status = job.status;
        watchRunningJob(job.id);
        messages.value = (job.messages || []).map(m => ({
          ...m, loading: false, cards: (m.cards || []).map(hydrateCard),
        }));
        treeOpen.value = false;
        scrollDown();
      } finally { taskBusy.value = false; }
    }
    function retryJob() {
      if (busy.value || !jobId.value) return;
      streamChatRequest({ job_id: jobId.value, card_action: { type: 'retry' } },
        { role: 'user', text: '继续上次分析', cards: [] });
    }

    async function init() {
      meta.value = await api('/api/meta');
      const libs = await api('/api/libraries');
      libraryId.value = libs[0]?.id || 1;
      await loadTree();
      await loadCases(1);
      await refreshTotalAll();
    }

    // ---------- 4 级菜单树（产品 - 模块 - 一级菜单 - 二级菜单） ----------
    const totalAll = ref(0);
    const modulePathMap = computed(() => {
      const map = {};
      const walk = (nodes, prefix) => nodes.forEach(n => { map[n.id] = prefix + '/' + n.name; walk(n.children || [], map[n.id]); });
      walk(tree.value, ''); return map;
    });
    const currentModulePath = computed(() => moduleId.value ? (modulePathMap.value[moduleId.value] || '') : '');

    function formatHierarchy(row) {
      const parts = [row.product, row.module_name, row.menu_l1, row.menu_l2].filter(Boolean);
      return parts.length ? parts.join(' / ') : (row.module_path || '').replace(/^\/+/, '').replace(/\//g, ' / ');
    }

    function levelOptions(target, lvl) {
      if (!target) return [];
      let nodes = tree.value || [];
      const keys = ['product', 'module_name', 'menu_l1', 'menu_l2'];
      for (let i = 0; i < lvl; i++) {
        const name = (target[keys[i]] || '').trim();
        const found = nodes.find(n => n.name === name);
        if (!found) return [];
        nodes = found.children || [];
      }
      return nodes.map(n => n.name);
    }

    function onHierarchyLevelChange(h, lvl) {
      const keys = ['product', 'module_name', 'menu_l1', 'menu_l2'];
      for (let i = lvl + 1; i < 4; i++) {
        const opts = levelOptions(h, i);
        if (opts.length && h[keys[i]] && !opts.includes(h[keys[i]])) {
          h[keys[i]] = '';
        }
      }
    }

    function applyCandidatePath(h, cp) {
      const [p0, p1, p2, p3] = splitPath(cp);
      h.product = p0; h.module_name = p1; h.menu_l1 = p2; h.menu_l2 = p3;
    }

    async function refreshTotalAll() {
      const r = await api(`/api/cases?library_id=${libraryId.value}&size=1`);
      totalAll.value = r.total;
    }
    async function loadTree() {
      tree.value = await api(`/api/libraries/${libraryId.value}/modules`);
    }
    function selectModule(id) {
      moduleId.value = id;
      treeOpen.value = false;
      if (!id) treeRef.value?.setCurrentKey(null);
      reloadList();
    }
    async function addModule(parent) {
      const { value } = await ElMessageBox.prompt(parent ? `在「${parent.name}」下新建子模块/菜单` : '新建一级产品/系统', '新建节点', { inputPattern: /\S+/, inputErrorMessage: '请输入名称' });
      await api('/api/modules', { method: 'POST', json: { library_id: libraryId.value, parent_id: parent ? parent.id : null, name: value.trim() } });
      await loadTree();
    }
    async function renameModule(node) {
      const { value } = await ElMessageBox.prompt('新名称', '重命名', { inputValue: node.name });
      await api(`/api/modules/${node.id}`, { method: 'PUT', json: { name: value.trim() } }); await loadTree(); reloadList();
    }
    async function deleteModule(node) {
      await ElMessageBox.confirm(`删除「${node.name}」及其下级节点？`, '确认', { type: 'warning' });
      await api(`/api/modules/${node.id}`, { method: 'DELETE' }); if (moduleId.value === node.id) moduleId.value = null; await loadTree();
    }

    // ---------- 列表与双模式搜索 ----------
    async function loadCases(p) {
      if (p) page.value = p;
      loading.value = true;
      const qs = new URLSearchParams({ library_id: libraryId.value, page: page.value, size: pageSize.value, status: filters.status || '' });
      if (moduleId.value) qs.set('module_id', moduleId.value);
      ['priority', 'case_type', 'stage', 'source', 'version', 'requirement_ids'].forEach(k => {
        if (filters[k]) qs.set(k, filters[k]);
      });
      try { const r = await api('/api/cases?' + qs); cases.value = r.items; total.value = r.total; }
      finally { loading.value = false; }
    }

    async function runSearch() {
      const q = searchQ.value.trim();
      if (!q) return clearSearch();
      activeQuery.value = q;
      page.value = 1;
      selected.value = [];
      loading.value = true;
      try {
        const statusList = (filters.status || '').split(',').filter(Boolean);
        const r = await api('/api/search', { method: 'POST', json: {
          query: q,
          mode: searchMode.value,
          top_k: 200,
          filters: {
            library_id: libraryId.value,
            module_id: moduleId.value,
            case_type: filters.case_type || null,
            stage: filters.stage || null,
            source: filters.source || null,
            version: filters.version || null,
            requirement_ids: filters.requirement_ids || null,
            priority: filters.priority ? [filters.priority] : null,
            status: statusList.length ? statusList : null,
          },
        } });
        searchHits.value = r.items || [];
        total.value = searchHits.value.length;
      } finally { loading.value = false; }
    }

    function clearSearch() {
      searchQ.value = '';
      if (!activeQuery.value) return;
      activeQuery.value = '';
      searchHits.value = [];
      selected.value = [];
      loadCases(1);
    }
    function onModeChange() { if (searchQ.value.trim()) runSearch(); }
    function reloadList() { if (inSearchMode.value) runSearch(); else loadCases(1); }
    function onPageChange(p) { page.value = p; if (!inSearchMode.value) loadCases(p); }

    const hitLabel = h => ({
      keyword: '关键字', id: '编号', title: '标题', steps: '步骤/预期', exact: '精确',
    }[h] || h);

    async function batch(cmd) {
      const ids = selected.value.map(r => r.id);
      let body = cmd;
      if (cmd === 'move') {
        const { value } = await ElMessageBox.prompt('输入目标路径（产品/模块/一级菜单/二级菜单，不存在将自动创建）', '批量移动菜单');
        const [product, module_name, menu_l1, menu_l2] = splitPath(value);
        if (!product) return ElMessage.error('路径不能为空');
        body = { product, module_name, menu_l1, menu_l2 };
      } else if (cmd === 'version') {
        const { value } = await ElMessageBox.prompt('输入版本号（如 v2.4）', '批量设置版本');
        body = { version: (value || '').trim() };
      } else if (cmd === 'req') {
        const { value } = await ElMessageBox.prompt('输入研发需求ID（如 REQ-2026-108）', '批量设置研发需求ID');
        body = { requirement_ids: (value || '').trim() };
      }
      await api('/api/cases/batch', { method: 'POST', json: { ids, ...body } });
      ElMessage.success(`已更新 ${ids.length} 条`); reloadList(); loadTree(); refreshTotalAll();
    }

    async function exportCases() {
      const qs = new URLSearchParams({ library_id: libraryId.value, status: filters.status || 'active,draft,investigate' });
      if (selected.value.length) {
        qs.set('ids', selected.value.map(r => r.id).join(','));
      } else if (inSearchMode.value) {
        if (!searchHits.value.length) return ElMessage.warning('当前搜索结果为空，无可导出用例');
        qs.set('ids', searchHits.value.map(r => r.id).join(','));
      } else if (moduleId.value) {
        qs.set('module_id', moduleId.value);
      }
      const res = await api('/api/cases/export?' + qs);
      const blob = await res.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = inSearchMode.value ? `用例搜索_${activeQuery.value.slice(0, 20)}.xlsx` : '用例导出.xlsx';
      a.click();
    }

    // ---------- 用例新建 / 编辑（含未保存前的图片与文档上传） ----------
    const editorOpen = ref(false); const editorTab = ref('case');
    const editing = ref(emptyCase(1, '')); const history = ref([]);
    const similarCases = ref([]); let simTimer = null; const pendingDraft = ref(null);
    const caseFileInput = ref(null); let caseUploadKind = 'attachment';

    const editingStages = computed({
      get: () => (editing.value.stage || '').split(',').filter(Boolean),
      set: v => { editing.value.stage = v.join(','); },
    });
    const caseImages = computed(() => (editing.value.attachments || []).filter(
      a => (a.mime || '').startsWith('image/') || a.kind === 'image'));
    const caseDocs = computed(() => (editing.value.attachments || []).filter(
      a => !((a.mime || '').startsWith('image/') || a.kind === 'image')));

    function onEditHierarchyChange(lvl) { onHierarchyLevelChange(editing.value, lvl); }

    function newCase(prefill) {
      pendingDraft.value = null;
      editing.value = { ...emptyCase(libraryId.value, currentModulePath.value), ...(prefill || {}) };
      if (!editing.value.attachment_ids) editing.value.attachment_ids = [];
      if (!editing.value.attachments) editing.value.attachments = [];
      similarCases.value = []; editorTab.value = 'case'; editorOpen.value = true;
    }
    async function openCase(id) {
      pendingDraft.value = null;
      const c = await api(`/api/cases/${id}`);
      if (!c.steps.length) c.steps.push({ step: '', expected: '', level: 0 });
      editing.value = { ...c, attachment_ids: [], note: '' };
      similarCases.value = []; editorTab.value = 'case'; editorOpen.value = true;
      history.value = await api(`/api/cases/${id}/history`);
    }
    function checkSimilar() {
      clearTimeout(simTimer);
      if (editing.value.id || editing.value.title.length < 4) { similarCases.value = []; return; }
      simTimer = setTimeout(async () => {
        similarCases.value = await api('/api/cases/similar', { method: 'POST', json: {
          library_id: libraryId.value, title: editing.value.title, precondition: editing.value.precondition,
          steps: editing.value.steps } });
      }, 600);
    }
    function stepNo(i) {
      const c = [0, 0, 0]; const steps = editing.value.steps;
      for (let k = 0; k <= i; k++) {
        const lvl = Math.min(Math.max(Number(steps[k].level) || 0, 0), 2);
        c[lvl]++;
        for (let m = lvl + 1; m < 3; m++) c[m] = 0;
        if (lvl > 0 && c[0] === 0) c[0] = 1;
        if (lvl === 2 && c[1] === 0) c[1] = 1;
      }
      const lvl = Math.min(Math.max(Number(steps[i].level) || 0, 0), 2);
      return c.slice(0, lvl + 1).join('.');
    }
    function moveStep(i, d) { const s = editing.value.steps; [s[i], s[i + d]] = [s[i + d], s[i]]; }

    async function uploadOneFile(file, kind, caseId = null) {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('kind', kind || 'auto');
      if (caseId) fd.append('case_id', caseId);
      return api('/api/attachments', { method: 'POST', body: fd });
    }

    function triggerCaseUpload(kind) {
      caseUploadKind = kind;
      if (caseFileInput.value) { caseFileInput.value.value = ''; caseFileInput.value.click(); }
    }
    async function onCaseFilesSelected(e) {
      const files = Array.from(e.target.files || []);
      for (const f of files) await attachFileToEditing(f, caseUploadKind);
    }
    async function onEditorPaste(e) {
      const items = Array.from(e.clipboardData?.items || []);
      const imgItems = items.filter(it => it.type.startsWith('image/'));
      if (!imgItems.length) return;
      for (const it of imgItems) {
        const blob = it.getAsFile();
        if (blob) {
          const f = new File([blob], `截图_${Date.now()}.png`, { type: blob.type || 'image/png' });
          await attachFileToEditing(f, 'image');
        }
      }
    }
    async function attachFileToEditing(file, kind) {
      const att = await uploadOneFile(file, kind, editing.value.id);
      editing.value.attachments.push(att);
      if (!editing.value.id) editing.value.attachment_ids.push(att.id);
      if (kind === 'prd' && !editing.value.prd_doc) editing.value.prd_doc = att.filename;
      if (kind === 'design' && !editing.value.design_doc) editing.value.design_doc = att.filename;
      ElMessage.success(`已上传 ${att.filename}`);
    }
    async function deleteAttachment(a) {
      await api(`/api/attachments/${a.id}`, { method: 'DELETE' });
      editing.value.attachments = editing.value.attachments.filter(x => x.id !== a.id);
      editing.value.attachment_ids = (editing.value.attachment_ids || []).filter(id => id !== a.id);
    }

    async function saveCase() {
      const c = editing.value;
      if (!c.title.trim()) return ElMessage.error('请填写用例名称');
      const body = { ...c };
      ['id', 'attachments', 'module_path', 'created_at', 'updated_at', 'owner', 'reviewer', 'revision', 'zentao_id'].forEach(k => delete body[k]);
      if (pendingDraft.value && !c.id) {
        const draft = pendingDraft.value;
        const result = await acceptDrafts([{ ...draft, ...body }], body.attachment_ids);
        if (result) {
          Object.assign(draft, body);
          draft._state = 'accepted';
          draft.accepted_case_id = result[0];
          editorOpen.value = false;
        }
        return;
      }
      if (c.id) {
        await api(`/api/cases/${c.id}`, { method: 'PUT', json: body });
        ElMessage.success('已保存');
      } else {
        const r = await api('/api/cases', { method: 'POST', json: body });
        editing.value.id = r.id;
        ElMessage.success('已创建');

      }
      const fresh = await api(`/api/cases/${editing.value.id}`);
      editing.value = { ...fresh, attachment_ids: [], note: '' };
      history.value = await api(`/api/cases/${fresh.id}/history`);
      reloadList(); loadTree(); refreshTotalAll();
    }

    // ---------- 导入 ----------
    const importOpen = ref(false); const importFile = ref(null); const importPreview = ref(null); const importDone = ref(false);
    const importForm = reactive({ source: 'zentao', status: 'active', default_module: '' });
    const importSummary = computed(() => {
      const p = importPreview.value; if (!p) return '';
      return importDone.value
        ? `导入完成：新增 ${p.created}，更新 ${p.updated}，跳过 ${p.skipped}，错误 ${p.errors.length}`
        : `共识别 ${p.total} 行，错误 ${p.errors.length} 行（下方预览前 20 条）`;
    });
    async function runImport(dry) {
      const fd = new FormData();
      fd.append('library_id', libraryId.value); fd.append('file', importFile.value);
      Object.entries(importForm).forEach(([k, v]) => fd.append(k, v)); fd.append('dry_run', dry);
      importPreview.value = await api('/api/imports/excel', { method: 'POST', body: fd });
      importDone.value = !dry;
      if (!dry) { ElMessage.success('导入完成'); loadTree(); reloadList(); refreshTotalAll(); }
    }

    // ---------- AI 助手：上传 PRD/UI图 + 交互式决策卡片 + 批量生成草稿 ----------
    const messages = ref([]); const chatInput = ref(''); const chatting = ref(false);
    const pendingFiles = ref([]); const uploadingChat = ref(false); const chatFileInput = ref(null);
    const busy = computed(() => uploadingChat.value || ztLoading.value || chatting.value || taskBusy.value || accepting.value);
    const allCards = computed(() => messages.value.flatMap(m => m.cards || []));
    const allDrafts = computed(() => allCards.value.filter(c => c.type === 'case_drafts').flatMap(c => c.items));
    const latestCoverage = computed(() => allCards.value.filter(c => c.type === 'coverage').at(-1));
    function linkedDrafts(point) {
      return allDrafts.value.filter(d => !d.discarded && (d.point_ids || []).includes(point.id));
    }
    function coverageLabel(point) {
      if (!point.selected) return '未选择';
      if (point.action === '复用') return '复用已有';
      if (point.action === '待确认') return '待确认';
      const matches = linkedDrafts(point);
      if (!matches.length) return '待覆盖';
      return matches.some(d => d.accepted_case_id) ? '已入库' : matches.length + ' 条草稿';
    }
    const coveredCount = computed(() => (latestCoverage.value?.items || []).filter(p =>
      p.selected && (p.action === '复用' || linkedDrafts(p).length)).length);
    function selectedCount(card) {
      return card.items.filter(p => p.selected && p.action !== '待确认').length;
    }
    async function confirmCoverage(card) {
      if (busy.value || card._submitted || !selectedCount(card)) return;
      if (card.items.some(p => !p.point.trim() || (p.selected && p.action === '待确认'))) {
        return ElMessage.warning('请填写选中的测试点并确定处理方式');
      }
      if (card.items.some(p => p.selected && p.action === '复用' && !p.case_id)) {
        return ElMessage.warning('没有匹配用例的测试点无法复用');
      }
      card._submitted = true;
      const ok = await streamChatRequest({
        job_id: card.job_id || jobId.value, library_id: libraryId.value,
        card_action: { type: 'confirm_coverage', items: card.items },
      }, { role: 'user', text: '已确认 ' + selectedCount(card) + ' 个测试点', cards: [] });
      if (!ok) card._submitted = false;
    }
    let chatUploadKind = 'prd';
    const msgBox = ref(null); let sessionId = 's' + Date.now();
    const tips = [
      '储值卡模块有哪些退款相关的用例？',
      '需求：次卡支持转赠给好友，转赠后原持有人不可再使用，每张卡仅可转赠一次。请生成测试用例',
      '检查「票务高级管理/退票手续费规则」已覆盖哪些边界，还缺什么异常场景',
    ];


    // ---------- 禅道需求 → 关联文档 → 关联任务（确认后读取）→ 生成用例 ----------
    const ztUrl = ref(''); const ztLoading = ref(false); const ztInput = ref(null);
    const integrations = ref(null);
    async function loadIntegrations() {
      try { integrations.value = await api('/api/integrations/status'); } catch (e) { integrations.value = null; }
    }
    function openZentaoAssistant() {
      switchWorkspace('analysis');
      nextTick(() => ztInput.value?.focus());
    }
    const srcIcon = t => ({ zentao_story: '📌', zentao_task: '🛠', zentao_file: '📎', yuque: '📗',
      feishu: '📘', figma: '🎨', upload: '📄', other: '🔗' }[t] || '📄');
    const okCount = list => (list || []).filter(s => s.status === 'ok').length;

    const yuqueOpening = ref(false);
    async function loginYuque() {
      yuqueOpening.value = true;
      try {
        await api('/api/integrations/yuque/login', { method: 'POST' });
        ElMessage.success('请在专用 Chrome 窗口登录语雀，关闭窗口后重新读取。');
        await loadIntegrations();
      } finally { yuqueOpening.value = false; }
    }
    async function readZentaoStory() {
      const url = ztUrl.value.trim();
      if (!url || busy.value) return;
      if (!/^https?:\/\//i.test(url) && !/^#?\d+$/.test(url)) return ElMessage.warning('请粘贴禅道需求详情页地址');
      if (/^https:\/\/(?:[A-Za-z0-9-]+\.)*(?:yuque\.com|feishu\.cn|feishu\.net|larksuite\.com|larkoffice\.com)\//i.test(url)) {
        ztLoading.value = true;
        try {
          const doc = await api('/api/documents/read', {method:'POST', json:{url}});
          pendingFiles.value.push(doc);
          ztUrl.value = '';
          ElMessage.success('已读取文档，点击发送开始新分析，或与下一条禅道需求一起使用。');
        } finally { ztLoading.value = false; }
        return;
      }
      resetChat(true);
      ztLoading.value = true;
      messages.value.push({ role: 'user', text: '🔗 禅道需求：' + url, files: [], cards: [] });
      const bot = reactive({ role: 'bot', text: '', cards: [], steps: ['正在读取禅道需求及需求中的语雀 / 飞书 / Figma 文档'], loading: true });
      messages.value.push(bot); scrollDown();
      try {
        const r = await api('/api/zentao/story', { method: 'POST', json: { url } });
        jobId.value = r.job_id;
        inputMode.value = 'question';
        loadJobs();
        ztUrl.value = '';
        const card = reactive({
          type: 'zentao_story', ...r, taskSources: [],
          _taskChecked: (r.tasks || []).map(t => t.id), _phase: (r.tasks || []).length ? 'confirm' : 'done',
        });
        const failed = r.sources.filter(s => s.status === 'failed').length;
        bot.text = `已读取禅道需求 #${r.story.id}「${r.story.title}」及 ${okCount(r.sources) - 1} 份关联文档`
          + (failed ? `，${failed} 个链接未能读取（见下方原因）` : '') + '。'
          + (r.tasks.length ? `\n发现 **${r.tasks.length}** 个关联研发任务，请确认是否继续读取任务描述与设计文档。` : '\n未发现关联研发任务，直接开始分析。');
        bot.cards.push(card);
        bot.loading = false;
        if (!r.tasks.length) await startZentaoAnalysis(card);
      } catch (e) {
        bot.text = '读取失败：' + e.message;
      } finally { bot.loading = false; ztLoading.value = false; scrollDown(); }
    }

    async function confirmZentaoTasks(card) {
      if (busy.value || !card._taskChecked.length || card._phase !== 'confirm') return;
      taskBusy.value = true;
      card._phase = 'reading';
      try {
        const r = await api('/api/zentao/tasks', { method: 'POST', json: {
          job_id: card.job_id || jobId.value, base_url: card.base_url, story_id: card.story.id, task_ids: card._taskChecked } });
        card.taskSources = r.sources;
        card.attachment_ids = [...card.attachment_ids, ...r.attachment_ids];
        card.meta = { ...card.meta, ...r.meta };
        await startZentaoAnalysis(card);
      } catch (e) { card._phase = 'confirm'; }
      finally { taskBusy.value = false; }
    }
    async function skipZentaoTasks(card) {
      if (busy.value || card._phase !== 'confirm') return;
      card._taskChecked = [];
      await startZentaoAnalysis(card);
    }
    async function startZentaoAnalysis(card) {
      card._phase = 'done';
      const s = card.story;
      const usedTasks = (card.taskSources || []).filter(x => x.source_type === 'zentao_task' && x.status === 'ok');
      const lines = [
        `请基于禅道需求 #${s.id}「${s.title}」` + (usedTasks.length ? `及关联的 ${usedTasks.length} 个研发任务` : '')
          + '，结合已读取的需求描述、关联文档' + (usedTasks.length ? '、任务描述与设计文档' : '')
          + '，先弹出确认卡片让我确认归属菜单、版本与待定问题，再批量生成测试用例。',
        `研发需求ID：${card.meta.requirement_ids || '#' + s.id}`,
      ];
      if (card.meta.prd_doc) lines.push(`Prod文档：${card.meta.prd_doc}`);
      if (card.meta.design_doc) lines.push(`研发设计文档：${card.meta.design_doc}`);
      const extra = pendingFiles.value.splice(0);
      if (chatInput.value.trim()) lines.push('补充要求：' + chatInput.value.trim());
      chatInput.value = '';
      await streamChatRequest({
        job_id: card.job_id || jobId.value, message: lines.join('\n'), session_id: sessionId, library_id: libraryId.value, module_id: moduleId.value,
        attachment_ids: [...card.attachment_ids, ...extra.map(f => f.id)],
      }, { role: 'user', text: `开始分析禅道需求 #${s.id}` + (usedTasks.length ? ` 及 ${usedTasks.length} 个关联任务` : ''), files: extra, cards: [] });
    }
    function resetChat(keepInput = false) {
      messages.value = [];
      clearTimeout(pollingTimer);
      if (keepInput !== true) {
        pendingFiles.value = [];
        chatInput.value = '';
        ztUrl.value = '';
      }
      jobId.value = null;
      inputMode.value = workspace.value === 'analysis' ? 'analysis' : 'question';
      canRetry.value = false;
      sessionId = 's' + Date.now();
      treeOpen.value = false;
    }
    const scrollDown = () => nextTick(() => { if (msgBox.value) msgBox.value.scrollTop = msgBox.value.scrollHeight; });
    const kindIcon = k => ({ prd: '📄', design: '📐', image: '🖼', attachment: '📎' }[k] || '📎');
    const kindText = k => ({ prd: 'Prod文档', design: '研发设计', image: '图片', attachment: '附件' }[k] || '附件');

    function triggerChatUpload(kind) {
      chatUploadKind = kind;
      if (chatFileInput.value) { chatFileInput.value.value = ''; chatFileInput.value.click(); }
    }
    async function onChatFilesSelected(e, requestedKind = chatUploadKind) {
      const files = Array.from(e.target.files || []);
      if (busy.value || !files.length) return;
      uploadingChat.value = true;
      try {
        for (const f of files) {
          const ext = (f.name.split('.').pop() || '').toLowerCase();
          let k = requestedKind;
          if (['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp'].includes(ext) && k === 'prd') k = 'image';
          const att = await uploadOneFile(f, k, null);
          pendingFiles.value.push(att);
        }
      } finally { uploadingChat.value = false; }
    }
    async function onAiPaste(e) {
      if (busy.value) return;
      const items = Array.from(e.clipboardData?.items || []);
      const imgItems = items.filter(it => it.type.startsWith('image/'));
      if (!imgItems.length) return;
      uploadingChat.value = true;
      try {
        for (const it of imgItems) {
          const blob = it.getAsFile();
          if (blob) {
            const f = new File([blob], `UI截图_${Date.now()}.png`, { type: blob.type || 'image/png' });
            const att = await uploadOneFile(f, 'image', null);
            pendingFiles.value.push(att);
          }
        }
      } finally { uploadingChat.value = false; }
    }

    function hydrateCard(rawCard) {
      const c = reactive(rawCard);
      if (c.type === 'decision_card') {
        c._submitted = !!c._submitted;
        c._note ??= '';
        c.hierarchy = c.hierarchy || { product: '', module_name: '', menu_l1: '', menu_l2: '' };
        c.meta = c.meta || { version: '', requirement_ids: '', prd_doc: '', design_doc: '', case_type: '功能测试', stage: '功能测试阶段' };
        c._selectedScopes ??= [...(c.scope_options || [])];
        c._answers ??= {};
        (c.questions || []).forEach(q => {
          if (q.multi && typeof c._answers[q.id] === 'string') {
            c._answers[q.id] = c._answers[q.id].split('、').filter(Boolean);
          }
          c._answers[q.id] ??= q.multi ? (q.options?.[0] ? [q.options[0]] : []) : (q.options?.[0] || '');
        });
      } else if (c.type === 'coverage' && !c._submitted) {
        c.items.forEach(p => { if (p.action === '复用' && p.case_id) p.selected = true; });
      } else if (c.type === 'case_drafts') {
        (c.items || []).forEach(d => {
          d._checked = true;
          d._open = false;
          d._state = d.accepted_case_id ? 'accepted' : (d.discarded ? 'discarded' : '');
        });
      } else if (c.type === 'zentao_story') {
        c.taskSources ??= [];
        c._taskChecked ??= (c.tasks || []).map(t => t.id);
        c._phase ??= 'confirm';
      }
      return c;
    }

    async function streamChatRequest(payload, userBubble) {
      chatting.value = true;
      canRetry.value = false;
      let succeeded = false;
      let failed = false;
      messages.value.push(userBubble);
      const bot = reactive({ role: 'bot', text: '', cards: [], steps: [], loading: true });
      messages.value.push(bot); scrollDown();
      try {
        const res = await fetch('/api/chat/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...authHeader.value },
          body: JSON.stringify(payload),
        });
        if (res.status === 401) logout();
        if (!res.ok) {
          const detail = await res.json().catch(() => ({}));
          throw new Error(typeof detail.detail === 'string' ? detail.detail : res.statusText);
        }
        const reader = res.body.getReader(); const decoder = new TextDecoder(); let buf = '';
        while (true) {
          const { value, done } = await reader.read(); if (done) break;
          buf += decoder.decode(value, { stream: true });
          let idx;
          while ((idx = buf.indexOf('\n\n')) >= 0) {
            const line = buf.slice(0, idx).trim(); buf = buf.slice(idx + 2);
            if (!line.startsWith('data:')) continue;
            const ev = JSON.parse(line.slice(5));
            if (ev.type === 'job') jobId.value = ev.job_id;
            else if (ev.type === 'done') succeeded = true;
            else if (ev.type === 'step') bot.steps.push(ev.label);
            else if (ev.type === 'token') bot.text += ev.text;
            else if (ev.type === 'card') bot.cards.push(hydrateCard(ev.card));
            else if (ev.type === 'error') { failed = true; bot.text += '\n[错误] ' + ev.message; }
            scrollDown();
          }
        }
        if (!succeeded && !failed) bot.text += '\n连接中断，请从任务历史检查进度。';
      } catch (e) { bot.text += '\n[请求失败] ' + e.message; }
      finally {
        bot.loading = false;
        chatting.value = false;
        if (jobId.value) {
          await loadJobs();
          watchRunningJob(jobId.value);
          canRetry.value = !!activeJob.value?.retryable || activeJob.value?.status === 'failed';
        }
        scrollDown();
      }
      return (succeeded && !failed) || canRetry.value;
    }

    async function sendChat() {
      const text = chatInput.value.trim();
      const files = [...pendingFiles.value];
      if ((!text && !files.length) || busy.value || ztUrl.value.trim()) return;
      const wantsGeneration = /(?:生成|编写|设计|整理|新增|补充|写).{0,20}(?:用例|测试点)|^需求[：:]/.test(text);
      const startJob = files.length > 0 || wantsGeneration || inputMode.value === 'analysis';
      if (startJob) resetChat(true);
      inputMode.value = 'question';
      chatInput.value = '';
      pendingFiles.value = [];
      await streamChatRequest({
        message: text,
        ...(startJob ? { new_job: true } : { job_id: jobId.value }),
        session_id: sessionId,
        library_id: libraryId.value,
        module_id: moduleId.value,
        attachment_ids: files.map(f => f.id),
      }, { role: 'user', text: text || '请解析上传的文档与UI图并批量生成测试用例', files, cards: [] });
    }

    async function submitDecisionCard(card) {
      if (busy.value || card._submitted) return;
      if (card.show_hierarchy && !(card.hierarchy.product || '').trim()) {
        return ElMessage.warning('请选择或输入归属「产品」');
      }
      card._submitted = true;
      const answers = (card.questions || []).map(q => ({
        id: q.id,
        question: q.question,
        answer: Array.isArray(card._answers[q.id]) ? card._answers[q.id].join('、') : (card._answers[q.id] || ''),
      }));
      const hPath = [card.hierarchy.product, card.hierarchy.module_name, card.hierarchy.menu_l1, card.hierarchy.menu_l2]
        .filter(Boolean).join(' / ');
      const summary = hPath ? `已确认归属「${hPath}」，开始分析测试点` : '已确认选项，开始生成';
      const ok = await streamChatRequest({
        job_id: card.job_id || jobId.value,
        message: card._note || '',
        session_id: sessionId,
        library_id: libraryId.value,
        module_id: moduleId.value,
        attachment_ids: card.attachment_ids || [],
        card_action: {
          type: 'confirm_generation',
          hierarchy: card.hierarchy,
          meta: card.meta,
          selected_scopes: card._selectedScopes || [],
          answers,
          custom_note: card._note || '',
          attachment_ids: card.attachment_ids || [],
        },
      }, { role: 'user', text: summary, cards: [] });
      if (!ok) card._submitted = false;
    }

    async function acceptDrafts(drafts, attIds = []) {
      if (busy.value || !drafts.length) return;
      accepting.value = true;
      try {
        const payload = drafts.map(d => Object.fromEntries(Object.entries(d).filter(([k]) => !k.startsWith('_'))));
        const r = await api('/api/drafts/accept', {
          method: 'POST',
          json: { job_id: jobId.value, library_id: libraryId.value, drafts: payload, attachment_ids: attIds || [] },
        });
        const acceptedIds = r.accepted_ids || r.created;
        drafts.forEach((d, i) => {
          d._state = 'accepted';
          d.accepted_case_id = acceptedIds[i];
        });
        ElMessage.success('已入库 ' + r.created.length + ' 条用例');
        loadTree(); reloadList(); refreshTotalAll(); loadJobs();
        return acceptedIds;
      } finally { accepting.value = false; }
    }
    async function discardDraft(draft) {
      if (busy.value) return;
      accepting.value = true;
      try {
        if (jobId.value) {
          await api('/api/jobs/' + encodeURIComponent(jobId.value) + '/discard', {
            method: 'POST', json: { draft_id: draft.draft_id },
          });
          loadJobs();
        }
        draft.discarded = true;
        draft._state = 'discarded';
      } finally { accepting.value = false; }
    }

    function editDraft(d, attIds = []) {

      const [p0, p1, p2, p3] = d.product ? [d.product, d.module_name, d.menu_l1, d.menu_l2] : splitPath(d.module_path);
      newCase({
        product: p0, module_name: p1, menu_l1: p2, menu_l2: p3,
        title: d.title, precondition: d.precondition, priority: d.priority,
        case_type: d.case_type, stage: d.stage || '功能测试阶段',
        keywords: d.keywords, version: d.version || '',
        requirement_ids: d.requirement_ids || '',
        prd_doc: d.prd_doc || '', design_doc: d.design_doc || '',
        attachment_ids: [...(attIds || []), ...(d.attachment_ids || [])],
        source: 'ai',
        steps: (d.steps || []).map(s => ({ step: s.step, expected: s.expected, level: s.level || 0 })),
      });
      pendingDraft.value = d;
    }

    // ---------- 用户管理与排版 ----------
    async function onUserCmd(cmd) {
      if (cmd === 'logout') return logout();
      if (cmd === 'newUser') {
        const { value } = await ElMessageBox.prompt('格式：用户名,显示名,初始密码(≥6位)', '新建用户');
        const [username, display_name, password] = value.split(/[,，]/).map(s => s.trim());
        await api('/api/users', { method: 'POST', json: { username, display_name, password } });
        ElMessage.success('已创建');
      }
    }
    const fmt = t => t ? String(t).replace('T', ' ').slice(0, 16) : '';
    const statusTag = s => ({ active: 'success', draft: 'warning', investigate: 'primary', deprecated: 'info' }[s]);
    function renderMd(raw) {
      const esc = s => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
      const inline = s => esc(s)
        .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
        .replace(/`([^`]+)`/g, '<code>$1</code>')
        .replace(/#(\d{3,6})\b/g, '<a data-cid="$1">#$1</a>');
      const lines = String(raw || '').split('\n');
      const out = []; let i = 0;
      while (i < lines.length) {
        const line = lines[i];
        if (/^\s*\|.+\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|[\s\-:|]+\|\s*$/.test(lines[i + 1])) {
          const cells = r => r.trim().replace(/^\||\|$/g, '').split('|').map(c => inline(c.trim()));
          const head = cells(line).map(c => `<th>${c}</th>`).join('');
          i += 2; const rows = [];
          while (i < lines.length && /^\s*\|.+\|\s*$/.test(lines[i])) {
            rows.push('<tr>' + cells(lines[i]).map(c => `<td>${c}</td>`).join('') + '</tr>'); i++;
          }
          out.push(`<table><thead><tr>${head}</tr></thead><tbody>${rows.join('')}</tbody></table>`); continue;
        }
        const hm = line.match(/^(#{1,4})\s+(.+)$/);
        if (hm) { out.push(`<h4>${inline(hm[2])}</h4>`); i++; continue; }
        if (/^\s*[-*]\s+/.test(line)) {
          const items = [];
          while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) { items.push(`<li>${inline(lines[i].replace(/^\s*[-*]\s+/, ''))}</li>`); i++; }
          out.push(`<ul>${items.join('')}</ul>`); continue;
        }
        if (/^\s*\d+\.\s+/.test(line)) {
          const items = [];
          while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) { items.push(`<li>${inline(lines[i].replace(/^\s*\d+\.\s+/, ''))}</li>`); i++; }
          out.push(`<ol>${items.join('')}</ol>`); continue;
        }
        if (!line.trim()) { i++; continue; }
        out.push(`<p>${inline(line)}</p>`); i++;
      }
      return out.join('');
    }
    function onMdClick(e) {
      const cid = e.target?.dataset?.cid;
      if (cid) openCase(Number(cid));
    }

    onMounted(async () => {
      window.addEventListener('keydown', e => {
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
          e.preventDefault();
          if (user.value) {
            if (workspace.value === 'knowledge') knowledgeInput.value?.focus();
            else if (workspace.value === 'analysis') ztInput.value?.focus();
            else searchInput.value?.focus();
          }
        }
      });
      if (token.value) { try { user.value = await api('/api/auth/me'); await init(); loadIntegrations(); } catch (e) { logout(); } }
    });

    return {
      workspace, switchWorkspace, inputMode, showFilters, treeOpen, jobs, jobId, loadJobs, resumeJob, statusLabels, activeJob,
      latestCoverage, allDrafts, coveredCount, coverageLabel, selectedCount, confirmCoverage,
      busy, canRetry, retryJob, accepting, discardDraft, pendingDraft,
      knowledge, knowledgeInput, filePicker, pickKnowledge, searchKnowledge, searchKinds,
      token, user, loginForm, login, logout, meta, libraryId, tree, treeRef, treeFilter, filterTreeNode, moduleId, totalAll,
      currentModulePath, formatHierarchy, levelOptions, onHierarchyLevelChange, applyCandidatePath,
      selectModule, addModule, renameModule, deleteModule,
      cases, pagedCases, total, page, pageSize, loading, selected, filters, loadCases, reloadList, onPageChange, batch, exportCases,
      searchMode, searchQ, activeQuery, inSearchMode, searchInput, runSearch, clearSearch, onModeChange, hitLabel,
      editorOpen, editorTab, editing, editingStages, caseImages, caseDocs, caseFileInput, history, similarCases,
      newCase, openCase, checkSimilar, onEditHierarchyChange, stepNo, moveStep, saveCase,
      triggerCaseUpload, onCaseFilesSelected, onEditorPaste, deleteAttachment,
      importOpen, importFile, importPreview, importDone, importForm, importSummary, runImport,
      aiOpen, messages, chatInput, chatting, pendingFiles, uploadingChat, chatFileInput,
      ztUrl, ztLoading, ztInput, integrations, loginYuque, yuqueOpening, openZentaoAssistant, readZentaoStory, confirmZentaoTasks, skipZentaoTasks,
      srcIcon, okCount, startZentaoAnalysis,
      triggerChatUpload, onChatFilesSelected, onAiPaste, kindIcon, kindText,
      msgBox, tips, resetChat, sendChat, submitDecisionCard, acceptDrafts, editDraft,
      onUserCmd, fmt, statusTag, renderMd, onMdClick,
    };
  },
}).use(ElementPlus, { locale: window.ElementPlusLocaleZhCn }).mount('#app');
