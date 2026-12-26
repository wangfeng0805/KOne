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
  props: {
    api: { type: Function, required: true },
    libraryId: { type: Number, default: 1 },
    canManage: { type: Boolean, default: false },
    featureId: { type: Number, default: null },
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
    const tab = ref('prd');
    const previewMode = ref(false);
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

    const renderedPrd = computed(() => {
      if (window.renderArchiveMarkdown) {
        return window.renderArchiveMarkdown(form.current_prd || '（暂无现行 PRD 口径，可在右侧编辑或点击「AI 从关联文档合成现行口径」）', 0, props.token);
      }
      return form.current_prd || '';
    });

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

    async function loadDetail() {
      if (!props.featureId) {
        detail.value = null;
        return;
      }
      loading.value = true;
      try {
        const data = await props.api(`${base}/${props.featureId}?library_id=${props.libraryId}`);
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
      } catch (e) {
        ElMessage.error(e.message || '加载功能点详情失败');
      } finally {
        loading.value = false;
      }
    }

    async function saveFeature() {
      if (!detail.value) return;
      if (!form.name.trim() || !form.product.trim()) {
        ElMessage.warning('请填写产品和功能点名称');
        return;
      }
      saving.value = true;
      try {
        const updated = await props.api(`${base}/${detail.value.id}`, {
          method: 'PUT',
          json: { library_id: props.libraryId, ...form },
        });
        detail.value = updated;
        ElMessage.success('功能点现行 PRD 已保存');
        emit('changed');
      } catch (e) {
        ElMessage.error(e.message || '保存失败');
      } finally {
        saving.value = false;
      }
    }

    async function removeFeature() {
      if (!detail.value) return;
      try {
        await ElMessageBox.confirm(`确认删除功能点「${detail.value.name}」？（不会删除已关联的底层历史文档）`, '删除确认', { type: 'warning' });
      } catch { return; }
      try {
        await props.api(`${base}/${detail.value.id}?library_id=${props.libraryId}`, { method: 'DELETE' });
        ElMessage.success('功能点已删除');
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
          json: { library_id: props.libraryId, doc_ids: docIds, relation: 'reference' },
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
        detail.value = await props.api(`${base}/${detail.value.id}/docs/${docId}?library_id=${props.libraryId}`, { method: 'DELETE' });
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

    function applySynthesized(mode) {
      if (!synResult.value?.draft_prd) return;
      if (mode === 'replace') {
        form.current_prd = synResult.value.draft_prd;
      } else {
        form.current_prd = (form.current_prd ? form.current_prd + '\n\n---\n\n' : '') + synResult.value.draft_prd;
      }
      synOpen.value = false;
      tab.value = 'prd';
      ElMessage.success('已填入现行 PRD 编辑器，请核对后点击「保存现行口径」');
    }

    function openPromote() {
      if (!detail.value) return;
      Object.assign(promoteForm, {
        folder: [detail.value.product, detail.value.module_name].filter(Boolean).join(' / ') || '功能点PRD',
        version: form.version || '',
        domain: '',
        allow_ai: true,
        allow_product: true,
        team_confirmed: false,
      });
      promoteOpen.value = true;
    }

    async function runPromote() {
      if (!detail.value) return;
      promoting.value = true;
      try {
        const res = await props.api(`${base}/${detail.value.id}/promote`, {
          method: 'POST',
          json: { library_id: props.libraryId, ...promoteForm },
        });
        detail.value = res.feature;
        form.status = res.feature.status;
        promoteOpen.value = false;
        ElMessage.success(`已同步至 AI 知识库（#${res.source.id} · ${res.source.parts} 段）`);
        emit('promoted', res.source);
        emit('changed');
      } catch (e) {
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
      statusMeta, docStatusMeta, loading, extracting, scopeList, detail, tab, previewMode, saving, form,
      renderedPrd, fmtTime, saveFeature, removeFeature, bindDocIds, unbindDoc, openScopePrd,
      bindOpen, bindQ, bindLoading, bindHits, openBindDialog, searchBindDocs,
      synOpen, synLoading, synInstruction, synResult, openSynthesize, runSynthesize, applySynthesized,
      promoteOpen, promoting, promoteForm, openPromote, runPromote, loadDetail,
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
              <el-tag v-if="scopeList.some(f => f.promoted_source_id)" size="small" type="success" effect="plain">已同步 AI 知识库</el-tag>
              <el-tag v-else-if="scopeList.some(f => f.has_prd)" size="small" type="warning" effect="plain">已沉淀现行 PRD 草稿</el-tag>
              <span class="ek-muted">下方已自动筛选出该{{ scope.module_name ? '模块' : '产品' }}关联的全部历史文档</span>
            </div>
          </div>
          <div class="fw-actions">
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
              <el-button link type="primary" @click="$emit('back')">← 返回归档检索</el-button>
              <span>/ {{ detail.product }}<template v-if="detail.module_name"> / {{ detail.module_name }}</template></span>
            </div>
            <div class="fw-title-row">
              <h2>{{ detail.name }}</h2>
              <el-tag :type="statusMeta[detail.status]?.tag || 'info'">{{ statusMeta[detail.status]?.label }}</el-tag>
              <el-tag v-if="detail.version" effect="plain">{{ detail.version }}</el-tag>
              <el-tag v-if="detail.project" type="warning" effect="plain">{{ detail.project }}</el-tag>
              <el-tag v-if="detail.promoted_source" type="success" effect="plain">已同步 AI 知识库 #{{ detail.promoted_source.id }} R{{ detail.promoted_source.revision }}</el-tag>
            </div>
          </div>
          <div class="fw-actions">
            <el-button type="primary" plain @click="openSynthesize" :disabled="!detail.docs.length">AI 合成现行 PRD</el-button>
            <el-button type="primary" :loading="saving" @click="saveFeature">保存现行口径</el-button>
            <el-button v-if="canManage && form.status!=='deprecated'" type="success" plain @click="openPromote">
              {{ detail.promoted_source ? '重新同步 AI 知识库' : '同步至 AI 知识库' }}
            </el-button>
            <el-button link type="danger" @click="removeFeature">删除</el-button>
          </div>
        </header>

        <el-tabs v-model="tab" class="fw-tabs">
          <el-tab-pane label="现行 PRD 口径" name="prd">
            <div class="fw-meta-bar">
              <el-input v-model="form.name" placeholder="功能点名称" size="small"/>
              <el-input v-model="form.product" placeholder="所属产品" size="small"/>
              <el-input v-model="form.module_name" placeholder="所属模块" size="small"/>
              <el-input v-model="form.project" placeholder="客户项目（留空为标准）" size="small"/>
              <el-input v-model="form.version" placeholder="当前版本（如 V2.5）" size="small"/>
              <el-select v-model="form.status" size="small">
                <el-option v-for="(m, k) in statusMeta" :key="k" :value="k" :label="m.label"/>
              </el-select>
            </div>
            <el-input v-model="form.summary" placeholder="一句话概述该功能点的核心职责与适用边界" size="small" style="margin-bottom:10px"/>
            <div class="fw-editor-bar">
              <strong>当前态现行 PRD 正文（Markdown）</strong>
              <el-radio-group v-model="previewMode" size="small">
                <el-radio-button :value="false">编辑</el-radio-button>
                <el-radio-button :value="true">预览</el-radio-button>
              </el-radio-group>
            </div>
            <div v-if="previewMode" class="ak-md-view" v-html="renderedPrd"></div>
            <el-input v-else v-model="form.current_prd" type="textarea" :rows="14"
              placeholder="编写或点右上角「AI 合成现行 PRD」自动基于下方关联文档生成当前态规则初稿…"/>
            <div style="margin-top:12px">
              <strong style="display:block;margin-bottom:6px;font-size:13px">待澄清问题 / 客户定制例外备注</strong>
              <el-input v-model="form.clarification_notes" type="textarea" :rows="3"
                placeholder="记录尚未拍板的口径冲突、客户特殊配置或已确认的废弃条款说明"/>
            </div>
          </el-tab-pane>

          <el-tab-pane :label="'关联文档 (' + detail.docs.length + ')'" name="docs">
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

          <el-tab-pane :label="'关联禅道需求 (' + detail.stories.length + ')'" name="stories">
            <p class="ek-muted">自动汇总来自关联文档挂接及标题匹配的 2025/2026 禅道需求（SR / UR）。</p>
            <el-empty v-if="!detail.stories.length" description="暂未匹配到关联禅道需求"/>
            <div v-for="s in detail.stories" :key="s.external" class="fw-list-row">
              <div>
                <el-tag size="small" effect="plain">{{ s.kind }}</el-tag>
                <a v-if="s.url" :href="s.url" target="_blank" rel="noreferrer" style="margin-left:6px;font-weight:600">#{{ s.external }} {{ s.title }} ↗</a>
                <b v-else style="margin-left:6px">#{{ s.external }} {{ s.title }}</b>
              </div>
              <span class="ek-muted">{{ [s.project, s.product, s.status, s.opened_date?.slice(0,10)].filter(Boolean).join(' · ') }}</span>
            </div>
          </el-tab-pane>

          <el-tab-pane :label="'关联测试用例 (' + detail.cases.length + ')'" name="cases">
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
          <pre class="fw-syn-out">{{ synResult.draft_prd }}</pre>
        </template>
        <template #footer v-if="synResult">
          <el-button @click="synOpen=false">关闭</el-button>
          <el-button @click="applySynthesized('append')">追加到正文末尾</el-button>
          <el-button type="primary" @click="applySynthesized('replace')">采纳替换当前正文</el-button>
        </template>
      </el-dialog>

      <!-- 同步至 AI 知识库弹窗（仅管理员） -->
      <el-dialog v-model="promoteOpen" title="同步现行 PRD 至 AI 知识库" width="min(94vw, 540px)" append-to-body>
        <p class="ek-muted" style="margin-top:0">同步后该现行 PRD 口径将切块进入 BGE 向量库，供小卡自动查证与产品知识问答引用，并标记为「现行有效」。</p>
        <el-form label-position="top">
          <el-form-item label="AI 知识库目录" required><el-input v-model="promoteForm.folder" maxlength="128"/></el-form-item>
          <div class="ek-fields ek-meta">
            <el-form-item label="版本"><el-input v-model="promoteForm.version" maxlength="64" placeholder="如 V2.5"/></el-form-item>
            <el-form-item label="业务领域"><el-input v-model="promoteForm.domain" maxlength="128" placeholder="选填"/></el-form-item>
          </div>
          <div class="ek-permissions">
            <el-checkbox v-model="promoteForm.team_confirmed">确认该现行 PRD 口径已核验无误，允许进入团队 AI 知识库</el-checkbox>
            <el-checkbox v-model="promoteForm.allow_ai">允许小卡在需求分析与查证时自动召回引用</el-checkbox>
            <el-checkbox v-model="promoteForm.allow_product" :disabled="!promoteForm.allow_ai">同时允许产品知识助手引用</el-checkbox>
          </div>
        </el-form>
        <template #footer>
          <el-button @click="promoteOpen=false">取消</el-button>
          <el-button type="primary" :loading="promoting" :disabled="!promoteForm.team_confirmed || !promoteForm.folder.trim()" @click="runPromote">确认进入 AI 知识库</el-button>
        </template>
      </el-dialog>
    </section>
  `,
};
