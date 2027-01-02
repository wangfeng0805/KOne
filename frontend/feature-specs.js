// Review history and the editor both refer to PRD revision IDs, never the search index revision.
window.PrdPublication = {
  props: ['status', 'revision'],
  setup() {
    const labels = {
      current: ['success', 'AI 知识库生效中'],
      archived: ['info', 'AI 知识库已归档'],
      restricted: ['warning', '仅限人工查阅'],
      revoked: ['danger', 'AI 知识库已撤回'],
    };
    return { labels };
  },
  template: `<el-tag v-if="labels[status]" class="prd-publication" size="small" :type="labels[status][0]" effect="plain">{{ labels[status][1] }}<template v-if="revision"> · R{{ revision }}</template></el-tag>`,
};

/* 企业知识中心 · 左侧产品-模块-功能点目录树 + 右侧四维 PRD 澄清工作区 */
window.FeatureTreeNav = {
  name: 'FeatureTreeNav',
  props: {
    api: { type: Function, required: true },
    libraryId: { type: Number, default: 1 },
    activeFeatureId: { type: Number, default: null },
    activeScope: { type: Object, default: null },
  },
  emits: ['select-feature', 'select-scope', 'clear', 'create-feature'],
  setup(props, { emit }) {
    const { ref, computed, watch, onMounted } = Vue;
    const tree = ref({ products: [], feature_total: 0, verified_total: 0, archive_total: 0 });
    const q = ref('');
    const expanded = ref({});
    const groupOpen = ref({ '标准产品': true, '定制': false, '其他': false });
    const loading = ref(false);

    async function reload() {
      loading.value = true;
      try {
        const data = await props.api(`/api/enterprise/features/tree?library_id=${props.libraryId}`, { quiet: true });
        tree.value = data || { products: [], feature_total: 0, verified_total: 0, archive_total: 0 };
      } catch (_) {}
      finally { loading.value = false; }
    }

    const filteredProducts = computed(() => {
      const term = q.value.trim().toLowerCase();
      if (!term) return tree.value.products;
      const out = [];
      for (const p of tree.value.products) {
        const prodMatch = p.product.toLowerCase().includes(term) || (p.category || '').toLowerCase().includes(term);
        const mods = (p.modules || []).filter(m => prodMatch || m.module_name.toLowerCase().includes(term));
        if (prodMatch || mods.length) {
          out.push({ ...p, modules: mods });
        }
      }
      return out;
    });

    const groupedProducts = computed(() => {
      const order = ['标准产品', '定制', '其他'];
      const buckets = { '标准产品': [], '定制': [], '其他': [] };
      for (const p of filteredProducts.value) {
        const cat = buckets[p.category] ? p.category : '标准产品';
        buckets[cat].push(p);
      }
      return order
        .filter(k => buckets[k].length)
        .map(k => ({
          category: k,
          items: buckets[k],
          docTotal: buckets[k].reduce((s, p) => s + (p.doc_count || 0), 0),
        }));
    });

    function toggleGroup(cat) {
      groupOpen.value[cat] = !groupOpen.value[cat];
    }

    function isGroupOpen(cat) {
      return Boolean(q.value.trim()) || Boolean(groupOpen.value[cat]);
    }

    function toggle(product) {
      expanded.value[product] = !expanded.value[product];
    }

    function isExpanded(product) {
      return Boolean(q.value.trim()) || Boolean(expanded.value[product]);
    }

    function pickProduct(p) {
      if ((p.modules || []).length) expanded.value[p.product] = true;
      emit('select-scope', { product: p.product, module_name: '', module_id: p.module_id || null });
    }

    function pickModule(p, m) {
      expanded.value[p.product] = true;
      emit('select-scope', { product: p.product, module_name: m.module_name, module_id: m.module_id || null });
    }

    watch(() => props.activeScope, sc => {
      if (!sc?.product) return;
      const hit = tree.value.products.find(p => p.product === sc.product);
      if (hit) {
        const cat = hit.category || '标准产品';
        groupOpen.value[cat] = true;
        if ((hit.modules || []).length) expanded.value[hit.product] = true;
      }
    });

    watch(() => props.libraryId, reload);
    onMounted(reload);

    return {
      tree, q, loading, filteredProducts, groupedProducts,
      reload, toggleGroup, isGroupOpen, toggle, isExpanded, pickProduct, pickModule,
    };
  },
  template: `
    <div class="ft-nav" aria-label="产品与模块导航">
      <div class="ft-nav-head">
        <small>产品与模块目录</small>
      </div>
      <div class="ft-nav-filter">
        <input v-model="q" type="search" placeholder="搜索产品 / 模块" aria-label="筛选产品或模块"/>
      </div>
      <div class="ft-tree" v-loading="loading">
        <div v-for="grp in groupedProducts" :key="grp.category" class="ft-group">
          <button type="button" class="ft-group-head" :title="grp.category + '：' + grp.items.length + ' 个产品 / ' + grp.docTotal + ' 篇文档'" @click="toggleGroup(grp.category)">
            <span>{{ isGroupOpen(grp.category) ? '▾' : '▸' }} {{ grp.category }}</span>
            <i>{{ grp.items.length }}/{{ grp.docTotal }}</i>
          </button>
          <div v-if="isGroupOpen(grp.category)" class="ft-group-body">
            <div v-for="p in grp.items" :key="p.product" class="ft-prod">
              <div class="ft-prod-row" :class="{current: activeScope?.product===p.product && !activeScope?.module_name}">
                <button v-if="p.modules?.length" type="button" class="ft-caret" :aria-label="'展开 ' + p.product" @click="toggle(p.product)">
                  {{ isExpanded(p.product) ? '▾' : '▸' }}
                </button>
                <span v-else class="ft-caret-empty" aria-hidden="true"></span>
                <button type="button" class="ft-label" :title="p.product + '（' + (p.doc_count || 0) + ' 篇历史文档）'" @click="pickProduct(p)">
                  <span class="ft-name-wrap">
                    <span v-if="p.has_prd" class="ft-prd-dot" title="已沉淀现行 PRD"></span>
                    <span>{{ p.product }}</span>
                  </span>
                  <i v-if="p.doc_count" class="ft-badge-doc">{{ p.doc_count }}篇</i>
                </button>
              </div>
              <div v-if="p.modules?.length && isExpanded(p.product)" class="ft-children">
                <div v-for="m in p.modules" :key="m.module_name" class="ft-mod">
                  <div class="ft-mod-row" :class="{current: activeScope?.product===p.product && activeScope?.module_name===m.module_name}">
                    <button type="button" class="ft-mod-btn" :title="p.product + ' / ' + m.module_name + '（' + (m.doc_count || 0) + ' 篇文档）'" @click="pickModule(p, m)">
                      <span class="ft-name-wrap">
                        <span v-if="m.has_prd" class="ft-prd-dot" title="已沉淀模块现行 PRD"></span>
                        <span>{{ m.module_name }}</span>
                      </span>
                      <i v-if="m.doc_count" class="ft-badge-doc">{{ m.doc_count }}篇</i>
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  `,
};

window.FeatureWorkspace = {
  name: 'FeatureWorkspace',
  components: {
    PrdTemplates: window.PrdTemplates,
    PrdPrecheck: window.PrdPrecheck,
    PrdPublication: window.PrdPublication,
    PrdEditor: Vue.defineAsyncComponent({
      loader: () => import('/static/prd-editor.js?v=feishu-6').then(m => m.default),
      loadingComponent: { template: '<p>正在加载编辑器…</p>' },
      errorComponent: { template: '<p role="alert">编辑器加载失败，请刷新后重试。</p>' },
    }),
  },
  props: {
    api: { type: Function, required: true },
    libraryId: { type: Number, default: 1 },
    canManage: { type: Boolean, default: false },
    featureId: { type: Number, default: null },
    authorOnly: Boolean,
    drafts: { type: Map, required: true },
    scope: { type: Object, default: null },
    token: { type: String, default: '' },
  },
  emits: ['back', 'select-feature', 'changed', 'open-doc', 'open-case', 'promoted', 'create-feature'],
  setup(props, { emit }) {
    const { ref, reactive, computed, watch } = Vue;
    const { ElMessage, ElMessageBox } = ElementPlus;
    const base = '/api/enterprise/features';

    const statusMeta = {
      draft: { label: '待澄清', tag: 'warning' },
      verified: { label: '现行有效', tag: 'success' },
      deprecated: { label: '已废弃', tag: 'danger' },
    };
    const docStatusMeta = {
      unverified: { label: '待核验', tag: 'info' },
      verified: { label: '现行有效', tag: 'success' },
      partial_deprecated: { label: '部分废弃', tag: 'warning' },
      deprecated: { label: '已废弃', tag: 'danger' },
    };

    const loading = ref(false);
    const extracting = ref(false);
    const scopeList = ref([]);
    const detail = ref(null);
    const publication = computed(() => detail.value?.review_publication);
    const canRestore = computed(() => ['restricted', 'revoked'].includes(publication.value?.status));
    const tab = ref('prd');
    const uploading = ref(false);
    const draftKey = props.libraryId + ':' + props.featureId;
    const conflicted = ref(false);
    const expected = () => ({expected_updated_at:detail.value.updated_at});
    const query = () => new URLSearchParams({library_id:props.libraryId,...expected()});
    const saving = ref(false);

    const form = reactive({
      name: '',
      product: '',
      module_name: '',
      project: '',
      version: '',
      status: 'draft',
      summary: '',
      current_prd: '',
      clarification_notes: '',
    });
    const canPromote = computed(() => props.canManage && form.status !== 'deprecated' &&
      (!publication.value || canRestore.value));

    // AI synthesis state
    const synOpen = ref(false);
    const synLoading = ref(false);
    const synInstruction = ref('');
    const synResult = ref(null);

    // Search archive to bind more docs
    const bindOpen = ref(false);
    const bindQ = ref('');
    const bindLoading = ref(false);
    const bindHits = ref([]);

    // Promote to top-tier EnterpriseSource
    const promoteOpen = ref(false);
    const promoting = ref(false);
    const promoteForm = reactive({
      folder: '',
      version: '',
      domain: '',
      allow_ai: true,
      allow_product: false,
      team_confirmed: false,
    });

    function fmtTime(val) {
      if (!val) return '—';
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

    const dirty = computed(() => Boolean(detail.value) && Object.keys(form).some(
      k => form[k] !== (detail.value[k] || (k === 'status' ? 'draft' : ''))));
    const precheckOpen = ref(false);
    const precheckRequest = computed(() => {
      if (!detail.value || detail.value.id !== props.featureId || dirty.value || conflicted.value ||
          !detail.value.current_prd?.trim()) return null;
      return {library_id:props.libraryId,...expected()};
    });
    function openPrecheck() {
      if (conflicted.value) return ElMessage.warning('请先重新加载并合并修改，再预检。');
      if (!precheckRequest.value) return ElMessage.warning('请先保存 PRD 正文再预检。');
      precheckOpen.value=true;
    }
    watch(precheckRequest, () => { precheckOpen.value=false; });
    watch(() => [dirty.value, ...Object.values(form),detail.value?.updated_at], () => {
      if (!props.featureId || !detail.value) return;
      if (dirty.value) {
        if (!conflicted.value) props.drafts.set(draftKey,{form:{...form},stamp:detail.value.updated_at});
        else if (props.drafts.has(draftKey)) props.drafts.get(draftKey).form = {...form};
      } else props.drafts.delete(draftKey);
    });
    async function discard(){
      try {
        await ElMessageBox.confirm('丢弃本页尚未保存的修改并加载最新正文？','重新加载',{type:'warning'});
      } catch {return;}
      await loadDetail(true);
    }

    async function loadScopeList() {
      if (!props.scope) return;
      loading.value = true;
      try {
        const params = new URLSearchParams({
          library_id: props.libraryId,
          product: props.scope.product || '',
          module_name: props.scope.module_name || '',
        });
        const data = await props.api(`${base}?${params}`);
        scopeList.value = data.items || [];
      } catch (e) {
        ElMessage.error(e.message || '加载功能点列表失败');
      } finally {
        loading.value = false;
      }
    }

    async function loadDetail(dropDraft = false) {
      if (!props.featureId) {
        detail.value = null;
        return;
      }
      loading.value = true;
      try {
        const data = await props.api(`${base}/${props.featureId}?library_id=${props.libraryId}`);
        if (dropDraft) props.drafts.delete(draftKey);
        const cached = props.drafts.get(draftKey);
        conflicted.value = Boolean(cached && cached.stamp !== data.updated_at);
        detail.value = data;
        Object.assign(form, {
          name: data.name || '',
          product: data.product || '',
          module_name: data.module_name || '',
          project: data.project || '',
          version: data.version || '',
          status: data.status || 'draft',
          summary: data.summary || '',
          current_prd: data.current_prd || '',
          clarification_notes: data.clarification_notes || '',
        });
        if (cached) {
          Object.assign(form, cached.form);
          ElMessage.info('已恢复本页尚未保存的 PRD 修改');
        }
      } catch (e) {
        ElMessage.error(e.message || '加载功能点详情失败');
      } finally {
        loading.value = false;
      }
    }

    const applyingTemplate = ref(false);
    async function applyTemplate(template_id) {
      if (applyingTemplate.value || !detail.value || uploading.value || saving.value || conflicted.value) return;
      const previous = form.current_prd;
      if (previous.trim()) {
        try {
          await ElMessageBox.confirm('当前正文将被模板替换，包括尚未保存的修改。确认后仍需手动保存文档。',
            '加载 PRD 模板', {type:'warning', confirmButtonText:'替换正文', cancelButtonText:'取消'});
        } catch { return; }
      }
      applyingTemplate.value = true;
      try {
        const {name,product,module_name,version,project} = form;
        const result = await props.api(`${base}/${detail.value.id}/template`, {
          method:'POST', json:{library_id:props.libraryId,template_id,name,product,module_name,version,project},
        });
        if (form.current_prd !== previous || uploading.value || saving.value || conflicted.value) {
          return ElMessage.warning('正文正在变化，请稍后重新选择模板');
        }
        form.current_prd = result.body;
        ElMessage.success('模板已加载，请核对正文后保存');
      } catch(e) { ElMessage.error(e.message || '模板加载失败'); }
      finally { applyingTemplate.value = false; }
    }

    async function saveFeature(opts = {}) {
      const silent = Boolean(opts && opts.silent);
      if (!detail.value || saving.value || uploading.value || conflicted.value) return;
      const submitted = {...form};
      if (props.authorOnly) delete submitted.status;
      if (submitted.current_prd.length > 300000) return ElMessage.warning('PRD 正文不能超过 30 万字符');
      if (!form.name.trim() || !form.product.trim()) {
        if (!silent) ElMessage.warning('请填写产品和功能点名称');
        return;
      }
      saving.value = true;
      try {
        const updated = await props.api(`${base}/${detail.value.id}`, {
          method: 'PUT',
          json: { library_id: props.libraryId, ...submitted, ...expected() },
        });
        detail.value = updated;
        for (const key of Object.keys(submitted)) {
          if (form[key] === submitted[key]) form[key] = updated[key] || '';
        }
        if (!silent) ElMessage.success(updated.is_file ? 'PRD 已保存' : '功能点现行 PRD 已保存');
        emit('changed');
      } catch (e) {
        if(e.status===409) conflicted.value=true;
        if (!silent || e.status === 409) ElMessage.error(e.message || '保存失败');
      } finally {
        saving.value = false;
      }
    }

    async function removeFeature() {
      if (!detail.value) return;
      try {
        await ElMessageBox.confirm(`确认删除${detail.value.is_file ? 'PRD 文件' : '功能点'}「${detail.value.name}」？正文、历史版本和图片将同时删除，不可恢复。关联的底层历史文档会保留。`, '删除确认', { type: 'warning' });
      } catch { return; }
      try {
        await props.api(`${base}/${detail.value.id}?${query()}`, { method: 'DELETE' });
        props.drafts.delete(draftKey);
        ElMessage.success(detail.value.is_file ? 'PRD 文件已删除' : '功能点已删除');
        emit('changed');
        emit('back');
      } catch (e) {
        ElMessage.error(e.message || '删除失败');
      }
    }

    async function bindDocIds(docIds) {
      if (!detail.value || !docIds.length) return;
      try {
        detail.value = await props.api(`${base}/${detail.value.id}/docs`, {
          method: 'POST',
          json: { library_id: props.libraryId, doc_ids: docIds, relation: 'reference', ...expected() },
        });
        ElMessage.success(`已关联 ${docIds.length} 篇文档`);
        emit('changed');
      } catch (e) {
        ElMessage.error(e.message || '关联文档失败');
      }
    }

    async function unbindDoc(docId) {
      if (!detail.value) return;
      try {
        detail.value = await props.api(`${base}/${detail.value.id}/docs/${docId}?${query()}`, { method: 'DELETE' });
        ElMessage.success('已解除关联');
        emit('changed');
      } catch (e) {
        ElMessage.error(e.message || '解除关联失败');
      }
    }

    async function searchBindDocs() {
      bindLoading.value = true;
      try {
        const data = await props.api('/api/enterprise/archive/search', {
          method: 'POST',
          json: { library_id: props.libraryId, q: bindQ.value.trim(), size: 15, page: 1 },
        });
        const existing = new Set((detail.value?.docs || []).map(d => d.id));
        bindHits.value = (data.items || []).filter(d => !existing.has(d.id));
      } catch (e) {
        ElMessage.error(e.message || '检索失败');
      } finally {
        bindLoading.value = false;
      }
    }

    function openBindDialog() {
      bindQ.value = detail.value?.name || '';
      bindOpen.value = true;
      searchBindDocs();
    }

    function openSynthesize() {
      synResult.value = null;
      synInstruction.value = '';
      synOpen.value = true;
    }

    async function runSynthesize() {
      if (!detail.value) return;
      synLoading.value = true;
      try {
        synResult.value = await props.api(`${base}/${detail.value.id}/synthesize`, {
          method: 'POST',
          json: { library_id: props.libraryId, instruction: synInstruction.value.trim() },
        });
      } catch (e) {
        ElMessage.error(e.message || 'AI 合成失败');
      } finally {
        synLoading.value = false;
      }
    }

    async function applySynthesized(mode) {
      if (!synResult.value?.draft_prd) return;
      if (mode === 'replace') {
        if (form.current_prd && form.current_prd !== detail.value.current_prd) {
          try {
            await ElMessageBox.confirm('要用 AI 初稿替换尚未保存的正文吗？', '替换当前正文',
              {type:'warning',confirmButtonText:'确认替换',cancelButtonText:'取消'});
          } catch {return;}
        }
        form.current_prd = synResult.value.draft_prd;
      } else {
        form.current_prd = (form.current_prd ? form.current_prd + '\n\n---\n\n' : '') + synResult.value.draft_prd;
      }
      synOpen.value = false;
      tab.value = 'prd';
      ElMessage.success('已填入现行 PRD 编辑器，请核对后点击「保存现行口径」');
    }

    function openPromote() {
      if (!detail.value || !canPromote.value) return;
      Object.assign(promoteForm, {
        // 打开弹窗时记录管理员看到的版本，提交时沿用它，避免给期间发布的新版误授权。
        expected_source_revision: publication.value ? detail.value.promoted_source?.revision : undefined,
        folder: publication.value ? detail.value.promoted_source?.folder || '功能点PRD'
          : [detail.value.product, detail.value.module_name].filter(Boolean).join(' / ') || '功能点PRD',
        version: publication.value ? '' : form.version || '',
        domain: '',
        allow_ai: true,
        allow_product: !publication.value,
        team_confirmed: false,
      });
      promoteOpen.value = true;
    }

    async function runPromote() {
      if (!detail.value || !canPromote.value || dirty.value || uploading.value || saving.value || conflicted.value) return;
      promoting.value = true;
      try {
        const res = await props.api(`${base}/${detail.value.id}/promote`, {
          method: 'POST',
          json: { library_id: props.libraryId, ...promoteForm, ...expected() },
        });
        detail.value = res.feature;
        form.status = res.feature.status;
        promoteOpen.value = false;
        ElMessage.success(publication.value ? `已恢复评审版 R${publication.value.revision_id} 的授权`
          : `已同步至 AI 知识库（#${res.source.id} · ${res.source.parts} 段）`);
        emit('promoted', res.source);
        emit('changed');
      } catch (e) {
        if (e.status===409) {
          conflicted.value=true;
          promoteOpen.value=false;
          tab.value='prd';
        }
        ElMessage.error(e.message || '同步失败');
      } finally {
        promoting.value = false;
      }
    }

    async function openScopePrd() {
      if (!props.scope?.product) return;
      extracting.value = true;
      try {
        const res = await props.api(`${base}/ensure-scope`, {
          method: 'POST',
          json: {
            library_id: props.libraryId,
            product: props.scope.product,
            module_name: props.scope.module_name || '',
          },
        });
        emit('changed');
        emit('select-feature', res.id);
      } catch (e) {
        ElMessage.error(e.message || '打开现行 PRD 工作区失败');
      } finally {
        extracting.value = false;
      }
    }

    watch(() => [props.featureId, props.scope, props.libraryId], () => {
      if (props.featureId) {
        tab.value = 'prd';
        loadDetail();
      } else if (props.scope) {
        detail.value = null;
        loadScopeList();
      }
    }, { immediate: true });

    return {
      precheckOpen, precheckRequest, openPrecheck,
      statusMeta, docStatusMeta, loading, extracting, scopeList, detail, tab, uploading, dirty, conflicted, discard, saving, form,
      applyTemplate, applyingTemplate, fmtTime, saveFeature, removeFeature, bindDocIds, unbindDoc, openScopePrd,
      bindOpen, bindQ, bindLoading, bindHits, openBindDialog, searchBindDocs,
      synOpen, synLoading, synInstruction, synResult, openSynthesize, runSynthesize, applySynthesized,
      publication, canRestore, canPromote, promoteOpen, promoting, promoteForm, openPromote, runPromote, loadDetail,
    };
  },
  template: `
    <section class="fw-panel" :class="{'fw-panel-compact': !featureId && scope}" v-loading="loading" aria-label="产品与模块现行 PRD 澄清工作区">
      <!-- 视图 A：选定产品 / 模块时的紧凑顶部条（下方直接展示该范围全部历史文档） -->
      <template v-if="!featureId && scope">
        <header class="fw-scope-bar">
          <div>
            <div class="fw-crumb">
              <el-button link type="primary" @click="$emit('back')">← 返回全部知识</el-button>
              <span>/ {{ scope.product }}<template v-if="scope.module_name"> / {{ scope.module_name }}</template></span>
            </div>
            <div class="fw-title-row">
              <h2>{{ scope.module_name || scope.product }}</h2>
              <el-tag v-if="scopeList.some(f => f.promoted_source_id)" size="small" type="success" effect="plain">有知识库同步记录</el-tag>
              <el-tag v-else-if="scopeList.some(f => f.has_prd)" size="small" type="warning" effect="plain">已沉淀现行 PRD 草稿</el-tag>
              <span class="ek-muted">下方已自动筛选出该{{ scope.module_name ? '模块' : '产品' }}关联的全部历史文档</span>
            </div>
          </div>
          <div class="fw-actions">
            <el-button type="primary" @click="$emit('create-feature', scope)">＋ 新建 PRD</el-button>
            <el-button type="primary" plain :loading="extracting" @click="openScopePrd">
              {{ scopeList.length ? '查看 / 编辑现行 PRD' : '维护 / AI 合成现行 PRD' }}
            </el-button>
          </div>
        </header>
      </template>

      <!-- 视图 B：产品 / 模块四维 PRD 澄清工作区 -->
      <template v-else-if="detail">
        <header class="fw-head">
          <div>
            <div class="fw-crumb">
              <el-button link type="primary" @click="$emit('back')">{{ detail.is_file ? '← 返回文档列表' : '← 返回归档检索' }}</el-button>
              <span>/ {{ detail.product }}<template v-if="detail.module_name"> / {{ detail.module_name }}</template></span>
            </div>
            <div class="fw-title-row">
              <h2>{{ detail.name }}</h2>
              <el-tag :type="statusMeta[detail.status]?.tag || 'info'">{{ statusMeta[detail.status]?.label }}</el-tag>
              <el-tag v-if="detail.version" effect="plain">{{ detail.version }}</el-tag>
              <el-tag v-if="detail.project" type="warning" effect="plain">{{ detail.project }}</el-tag>
              <prd-publication v-if="publication" :status="publication.status" :revision="publication.revision_id"/>
              <el-tag v-else-if="detail.promoted_source" :type="dirty || detail.promoted_source.content_current === false ? 'warning':'success'" effect="plain">{{ dirty || detail.promoted_source.content_current === false ? 'AI 知识库待更新' : '已同步 AI 知识库' }} · R{{ detail.promoted_source.revision }}</el-tag>
            </div>
            <div v-if="publication" class="ek-muted">
              {{ fmtTime(publication.published_at) }} 评审发布。保存草稿不影响已发布版本，新版需重新提交产品评审。
              <template v-if="form.status==='deprecated'">{{ detail.status==='deprecated' ? '已废弃，小卡不能引用。' : '保存为已废弃后，将撤回知识库引用。' }}</template>
              <template v-else-if="canRestore">小卡暂时不能引用。{{ canPromote ? '可恢复评审版授权。' : '请联系管理员恢复授权。' }}</template>
            </div>
          </div>
          <div class="fw-actions">
            <el-button :disabled="uploading || saving" @click="$emit('create-feature', {product: form.product, module_name: form.module_name, project: form.project})">＋ 新建 PRD</el-button>
            <el-button type="primary" plain v-if="!authorOnly" @click="openSynthesize" :disabled="uploading || !detail.docs.length">AI 合成现行 PRD</el-button>
            <el-button type="primary" plain :disabled="loading || uploading || saving || applyingTemplate" @click="openPrecheck">AI 预检</el-button>
            <el-button type="primary" :loading="saving" :disabled="uploading || conflicted" @click="saveFeature">{{ detail.is_file ? '保存 PRD' : '保存现行口径' }}</el-button>
            <el-button v-if="canPromote" type="success" plain :disabled="dirty||uploading||saving||conflicted" :title="dirty?'请先保存文档':''" @click="openPromote">
              {{ canRestore ? '恢复评审版授权' : detail.promoted_source ? '重新同步 AI 知识库' : '同步至 AI 知识库' }}
            </el-button>
            <el-button v-if="!authorOnly && !publication" link type="danger" @click="removeFeature">删除</el-button>
          </div>
        </header>

        <el-dialog v-model="precheckOpen" title="PRD 预检" class="prd-check-dialog" width="min(94vw, 660px)"
          append-to-body destroy-on-close :close-on-click-modal="false">
          <prd-precheck v-if="precheckOpen" :api="api" :path="'/api/enterprise/features/'+detail.id+'/precheck'"
            :request="precheckRequest" @reload="precheckOpen=false; loadDetail()">
            <p>{{ [detail.name,detail.version,fmtTime(detail.updated_at)+' 保存'].filter(Boolean).join(' · ') }}</p>
          </prd-precheck>
          <template #footer><el-button @click="precheckOpen=false">返回编辑</el-button></template>
        </el-dialog>
        <el-tabs v-model="tab" class="fw-tabs">
          <el-tab-pane :label="detail.is_file ? 'PRD 正文' : '现行 PRD 口径'" name="prd">
            <div class="fw-meta-bar">
              <el-input v-model="form.name" :placeholder="detail.is_file ? '文档标题' : '功能点名称'" size="small"/>
              <el-input v-model="form.product" placeholder="所属产品" size="small"/>
              <el-input v-model="form.module_name" placeholder="所属模块" size="small"/>
              <el-input v-model="form.project" placeholder="客户项目（留空为标准）" size="small"/>
              <el-input v-model="form.version" placeholder="当前版本（如 V2.5）" size="small"/>
              <el-select v-if="!authorOnly" v-model="form.status" size="small">
                <el-option v-for="(m, k) in statusMeta" :key="k" :value="k" :label="m.label"/>
              </el-select>
            </div>
            <el-input v-model="form.summary" placeholder="一句话概述该功能点的核心职责与适用边界" size="small" style="margin-bottom:10px"/>
            <div v-if="conflicted" class="pd-error" role="alert">其他人已更新此 PRD。请先复制本地修改，再加载最新版本合并。
              <el-button type="primary" link @click="discard">重新加载</el-button>
            </div>
            <prd-editor v-model="form.current_prd" :api="api" :feature="detail.id" :title="form.name" :is-file="detail.is_file"
              :library="libraryId" :dirty="dirty" :saving="saving||conflicted" @busy="uploading=$event" @save="saveFeature($event)">
              <template #revision="{revision}">
                <prd-publication :status="revision.publication_status"/>
              </template>
              <template #templates>
                <prd-templates :api="api" :can-manage="canManage" :disabled="applyingTemplate||uploading||saving||conflicted"
                  @apply="applyTemplate"></prd-templates>
              </template>
            </prd-editor>
            <div class="pd-notice" v-if="dirty">
              修改尚未保存。{{ publication ? '保存后仍需通过产品评审才能更新知识库。' : '保存后可由管理员同步至 AI 知识库。' }}
              <el-button link :disabled="uploading || saving" @click="discard">放弃修改</el-button>
            </div>
            <div style="margin-top:12px">
              <strong style="display:block;margin-bottom:6px;font-size:13px">待澄清问题 / 客户定制例外备注</strong>
              <el-input v-model="form.clarification_notes" type="textarea" :rows="3"
                placeholder="记录尚未拍板的口径冲突、客户特殊配置或已确认的废弃条款说明"/>
            </div>
          </el-tab-pane>

          <el-tab-pane v-if="!authorOnly" :label="'关联文档 (' + detail.docs.length + ')'" name="docs">
            <div class="fw-tab-bar">
              <span class="ek-muted">挂载在该功能点下的历史/增量语雀与飞书文档（按真实时间倒序），作为合成与核验现行 PRD 的依据。</span>
              <el-button size="small" type="primary" plain @click="openBindDialog">＋ 从归档库关联文档</el-button>
            </div>
            <el-empty v-if="!detail.docs.length" description="尚未关联文档，可从下方智能推荐一键挂接或去归档库检索"/>
            <article v-for="doc in detail.docs" :key="doc.id" class="fw-doc-row">
              <div class="fw-doc-top">
                <el-tag size="small" :type="docStatusMeta[doc.status]?.tag || 'info'">{{ doc.status_label }}</el-tag>
                <button type="button" class="ak-doc-title" @click="$emit('open-doc', doc.id)">{{ doc.title }}</button>
                <el-tag v-if="doc.has_image_notes" size="small" type="success" effect="plain">已解析图片</el-tag>
                <span class="spacer"></span>
                <span class="ak-time">更新：{{ fmtTime(doc.doc_updated_at) }}</span>
              </div>
              <div v-if="doc.deprecation_note" class="ak-note-callout"><strong>废弃批注：</strong>{{ doc.deprecation_note }}</div>
              <p class="ek-muted">{{ doc.repo }} · {{ doc.doc_type }} · {{ doc.char_count }} 字</p>
              <div class="fw-doc-ops">
                <el-button link size="small" type="primary" @click="$emit('open-doc', doc.id)">查看图文全文 / 纯化</el-button>
                <a v-if="doc.url" :href="doc.url" target="_blank" rel="noreferrer" class="el-link el-link--primary" style="font-size:12px">打开原链接 ↗</a>
                <el-button link size="small" type="danger" @click="unbindDoc(doc.id)">解除关联</el-button>
              </div>
            </article>

            <section v-if="detail.suggested_docs?.length" class="fw-suggest">
              <h4>智能推荐候选文档（按功能点/模块自动匹配，一键挂接）</h4>
              <div v-for="s in detail.suggested_docs" :key="s.id" class="fw-sug-row">
                <div>
                  <button type="button" class="ak-doc-title" style="font-size:13px" @click="$emit('open-doc', s.id)">{{ s.title }}</button>
                  <div class="ek-muted">{{ s.repo }} · {{ s.doc_type }} · 更新 {{ fmtTime(s.doc_updated_at).slice(0, 10) }}</div>
                </div>
                <el-button size="small" plain type="primary" @click="bindDocIds([s.id])">＋ 关联</el-button>
              </div>
            </section>
          </el-tab-pane>

          <el-tab-pane v-if="!authorOnly" :label="'关联禅道需求 (' + detail.stories.length + ')'" name="stories">
            <p class="ek-muted">按已保存的 Figma 快照、关联文档及标题匹配禅道需求。同一设计节点仅供核对，不能确认需求已评审。</p>
            <el-empty v-if="!detail.stories.length" description="暂未匹配到关联禅道需求"/>
            <div v-for="s in detail.stories" :key="s.external" class="fw-list-row">
              <div>
                <el-tag size="small" effect="plain">{{ s.kind }}</el-tag>
                <el-tag v-if="s.source==='figma'" type="success" size="small" style="margin-left:6px">同一设计节点</el-tag>
                <a v-if="s.url" :href="s.url" target="_blank" rel="noreferrer" style="margin-left:6px;font-weight:600">#{{ s.external }} {{ s.title }} ↗</a>
                <b v-else style="margin-left:6px">#{{ s.external }} {{ s.title }}</b>
              </div>
              <span class="ek-muted">{{ [s.project, s.product, s.status, s.opened_date?.slice(0,10)].filter(Boolean).join(' · ') }}</span>
            </div>
          </el-tab-pane>

          <el-tab-pane v-if="!authorOnly" :label="'关联测试用例 (' + detail.cases.length + ')'" name="cases">
            <p class="ek-muted">自动关联用例库中同产品/模块或标题匹配的有效测试用例，点击可直接打开编辑。</p>
            <el-empty v-if="!detail.cases.length" description="暂未匹配到关联测试用例"/>
            <div v-for="c in detail.cases" :key="c.id" class="fw-list-row">
              <div>
                <el-tag size="small" type="info">P{{ c.priority }}</el-tag>
                <el-button link type="primary" style="margin-left:6px" @click="$emit('open-case', c.id)">#{{ c.id }} {{ c.title }}</el-button>
              </div>
              <span class="ek-muted">{{ [c.product, c.module_name, c.requirement_ids].filter(Boolean).join(' · ') }}</span>
            </div>
          </el-tab-pane>
        </el-tabs>
      </template>

      <el-button v-else-if="featureId && !loading" link type="primary" @click="$emit('back')">← 返回文档列表</el-button>

      <!-- 从归档库搜索关联文档弹窗 -->
      <el-dialog v-model="bindOpen" title="从历史归档库关联文档" width="min(94vw, 680px)" append-to-body>
        <div class="ak-search-row" style="margin-bottom:10px">
          <el-input v-model="bindQ" placeholder="输入关键词搜索语雀 / 飞书历史文档" clearable @keydown.enter="searchBindDocs"/>
          <el-button type="primary" :loading="bindLoading" @click="searchBindDocs">搜索</el-button>
        </div>
        <div v-loading="bindLoading" style="max-height:420px;overflow:auto">
          <el-empty v-if="!bindLoading && !bindHits.length" description="没有找到新的可关联文档"/>
          <div v-for="d in bindHits" :key="d.id" class="fw-sug-row">
            <div>
              <b>{{ d.title }}</b>
              <div class="ek-muted">{{ d.repo }} · {{ d.doc_type }} · 更新 {{ fmtTime(d.doc_updated_at).slice(0, 10) }}</div>
            </div>
            <el-button size="small" type="primary" plain @click="bindDocIds([d.id]).then(searchBindDocs)">关联</el-button>
          </div>
        </div>
      </el-dialog>

      <!-- AI 合成现行 PRD 弹窗 -->
      <el-dialog v-model="synOpen" title="AI 基于关联文档合成现行 PRD 初稿" width="min(94vw, 760px)" append-to-body>
        <p class="ek-muted" style="margin-top:0">系统将按真实修改时间从早到晚读取本功能点关联的未废弃文档，自动注入「部分废弃批注」与「图片/流程图解析补充」，合成当前态 PRD 初稿（不会自动覆盖，确认采纳后才填入编辑器）。</p>
        <el-input v-model="synInstruction" type="textarea" :rows="2" placeholder="可选：补充重点关注项（如：重点理清西九定制与标准版的差异）" style="margin-bottom:10px"/>
        <el-button type="primary" :loading="synLoading" @click="runSynthesize">开始合成初稿</el-button>
        <template v-if="synResult">
          <el-alert v-for="(w, i) in synResult.warnings" :key="i" type="warning" :title="w" :closable="false" style="margin-top:8px"/>
          <ai-receipt :result="synResult" :archives="synResult.docs"></ai-receipt>
          <pre class="fw-syn-out">{{ synResult.draft_prd }}</pre>
        </template>
        <template #footer v-if="synResult">
          <el-button @click="synOpen=false">关闭</el-button>
          <el-button @click="applySynthesized('append')">追加到正文末尾</el-button>
          <el-button type="primary" @click="applySynthesized('replace')">采纳替换当前正文</el-button>
        </template>
      </el-dialog>

      <!-- 同步至 AI 知识库弹窗（仅管理员） -->
      <el-dialog v-model="promoteOpen" :title="publication ? '恢复评审版授权' : '同步现行 PRD 至 AI 知识库'" width="min(94vw, 540px)" append-to-body>
        <p v-if="publication">仅恢复已通过产品评审的 R{{ publication.revision_id }}，不包含编辑区的草稿。恢复后，小卡可将相关片段提交给所选模型。</p>
        <p v-else class="ek-muted" style="margin-top:0">同步后该现行 PRD 口径将切块进入 BGE 向量库，供小卡自动查证与产品知识问答引用，并标记为「现行有效」。</p>
        <el-form label-position="top">
          <el-form-item v-if="!publication" label="AI 知识库目录" required><el-input v-model="promoteForm.folder" maxlength="128"/></el-form-item>
          <div v-if="!publication" class="ek-fields ek-meta">
            <el-form-item label="版本"><el-input v-model="promoteForm.version" maxlength="64" placeholder="如 V2.5"/></el-form-item>
            <el-form-item label="业务领域"><el-input v-model="promoteForm.domain" maxlength="128" placeholder="选填"/></el-form-item>
          </div>
          <div class="ek-permissions">
            <el-checkbox v-model="promoteForm.team_confirmed">{{ publication ? '确认恢复团队共享并允许小卡引用该评审版' : '确认该现行 PRD 口径已核验无误，允许进入团队 AI 知识库' }}</el-checkbox>
            <el-checkbox v-if="!publication" v-model="promoteForm.allow_ai">允许小卡在需求分析与查证时自动召回引用</el-checkbox>
            <el-checkbox v-model="promoteForm.allow_product" :disabled="!promoteForm.allow_ai">同时允许产品知识助手引用</el-checkbox>
          </div>
        </el-form>
        <template #footer>
          <el-button @click="promoteOpen=false">取消</el-button>
          <el-button type="primary" :loading="promoting" :disabled="!promoteForm.team_confirmed || !promoteForm.folder.trim()" @click="runPromote">{{ publication ? '确认恢复授权' : '确认进入 AI 知识库' }}</el-button>
        </template>
      </el-dialog>
    </section>
  `,
};

window.PrdFiles = {
  components: {PrdTemplates: window.PrdTemplates},
  props: {
    canManage: Boolean,
    api: { type: Function, required: true }, libraryId: Number, product: String, moduleName: String,
    query: String, authorOnly: Boolean, inScope: Boolean,
  },
  emits: ['create', 'edit', 'loaded'],
  setup(props, { emit }) {
    const files = Vue.ref([]);
    const error = Vue.ref('');
    Vue.watch(() => props.libraryId, async (id, _, cleanup) => {
      let active = true;
      cleanup(() => { active = false; });
      files.value = [];
      emit('loaded', []);
      error.value = '';
      try {
        const data = await props.api('/api/enterprise/features/files?library_id=' + id);
        if (!active) return;
        files.value = data.items || [];
        emit('loaded', files.value);
      } catch (e) {
        if (active) error.value = e.message || '文档列表加载失败';
      }
    }, { immediate: true });
    const filtered = Vue.computed(() => {
      const words = (props.query || '').trim().toLowerCase().split(/\s+/);
      return files.value.filter(f => (!props.product || f.product === props.product)
        && (!props.moduleName || f.module_name === props.moduleName)
        && words.every(w => [f.name, f.product, f.module_name].join(' ').toLowerCase().includes(w)));
    });
    return { filtered, error };
  },
  template: `
    <section v-if="!inScope || filtered.length || error" class="prd-files" aria-label="PRD 文档">
      <header>
        <strong>PRD 文档</strong>
        <prd-templates v-if="canManage" :api="api" can-manage manage-only></prd-templates>
        <span class="ek-muted" v-if="authorOnly">仅显示本人创建的文档，测试团队可查看和编辑。</span>
        <span class="ek-muted" v-else>{{ filtered.length }} 篇 · 独立保存，不替换目录现行 PRD</span>
        <el-button v-if="!inScope" type="primary" size="small"
          @click="$emit('create', {product, module_name:moduleName})">＋ 新建 PRD</el-button>
      </header>
      <span v-if="error" role="alert">{{ error }}</span>
      <div v-if="filtered.length" class="prd-file-list">
        <button type="button" v-for="file in filtered" :key="file.id" @click="$emit('edit',file.id)">
          <strong>{{ file.name }}</strong>
          <span>{{ [file.product,file.module_name].filter(Boolean).join(' / ') }}</span>
          <span>{{ file.archive_id ? '归档副本' : '' }}</span>
          <b>编辑</b>
        </button>
      </div>
    </section>
  `,
};
