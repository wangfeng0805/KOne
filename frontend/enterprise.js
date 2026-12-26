/* AnTank enterprise knowledge. The calling workspace supplies its authenticated API client. */
window.EnterpriseKnowledge = {
  name: 'EnterpriseKnowledge',
  props: {
    api: { type: Function, required: true }, libraryId: { type: Number, default: 1 },
    project: { type: String, default: '' }, product: { type: String, default: '' },
    moduleName: { type: String, default: '' }, query: { type: String, default: '' },
    kind: { type: String, default: 'all' }, searching: Boolean,
  },
  setup(props) {
    const { ref, reactive, computed, watch, onMounted } = Vue;
    const { ElMessage, ElMessageBox } = ElementPlus;
    const base = '/api/enterprise';
    const labels = {product:'产品', module:'模块', project:'项目', version:'版本'};
    const extended = Boolean(window.PlatformPanel);
    if (extended) Object.assign(labels,{domain:'业务领域',knowledge_type:'知识类型'});
    const outcomes = {imported:'已导入', updated:'已更新', unchanged:'无变化', skipped:'已跳过',
      failed:'需重试', revoked:'已撤回', active:'有效'};
    const names = {yuque:'语雀', feishu:'飞书', zentao:'禅道'};
    const directory = reactive({can_manage:false, options:{}, catalog:{}, active:0, items:[]});
    const scope = reactive({product:props.product || '', module:props.moduleName || '', project:props.project, version:''});
    const q = ref(props.query), hits = ref([]), ran = ref(false), busy = ref(false), error = ref('');
    const showFilters = ref(false);
    const activeScopeCount = computed(() => Object.keys(labels).filter(k => Boolean(scope[k])).length);
    const fieldOptions = computed(() => {
      const cat = directory.catalog || {};
      const prodNames = [...new Set([...Object.keys(cat), ...(directory.options?.product || [])])].sort();
      const modNames = scope.product
        ? [...new Set([...(cat[scope.product] || []), ...(directory.options?.module || [])])].sort()
        : [...new Set([...Object.values(cat).flat(), ...(directory.options?.module || [])])].sort();
      return {
        ...(directory.options || {}),
        product: prodNames,
        module: modNames,
      };
    });
    function onScopeChange(key) {
      if (key === 'product' && scope.module) {
        const allowed = directory.catalog?.[scope.product] || [];
        if (scope.product && allowed.length && !allowed.includes(scope.module)) scope.module = '';
      }
      if (q.value.trim()) lookup();
    }
    const open = ref(false), tab = ref('list'), folder = ref(''), history = ref([]), selected = ref(null);
    const form = reactive({folder:'', project:'', product:'', module:'', version:'', urls:'',
      team_confirmed:false, allow_ai:false, domain:'', knowledge_type:'PRD', allow_product:false});
    const syncing = ref(false), progress = ref(''), results = ref([]), regrant = ref(null);
    const isLocalSnapshotUrl = url => /^https:\/\/www\.yuque\.com\/(?:archive\/doc|feature-spec)\//i.test(String(url || ''));
    const canOnlineSync = d => Boolean(d && (d.source === 'yuque' || d.source === 'feishu') && d.url && !isLocalSnapshotUrl(d.url));
    const rowLimit = ref(60);
    const folders = computed(() => [...new Set(directory.items.map(item => item.folder))]);
    const rows = computed(() => directory.items.filter(d => !folder.value || d.folder === folder.value));
    const visibleRows = computed(() => rows.value.slice(0, rowLimit.value));
    const eligible = computed(() => rows.value.filter(d => d.status !== 'revoked' && canOnlineSync(d)));
    const links = computed(() => form.urls.split(/\r?\n/).map(line => line.trim()).filter(Boolean));
    const canSearch = computed(() => Boolean(q.value.trim()) && !busy.value);
    const sourcePath = id => base + '/sources/' + id;
    const time = value => new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z').toLocaleString('zh-CN');
    const post = (url, json) => props.api(url, {method:'POST', json:{library_id:props.libraryId, ...json}});
    function describe(d) {
      return [d.product, d.module, d.project, d.version, d.domain, d.knowledge_type].filter(Boolean).join(' / ') || '通用';
    }
    let ticket = 0;
    function invalidate() {
      ticket++; busy.value = false; ran.value = false; hits.value = []; error.value = '';
    }
    async function reload() {
      const lib = props.libraryId;
      try {
        const state = await props.api(base + '/sources?library_id=' + lib);
        if (lib === props.libraryId) Object.assign(directory, state);
      } catch(e) { error.value = e.message; }
    }
    async function lookup() {
      if (!q.value.trim()) return;
      invalidate();
      const current = ticket;
      busy.value = true;
      try {
        const data = await post(base + '/search', {query:q.value.trim(), ...scope});
        if (ticket === current) { hits.value = data.items; ran.value = true; }
      } catch(e) { if (ticket === current) error.value = e.message; }
      finally { if (ticket === current) busy.value = false; }
    }
    function prepare(doc = null) {
      regrant.value = doc;
      Object.assign(form, {
        folder:doc?.folder || folder.value, project:doc?.project ?? scope.project, product:doc?.product ?? scope.product,
        version:doc?.version ?? scope.version, module:doc?.module || '', urls:doc?.url || '',
        team_confirmed:false, allow_ai:false, allow_product:false, domain:doc?.domain || '', knowledge_type:doc?.knowledge_type || 'PRD',
      });
      tab.value = 'add';
    }
    async function grant(doc) {
      try {
        await ElMessageBox.confirm(doc.allow_product ? '取消后产品助手无法继续引用该文档。' :
          '允许产品助手引用文档，并向配置的对话模型提交相关片段。小卡已有授权保持不变。',
          doc.title || doc.url);
      } catch { return; }
      syncing.value=true;
      try {
        await post(sourcePath(doc.id)+'/product',{revision:doc.revision,expected:doc.allow_product,enabled:!doc.allow_product});
        ElMessage.success('产品助手授权已更新');
      } catch(e) { error.value=e.message; }
      finally { syncing.value=false; await reload(); }
    }
    async function inspect(doc) {
      const path = sourcePath(doc.id) + '/history?library_id=' + props.libraryId;
      try {
        history.value = (await props.api(path)).items;
        selected.value = doc;
        tab.value = 'history';
      } catch(e) { error.value = e.message; }
    }
    async function revoke(doc) {
      try {
        await ElMessageBox.confirm('撤回后，将删除正文及索引，旧引用不能再用于生成。仅保留来源与修订记录。',
          '撤回「' + (doc.title || doc.url) + '」', {confirmButtonText:'撤回资料',cancelButtonText:'取消',type:'warning'});
      } catch { return; }
      syncing.value = true;
      try {
        await post(sourcePath(doc.id) + '/revoke', {revision:doc.revision});
        invalidate();
        ElMessage.success('已撤回文档');
      } catch(e) { error.value = e.message; }
      finally { syncing.value = false; await reload(); }
    }
    async function runSync(existing = null) {
      if (syncing.value) return;
      if (!existing && (!form.team_confirmed || !form.folder.trim() || !links.value.length))
        return ElMessage.warning('请填写目录、链接，并确认团队使用范围');
      const metadata = {folder:form.folder.trim(), product:form.product.trim(), module:form.module.trim(),
        project:form.project.trim(), version:form.version.trim(), allow_ai:form.allow_ai};
      if (extended) Object.assign(metadata,{domain:form.domain.trim(), knowledge_type:form.knowledge_type.trim() || 'PRD',
        allow_product:form.allow_ai && form.allow_product});
      const tasks = existing || (regrant.value ? [regrant.value] : [...links.value]);
      if (!tasks.length) return;
      const scopeLabel = existing ? '沿用各文档原有适用范围与 AI 授权' :
        describe(metadata) + (metadata.allow_ai ? (metadata.allow_product ? '，允许小卡与产品助手引用' : '，仅允许小卡引用') : '，仅供人工查阅');
      try {
        await ElMessageBox.confirm('确认这 ' + tasks.length + ' 份资料仍可向团队共享。' + scopeLabel +
          '。若无法重新读取原文，旧内容将暂停使用。', '确认同步范围',
          {confirmButtonText:'开始同步',cancelButtonText:'取消',closeOnClickModal:false});
      } catch { return; }
      syncing.value = true; results.value = []; tab.value = 'result'; invalidate();
      const lib = props.libraryId;
      const seen = new Set();
      try {
        for (const item of tasks) {
          if (lib !== props.libraryId) break;
          const url = item.url || item;
          progress.value = '正在同步 ' + (results.value.length + 1) + ' / ' + tasks.length;
          if (seen.has(url)) {
            results.value.push({url,result:'skipped',reason:'本批链接重复'});
            continue;
          }
          seen.add(url);
          const body = {team_confirmed:true, ...(!existing ? metadata : {})};
          if (item.id) body.targets = [{id:item.id, revision:item.revision}];
          else body.urls = [item];
          if (!existing && regrant.value) body.reauthorize = true;
          try {
            const response = await post(base + '/read-yuque', body);
            results.value.push(...response.items);
          } catch(e) { results.value.push({url,result:'failed',reason:e.message}); }
        }
      } finally {
        syncing.value = false; progress.value = ''; form.team_confirmed = false;
        await reload();
      }
    }
    function manage() {
      tab.value = syncing.value ? 'result' : 'list';
      if (!directory.items.length && !syncing.value) prepare();
      open.value = true;
    }
    watch(scope, invalidate);
    watch(q, invalidate, {flush:'sync'});
    watch(() => props.project, value => { scope.project = value; });
    watch(() => props.product, value => {
      scope.product = value || '';
      if (q.value.trim()) lookup();
    });
    watch(() => props.moduleName, value => {
      scope.module = value || '';
      if (q.value.trim()) lookup();
    });
    watch(() => props.libraryId, () => {
      invalidate(); open.value = false; folder.value = '';
      Object.assign(directory, {can_manage:false,items:[],active:0,options:{},catalog:{}});
      reload();
    });
    watch(() => props.query, value => { q.value = (value || '').slice(0, 2000); });
    watch(() => props.searching, value => {
      if (!value) return;
      invalidate();
      if (['all','document'].includes(props.kind) && props.query.trim()) {
        q.value = props.query.slice(0,2000); lookup();
      }
    });
    onMounted(reload);
    return {grant, extended, labels, outcomes, names, directory, scope, fieldOptions, onScopeChange, q, hits, ran, busy, error, showFilters, activeScopeCount, open, tab, folder, history,
      selected, form, syncing, progress, results, regrant, folders, rows, visibleRows, rowLimit, eligible, isLocalSnapshotUrl, canOnlineSync, links, canSearch, time,
      describe, reload, lookup, prepare, inspect, revoke, runSync, manage};
  },
  template: `
    <section class="ek-panel" aria-label="AnTank 企业知识服务" @paste.stop>
      <header class="ek-line">
        <strong>AI知识库</strong>
        <span class="ek-muted">小卡与产品问答自动查证 · {{ directory.active }} 份已入库文档<template v-if="!directory.active">（在下方点「进入AI知识库」或产品/模块内点「同步至AI知识库」加入）</template></span>
        <el-tag v-if="ran && hits.length" size="small" type="success">命中 {{ hits.length }} 条</el-tag>
        <span v-else-if="ran && !hits.length" class="ek-muted" role="status">· 无匹配规则</span>
        <span class="spacer"></span>
        <el-button size="small" plain @click="showFilters = !showFilters">
          {{ showFilters ? '收起范围' : (activeScopeCount ? '适用范围 (' + activeScopeCount + ')' : '适用范围') }}
        </el-button>
        <el-button v-if="directory.can_manage" size="small" type="primary" plain @click="manage">
          {{ syncing ? progress : '管理语雀与飞书文档' }}
        </el-button>
      </header>
      <div v-if="showFilters" class="ek-scope-box">
        <div class="ek-fields">
          <el-select v-for="(label,key) in labels" :key="key" v-model="scope[key]" size="small" :aria-label="'资料' + label"
            :placeholder="label + ' · 通用'" clearable filterable @change="onScopeChange(key)">
            <el-option v-for="name in fieldOptions[key]" :key="name" :value="name" :label="name"/>
          </el-select>
        </div>
        <div class="ek-line" style="margin-top:8px">
          <span class="ek-muted">未指定的范围只查通用资料；指定项目或版本后同时查该范围的专用资料。使用上方搜索框检索。</span>
          <span class="spacer"></span>
          <el-button size="small" :loading="busy" :disabled="!canSearch" @click="lookup">按范围重查</el-button>
        </div>
      </div>
      <p v-if="error" class="ek-warning">{{ error }}</p>
      <article v-for="hit in hits" :key="hit.id" class="ek-row">
        <div class="ek-line">
          <el-tag size="small">{{ isLocalSnapshotUrl(hit.url) ? '本地归档' : names[hit.source] }}</el-tag>
          <strong v-if="isLocalSnapshotUrl(hit.url)">{{ hit.title }}</strong>
          <a v-else :href="hit.url" target="_blank" rel="noreferrer">{{ hit.title }} ↗</a>
          <span class="ek-muted">R{{ hit.revision }} · {{ hit.location }}</span>
          <el-tag v-if="!hit.allow_ai" size="small" type="info">仅供人工查阅</el-tag>
        </div>
        <p class="ek-text">{{ hit.text }}</p>
        <small class="ek-muted">{{ hit.folder }} · {{ describe(hit) }} · {{ time(hit.checked_at) }} 同步</small>
      </article>
      <el-drawer v-model="open" title="AI知识库 · 文档管理" class="ek-drawer" append-to-body size="min(740px, 100vw)">
        <div class="ek-body" @paste.stop>
          <div class="ek-line">
            <el-button :type="tab==='list'?'primary':''" :disabled="syncing" @click="tab='list';reload()">文档目录</el-button>
            <el-button :type="tab==='add'?'primary':''" :disabled="syncing" @click="prepare()">导入链接</el-button>
            <el-button v-if="results.length || syncing" :type="tab==='result'?'primary':''" @click="tab='result'">同步结果</el-button>
          </div>
          <template v-if="tab==='list'">
            <div class="ek-line ek-search">
              <el-select v-model="folder" filterable clearable placeholder="全部目录" aria-label="筛选资料目录">
                <el-option v-for="f in folders" :key="f" :label="f" :value="f"/>
              </el-select>
              <el-button :disabled="syncing || !eligible.length" @click="runSync(eligible)">同步所列文档 ({{ eligible.length }})</el-button>
            </div>
            <p class="ek-muted">按目录重读带有真实在线语雀/飞书链接的文档；本地归档无外链文档已自动跳过在线重拉，避免误清空向量。</p>
            <el-empty v-if="!rows.length" description="还没有登记产品文档"/>
            <article class="ek-row" v-for="doc in visibleRows" :key="doc.id">
              <div class="ek-line">
                <el-tag :type="doc.status==='active'?'success':doc.status==='failed'?'warning':'info'" size="small">{{ outcomes[doc.status] }}</el-tag>
                <template v-if="isLocalSnapshotUrl(doc.url)">
                  <strong>{{ doc.title }}</strong>
                  <el-tag size="small" type="info" effect="plain">本地归档</el-tag>
                </template>
                <a v-else :href="doc.url" target="_blank" rel="noreferrer">{{ doc.title || doc.url }} ↗</a>
              </div>
              <p>{{ doc.folder }} · {{ isLocalSnapshotUrl(doc.url) ? '本地归档' : names[doc.source] }} · {{ describe(doc) }} · {{ doc.allow_ai ? (doc.allow_product ? '小卡与产品助手' : '仅小卡') : '仅供人工查阅' }}</p>
              <div class="ek-muted">R{{ doc.revision }} · {{ doc.parts }} 段 · {{ doc.model ? '关键词与向量' : '关键词' }} · {{ time(doc.checked_at) }}</div>
              <p v-if="doc.reason" class="ek-warning">{{ doc.reason }}</p>
              <div class="ek-line">
                <el-button v-if="extended && doc.allow_ai && doc.status==='active'" link :disabled="syncing" @click="grant(doc)">{{doc.allow_product?'取消产品助手授权':'授权产品助手'}}</el-button>
                <el-button link @click="inspect(doc)">同步记录</el-button>
                <template v-if="doc.status!=='revoked'">
                  <el-button v-if="canOnlineSync(doc)" link type="primary" :disabled="syncing" @click="runSync([doc])">{{ doc.status==='failed'?'重试':'重新同步' }}</el-button>
                  <el-button link type="danger" :disabled="syncing" @click="revoke(doc)">撤回</el-button>
                </template>
                <el-button v-else-if="canOnlineSync(doc)" link type="primary" @click="prepare(doc)">重新授权</el-button>
              </div>
            </article>
            <div v-if="rows.length > visibleRows.length" style="text-align:center;margin-top:10px">
              <el-button size="small" @click="rowLimit += 100">加载更多（已显示 {{ visibleRows.length }} / {{ rows.length }} 份）</el-button>
            </div>
          </template>
          <template v-else-if="tab==='add'">
            <p class="ek-muted">仅同步文档正文。语雀使用本人 Chrome 助手，飞书使用已获文档授权的应用。目录用于分批维护已选链接，不会扫描其他页面。</p>
            <el-form label-position="top" @submit.prevent="runSync()">
              <el-form-item label="目录名称" required>
                <el-input v-model="form.folder" maxlength="128" placeholder="如 票务 / 退款规则"/>
              </el-form-item>
              <el-form-item label="语雀或飞书文档详情链接" required>
                <el-input type="textarea" :rows="5" v-model="form.urls" :readonly="!!regrant" placeholder="每行一条 HTTPS 链接，可混合两个来源"/>
              </el-form-item>
              <div class="ek-fields ek-meta">
                <el-form-item v-for="(label,key) in {...labels,module:'业务模块'}" :key="key" :label="label">
                  <el-input v-model="form[key]" maxlength="128" placeholder="留空为通用"/>
                </el-form-item>
              </div>
              <div class="ek-permissions">
                <el-checkbox v-model="form.team_confirmed">确认全部正文可在团队共享库使用，适用范围已核对</el-checkbox>
                <el-checkbox v-model="form.allow_ai">允许小卡引用并向配置的模型提交相关片段</el-checkbox>
                <el-checkbox v-if="extended" v-model="form.allow_product" :disabled="!form.allow_ai">同时允许产品知识助手引用并提交模型</el-checkbox>
                <p class="ek-muted">项目用于筛选，团队成员可自行选择项目。请勿导入受限资料。</p>
              </div>
              <el-button type="primary" :disabled="!links.length || !form.folder.trim() || !form.team_confirmed || syncing"
                native-type="submit">{{ regrant ? '重新授权并同步' : '同步 ' + links.length + ' 份文档' }}</el-button>
            </el-form>
          </template>
          <template v-else-if="tab==='history'">
            <h3>{{ selected.title || selected.url }}</h3>
            <div class="ek-row" v-for="(event,index) in history" :key="index">
              {{ time(event.at) }} · {{ event.actor }} · {{ outcomes[event.result] }} · R{{ event.revision }} · {{ event.parts }} 段
              · {{ event.allow_ai ? '允许 AI 引用' : '仅供人工查阅' }}
            </div>
          </template>
          <template v-else>
            <p role="status">{{ progress || ('已处理 ' + results.length + ' 条文档链接') }}</p>
            <div v-for="(row,i) in results" :key="i" class="ek-row">
              <el-tag :type="row.result==='failed'?'warning':row.result==='skipped'?'info':'success'" size="small">{{ outcomes[row.result] }}</el-tag>
              {{ row.title || row.url }}
              <span v-if="row.parts" class="ek-muted"> · R{{ row.revision }} · {{ row.parts }} 段</span>
              <p v-if="row.reason" class="ek-warning">{{ row.reason }}</p>
            </div>
          </template>
        </div>
      </el-drawer>
    </section>
  `,
};

