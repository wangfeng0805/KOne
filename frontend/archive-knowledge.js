/* 安全 Markdown 富文本与本地归档图片渲染器（严格转义 HTML，零 XSS 风险） */
window.renderArchiveMarkdown = function renderArchiveMarkdown(raw, docId, canDownload = false) {
  const esc = s => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const text = String(raw || '').replace(/\r\n?/g, '\n');
  const codeBlocks = [];
  const stripped = text.replace(/```[^\n]*\n([\s\S]*?)```/g, (_, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre class="ak-code">${esc(code)}</pre>`);
    return `\n@@CODE_${idx}@@\n`;
  });

  function inline(s) {
    let out = esc(s);
    // Images: ![alt](src)
    out = out.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;[^&]*&quot;)?\)/g, (_, alt, src) => {
      const cleanSrc = src.replace(/&amp;/g, '&');
      const cap = alt ? `<figcaption>${alt}</figcaption>` : '';
      if (/^https?:\/\//i.test(cleanSrc)) {
        return `<figure class="ak-img-fig"><a href="${esc(cleanSrc)}" target="_blank" rel="noreferrer"><img src="${esc(cleanSrc)}" alt="${alt || '文档内嵌图片'}" loading="lazy" referrerpolicy="no-referrer"/></a>${cap}</figure>`;
      } else if (docId && !canDownload) {
        return '<span class="ek-muted">原图需「下载原件」权限</span>';
      } else if (docId) {
        return `<figure class="ak-img-fig"><a target="_blank" rel="noreferrer"><img data-archive-ref="${esc(cleanSrc)}" alt="${alt || '文档内嵌图片'}"/></a>${cap}</figure>`;
      }
      return `<span class="ek-muted">[图片: ${alt || src}]</span>`;
    });
    // Links: [text](https://...)
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, (_, label, url) =>
      `<a href="${url}" target="_blank" rel="noreferrer">${label} ↗</a>`);
    out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
    out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    return out;
  }

  const lines = stripped.split('\n');
  const html = [];
  let inList = false;
  let tableRows = [];
  function flushList() { if (inList) { html.push('</ul>'); inList = false; } }
  function flushTable() {
    if (!tableRows.length) return;
    const rows = tableRows.filter(r => !/^\|?[\s:|-]+\|?$/.test(r.trim()));
    if (rows.length) {
      html.push('<table class="ak-table">');
      rows.forEach((row, ri) => {
        const cells = row.trim().replace(/^\||\|$/g, '').split('|');
        const tag = ri === 0 ? 'th' : 'td';
        html.push('<tr>' + cells.map(c => `<${tag}>${inline(c.trim())}</${tag}>`).join('') + '</tr>');
      });
      html.push('</table>');
    }
    tableRows = [];
  }

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (/^@@CODE_(\d+)@@$/.test(line)) {
      flushList(); flushTable();
      html.push(codeBlocks[Number(line.match(/\d+/)[0])]);
      continue;
    }
    if (line.includes('|') && line.split('|').length >= 3) {
      flushList();
      tableRows.push(rawLine);
      continue;
    }
    flushTable();
    if (!line) { flushList(); continue; }
    const h = line.match(/^(#{1,4})\s+(.+)$/);
    if (h) {
      flushList();
      html.push(`<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`);
      continue;
    }
    const li = line.match(/^[-*•]\s+(.+)$/);
    if (li) {
      if (!inList) { html.push('<ul>'); inList = true; }
      html.push(`<li>${inline(li[1])}</li>`);
      continue;
    }
    flushList();
    html.push(`<p>${inline(line)}</p>`);
  }
  flushList();
  flushTable();
  return html.join('');
};

/* 历史文档搜索与纯化中心（底层归档池：仅人工检索、标定与勾选喂 AI，严禁小卡自动召回） */
window.ArchiveKnowledge = {
  name: 'ArchiveKnowledge',
  props: {
    api: { type: Function, required: true },
    libraryId: { type: Number, default: 1 },
    canManage: { type: Boolean, default: false },
    product: { type: String, default: '' },
    moduleName: { type: String, default: '' },
    query: { type: String, default: '' },
    searching: { type: Boolean, default: false },
  },
  emits: ['promoted', 'feature-bound', 'select-scope', 'scope-change', 'edit-prd'],
  setup(props, { emit }) {
    const { ref, reactive, computed, watch, onMounted } = Vue;
    const { ElMessage, ElMessageBox } = ElementPlus;
    const base = '/api/enterprise/archive';
    const canDownload = Vue.inject('canDownloadOriginal', ref(false));

    const statusMeta = {
      unverified: { label: '待核验', tag: 'info' },
      verified: { label: '现行有效', tag: 'success' },
      partial_deprecated: { label: '部分废弃', tag: 'warning' },
      deprecated: { label: '已废弃', tag: 'danger' },
    };
    const sourceLabels = { yuque: '语雀归档', feishu: '飞书文档', figma: 'Figma 设计稿', zentao: '禅道需求', manual: '人工补录' };
    const sortOptions = [
      { value: 'updated_desc', label: '最新修改优先（现行置顶）' },
      { value: 'updated_asc', label: '修改时间正序（看版本演进）' },
      { value: 'relevance', label: '关键词相关度优先' },
    ];

    const stats = reactive({
      total: 0,
      by_status: { unverified: 0, verified: 0, partial_deprecated: 0, deprecated: 0 },
      release_logs: 0,
      suspect_deprecated: 0,
      promoted: 0,
      repos: [],
      doc_types: [],
      products: [],
      product_groups: {},
      product_modules: {},
      projects: [],
    });

    const filters = reactive({
      q: '',
      repo: '',
      doc_type: '',
      product: props.product || '',
      module_name: props.moduleName || '',
      project: '',
      status: '',
      include_deprecated: false,
      include_release_logs: false,
      only_suspect: false,
      only_linked: false,
      sort: 'updated_desc',
      boost_verified: true,
    });

    const productGroups = computed(() => {
      const pg = stats.product_groups || {};
      const order = ['标准产品', '定制', '其他'];
      const groups = order.filter(k => (pg[k] || []).length).map(k => ({ label: k, options: pg[k] }));
      if (groups.length) return groups;
      return stats.products.length ? [{ label: '全部产品', options: stats.products }] : [];
    });

    const moduleOptions = computed(() => {
      const pm = stats.product_modules || {};
      if (filters.product) return pm[filters.product] || [];
      return [...new Set(Object.values(pm).flat())].sort();
    });

    function onProductFilterChange() {
      if (filters.product && filters.module_name) {
        const allowed = (stats.product_modules || {})[filters.product] || [];
        if (!allowed.includes(filters.module_name)) filters.module_name = '';
      }
      scopeChanged();
    }

    function scopeChanged() {
      filters.product ||= '';
      filters.module_name ||= '';
      emit('scope-change', {product:filters.product,module:filters.module_name});
      search(1);
    }

    function widenScope() {
      filters.product = '';
      filters.module_name = '';
      scopeChanged();
    }

    const items = ref([]);
    const total = ref(0);
    const scopeCounts = reactive({
      ready: false,
      total: 0,
      unverified: 0,
      verified: 0,
      partial_deprecated: 0,
      deprecated: 0,
      suspect_deprecated: 0,
    });
    const viewCounts = computed(() => (
      scopeCounts.ready
        ? scopeCounts
        : {
          total: stats.total,
          unverified: stats.by_status.unverified,
          verified: stats.by_status.verified,
          partial_deprecated: stats.by_status.partial_deprecated,
          deprecated: stats.by_status.deprecated,
          suspect_deprecated: stats.suspect_deprecated,
        }
    ));
    function docModules(doc) {
      if (!doc) return [];
      if (Array.isArray(doc.module_names) && doc.module_names.length) return doc.module_names;
      return doc.module_name ? [doc.module_name] : [];
    }
    const page = ref(1);
    const size = ref(15);
    const loading = ref(false);
    const error = ref('');
    const showFilters = ref(false);
    const activeFilterCount = computed(() =>
      [filters.repo, filters.doc_type, filters.product, filters.module_name, filters.project, filters.include_deprecated, filters.include_release_logs, filters.only_linked]
        .filter(Boolean).length
    );

    // Up to 50 for batch reading, 5 for summarization and comparison.
    const selectedMap = reactive({});
    const selectedDocs = computed(() => Object.values(selectedMap));
    const selectedIds = computed(() => selectedDocs.value.map(d => d.id));
    const isSelected = id => Boolean(selectedMap[id]);

    function toggleSelect(doc) {
      if (selectedMap[doc.id]) {
        delete selectedMap[doc.id];
        return;
      }
      if (doc.retired_by_prd) return;
      if (selectedIds.value.length >= 50) {
        ElMessage.warning('单次批量解析最多勾选 50 篇文档');
        return;
      }
      selectedMap[doc.id] = {
        id: doc.id,
        title: doc.title,
        doc_updated_at: doc.doc_updated_at,
        status: doc.status,
      };
    }

    function clearSelected() {
      Object.keys(selectedMap).forEach(k => delete selectedMap[k]);
    }

    // Detail & purification drawer
    const detailOpen = ref(false);
    const detailLoading = ref(false);
    const detail = ref(null);
    const bodyViewMode = ref('rich');
    const savingStatus = ref(false);
    const statusForm = reactive({
      status: 'unverified',
      deprecation_note: '',
      replaced_by_id: '',
      product: '',
      module_names: [],
      project: '',
      doc_type: '',
    });
    const statusModuleOptions = computed(() => {
      const pm = stats.product_modules || {};
      return statusForm.product ? (pm[statusForm.product] || []) : [];
    });
    function onStatusProductChange() {
      const allowed = statusModuleOptions.value;
      statusForm.module_names = (statusForm.module_names || []).filter(m => allowed.includes(m));
    }
    function jumpScope(product, moduleName = '') {
      if (!product) return;
      detailOpen.value = false;
      emit('select-scope', { product, module_name: moduleName || '', module_id: null });
    }

    // Quick bind archive doc to a Feature Point
    const bindFeatOpen = ref(false);
    const bindFeatDoc = ref(null);
    const featureChoices = ref([]);
    const chosenFeatureId = ref(null);
    const bindingFeat = ref(false);

    const existingLocalImageCount = computed(() =>
      (detail.value?.local_images || []).filter(i => i.exists).length
    );
    const renderedDetailBody = computed(() => {
      if (!detail.value) return '';
      return window.renderArchiveMarkdown(detail.value.body_text || '', detail.value.id, canDownload.value);
    });
    // Only fetch local references through the authenticated API. Never put the login token in a URL.
    const previewBody = ref(null);
    watch([previewBody, renderedDetailBody, detailOpen, canDownload, () => detail.value?.id, () => props.libraryId],
      ([root, , open, granted, id, library], _, cleanup) => {
        if (!root || !open || !granted || !id) return;
        const controller = new AbortController();
        const objects = [];
        const observer = new IntersectionObserver(entries => {
          for (const {target, isIntersecting} of entries) {
            if (!isIntersecting) continue;
            observer.unobserve(target);
            showImage(target);
          }
        }, {rootMargin:'200px'});
        async function showImage(img) {
          try {
            const params = new URLSearchParams({ref:img.dataset.archiveRef, library_id:library});
            const response = await props.api(`${base}/${id}/asset?${params}`,
              {quiet:true, signal:controller.signal, cache:'no-store'});
            const blob = await response.blob();
            if (controller.signal.aborted) return;
            if (!/^image\/(jpeg|png|webp|bmp|gif)$/i.test(blob.type)) throw new Error();
            const url = URL.createObjectURL(blob);
            objects.push(url);
            img.src = img.parentElement.href = url;
          } catch {
            if (!controller.signal.aborted) img.alt = '原图未授权或暂不可用';
          }
        }
        root.querySelectorAll('img[data-archive-ref]').forEach(img => observer.observe(img));
        cleanup(() => {
          controller.abort();
          observer.disconnect();
          objects.forEach(url => URL.revokeObjectURL(url));
        });
      }, {flush:'post'});

    // Quick promote dialog (admin only)
    const promoteOpen = ref(false);
    const promoting = ref(false);
    const promoteTarget = ref(null);
    const promoteForm = reactive({
      folder: '',
      product: '',
      module: '',
      project: '',
      version: '',
      domain: '',
      knowledge_type: 'PRD',
      allow_ai: true,
      allow_product: false,
      team_confirmed: false,
    });

    // Unified upload / link-import / manual add doc dialog
    const createOpen = ref(false);
    const createTab = ref('link');
    const creating = ref(false);
    const linkForm = reactive({
      urlsText: '',
      product: '',
      module_names: [],
      project: '',
      doc_type: 'PRD',
      auto_promote: true,
    });
    const linkResults = ref([]);
    const uploadFileObj = ref(null);
    const createForm = reactive({
      title: '',
      source_type: 'feishu',
      repo: '人工补录',
      doc_type: 'PRD',
      folder_path: '',
      url: '',
      product: '',
      module_name: '',
      project: '',
      doc_updated_at: '',
      status: 'verified',
      deprecation_note: '',
      body_text: '',
    });
    const linkModuleOptions = computed(() => {
      const pm = stats.product_modules || {};
      return linkForm.product ? (pm[linkForm.product] || []) : [];
    });
    function onLinkProductChange() {
      const allowed = linkModuleOptions.value;
      linkForm.module_names = (linkForm.module_names || []).filter(m => allowed.includes(m));
    }

    // AI analyze drawer
    const aiOpen = ref(false);
    const aiLoading = ref(false);
    const aiMode = ref('compare');
    const aiQuestion = ref('');
    const aiResult = ref(null);
    const aiError = ref('');

    function fmtTime(val) {
      if (!val) return '时间未知';
      const s = String(val);
      try {
        const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(s) ? s : s + 'Z');
        if (Number.isNaN(d.getTime())) return s.slice(0, 16);
        const pad = n => String(n).padStart(2, '0');
        return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
      } catch {
        return s.slice(0, 16);
      }
    }

    let reqSeq = 0, statsSeq = 0;
    const retryPage = ref(1);
    async function loadStats() {
      const seq = ++statsSeq;
      try {
        const data = await props.api(`${base}/stats?library_id=${props.libraryId}`, { quiet: true });
        if (seq === statsSeq) Object.assign(stats, data);
      } catch (_) {}
    }

    async function search(targetPage = 1) {
      const seq = ++reqSeq;
      loading.value = true;
      error.value = '';
      try {
        const payload = {
          library_id: props.libraryId,
          ...filters,
          page: targetPage,
          size: size.value,
        };
        const data = await props.api(`${base}/search`, { method: 'POST', json: payload });
        if (seq !== reqSeq) return;
        items.value = data.items || [];
        for (const doc of items.value) if (doc.retired_by_prd) delete selectedMap[doc.id];
        total.value = data.total || 0;
        if (data.status_counts) {
          Object.assign(scopeCounts, { ready: true, ...data.status_counts });
        }
        page.value = targetPage;
      } catch (e) {
        if (seq !== reqSeq) return;
        error.value = e.message || '查询历史文档失败';
        retryPage.value = targetPage;
        items.value = [];
        total.value = 0;
        scopeCounts.ready = false;
      } finally {
        if (seq === reqSeq) loading.value = false;
      }
    }

    function applyQuickFilter(preset) {
      filters.status = '';
      filters.only_suspect = false;
      filters.include_deprecated = false;
      if (preset === 'unverified') filters.status = 'unverified';
      else if (preset === 'verified') filters.status = 'verified';
      else if (preset === 'partial_deprecated') filters.status = 'partial_deprecated';
      else if (preset === 'deprecated') {
        filters.status = 'deprecated';
        filters.include_deprecated = true;
      } else if (preset === 'suspect') {
        filters.only_suspect = true;
        filters.include_deprecated = true;
      }
      search(1);
    }

    function resetFilters() {
      Object.assign(filters, {
        repo: '',
        doc_type: '',
        product: '',
        module_name: '',
        project: '',
        status: '',
        include_deprecated: false,
        include_release_logs: false,
        only_suspect: false,
        only_linked: false,
        sort: 'updated_desc',
        boost_verified: true,
      });
      scopeChanged();
    }

    async function openDetail(doc) {
      const id = typeof doc === 'number' ? doc : doc.id;
      detailOpen.value = true;
      detailLoading.value = true;
      detail.value = null;
      bodyViewMode.value = 'rich';
      try {
        const data = await props.api(`${base}/${id}?library_id=${props.libraryId}`);
        detail.value = data;
        if (data.retired_by_prd) {
          delete selectedMap[id];
          const card = items.value.find(row => row.id === id);
          if (card) Object.assign(card, { retired_by_prd: true, status: data.status,
            deprecation_note: data.deprecation_note, promoted_source_id: null });
        }
        Object.assign(statusForm, {
          status: data.status,
          deprecation_note: data.deprecation_note || '',
          replaced_by_id: data.replaced_by_id ? String(data.replaced_by_id) : '',
          product: data.product || '',
          module_names: docModules(data),
          project: data.project || '',
          doc_type: data.doc_type || 'PRD',
        });
      } catch (e) {
        ElMessage.error(e.message || '读取文档失败');
        detailOpen.value = false;
      } finally {
        detailLoading.value = false;
      }
    }

    async function openBindFeature(doc) {
      bindFeatDoc.value = doc;
      chosenFeatureId.value = null;
      bindFeatOpen.value = true;
      try {
        const data = await props.api(`/api/enterprise/features?library_id=${props.libraryId}`, { quiet: true });
        featureChoices.value = data.items || [];
      } catch (_) {
        featureChoices.value = [];
      }
    }

    async function submitBindFeature() {
      if (!bindFeatDoc.value || !chosenFeatureId.value) return;
      bindingFeat.value = true;
      try {
        await props.api(`/api/enterprise/features/${chosenFeatureId.value}/docs`, {
          method: 'POST',
          json: { library_id: props.libraryId, doc_ids: [bindFeatDoc.value.id], relation: 'reference' },
        });
        ElMessage.success('已归属到功能点');
        bindFeatOpen.value = false;
        emit('feature-bound', chosenFeatureId.value);
      } catch (e) {
        ElMessage.error(e.message || '归属失败');
      } finally {
        bindingFeat.value = false;
      }
    }

    async function quickMark(doc, newStatus) {
      if (newStatus === 'partial_deprecated' || newStatus === 'deprecated') {
        await openDetail(doc);
        statusForm.status = newStatus;
        return;
      }
      try {
        const updated = await props.api(`${base}/${doc.id}/status`, {
          method: 'PATCH',
          json: { library_id: props.libraryId, status: newStatus },
        });
        ElMessage.success(newStatus === 'verified'
          ? '已标为「现行有效」（归档置顶）。如需进入上方 AI 知识库供小卡自动查证，请点「进入AI知识库」。'
          : `已标记为「${statusMeta[newStatus].label}」`);
        if (detail.value && detail.value.id === doc.id) detail.value = updated;
        if (selectedMap[doc.id]) selectedMap[doc.id].status = updated.status;
        await Promise.all([loadStats(), search(page.value)]);
      } catch (e) {
        ElMessage.error(e.message || '更新状态失败');
      }
    }

    async function saveStatus() {
      if (!detail.value) return;
      const repRaw = String(statusForm.replaced_by_id || '').trim();
      const repId = repRaw ? Number(repRaw) : null;
      if (repRaw && (!Number.isInteger(repId) || repId < 1)) {
        ElMessage.warning('替代文档 ID 必须为正整数');
        return;
      }
      savingStatus.value = true;
      try {
        const body = {
          library_id: props.libraryId,
          status: statusForm.status,
          deprecation_note: statusForm.deprecation_note,
          product: statusForm.product,
          module_names: statusForm.module_names || [],
          project: statusForm.project,
          doc_type: statusForm.doc_type,
          replaced_by_id: repId,
          clear_replaced_by: !repId,
        };
        const updated = await props.api(`${base}/${detail.value.id}/status`, { method: 'PATCH', json: body });
        const wasPromoted = Boolean(detail.value.promoted_source_id);
        detail.value = updated;
        if (selectedMap[updated.id]) selectedMap[updated.id].status = updated.status;
        ElMessage.success(wasPromoted && !updated.promoted_source_id
          ? '已标记为已废弃，并自动从 AI 知识库移出'
          : '纯化标定与产品/模块归属已保存');
        if (wasPromoted !== Boolean(updated.promoted_source_id)) emit('promoted', null);
        emit('feature-bound', updated.id);
        await Promise.all([loadStats(), search(page.value)]);
      } catch (e) {
        ElMessage.error(e.message || '保存失败');
      } finally {
        savingStatus.value = false;
      }
    }

    function openPromote(doc) {
      promoteTarget.value = doc;
      Object.assign(promoteForm, {
        folder: [doc.product, doc.module_name].filter(Boolean).join(' / ') || doc.folder_path || doc.repo || '产品规则',
        product: doc.product || '',
        module: doc.module_name || '',
        project: doc.project || '',
        version: '',
        domain: '',
        knowledge_type: doc.doc_type || 'PRD',
        allow_ai: true,
        allow_product: false,
        team_confirmed: false,
      });
      promoteOpen.value = true;
    }

    async function runPromote() {
      if (!promoteTarget.value) return;
      if (!promoteForm.team_confirmed || !promoteForm.folder.trim()) {
        ElMessage.warning('请填写目录名称并确认团队共享范围');
        return;
      }
      promoting.value = true;
      try {
        const res = await props.api(`${base}/${promoteTarget.value.id}/promote`, {
          method: 'POST',
          json: { library_id: props.libraryId, ...promoteForm, folder: promoteForm.folder.trim() },
        });
        ElMessage.success(`已进入 AI 知识库（#${res.source.id} · ${res.source.parts} 段）`);
        promoteOpen.value = false;
        if (detail.value && detail.value.id === promoteTarget.value.id) detail.value = res.document;
        emit('promoted', res.source);
        await Promise.all([loadStats(), search(page.value)]);
      } catch (e) {
        ElMessage.error(e.message || '加入 AI 知识库失败');
      } finally {
        promoting.value = false;
      }
    }

    async function demoteDoc(doc) {
      if (!doc?.promoted_source_id) return;
      try {
        await ElMessageBox.confirm(
          `确认将《${doc.title}》移出 AI 知识库？移出后小卡与产品问答将不再自动召回该文档（底层历史归档仍会保留）。`,
          '移出 AI 知识库',
          { type: 'warning', confirmButtonText: '确认移出', cancelButtonText: '取消' },
        );
      } catch {
        return;
      }
      try {
        const res = await props.api(`${base}/${doc.id}/demote`, {
          method: 'POST',
          json: { library_id: props.libraryId },
        });
        ElMessage.success('已移出 AI 知识库');
        if (detail.value && detail.value.id === doc.id) detail.value = res.document;
        emit('promoted', null);
        await Promise.all([loadStats(), search(page.value)]);
      } catch (e) {
        ElMessage.error(e.message || '移出 AI 知识库失败');
      }
    }

    // Reuse only destinations, never URLs, file names, or document contents. Current selections take priority.
    let destinationEpoch = 0;
    Vue.onBeforeUnmount(() => { destinationEpoch++; });
    const lastUpload = computed(() => {
      if (!createOpen.value || !window.AssistMemory?.enabled.value) return null;
      const manual = createTab.value === 'manual';
      if (manual ? (createForm.product || createForm.module_name) : (linkForm.product || linkForm.module_names?.length)) return null;
      const previous = window.AssistMemory.get('archiveUpload');
      if (!previous || !productGroups.value.some(group => group.options.includes(previous.product))) return null;
      const modules = previous.modules;
      if (!Array.isArray(modules) || (manual && modules.length > 1)) return null;
      if (!modules.every(name => (stats.product_modules[previous.product] || []).includes(name))) return null;
      return previous;
    });
    function useLastUpload() {
      const previous = lastUpload.value;
      if (!previous || creating.value) return;
      if (createTab.value === 'manual') {
        createForm.product = previous.product;
        createForm.module_name = previous.modules[0] || '';
      } else {
        linkForm.product = previous.product;
        linkForm.module_names = [...previous.modules];
      }
    }
    function captureDestination(form) {
      const epoch = destinationEpoch;
      const enabled = window.AssistMemory?.enabled.value;
      const product = form.product;
      const modules = [...docModules(form)];
      return (success = true) => {
        if (epoch !== destinationEpoch) return false;
        if (success && enabled && product) window.AssistMemory.set('archiveUpload', {product,modules});
        return true;
      };
    }

    function openCreate(initialTab = 'link') {
      createTab.value = typeof initialTab === 'string' ? initialTab : 'link';
      linkResults.value = [];
      uploadFileObj.value = null;
      Object.assign(linkForm, {
        urlsText: '',
        product: filters.product || '',
        module_names: filters.module_name ? [filters.module_name] : [],
        project: filters.project || '',
        doc_type: 'PRD',
        auto_promote: props.canManage,
      });
      Object.assign(createForm, {
        title: '',
        source_type: 'feishu',
        repo: '人工补录',
        doc_type: 'PRD',
        folder_path: '',
        url: '',
        product: filters.product || '',
        module_name: filters.module_name || '',
        project: filters.project || '',
        doc_updated_at: '',
        status: 'verified',
        deprecation_note: '',
        body_text: '',
      });
      createOpen.value = true;
    }

    function onPickUploadFile(ev) {
      const f = ev.target?.files?.[0] || null;
      uploadFileObj.value = f;
    }

    async function submitImportLinks() {
      const lines = (linkForm.urlsText || '')
        .split(/\r?\n/)
        .map(s => s.trim())
        .filter(Boolean);
      if (!lines.length) {
        ElMessage.warning('请填写禅道需求号或粘贴禅道、飞书、语雀、Figma 地址');
        return;
      }
      const saveDestination = captureDestination(linkForm);
      creating.value = true;
      linkResults.value = [];
      try {
        const res = await props.api(`${base}/import-links`, {
          method: 'POST',
          json: {
            library_id: props.libraryId,
            urls: lines,
            product: linkForm.product,
            module_names: linkForm.module_names,
            project: linkForm.project,
            doc_type: linkForm.doc_type || 'PRD',
            auto_promote: Boolean(props.canManage && linkForm.auto_promote),
          },
        });
        if (!saveDestination(res.ok_count > 0)) return;
        linkResults.value = res.items || [];
        if (res.ok_count > 0) {
          const result = `成功导入 ${res.ok_count} 篇文档` + (res.kb_count ? `（其中 ${res.kb_count} 篇已自动进入 AI 知识库）` : '');
          if (res.failed_count) ElMessage.warning(`${result}，另有 ${res.failed_count} 条失败，请查看下方原因`);
          else ElMessage.success(result);
          if (res.kb_count) emit('promoted', null);
          emit('feature-bound', null);
          await Promise.all([loadStats(), search(1)]);
          if (!res.failed_count) {
            linkForm.urlsText = '';
          }
        } else {
          ElMessage.warning('未能成功拉取文档，请查看下方失败原因');
        }
      } catch (e) {
        ElMessage.error(e.message || '地址导入失败');
      } finally {
        creating.value = false;
      }
    }

    async function submitUploadFile() {
      if (!uploadFileObj.value) {
        ElMessage.warning('请先选择要上传的本地文档文件');
        return;
      }
      const saveDestination = captureDestination(linkForm);
      creating.value = true;
      try {
        const fd = new FormData();
        fd.append('file', uploadFileObj.value);
        fd.append('library_id', String(props.libraryId));
        fd.append('product', linkForm.product || '');
        fd.append('module_names_json', JSON.stringify(linkForm.module_names || []));
        fd.append('project', linkForm.project || '');
        fd.append('doc_type', linkForm.doc_type || 'PRD');
        fd.append('auto_promote', String(Boolean(props.canManage && linkForm.auto_promote)));
        const res = await props.api(`${base}/upload-file`, { method: 'POST', body: fd });
        if (!saveDestination()) return;
        ElMessage.success(`已上传《${res.title}》（${res.char_count} 字）` + (res.kb_synced ? ' 并进入 AI 知识库' : ''));
        if (res.reading) ElMessage.info('请在文档的「图文与影响」中核对配图，再同步到 AI 知识库');
        if (res.kb_synced) emit('promoted', null);
        emit('feature-bound', res.doc_id);
        createOpen.value = false;
        await Promise.all([loadStats(), search(1)]);
      } catch (e) {
        ElMessage.error(e.message || '上传本地文档失败');
      } finally {
        creating.value = false;
      }
    }

    async function submitCreate() {
      if (!createForm.title.trim() || !createForm.body_text.trim()) {
        ElMessage.warning('请填写文档标题和正文内容');
        return;
      }
      const saveDestination = captureDestination(createForm);
      creating.value = true;
      try {
        const created = await props.api(base, {
          method: 'POST',
          json: { library_id: props.libraryId, ...createForm },
        });
        if (!saveDestination()) return;
        if (props.canManage && linkForm.auto_promote && created?.id) {
          const folder = [created.product, created.module_name].filter(Boolean).join(' / ') || '人工补录';
          await props.api(`${base}/${created.id}/promote`, {
            method: 'POST',
            json: {
              library_id: props.libraryId,
              folder,
              product: created.product || '',
              module: created.module_name || '',
              project: created.project || '',
              knowledge_type: created.doc_type || 'PRD',
              allow_ai: true,
              allow_product: true,
              team_confirmed: true,
            },
          });
          emit('promoted', null);
        }
        ElMessage.success('已保存至文档知识库');
        emit('feature-bound', created?.id || null);
        createOpen.value = false;
        await Promise.all([loadStats(), search(1)]);
      } catch (e) {
        ElMessage.error(e.message || '补录失败');
      } finally {
        creating.value = false;
      }
    }

    function openAiAnalyze(mode) {
      if (!selectedIds.value.length || selectedIds.value.length > 5) {
        ElMessage.warning('请先勾选 1 至 5 篇文档');
        return;
      }
      aiMode.value = mode || (selectedIds.value.length > 1 ? 'compare' : 'summarize');
      aiError.value = '';
      aiResult.value = null;
      aiOpen.value = true;
      if (aiMode.value !== 'qa') runAiAnalyze();
    }

    async function runAiAnalyze() {
      if (!selectedIds.value.length) return;
      if (aiMode.value === 'qa' && !aiQuestion.value.trim()) {
        ElMessage.warning('请输入想让 AI 回答的具体问题');
        return;
      }
      aiLoading.value = true;
      aiError.value = '';
      try {
        const res = await props.api(`${base}/analyze`, {
          method: 'POST',
          json: {
            library_id: props.libraryId,
            doc_ids: selectedIds.value,
            mode: aiMode.value,
            question: aiQuestion.value.trim(),
          },
        });
        aiResult.value = res;
      } catch (e) {
        aiError.value = e.message || 'AI 分析失败';
      } finally {
        aiLoading.value = false;
      }
    }

    watch(() => props.libraryId, () => {
      destinationEpoch++;
      createOpen.value = false;
      items.value = [];
      total.value = 0;
      scopeCounts.ready = false;
      Object.assign(stats, {products:[],product_groups:{},product_modules:{}});
      clearSelected();
      loadStats();
      search(1);
    });

    watch(() => props.query, value => {
      const next = (value || '').trim();
      if (!next && filters.q) {
        filters.q = '';
        search(1);
      }
    });

    watch(() => [props.product, props.moduleName], ([prodVal, modVal]) => {
      const nextProd = (prodVal || '').trim();
      const nextMod = (modVal || '').trim();
      if (filters.product !== nextProd || filters.module_name !== nextMod) {
        filters.product = nextProd;
        filters.module_name = nextMod;
        search(1);
      }
    });

    watch(() => props.searching, value => {
      if (value) {
        filters.q = (props.query || '').trim();
        search(1);
      }
    });

    onMounted(() => {
      filters.q = (props.query || '').trim();
      loadStats();
      search(1);
    });

    return {
      lastUpload, useLastUpload, scopeChanged, widenScope, retryPage,
      statusMeta, sourceLabels, sortOptions, stats, viewCounts, docModules, filters, productGroups, moduleOptions, onProductFilterChange, items, total, page, size, loading, error,
      showFilters, activeFilterCount,
      selectedDocs, selectedIds, isSelected, toggleSelect, clearSelected,
      canDownload, previewBody, detailOpen, detailLoading, detail, bodyViewMode, existingLocalImageCount, renderedDetailBody, savingStatus, statusForm, statusModuleOptions, onStatusProductChange, jumpScope,
      bindFeatOpen, bindFeatDoc, featureChoices, chosenFeatureId, bindingFeat, openBindFeature, submitBindFeature,
      promoteOpen, promoting, promoteTarget, promoteForm,
      createOpen, createTab, creating, linkForm, linkResults, linkModuleOptions, onLinkProductChange, uploadFileObj, onPickUploadFile, createForm,
      aiOpen, aiLoading, aiMode, aiQuestion, aiResult, aiError,
      fmtTime, loadStats, search, applyQuickFilter, resetFilters, openDetail, quickMark, saveStatus,
      openPromote, runPromote, demoteDoc, openCreate, submitImportLinks, submitUploadFile, submitCreate, openAiAnalyze, runAiAnalyze,
    };
  },
  template: `
    <section class="ak-panel" aria-label="历史文档搜索与纯化中心" @paste.stop>
      <header class="ak-head">
        <div class="ak-title-row">
          <strong>历史文档搜索与纯化中心</strong>
          <el-tag size="small" type="info" effect="plain">底层归档池 · 仅人工检索与勾选喂 AI，小卡不自动召回</el-tag>
          <span class="ek-muted">· 共匹配 <b>{{ total }}</b> 篇</span>
        </div>
        <div class="ak-head-actions">
          <el-button size="small" type="primary" plain @click="openCreate('link')">＋ 上传文档（含 Figma）</el-button>
          <el-button size="small" @click="search(page)" :loading="loading">刷新</el-button>
        </div>
      </header>

      <div class="ak-toolbar">
        <div class="ak-stats" role="group" aria-label="纯化状态统计">
          <button type="button" :class="{active: !filters.status && !filters.only_suspect}" @click="applyQuickFilter('all')">
            全部 <b>{{ viewCounts.total }}</b>
          </button>
          <button type="button" :class="{active: filters.status==='unverified'}" @click="applyQuickFilter('unverified')">
            待核验 <b>{{ viewCounts.unverified }}</b>
          </button>
          <button type="button" class="st-verified" :class="{active: filters.status==='verified'}" @click="applyQuickFilter('verified')">
            现行有效 <b>{{ viewCounts.verified }}</b>
          </button>
          <button type="button" class="st-partial" :class="{active: filters.status==='partial_deprecated'}" @click="applyQuickFilter('partial_deprecated')">
            部分废弃 <b>{{ viewCounts.partial_deprecated }}</b>
          </button>
          <button type="button" class="st-dep" :class="{active: filters.status==='deprecated'}" @click="applyQuickFilter('deprecated')">
            已废弃 <b>{{ viewCounts.deprecated }}</b>
          </button>
          <button v-if="viewCounts.suspect_deprecated" type="button" class="st-partial" :class="{active: filters.only_suspect}" @click="applyQuickFilter('suspect')">
            疑似废弃 <b>{{ viewCounts.suspect_deprecated }}</b>
          </button>
        </div>
        <div class="ak-toolbar-right">
          <el-select v-model="filters.sort" size="small" aria-label="排序方式" style="width:190px" @change="search(1)">
            <el-option v-for="opt in sortOptions" :key="opt.value" :label="opt.label" :value="opt.value"/>
          </el-select>
          <el-button size="small" :type="showFilters || activeFilterCount ? 'primary' : 'default'" plain @click="showFilters = !showFilters">
            {{ showFilters ? '收起筛选' : (activeFilterCount ? '筛选 (' + activeFilterCount + ')' : '更多筛选') }}
          </el-button>
          <el-button v-if="activeFilterCount || filters.status || filters.only_suspect" size="small" link @click="resetFilters">重置</el-button>
        </div>
      </div>

      <div v-if="showFilters" class="ak-filters">
        <div class="ak-facet-row">
          <el-select v-model="filters.repo" size="small" clearable filterable placeholder="知识库" aria-label="筛选知识库" @change="search(1)">
            <el-option v-for="r in stats.repos" :key="r.name" :value="r.name" :label="r.name + ' (' + r.count + ')'"/>
          </el-select>
          <el-select v-model="filters.doc_type" size="small" clearable filterable placeholder="文档类型" aria-label="筛选文档类型" @change="search(1)">
            <el-option v-for="t in stats.doc_types" :key="t.name" :value="t.name" :label="t.name + ' (' + t.count + ')'"/>
          </el-select>
          <el-select v-model="filters.product" size="small" clearable filterable placeholder="所属产品" aria-label="筛选产品" @change="onProductFilterChange">
            <el-option-group v-for="grp in productGroups" :key="grp.label" :label="grp.label">
              <el-option v-for="p in grp.options" :key="p" :value="p" :label="p"/>
            </el-option-group>
          </el-select>
          <el-select v-model="filters.module_name" size="small" clearable filterable placeholder="模块" aria-label="筛选模块" @change="scopeChanged">
            <el-option v-for="m in moduleOptions" :key="m" :value="m" :label="m"/>
          </el-select>
          <el-select v-model="filters.project" size="small" clearable filterable placeholder="客户项目" aria-label="筛选项目" @change="search(1)">
            <el-option v-for="p in stats.projects" :key="p" :value="p" :label="p"/>
          </el-select>
          <el-select v-model="filters.status" size="small" clearable placeholder="纯化状态" aria-label="筛选纯化状态" @change="search(1)">
            <el-option v-for="(meta,k) in statusMeta" :key="k" :value="k" :label="meta.label"/>
          </el-select>
        </div>
        <div class="ak-toggles">
          <el-checkbox v-model="filters.include_deprecated" @change="search(1)">显示已废弃文档</el-checkbox>
          <el-checkbox v-model="filters.include_release_logs" @change="search(1)">包含发版日志 ({{ stats.release_logs }})</el-checkbox>
          <el-checkbox v-model="filters.only_linked" @change="search(1)">仅看关联禅道需求</el-checkbox>
          <span class="spacer"></span>
          <span class="ek-muted">已进入 AI 知识库 {{ stats.promoted }} 篇</span>
        </div>
      </div>

      <div v-if="selectedDocs.length" class="ak-pickbar" role="region" aria-label="已勾选喂 AI 的文档">
        <div class="ak-pick-list">
          <strong>已勾选 {{ selectedDocs.length }} / 50 篇 · AI 对比和提问限 5 篇</strong>
          <el-tag v-for="d in selectedDocs" :key="d.id" closable size="small" @close="toggleSelect(d)">
            {{ d.title.slice(0, 26) }}{{ d.title.length > 26 ? '…' : '' }} · {{ fmtTime(d.doc_updated_at).slice(0, 10) }}
          </el-tag>
        </div>
        <div class="ak-pick-actions">
          <visual-reading :api="api" :library="libraryId" :ids="selectedIds"></visual-reading>
          <el-button :disabled="selectedIds.length>5" type="primary" size="small" @click="openAiAnalyze(selectedDocs.length > 1 ? 'compare' : 'summarize')">
            {{ selectedDocs.length > 1 ? '送入 AI 对比版本差异' : '送入 AI 总结规则' }}
          </el-button>
          <el-button :disabled="selectedIds.length>5" size="small" @click="openAiAnalyze('qa')">围绕所选提问</el-button>
          <el-button size="small" link @click="clearSelected">清空</el-button>
        </div>
      </div>

      <p v-if="error" class="ek-warning" role="alert">{{ error }}
        <el-button link type="primary" @click="search(retryPage)">重试</el-button>
      </p>
      <div v-loading="loading" class="ak-list">
        <el-empty v-if="!error && !loading && !items.length" description="暂无匹配的历史文档">
          <el-button v-if="filters.product || filters.module_name" type="primary" plain @click="widenScope">扩大到所有产品</el-button>
          <el-button v-else-if="activeFilterCount || filters.status || filters.only_suspect" @click="resetFilters">清除筛选</el-button>
          <el-button v-else-if="page>1" @click="search(1)">回到第一页</el-button>
        </el-empty>
        <article v-for="doc in items" :key="doc.id" class="ak-card" :class="{'is-selected': isSelected(doc.id), 'is-dep': doc.status==='deprecated'}">
          <div class="ak-card-top">
            <el-checkbox :model-value="isSelected(doc.id)" :disabled="doc.retired_by_prd" @change="toggleSelect(doc)" :aria-label="'勾选 ' + doc.title"/>
            <el-tag size="small" :type="statusMeta[doc.status]?.tag || 'info'">{{ statusMeta[doc.status]?.label || doc.status }}</el-tag>
            <span v-if="doc.retired_by_prd" class="ek-muted">已由评审版 PRD 取代</span>
            <el-tag v-if="doc.suspect_deprecated && doc.status==='unverified'" size="small" type="warning" effect="plain">关联需求已取消 · 疑似废弃</el-tag>
            <el-tag v-if="doc.promoted_source_id" size="small" type="success" effect="plain">已进入AI知识库</el-tag>
            <button type="button" class="ak-doc-title" @click="openDetail(doc)">{{ doc.title }}</button>
            <span class="spacer"></span>
            <span class="ak-time">更新：{{ fmtTime(doc.doc_updated_at) }}</span>
          </div>
          <div class="ak-meta-line">
            <span>{{ sourceLabels[doc.source_type] || doc.source_type }} · {{ doc.repo }}</span>
            <span v-if="doc.folder_path">/ {{ doc.folder_path }}</span>
            <el-tag size="small" effect="plain">{{ doc.doc_type }}</el-tag>
            <button v-if="doc.product" type="button" class="ak-scope-link" :title="'跳转到产品「' + doc.product + '」'" @click="jumpScope(doc.product)">
              产品：{{ doc.product }}
            </button>
            <button v-for="m in docModules(doc)" :key="m" type="button" class="ak-scope-link is-mod"
              :class="{'is-active-mod': filters.module_name === m}"
              :title="'跳转到模块「' + doc.product + ' / ' + m + '」'" @click="jumpScope(doc.product, m)">
              模块：{{ m }}
            </button>
            <el-tag v-if="doc.project && doc.project !== doc.product" size="small" type="warning" effect="plain">{{ doc.project }}</el-tag>
            <span class="ek-muted">{{ doc.char_count }} 字</span>
          </div>
          <div v-if="doc.deprecation_note" class="ak-note-callout">
            <strong>废弃批注：</strong>{{ doc.deprecation_note }}
          </div>
          <p v-if="doc.snippet" class="ak-snippet">{{ doc.snippet }}</p>
          <div v-if="doc.linked_stories?.length" class="ak-stories">
            <span>关联禅道：</span>
            <a v-for="s in doc.linked_stories.slice(0, 4)" :key="s.id" :href="s.url || '#'" target="_blank" rel="noreferrer" class="ak-story-chip">
              #{{ s.id }} {{ (s.title || '').slice(0, 22) }} ({{ s.status_label || s.status }})
            </a>
          </div>
          <div class="ak-card-ops">
            <el-button link size="small" type="primary" @click="openDetail(doc)">{{doc.status==='unverified'?'去核验':'查看全文'}}</el-button>
            <el-button v-if="doc.retired_by_prd" :disabled="!canDownload" link size="small" @click="$emit('edit-prd',doc)">编辑为 PRD</el-button>
            <el-dropdown v-else trigger="click">
              <el-button link size="small">更多</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item :disabled="!canDownload" @click="$emit('edit-prd',doc)" title="打开可编辑的 PRD 副本，保留归档原文。需要下载原件权限。">编辑为 PRD</el-dropdown-item>
                  <el-dropdown-item v-if="doc.status!=='verified'" @click="quickMark(doc, 'verified')">标为现行</el-dropdown-item>
                  <el-dropdown-item @click="quickMark(doc, 'partial_deprecated')">部分废弃批注</el-dropdown-item>
                  <el-dropdown-item v-if="doc.status!=='deprecated'" @click="quickMark(doc, 'deprecated')">标为已废弃</el-dropdown-item>
                  <el-dropdown-item v-if="canManage && doc.status!=='deprecated'" divided @click="openPromote(doc)">
                    {{ doc.promoted_source_id ? '更新AI知识库' : '进入AI知识库' }}
                  </el-dropdown-item>
                  <el-dropdown-item v-if="canManage && doc.promoted_source_id" @click="demoteDoc(doc)">移出AI知识库</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </article>
      </div>

      <el-pagination v-if="total > size" class="ak-pager" layout="total, prev, pager, next"
        :total="total" :page-size="size" :current-page="page" @current-change="search"/>

      <!-- 全文与纯化标定抽屉 -->
      <el-drawer v-model="detailOpen" :title="detail ? detail.title : '文档详情'" append-to-body size="min(820px, 100vw)" destroy-on-close>
        <div v-loading="detailLoading" class="ak-detail">
          <template v-if="detail">
            <div class="ak-detail-meta">
              <el-tag :type="statusMeta[detail.status]?.tag || 'info'">{{ statusMeta[detail.status]?.label }}</el-tag>
              <button v-if="detail.product" type="button" class="ak-scope-link" @click="jumpScope(detail.product)">产品：{{ detail.product }}</button>
              <button v-for="m in docModules(detail)" :key="m" type="button" class="ak-scope-link is-mod" @click="jumpScope(detail.product, m)">模块：{{ m }}</button>
              <span>{{ detail.repo }} <template v-if="detail.folder_path">/ {{ detail.folder_path }}</template></span>
              <span>真实更新：<b>{{ fmtTime(detail.doc_updated_at) }}</b></span>
              <span v-if="detail.reviewed_by">最近标定：{{ detail.reviewed_by }} · {{ fmtTime(detail.reviewed_at) }}</span>
              <a v-if="detail.url" :href="detail.url" target="_blank" rel="noreferrer">打开原链接 ↗</a>
            </div>

            <div v-if="detail.replaced_by" class="ak-note-callout">
              <strong>替代文档：</strong>#{{ detail.replaced_by.id }} {{ detail.replaced_by.title }}（更新于 {{ fmtTime(detail.replaced_by.doc_updated_at) }}）
            </div>
            <div v-if="detail.promoted_source" class="ak-promoted-box">
              已进入 AI 知识库 · <b>#{{ detail.promoted_source.id }}</b>（{{ detail.promoted_source.folder }} · R{{ detail.promoted_source.revision }} · {{ detail.promoted_source.allow_ai ? '小卡可自动查证' : '仅供人工查阅' }}）
            </div>

            <div v-if="detail.retired_by_prd" class="ak-note-callout">
              <strong>已由评审版 PRD 取代。</strong>原文仅供查阅。如需更新，请打开对应的 PRD 重新送审。
              <div v-if="detail.deprecation_note">{{ detail.deprecation_note }}</div>
            </div>
            <section v-else class="ak-purify-box">
              <h3>纯化标定与产品/模块归属</h3>
              <div class="ak-purify-grid">
                <el-radio-group v-model="statusForm.status">
                  <el-radio-button v-for="(m, k) in statusMeta" :key="k" :value="k">{{ m.label }}</el-radio-button>
                </el-radio-group>
                <div class="ak-purify-tags">
                  <el-select v-model="statusForm.product" size="small" clearable filterable placeholder="所属产品" @change="onStatusProductChange">
                    <el-option-group v-for="grp in productGroups" :key="grp.label" :label="grp.label">
                      <el-option v-for="p in grp.options" :key="p" :value="p" :label="p"/>
                    </el-option-group>
                  </el-select>
                  <el-select v-model="statusForm.module_names" size="small" multiple collapse-tags collapse-tags-tooltip clearable filterable :disabled="!statusModuleOptions.length" :placeholder="statusModuleOptions.length ? '所属模块（可多选）' : '该产品无子模块'">
                    <el-option v-for="m in statusModuleOptions" :key="m" :value="m" :label="m"/>
                  </el-select>
                  <el-input v-model="statusForm.project" placeholder="客户项目（如 西九，留空为标准）" size="small"/>
                  <el-input v-model="statusForm.doc_type" placeholder="文档类型（PRD/操作手册等）" size="small"/>
                  <el-input v-if="statusForm.status==='deprecated'" v-model="statusForm.replaced_by_id" placeholder="替代文档 ID（选填）" size="small"/>
                </div>
                <el-input v-model="statusForm.deprecation_note" type="textarea" :rows="2"
                  placeholder="废弃说明 / 批注（标记为「部分废弃」时，人工勾选喂 AI 会自动把本批注置顶注入，指示 AI 忽略废弃条款）"/>
                <div class="ak-purify-actions">
                  <el-button type="primary" size="small" :loading="savingStatus" @click="saveStatus">保存纯化标定</el-button>
                  <el-button size="small" @click="toggleSelect(detail)">{{ isSelected(detail.id) ? '取消勾选喂 AI' : '勾选喂 AI' }}</el-button>
                  <el-button v-if="canManage && detail.status!=='deprecated'" size="small" type="success" plain @click="openPromote(detail)">
                    {{ detail.promoted_source_id ? '重新同步 AI 知识库' : '进入AI知识库（供小卡查证）' }}
                  </el-button>
                  <el-button v-if="canManage && detail.promoted_source_id" size="small" type="danger" plain @click="demoteDoc(detail)">
                    移出AI知识库
                  </el-button>
                </div>
              </div>
            </section>

            <section v-if="detail.linked_stories?.length" class="ak-detail-stories">
              <h3>关联禅道需求 ({{ detail.linked_stories.length }})</h3>
              <div v-for="s in detail.linked_stories" :key="s.id" class="ak-story-row">
                <a :href="s.url || '#'" target="_blank" rel="noreferrer">#{{ s.id }} {{ s.title }} ↗</a>
                <span>{{ s.year }} · {{ s.product }} · {{ s.status_label || s.status }}</span>
              </div>
            </section>

            <section class="ak-detail-body">
              <div class="fw-editor-bar">
                <h3>文档正文（{{ detail.char_count }} 字）</h3>
                <visual-reading v-if="!detail.retired_by_prd" :disabled="!canDownload" :api="api" :library="libraryId" :archive="detail.id" @reviewed="openDetail(detail)"></visual-reading>
                <el-button size="small" type="primary" plain title="打开可编辑的 PRD 副本，保留归档原文。需要下载原件权限。"
                  :disabled="!canDownload" @click="detailOpen=false; $emit('edit-prd',detail)">编辑为 PRD</el-button>
                <el-radio-group v-model="bodyViewMode" size="small">
                  <el-radio-button value="rich">图文预览</el-radio-button>
                  <el-radio-button value="raw">Markdown 原文</el-radio-button>
                </el-radio-group>
              </div>
              <div v-if="existingLocalImageCount" class="ak-img-bar">
                <span>本文含 <b>{{ existingLocalImageCount }}</b> 张本地内嵌图片（流程图 / 原型图）。</span>
                <span v-if="!canDownload">查看原图需要管理员授予「下载原件」权限。</span>
                <span v-else-if="!detail.retired_by_prd">视觉解析图片与流程图请打开「图文与影响」，核对后确认。</span>
              </div>
              <details v-if="detail.image_notes" open class="ak-img-notes">
                <summary><strong>图片与流程图解析补充</strong><template v-if="!detail.retired_by_prd">（人工喂 AI、AI 合成现行 PRD 及进入 AI 知识库时自动附带）</template></summary>
                <pre>{{ detail.image_notes }}</pre>
              </details>
              <div v-if="bodyViewMode==='rich'" ref="previewBody" class="ak-md-view" v-html="renderedDetailBody"></div>
              <pre v-else>{{ detail.body_text }}</pre>
            </section>
          </template>
        </div>
      </el-drawer>

      <!-- 归属到功能点弹窗 -->
      <el-dialog v-model="bindFeatOpen" title="将历史文档归属到功能点" width="min(94vw, 480px)" append-to-body>
        <p v-if="bindFeatDoc" class="ek-muted" style="margin-top:0">文档：《{{ bindFeatDoc.title }}》</p>
        <el-select v-model="chosenFeatureId" filterable placeholder="选择目标功能点（产品 / 模块 / 功能点）" style="width:100%">
          <el-option v-for="f in featureChoices" :key="f.id" :value="f.id"
            :label="[f.product, f.module_name, f.name].filter(Boolean).join(' / ')"/>
        </el-select>
        <p v-if="!featureChoices.length" class="ek-muted">当前尚未创建功能点，请先在左侧「产品 · 模块 · 功能点」点击「＋ 功能点」创建。</p>
        <template #footer>
          <el-button @click="bindFeatOpen=false">取消</el-button>
          <el-button type="primary" :loading="bindingFeat" :disabled="!chosenFeatureId" @click="submitBindFeature">确认归属</el-button>
        </template>
      </el-dialog>

      <!-- AI 理解 / 多版本对比抽屉 -->
      <el-drawer v-model="aiOpen" title="人工勾选喂 AI · 理解与多版本对比" append-to-body size="min(780px, 100vw)">
        <div class="ak-ai-drawer">
          <div class="ak-ai-picked">
            <strong>已按真实时间顺序送入的文档（{{ selectedDocs.length }} 篇）：</strong>
            <div v-for="d in selectedDocs" :key="d.id" class="ak-ai-doc-chip">
              <span>#{{ d.id }} {{ d.title }}</span>
              <small>{{ fmtTime(d.doc_updated_at) }} · {{ statusMeta[d.status]?.label }}</small>
            </div>
          </div>
          <div class="ak-ai-controls">
            <el-radio-group v-model="aiMode" size="small">
              <el-radio-button value="compare">多版本口径对比</el-radio-button>
              <el-radio-button value="summarize">提炼核心规则</el-radio-button>
              <el-radio-button value="qa">自定义提问</el-radio-button>
            </el-radio-group>
            <el-input v-model="aiQuestion" type="textarea" :rows="2"
              :placeholder="aiMode==='qa' ? '请输入你想基于所选文档确认的问题（必填）' : '可选：补充你重点关注的规则或字段（如：退票手续费计算基数）'"/>
            <el-button type="primary" :loading="aiLoading" @click="runAiAnalyze">开始 AI 分析</el-button>
          </div>
          <el-alert v-if="aiError" type="error" :title="aiError" :closable="false"/>
          <template v-if="aiResult">
            <el-alert v-for="(w, i) in aiResult.warnings" :key="i" type="warning" :title="w" :closable="false" style="margin-bottom:8px"/>
            <article class="ak-ai-answer">
              <pre>{{ aiResult.answer }}</pre>
              <ai-receipt :result="aiResult" :archives="aiResult.docs"></ai-receipt>
            </article>
          </template>
        </div>
      </el-drawer>

      <!-- 进入 AI 知识库弹窗（仅管理员） -->
      <el-dialog v-model="promoteOpen" title="进入 AI 知识库（供小卡自动查证）" width="min(94vw, 560px)" append-to-body>
        <p class="ek-muted" style="margin-top:0">加入后该文档将写入上方「AI 知识库」并切块建向量索引，供小卡自动查证，同时自动标记为「现行有效」。</p>
        <el-form label-position="top">
          <el-form-item label="AI 知识库目录名称" required>
            <el-input v-model="promoteForm.folder" maxlength="128"/>
          </el-form-item>
          <div class="ek-fields ek-meta">
            <el-form-item label="产品"><el-input v-model="promoteForm.product" maxlength="128" placeholder="留空为通用"/></el-form-item>
            <el-form-item label="模块"><el-input v-model="promoteForm.module" maxlength="128" placeholder="留空为通用"/></el-form-item>
            <el-form-item label="项目"><el-input v-model="promoteForm.project" maxlength="128" placeholder="留空为通用"/></el-form-item>
            <el-form-item label="版本"><el-input v-model="promoteForm.version" maxlength="128" placeholder="留空为通用"/></el-form-item>
            <el-form-item label="知识类型"><el-input v-model="promoteForm.knowledge_type" maxlength="128"/></el-form-item>
          </div>
          <div class="ek-permissions">
            <el-checkbox v-model="promoteForm.team_confirmed">确认正文已核验无误，允许进入团队 AI 知识库</el-checkbox>
            <el-checkbox v-model="promoteForm.allow_ai">允许小卡在需求分析与查证时自动召回引用</el-checkbox>
            <el-checkbox v-model="promoteForm.allow_product" :disabled="!promoteForm.allow_ai">同时允许产品知识助手引用</el-checkbox>
          </div>
        </el-form>
        <template #footer>
          <el-button @click="promoteOpen=false">取消</el-button>
          <el-button type="primary" :loading="promoting" :disabled="!promoteForm.team_confirmed || !promoteForm.folder.trim()" @click="runPromote">确认进入AI知识库</el-button>
        </template>
      </el-dialog>

      <el-dialog v-model="createOpen" title="上传文档至知识库" width="min(94vw, 680px)" append-to-body>
        <div style="margin-bottom:14px">
          <el-radio-group v-model="createTab" size="small">
            <el-radio-button value="link">通过地址上传</el-radio-button>
            <el-radio-button value="file">上传本地文档（Word / PDF / MD）</el-radio-button>
            <el-radio-button value="manual">手动粘贴正文</el-radio-button>
          </el-radio-group>
        </div>

        <button v-if="lastUpload" type="button" class="nw-link ak-last-upload" :disabled="creating" @click="useLastUpload">
          使用上次归属 · {{ [lastUpload.product, ...lastUpload.modules].join(' / ') }}
        </button>
        <template v-if="createTab==='link'">
          <p class="ek-muted" style="margin:0 0 10px">
            <b>禅道需求</b>可填地址或需求号（如 #6004）。系统会读取描述、验收标准、内嵌图文字，并从前 8 条链接中读取飞书、语雀和 Figma 文档。<br/>
            <b>飞书、语雀</b>可直接粘贴文档地址。读取语雀前请连接语雀助手。<br/>
            <b>Figma</b> 画框链接可读取文字并尝试获取截图。整份文件仅展示部分目录和画框链接。新版本单独归档为「待核验」，由管理员确认后加入 AI 知识库。
          </p>
          <el-form label-position="top">
            <el-form-item label="禅道 / 飞书 / 语雀 / Figma 地址（每行一条，最多 20 条）" required>
              <el-input v-model="linkForm.urlsText" type="textarea" :rows="5"
                placeholder="https://www.figma.com/design/Abc123/Prototype?node-id=2-35&#10;https://example.feishu.cn/wiki/xxxxxx&#10;#6004"/>
            </el-form-item>
            <div class="ek-fields ek-meta">
              <el-form-item label="所属产品（留空自动识别）">
                <el-select v-model="linkForm.product" clearable filterable placeholder="自动识别产品" style="width:100%" @change="onLinkProductChange">
                  <el-option-group v-for="grp in productGroups" :key="grp.label" :label="grp.label">
                    <el-option v-for="p in grp.options" :key="p" :value="p" :label="p"/>
                  </el-option-group>
                </el-select>
              </el-form-item>
              <el-form-item label="所属模块（留空自动识别）">
                <el-select v-model="linkForm.module_names" multiple collapse-tags clearable filterable :disabled="!linkModuleOptions.length"
                  :placeholder="linkModuleOptions.length ? '自动识别模块（可多选）' : '选定有子模块的产品后可选'" style="width:100%">
                  <el-option v-for="m in linkModuleOptions" :key="m" :value="m" :label="m"/>
                </el-select>
              </el-form-item>
              <el-form-item label="客户项目（选填）"><el-input v-model="linkForm.project" placeholder="留空自动识别"/></el-form-item>
              <el-form-item label="文档类型（Figma 固定为设计稿）"><el-input v-model="linkForm.doc_type" placeholder="PRD / 操作手册 / 需求单"/></el-form-item>
            </div>
            <el-checkbox v-if="canManage" v-model="linkForm.auto_promote">
              将禅道、飞书和语雀文档自动加入 AI 知识库（不含 Figma）
            </el-checkbox>
          </el-form>
          <div v-if="linkResults.length" style="margin-top:12px;max-height:180px;overflow:auto;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px;background:#f8fafc">
            <div v-for="(r, idx) in linkResults" :key="idx" style="font-size:12.5px;padding:4px 0;border-bottom:1px dashed #e2e8f0;overflow-wrap:anywhere">
              <span v-if="r.from_story" class="ek-muted">禅道 #{{ r.from_story }} · </span>
              <template v-if="r.status==='ok'">
                <el-tag size="small" type="success">{{ r.action==='unchanged' ? '已归档' : r.action==='updated' ? '已更新' : '已导入' }}</el-tag>
                <b style="margin-left:6px">{{ r.title }}</b>
                <span class="ek-muted"> · {{ r.char_count }} 字 · {{ [r.product, ...(r.module_names||[])].filter(Boolean).join('/') || '通用' }}</span>
                <el-tag v-if="r.kb_synced" size="small" type="primary" effect="plain" style="margin-left:6px">已入AI知识库</el-tag>
                <template v-if="r.source_type==='figma'">
                  <el-tag size="small" type="info">{{ statusMeta[r.archive_status]?.label }}</el-tag>
                  <el-button link size="small" type="primary" @click="createOpen=false; openDetail(r.doc_id)">查看归档</el-button>
                  <div v-if="r.warning" class="ek-warning">{{ r.warning }}</div>
                </template>
              </template>
              <template v-else>
                <el-tag size="small" type="danger">失败</el-tag>
                <span style="margin-left:6px">{{ r.input }}</span>
                <span style="color:#dc2626;margin-left:6px">{{ r.message }}</span>
              </template>
            </div>
          </div>
        </template>

        <template v-else-if="createTab==='file'">
          <p class="ek-muted" style="margin:0 0 10px">上传本地 Word（.docx/.doc）、PDF、Markdown（.md）、TXT、Excel/CSV 或 PNG、JPEG、WebP。配图先在本机识别，请在「图文与影响」核对后再同步知识。</p>
          <el-form label-position="top">
            <el-form-item label="选择本地文件" required>
              <input type="file" accept=".md,.txt,.docx,.doc,.pdf,.xlsx,.csv,.png,.jpg,.jpeg,.webp" @change="onPickUploadFile"/>
            </el-form-item>
            <div class="ek-fields ek-meta">
              <el-form-item label="所属产品（留空自动识别）">
                <el-select v-model="linkForm.product" clearable filterable placeholder="自动识别产品" style="width:100%" @change="onLinkProductChange">
                  <el-option-group v-for="grp in productGroups" :key="grp.label" :label="grp.label">
                    <el-option v-for="p in grp.options" :key="p" :value="p" :label="p"/>
                  </el-option-group>
                </el-select>
              </el-form-item>
              <el-form-item label="所属模块（留空自动识别）">
                <el-select v-model="linkForm.module_names" multiple collapse-tags clearable filterable :disabled="!linkModuleOptions.length"
                  :placeholder="linkModuleOptions.length ? '自动识别模块（可多选）' : '选定有子模块的产品后可选'" style="width:100%">
                  <el-option v-for="m in linkModuleOptions" :key="m" :value="m" :label="m"/>
                </el-select>
              </el-form-item>
              <el-form-item label="客户项目（选填）"><el-input v-model="linkForm.project" placeholder="留空自动识别"/></el-form-item>
              <el-form-item label="文档类型"><el-input v-model="linkForm.doc_type" placeholder="PRD / 操作手册"/></el-form-item>
            </div>
            <el-checkbox v-if="canManage" v-model="linkForm.auto_promote">
              上传后直接标为「现行有效」并自动进入「AI知识库」
            </el-checkbox>
          </el-form>
        </template>

        <template v-else>
          <el-form label-position="top">
            <el-form-item label="文档标题" required><el-input v-model="createForm.title" maxlength="512" placeholder="如：高级票务管理 V1.9.5 套票实名规则"/></el-form-item>
            <div class="ek-fields ek-meta">
              <el-form-item label="来源类型">
                <el-select v-model="createForm.source_type" style="width:100%">
                  <el-option value="feishu" label="飞书文档"/>
                  <el-option value="yuque" label="语雀文档"/>
                  <el-option value="zentao" label="禅道需求"/>
                  <el-option value="manual" label="其他本地/人工文档"/>
                </el-select>
              </el-form-item>
              <el-form-item label="文档类型"><el-input v-model="createForm.doc_type" placeholder="PRD / 操作手册 / 接口文档"/></el-form-item>
              <el-form-item label="标准产品"><el-input v-model="createForm.product" placeholder="如：高级票务管理"/></el-form-item>
              <el-form-item label="客户项目"><el-input v-model="createForm.project" placeholder="如：西九（留空为标准）"/></el-form-item>
              <el-form-item label="原链接（选填）"><el-input v-model="createForm.url" placeholder="https://..."/></el-form-item>
              <el-form-item label="文档真实更新时间（选填）"><el-input v-model="createForm.doc_updated_at" placeholder="2026-12-18 或留空使用当前时间"/></el-form-item>
            </div>
            <el-form-item label="文档正文（Markdown 或纯文本）" required>
              <el-input v-model="createForm.body_text" type="textarea" :rows="7" placeholder="粘贴文档正文内容"/>
            </el-form-item>
            <el-checkbox v-if="canManage" v-model="linkForm.auto_promote">保存后自动进入「AI知识库」</el-checkbox>
          </el-form>
        </template>

        <template #footer>
          <el-button @click="createOpen=false">关闭</el-button>
          <el-button v-if="createTab==='link'" type="primary" :loading="creating" @click="submitImportLinks">一键拉取并入库</el-button>
          <el-button v-else-if="createTab==='file'" type="primary" :loading="creating" @click="submitUploadFile">上传并入库</el-button>
          <el-button v-else type="primary" :loading="creating" @click="submitCreate">保存入库</el-button>
        </template>
      </el-dialog>
    </section>
  `,
};
