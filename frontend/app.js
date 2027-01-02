const { createApp, ref, reactive, computed, watch, nextTick, onMounted } = Vue;
const { ElMessage, ElMessageBox } = ElementPlus;

function splitPath(path) {
  const parts = String(path || '').replace(/^\/+|\/+$/g, '').split('/').filter(Boolean);
  return [parts[0] || '', parts[1] || '', parts[2] || '', parts.slice(3).join('/') || ''];
}

const documentFields = { prd_doc: 'PRD 文档', design_doc: '研发设计文档' };
const workId = /^(?:(?:禅道)?(?:研发)?(?:需求|任务|story|task)(?:[（(](?:story|task)[)）])?\s*(?:id|编号)?\s*[:：=-]?\s*)?#?\s*\d+$/i;

function isWorkReference(item, base) {
  if (item.split(/[,，、;]/).every(v => workId.test(v.trim()))) return true;
  if (!/^https?:\/\//i.test(item)) return false;
  try {
    const url = new URL(item);
    if (!url.hostname.endsWith('.chandao.net') && (!base || url.hostname !== new URL(base).hostname)) return false;
    const page = url.pathname.split('/').pop();
    return /^(?:(?:story|task|projectstory)-(?:view|storyView)|(?:execution|product)-storyView)-\d+(?:-\d+)*(?:\.html)?$/i.test(page)
      || ((!page || page === 'index.php') && /[?&](?:story|task)ID=\d+/i.test(url.search));
  } catch { return false; }
}

function documentLines(value) {
  return (Array.isArray(value) ? value.join('\n') : String(value || '')).replace(/；|\r\n?/g, '\n');
}

function documentList(value, base) {
  const docs = new Set();
  let error = '', duplicates = 0;
  documentLines(value).split('\n').forEach((line, index) => {
    const item = line.trim();
    if (!item) return;
    if (isWorkReference(item, base)) {
      error ||= '第 ' + (index + 1) + ' 行是需求或任务，请移除编号或禅道详情链接';
    } else if (docs.has(item)) duplicates++;
    else docs.add(item);
  });
  const text = [...docs].join('；');
  if ([...text].length > 1024) error ||= '合计不能超过 1024 个字符，请缩短名称或链接';
  return { text, items: [...docs], count: docs.size, duplicates, error };
}

function editorStep(step = {}) {
  // randomUUID requires a secure context, but the team also edits over intranet HTTP.
  const id = step.step_id || Array.from(crypto.getRandomValues(new Uint8Array(16)),
    n => n.toString(16).padStart(2, '0')).join('');
  return {step:'', expected:'', level:0, ...step, step_id:id,
    expected_overrides:(step.expected_overrides || []).map(rule=>({...rule})), attachment_ids:[...(step.attachment_ids || [])]};
}

const emptyCase = (libraryId, modulePath) => {
  const [product, module_name, menu_l1, menu_l2] = splitPath(modulePath);
  return {
    id: null, library_id: libraryId || 1, module_id: null,
    product, module_name, menu_l1, menu_l2,
    title: '', precondition: '', projects: [], environments: [], tags: [],
    steps: [editorStep()],
    case_type: '功能测试', stage: '功能测试阶段', priority: 2,
    keywords: '', version: '', requirement_ids: '', prd_doc: '', design_doc: '', bug_ids: '',
    status: 'active', source: 'manual', attachments: [], attachment_ids: [], note: '',
  };
};

const modelModes = {
  local:  { label: '本地模式', detail: '仅调用工作台服务器上的本地模型，不转云端。不可用时部分功能会降级，长资料建议分段。' },
  hybrid: { label: '混合模式', detail: '按场景使用本地或云端。自动选择时本地失败可转云端，固定本地时不转云端。' },
  cloud:  { label: '云端模式', detail: '使用工作台配置的云端模型。' },
  chatgpt: { label: 'ChatGPT 模式', detail: '按 ChatGPT 模式的场景配置调用云端模型，默认使用 OpenAI。' },
};

const ModelModePicker = {
  props: ['api', 'mode', 'platform', 'preference'],
  emits: ['select'],
  setup(props) {
    const status = ref(null), failed = ref(false);
    const revision = Vue.inject('modelRevision',ref(0));
    let latest = 0;
    watch([revision, () => props.mode], async () => {
      const ticket = ++latest;
      try {
        const result = await props.api('/api/platform/model-modes', {quiet:true, cache:'no-store'});
        if (ticket===latest) { status.value=result; failed.value=false; }
      } catch {
        if (ticket===latest) { status.value=null; failed.value=true; }
      }
    }, {immediate:true});
    return { modelModes, status, failed };
  },
  template: `
      <article class="model-mode-options" aria-label="AI 模式">
        <strong>管理员个人模式</strong>
        <span class="mode-source">{{modelModes[mode].label}} · {{platform==='local'?'平台限定本地':preference?'个人指定':'跟随平台设置'}}</span>
        <small v-if="platform==='local'" class="mode-restriction">平台当前限定本地模式。可清除个人偏好，或在上方切换平台默认。</small>
        <small>仅对当前浏览器中的管理员本人账号生效。其他账号不受影响。</small>
        <div class="model-mode-choices" role="group" aria-label="选择模型模式">
          <button v-for="(item,id) in modelModes" :key="id" type="button" :aria-label="item.label"
              :aria-pressed="id===mode" :disabled="platform==='local'||(id==='chatgpt'&&!status?.chatgpt_configured)" @click="$emit('select',id)">
            <b>{{item.label}}</b><span v-if="id===mode" aria-hidden="true">✓ 已选择</span>
            <small>{{item.detail}}</small>
          </button>
          <button type="button" aria-label="跟随平台设置" :aria-pressed="!preference" @click="$emit('select','')">
            <b>跟随平台设置</b><span v-if="!preference" aria-hidden="true">✓</span>
            <small>恢复平台默认模式，清除当前浏览器的个人选择。</small>
          </button>
        </div>
        <small>选择后从下一次请求开始生效。已提交的任务保持原模式，继续已有任务时，相关资料可能随新请求发往所选模型。</small>
        <div role="status" class="model-mode-status">
          <template v-if="status">
            <div :class="{unavailable:!status.local_available}">{{ status.local_available?'本地可用':'本地不可用' }} · {{ status.local_model || 'Qwen3.8 27B' }}</div>
            <div :class="{unavailable:!status.cloud_configured}">{{ status.cloud_configured?'云端用例生成 · '+status.cloud_model:'云端用例生成未配置密钥' }}</div>
            <div :class="{unavailable:!status.chatgpt_configured}">{{status.chatgpt_configured?'OpenAI 密钥已配置':'OpenAI 密钥未配置，请先在上方「云端密钥」中添加。'}}</div>
          </template>
          <span v-else-if="failed" class="unavailable">暂时无法检查模型状态，请刷新后再选 ChatGPT 模式。</span>
          <span v-else>正在检查模型状态…</span>
        </div>
      </article>`,
};

// Files are local drafts. Numeric IDs are served only to the owner or an administrator.
const RatingGallery = {
  props:{api:Function,jobId:String,images:Array,editable:Boolean,busy:Boolean},
  emits:['remove'],
  setup(props) {
    const urls=reactive(new Map()), failed=reactive(new Set()), requests=new Map();
    const visible=computed(()=>props.images.map(item=>urls.get(item)).filter(Boolean));
    function release(item) {
      requests.get(item)?.abort();
      requests.delete(item);
      if (urls.has(item)) URL.revokeObjectURL(urls.get(item));
      urls.delete(item);
      failed.delete(item);
    }
    async function load(item) {
      const controller=new AbortController();
      requests.set(item,controller);
      try {
        let blob=item;
        if(typeof item==='number') {
          const path='/api/jobs/'+encodeURIComponent(props.jobId)+'/rating/images/'+item;
          const response=await props.api(path,{quiet:true,signal:controller.signal,cache:'no-store'});
          blob=await response.blob();
        }
        if(!controller.signal.aborted) urls.set(item,URL.createObjectURL(blob));
      } catch {
        if(!controller.signal.aborted) failed.add(item);
      }
    }
    watch(()=>props.images,items=>{
      for(const item of requests.keys()) if(!items.includes(item)) release(item);
      for(const item of items) if(!requests.has(item)) load(item);
    },{immediate:true});
    Vue.onBeforeUnmount(()=>{for(const item of requests.keys()) release(item);});
    return {visible,urls,failed};
  },
  template:`
    <div class="rating-gallery">
      <div v-for="(item,i) in images" :key="urls.get(item)||i" class="rating-thumb">
        <el-image v-if="urls.has(item)" fit="cover" :src="urls.get(item)" :alt="'评价图片 '+(i+1)"
                  :preview-src-list="visible" :initial-index="visible.indexOf(urls.get(item))" preview-teleported/>
        <span v-else>{{failed.has(item)?'加载失败':'加载中…'}}</span>
        <button v-if="editable" type="button" :disabled="busy" :aria-label="'移除评价图片 '+(i+1)"
                @click="$emit('remove',item)">×</button>
      </div>
    </div>`
};

const workbenchApp = createApp({
  template: '#tpl',
  provide() {
    return {viewAttachment: id => this.$refs.fileViewer?.open(id)};
  },
  components: {
    ModelModePicker,
    OperationGuide: window.OperationGuide,
    StoryDeskCenter: window.StoryDesk.Center,
    JobProcess: window.JobProcess.Timeline,
    CaseProgress: window.CaseProgress,
    CaseStep: window.JobProcess.Step,
    TaskUsage: window.TaskUsage, MaterialList: window.MaterialList,
    DeskPanel: window.WorkspaceAssistant.DeskPanel,
    CollaborationCenter: window.WorkspaceCollaboration.Center,
    DeliveryHub: window.DeliveryHub,
    CaseStepFiles: window.CaseStepFiles,
    CaseFileImage: window.CaseFileImage,
    CaseFileViewer: window.CaseFileViewer,
    CaseExpectations: window.CaseExpectations,
    ClientExcel: window.ClientExcel,
    DocumentReferences: {
      props: ['modelValue', 'label', 'disabled', 'heading', 'base'],
      emits: ['update:modelValue'],
      computed: {
        lines() { return documentLines(this.modelValue); },
        list() { return documentList(this.modelValue, this.base); },
      },
      template: `
        <div class="doc-references">
          <div v-if="heading" class="doc-heading">
            {{ label }} <span v-if="list.count">{{ list.count }} 份</span>
            <small v-if="list.duplicates">另有 {{ list.duplicates }} 项重复，确认时合并</small>
          </div>
          <el-input type="textarea" :model-value="lines" @update:model-value="$emit('update:modelValue', $event)"
                    :autosize="{ minRows: 2, maxRows: 6 }" resize="vertical" :disabled="disabled"
                    :aria-label="label" placeholder="每行一个文档名称或链接，可粘贴多行" />
          <div v-if="list.error" class="doc-error" role="alert">{{ list.error }}</div>
        </div>`,
    },
    DecisionDocuments: {
      props: ['modelValue', 'label', 'kind', 'uploaded', 'disabled', 'busy', 'base'],
      emits: ['upload', 'remove'],
      computed: {
        uploadedList() { return this.uploaded || []; },
        existing() {
          const uploadedNames = new Set(this.uploadedList.map(f => f.filename));
          return documentList(this.modelValue, this.base).items.filter(name => !uploadedNames.has(name));
        },
        total() { return this.existing.length + this.uploadedList.length; },
      },
      methods: {
        isUrl(text) { return /^https?:\/\//i.test(text); },
        openPicker() {
          if (this.disabled || this.busy || !this.$refs.picker) return;
          this.$refs.picker.value = '';
          this.$refs.picker.click();
        },
        onPick(e) {
          const files = Array.from(e.target.files || []);
          if (files.length) this.$emit('upload', files);
          e.target.value = '';
        },
      },
      template: `
        <div class="doc-upload-box" :aria-label="label">
          <div class="doc-heading">
            {{ label }} <span v-if="total">{{ total }} 份</span>
          </div>
          <div class="dc-doc-list">
            <div v-for="name in existing" :key="'ref-'+name" class="dc-doc-item">
              <span class="dc-doc-name" :title="name">
                <a v-if="isUrl(name)" :href="name" target="_blank" rel="noopener noreferrer">{{ name }}</a>
                <template v-else>{{ name }}</template>
              </span>
              <span class="dc-doc-tag">已关联</span>
            </div>
            <div v-for="item in uploadedList" :key="'up-'+item.id" class="dc-doc-item uploaded">
              <span class="dc-doc-name" :title="item.filename">{{ item.filename }}</span>
              <span class="dc-doc-tag">已上传</span>
              <button v-if="!disabled" type="button" class="dc-doc-rm" :disabled="busy" @click="$emit('remove', item)">移除</button>
            </div>
            <div v-if="!total" class="dc-doc-empty">{{ disabled ? '未附文档' : '暂未上传文档' }}</div>
          </div>
          <div v-if="!disabled" class="dc-doc-actions">
            <input ref="picker" type="file" multiple hidden
                   accept=".docx,.pdf,.md,.txt,.xlsx,.csv,.png,.jpg,.jpeg,.webp" @change="onPick" />
            <button type="button" class="dc-doc-upload" :disabled="busy" @click="openPicker">＋ 上传{{ label }}</button>
          </div>
        </div>`,
    },
    AutoDecisions: {
      props: ['card'],
      template: `
        <details v-if="card.verification" class="auto-decisions">
          <summary>小卡已查证 · 正文图片 {{ card.verification.images }} 张 · 研发任务 {{ card.verification.tasks }} 项</summary>
          <div v-if="card.verification.knowledge">公司知识库匹配到 {{ card.verification.rules }} 条资料、{{ card.verification.code }} 段代码</div>
          <div v-else>本次未使用公司知识库</div>
          <div v-for="fact in card.verified_facts" :key="fact.subject">
            <strong>{{ fact.subject }}</strong>　{{ fact.answer }}<div>{{ fact.basis }}</div>
          </div>
        </details>
        <details v-if="card.auto_decisions?.length" class="auto-decisions">
          <summary>小卡已判断 {{ card.auto_decisions.length }} 项 · 查看依据</summary>
          <div v-for="(item,i) in card.auto_decisions" :key="i">
            <strong>{{ item.subject }}</strong>　{{ item.answer }}
            <div>{{ item.basis }}</div>
          </div>
        </details>`,
    },
    DraftReview: {
      props: ['card', 'busy', 'editing'],
      emits: ['ack'],
      computed: {
        review() { return this.card.self_review; },
        drafts() { return new Map(this.card.items.map(d=>[d.draft_id,d])); },
        rewrites() { return this.review.repairs?.filter(r=>r.kind==='rewrite').length || 0; },
        groups() {
          const issues = this.review.issues || [];
          const groups = this.review.groups || [];
          const indexes = groups.flatMap(g=>g.indexes);
          if (indexes.length===issues.length && new Set(indexes).size===issues.length &&
              indexes.every(i=>Number.isInteger(i) && i>=0 && i<issues.length)) return groups;
          // Fall back to all original prompts on old or incomplete review cards.
          return issues.map((_,i)=>({title:'核对项', indexes:[i]}));
        },
        required() { return this.review.status==='attention' && !this.review.acknowledged; },
      },
      methods: {
        label(id) {
          if (!id) return '全部草稿';
          const d = this.drafts.get(id);
          return [d?.point_ids?.join('、'), d?.title || '相关草稿'].filter(Boolean).join(' · ');
        },
        async locate(id) {
          const draft = this.drafts.get(id);
          if (!draft || this.editing) return;
          draft._open = true;
          await this.$nextTick();
          const nodes = this.$el.parentElement.querySelectorAll(':scope > [data-draft-id]');
          const target = Array.from(nodes).find(el=>el.dataset.draftId===id);
          target?.focus({preventScroll:true});
          target?.scrollIntoView({block:'center'});
        },
      },
      template: `
        <section class="draft-review" :class="{attention:required}" aria-label="小卡用例自检">
          <div class="review-head">
            <strong>小卡自检 · {{ review.status==='passed'?'已通过':review.status==='unavailable'?'基础检查完成':review.acknowledged?'已核对自检问题':'请核对风险' }}</strong>
            <span>已检查 {{review.checked}} 条 · 已修正 {{review.fixed}} 条<template v-if="review.duplicates_removed"> · 合并完全重复 {{review.duplicates_removed}} 条</template></span>
          </div>
          <div v-if="review.status==='unavailable' || review.model_available===false" class="review-fallback">基础检查已完成，模型自检未全部完成，请人工复核。</div>
          <details class="review-log" v-if="review.repair_attempted || review.repairs?.length || review.initial_issues?.length">
            <summary>初检与修正记录<template v-if="review.repair_attempted"> · 尝试重写 {{review.repair_attempted}} 条，复核通过 {{rewrites}} 条</template><template v-if="review.repairs?.length > rewrites"> · 已修正预期 {{review.repairs.length - rewrites}} 条</template></summary>
            <div v-for="(item,i) in review.repairs" :key="i">
              {{item.kind==='rewrite'?'已重写并通过复核':'已修正预期并通过复核'}} ·
              <button class="review-locate" type="button" v-if="!editing && drafts.has(item.draft_id)" @click="locate(item.draft_id)">{{label(item.draft_id)}}</button>
              <span v-else>{{label(item.draft_id)}}</span>
            </div>
            <div v-for="item in review.repair_skipped" :key="item.draft_id">
              保留原稿 · {{label(item.draft_id)}} · {{item.reason}}
            </div>
            <details v-if="review.initial_issues?.length">
              <summary>初检原文（{{review.initial_issues.length}} 条）</summary>
              <ul>
                <li v-for="(item,i) in review.initial_issues" :key="i">{{label(item.draft_id)}} · {{item.message}}</li>
              </ul>
            </details>
          </details>
          <div v-if="groups.length" class="review-findings">
            <b>{{review.acknowledged?'已核对':'需核对'}} {{groups.length}} 组问题 · {{review.issues.length}} 条提示</b>
            <details v-for="group in groups" :key="group.indexes[0]" :open="group.indexes.length===1">
              <summary>{{group.title}} · {{group.indexes.length}} 条提示</summary>
              <ul>
                <li v-for="i in group.indexes" :key="i">
                  <button v-if="!editing && drafts.has(review.issues[i].draft_id)" type="button" class="review-locate"
                          @click="locate(review.issues[i].draft_id)">{{label(review.issues[i].draft_id)}}</button>
                  <b v-else>{{label(review.issues[i].draft_id)}}</b> · {{review.issues[i].message}}
                </li>
              </ul>
            </details>
          </div>
          <div v-if="required && card.items.some(d=>!d._state)" class="review-head">
            <span>核对后可采纳或编辑入库，也可直接丢弃草稿。</span>
            <el-button type="warning" plain size="small" :disabled="busy" @click="$emit('ack',card)">确认已核对自检问题</el-button>
          </div>
        </section>`,
    },
    DecisionIgnore: {
      props: ['ignored', 'submitted', 'label'],
      emits: ['toggle'],
      template: `
        <span v-if="ignored || !submitted" class="dc-ignore-tools">
          <span v-if="ignored" class="dc-ignored-label">本次已忽略</span>
          <button v-if="!submitted" type="button" class="dc-ignore"
                  :aria-label="(ignored ? '恢复' : '本次需求忽略此范围') + ' · ' + label"
                  @click="$emit('toggle')">{{ ignored ? '恢复' : '本次需求忽略此范围' }}</button>
        </span>`,
    },
    CaseColumnHeader: {
      props: ['column'],
      emits: ['drag','move','hide'],
      template: `
        <span v-column-drag="{start:()=>$emit('drag',column.key),end:()=>$emit('drag',''),drop:()=>$emit('move',column.key)}"
              title="按住表头拖动列">{{ column.label }}</span>
        <button type="button" class="case-column-hide" :aria-label="'隐藏「'+column.label+'」列'"
                title="隐藏此列，可在「自定义列」中恢复" @mousedown.stop.prevent @keydown.stop
                @dragstart.stop.prevent @click.stop="$emit('hide')">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M3 3l18 18M9.6 5.3A10 10 0 0 1 12 5c5.5 0 9.5 7 9.5 7a18 18 0 0 1-3.1 4M6 6.8A19 19 0 0 0 2.5 12S6.5 19 12 19a9 9 0 0 0 5-1.5M10 10a2.83 2.83 0 0 0 4 4"/>
          </svg>
        </button>`
    },
    SupportCenter:window.SupportCenter,
    UserMemoryDrawer:window.UserMemoryDrawer,
    HomeContext:window.HomeContext, ContextSuggestions:window.ContextSuggestions, ContextPolicy:window.ContextPolicy,
    LanManager:window.WorkspaceLan.Manager,
    ToolDownloads:window.ToolDownloads,
    ProductWorkspace:window.ProductWorkspace.Panel,
    HomeActions:window.HomeActions, HomeDesk:window.HomeDesk, SmartImport:window.SmartImport, WorkReport:window.WorkReport, XiaokaLauncher:window.XiaokaLauncher, TestRail:window.TestRail, AgentHub:window.AgentHub,
    BusinessRules:window.BusinessRules, PlatformPanel:window.PlatformPanel, ScopeRules:window.ScopeRules, CoverageReview:window.CoverageReview,
    BugIntake:window.BugIntake, EnterpriseKnowledge:window.EnterpriseKnowledge, ArchiveKnowledge:window.ArchiveKnowledge,
    PrdTemplates:window.PrdTemplates, PrdFiles:window.PrdFiles, FeatureTreeNav:window.FeatureTreeNav, FeatureWorkspace:window.FeatureWorkspace,
    TestPlansView:window.TestPlansView, CaseReviewsView:window.CaseReviewsView,
    ExecutionCenter:window.ExecutionCenter,
  },
  setup() {
    const employees = reactive([{id: 1, name: '测试助手1', state: {}, progress: '待命'}]);
    const employeeId = ref(1);
    const employee = computed(() => employees.find(e => e.id === employeeId.value));
    let employeeSequence = 1;
    const newSession = () => 's' + (Date.now().toString(36) + Math.random().toString(36).slice(2));
    function employeeRef(key, initial) {
      const fresh = () => key === 'session' ? newSession() : Array.isArray(initial) ? [] : initial;
      employees[0].state[key] = fresh();
      return computed({get: () => {
        if (!(key in employee.value.state)) employee.value.state[key] = fresh();
        return employee.value.state[key];
      }, set: value => { employee.value.state[key] = value; }});
    }
    const memberReading = member => member?.state?.messages?.some(m =>
      m.cards?.some(card => card.type==='zentao_story' && card._phase==='reading'));
    const memberBusy = member => {
      const s = member?.state;
      return Boolean(s && (s.uploadingChat || s.ztLoading || s.chatting || s.taskBusy || s.processingFiles || s.accepting));
    };
    const isJobBusy = id => employees.some(e => e.state.jobId === id && (memberBusy(e) || memberReading(e)));
    const employeeLocked = computed(() => false);
    function switchEmployee(id) {
      clearTimeout(pollingTimer);
      employeeId.value = id;
      if (jobId.value) watchRunningJob(jobId.value);
      scrollDown();
    }
    function createEmployee() {
      const id = ++employeeSequence;
      employees.push({id, name: '测试助手' + id, state: {}, progress: '待命'});
      return employees.at(-1);
    }
    function addEmployee() {
      switchEmployee(createEmployee().id);
    }

    async function renameEmployee(member) {
      try {
        const {value} = await ElMessageBox.prompt('请输入助手名称（1–30个字符）', '重命名助手', {
          inputValue: member.name, confirmButtonText: '保存', cancelButtonText: '取消',
          inputValidator: value => (!!value?.trim() && value.trim().length <= 30) || '请输入1–30个字符',
        });
        if (employees.includes(member)) member.name = value.trim();
      } catch { /* cancelled */ }
    }
    async function deleteEmployee(member) {
      if (employees.length <= 1 || memberReading(member) || memberBusy(member)) return;
      if (!await confirmWrite(`删除「${member.name}」？该助手的当前对话、未发送输入和附件选择将被移除。已保存的分析任务仍可从任务历史打开。`, '删除助手')) return;
      if (employees.length <= 1 || memberReading(member) || memberBusy(member) || !employees.includes(member)) return;
      const index = employees.indexOf(member);
      if (employeeId.value === member.id) {
        const next = employees[index + 1] || employees[index - 1];
        switchEmployee(next.id);
      }
      employees.splice(index, 1);
    }

    const workspace = ref('cases'), matrixMode=ref(false);
    function goHome(){
      rolePage.value=false;
      if(!user.value?.agents) return switchWorkspace('cases');
      area.value='work';inHub.value=true;hub.value?.pick('home');
    }
    async function goJob(id){
      switchWorkspace('analysis');
      await resumeJob(id);
    }
    const exampleOpen = ref(false);
    const matrixFilter=ref('全部'), matrixSearch=ref('');
    const matrixLoading=ref(false);
    let matrixRequest=0;
    async function showMatrix(filter='全部'){
      const request=++matrixRequest, owner=employee.value;
      const loading=switchWorkspace('analysis');
      matrixMode.value=true;
      matrixFilter.value=filter;
      matrixSearch.value='';
      exampleOpen.value=false;
      const alreadyCompleted=()=>activeJob.value?.status==='completed' && Boolean(latestCoverage.value?.items?.length);
      const canRestore=()=>request===matrixRequest && matrixMode.value && !inHub.value &&
        area.value==='work' && employee.value===owner && !busy.value && !alreadyCompleted() &&
        !chatInput.value && !ztUrl.value && !pendingFiles.value.length;
      matrixLoading.value=canRestore();
      try {
        await loading;
        if(!canRestore()) return;
        // 覆盖矩阵仅展示已完成的分析任务；默认自动定位最近一条已完成且含测试点的任务。
        for(const entry of matrixJobs.value){
          const job=await api('/api/jobs/'+encodeURIComponent(entry.id));
          if(!canRestore()) return;
          if(job.messages?.some(m=>m.cards?.some(c=>c.type==='coverage' && c.items?.length))){
            await resumeJob(entry.id,job);
            return;
          }
        }
        exampleOpen.value=!jobs.value.length;
      } finally {
        if(request===matrixRequest) matrixLoading.value=false;
      }
    }
    function reviewPoints(){
      matrixMode.value=false;
      nextTick(()=>Array.from(document.querySelectorAll('.ai-panel .cr-review')).at(-1)?.scrollIntoView({block:'start'}));
    }
    function chooseKind(key){
      if(knowledge.busy)return;
      knowledge.kind=key;
      if(knowledge.searched) searchKnowledge();
    }
    const area=ref('work'), hub=ref(null);
    const chatExpanded=ref(false);
    const uiStyle=ref(localStorage.getItem('kasi.uiStyle')==='ai'?'ai':'traditional');
    function setUiStyle(value){uiStyle.value=value;localStorage.setItem('kasi.uiStyle',value);goHome();}
    const newTestOptions=()=>({
      sources:[], includeTasks:false, workerId:'', priority:1,
      requestId:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')
    });
    const newHome=()=>({skillIds:[],skillMode:'auto',reuseSaving:false,insertingReference:false,threadKey:'',threadRevision:0,folderId:0,task:null,contextVersion:0,input:'',conversation:'',busy:false,turns:[],error:'',keepDraft:false,optionsOpen:false,step:'',pendingText:'',pendingSource:null,
      storyInput:'',storyHint:'',fromChat:false,
      ...newTestOptions(),workers:[],reportVersion:0,personalVersion:0});
    const aiHome=reactive(newHome());
    const homeMethods=()=>aiHome.skillIds.length?{skill_ids:[...aiHome.skillIds]}:{};
    function finishHandoff(){
      // A submitted test job owns a snapshot. A subsequent home task starts independently.
      if(!aiHome.keepDraft){
        aiHome.input='';
        aiHome.skillIds=[];
        aiHome.skillMode='auto';
      }
    }
    const storyField=ref(null);
    const aiCapabilities=computed(()=>Object.entries(user.value?.agents||{})
      .filter(([,agent])=>!agent.planned).map(([key])=>key));
    function dispatchEmployee(text,enabled,source){
      text=text.split('\n\n【任务参考',1)[0];
      const testing=!!source || /测试|用例|回归|覆盖率|覆盖矩阵|测一下|怎么测|如何测|缺陷|验收场景|\b(?:qa|bug|test cases?)\b/i.test(text);
      if(testing) return enabled.includes('kasiqa') ? 'kasiqa' : '';
      if(enabled.includes('product')) return 'product';
      return enabled.includes('kasiqa') ? 'kasiqa' : '';
    }
    // 助手卡片隔离会话。实际运行名额由服务端调度，不能把待确认的会话当成空白卡片。
    function idleAssistant(member){
      const s=member.state;
      return !memberBusy(member) && !s.awaitingResult &&
        !s.jobId && !s.assignment && !s.messages?.length && !s.chatInput && !s.pendingFiles?.length &&
        !s.ztUrl && !s.taskProject && !s.designSources?.length;
    }
    function reserveHomeChat(){
      const member = idleAssistant(employee.value) ? employee.value : employees.find(idleAssistant) || createEmployee();
      const s = employee.value?.state || {};
      const loadingCurrent = s.uploadingChat || s.ztLoading || s.taskBusy || s.accepting || s.processingFiles;
      if (member!==employee.value && !loadingCurrent) switchEmployee(member.id);
      return member;
    }
    // 即时提问没有持久任务编号，仅在当前登录页展示助手与阶段，不复制问题正文。
    const liveTasks=computed(()=>employees.filter(e=>e.state.chatting).map(e=>({
      assistant:e.id, title:e.name, jobId:e.state.jobId, label:e.progress,
      waiting:e.state.waiting, since:e.state.phaseStarted,
    })));
    function openAssistant(id){
      if(employeeLocked.value || !canQA.value || !employees.some(e=>e.id===id))return;
      switchEmployee(id);
      enterQA('analysis');
    }
    function jobWorkerChanged(id,worker){
      // Refresh the displayed owner without reloading cards or clearing unsent edits.
      const entry=jobs.value.find(job=>job.id===id);
      if(entry) Object.assign(entry,worker);
      for(const {state} of employees){
        if(state.jobId===id && state.assignment) state.assignment.worker_id=worker.worker_id;
      }
      loadJobs().catch(()=>ElMessage.warning('负责人已更新，对话列表暂时无法刷新。'));
    }
    function openDeliveryJob({job_id,worker_id}){
      aiHome.reportVersion++;
      if(employeeLocked.value) return ElMessage.info('任务已提交，在当前操作完成后可从研发需求或工作台打开。');
      return openReportTask(job_id,worker_id || '');
    }
    function openReportTask(id,workerId=''){
      if(employeeLocked.value || !canQA.value || !id)return;
      jobWorkerId.value=workerId;
      const existing=employees.find(e=>e.state.jobId===id);
      if(existing){
        switchEmployee(existing.id);
        enterQA('analysis');
        // Preserve edits when returning to a decision already open in this tab.
        if(existing.state.assignment && !existing.state.chatting && !existing.state.chatInput
            && !existing.state.pendingFiles?.length && (canRetry.value || (!currentStory.value && !existing.state.assignment.delivery)))
          return resumeJob(id);
        return;
      }
      reserveHomeChat();
      return goJob(id);
    }
    function startQuickStory(text,source){
      if(aiHome.busy || aiHome.optionsOpen || !canQA.value)return;
      handoffHome(text,'kasiqa',source);
      // 快捷入口的需求号独立输入，保留首页未发送的草稿。
      aiHome.keepDraft=true;
    }
    async function openPrdJob(id){
      const owner=user.value, library=libraryId.value;
      aiHome.personalVersion++;
      aiHome.contextVersion++;
      await contextBinding()?.('job:'+id);
      if(owner!==user.value || library!==libraryId.value)return;
      if(employeeLocked.value)return ElMessage.info('PRD 已上传，可从首页待办打开并确认资料。');
      try{await openReportTask(id);}
      catch{ElMessage.warning('PRD 已上传，请从任务历史打开并确认资料。');}
    }
    async function submitAiHome(){
      const text=aiHome.input.trim();
      if(!text || aiHome.busy || aiHome.reuseSaving || aiHome.optionsOpen)return;
      if(user.value.workspace_actions)return desk.ask(text);
      // Compatibility for older authentication responses without the workspace manifest.
      window.AssistMemory.remember('home',text);
      const source=parseTestSource(text);
      return handoffHome(text,dispatchEmployee(text,aiCapabilities.value,source),source);
    }
    let homeQuestion;
    async function handoffHome(text,target,source){
      aiHome.error='';
      if(!target){
        aiHome.error='此任务需要测试身份，当前账号尚未开放此能力。';
        return;
      }
      if(target==='product'){
        aiHome.busy=true;
        const owner=user.value, library=libraryId.value;
        const controller=homeQuestion=new AbortController();
        const turn=window.ProductAnswer.start(text);
        try{
          const reply=reactive({role:'assistant',text:'',productAnswer:turn});
          aiHome.turns.push({role:'user',text},reply);
          homeDesk.value?.showLatest();
          const r=await window.ProductAnswer.ask(api,turn,{question:text,space_id:'*',conversation:aiHome.conversation,...homeMethods()},homeQuestion);
          if(user.value!==owner||library!==libraryId.value) return;
          aiHome.conversation=r.conversation||'';
          homeDesk.value?.remember('product',text,text);
          reply.methods=r.methods;
          reply.text=r.answer||r.text||'暂无回答';
          aiHome.input='';
        }catch(e){
          if(user.value===owner && library===libraryId.value){
            if(turn.retryable)desk.s.retry={text,run:()=>desk.ask(text,'product')};
            else if(e.status===429)desk.s.retry={text};
            if(e.status===404)aiHome.conversation='';
            aiHome.error=e.message;
          }
        }
        finally{
          if(homeQuestion===controller){
            homeQuestion=null;
            if(user.value===owner)aiHome.busy=false;
          }
        }
        return;
      }
      if(source || needsStory(text)){
        if(text.length>4000){aiHome.error='任务说明请控制在 4000 字以内。';return;}
        return openTestPrompt(text,source);
      }
      const member=reserveHomeChat();
      member.state.skillIds=[...aiHome.skillIds];
      finishHandoff();
      if(member===employee.value) enterQA('analysis');
      else ElMessage.info('已交给'+member.name+'，可在首页查看进度。');
      // 只等待提交，不占用首页输入框直到整个回复结束。
      void askAssistant(member,text).catch(()=>ElMessage.warning('暂时无法刷新助手状态，请查看原会话。'));
    }
    // 追问只补充来源，不重发原指令。首页和测试对话各自保留原有的确认步骤。
    function openTestPrompt(text,source,fromChat=false){
      if(!canQA.value || aiHome.busy || aiHome.optionsOpen)return;
      Object.assign(aiHome,{
        keepDraft:false, pendingText:text, pendingSource:source, fromChat,
        storyInput:'', storyHint:'', error:'', ...newTestOptions(),
        step:!source?'source':source.kind==='bug'?'bug':'choose',
        optionsOpen:true
      });
    }
    function continueStory(){
      if(!canQA.value || aiHome.busy || !aiHome.optionsOpen || aiHome.step!=='source' || !aiHome.storyInput.trim())return;
      const source=parseTestSource(aiHome.storyInput);
      if(source?.kind!=='story'){
        aiHome.storyHint='请填写禅道研发需求号（如 4482）或需求详情链接，不能使用任务号或缺陷号。';
        storyField.value?.focus();
        return;
      }
      source.note=aiHome.pendingText;
      if(aiHome.fromChat){
        aiHome.optionsOpen=false;
        return readZentaoStory(source);
      }
      // 换需求后重新确认资料授权，避免将上一条需求的勾选带到新任务。
      if(aiHome.pendingSource && aiHome.pendingSource.url!==source.url)Object.assign(aiHome,newTestOptions());
      aiHome.pendingSource=source;
      aiHome.step='choose';
    }
    function editStory(){
      if(!aiHome.storyInput){aiHome.optionsOpen=false;return;}
      aiHome.error='';
      aiHome.step='source';
      nextTick(()=>storyField.value?.focus());
    }
    // 首页和助手共用识别规则，确保「禅道号4482」先确认处理方式，避免误入即时提问队列。
    function parseTestSource(text) {
      const original = text.trim();
      // Pasted text can contain invisible separators, even between two digits.
      // Keep confirmed excerpts in the note, never use old IDs or URLs as the current target.
      text = original.split('\n\n【任务参考',1)[0].replace(/[\u200b-\u200f\u2060-\u2064\ufeff]/g, '').trim();
      const story = url => ({kind:'story', url, note:text === url && !original.includes('【任务参考') ? '' : original});
      const bug = url => ({kind:'bug', url});
      for (const raw of text.match(/https?:\/\/[^\s<>"，。；！？、）】」”\u4e00-\u9fff]+/gi) || []) {
        const url = raw.replace(/[)\].,;]+$/, '');
        let page;
        try { page = new URL(url); } catch { continue; }
        const name = page.pathname.split('/').pop();
        if (/^bug-view-\d+/i.test(name) || /[?&]bugID=\d+/i.test(page.search)) return bug(url);
        if (/^(?:(?:story|projectstory)-(?:view|storyView)|(?:execution|product)-storyView)-[1-9]\d*(?:-\d+)*(?:\.html)?$/i.test(name))
          return story(url);
        if ((!name || name === 'index.php') && /[?&]storyID=[1-9]\d*(?:&|$)/i.test(page.search)
            && !/[?&](?:taskID=|m=(?!(?:story|projectstory|execution|product)(?:&|$)))/i.test(page.search))
          return story(url);
      }
      text = text.replace(/[０-９]/g, digit => digit.normalize('NFKC'));
      if (/^[#＃]?\s*[1-9]\d*$/.test(text)) return story(text.replace('＃','#').replace(/\s+/g,''));
      const defect = text.match(/\bBUG-\d+\b/i);
      if (defect) return bug(defect[0]);
      const id = text.match(/(?:禅道|chandao|zentao)\s*(?:研发需求|需求|story)?\s*(?:编号|号|ID)?\s*[:：]?\s*[#＃]?\s*([1-9]\d*)/i);
      if (id) return story(id[1]);
      const ref = text.match(/(?:需求|story)\s*(?:编号|号|ID)?\s*[:：]?\s*[#＃]?\s*([1-9]\d*)/i);
      if (ref && (/[#＃号]|ID/i.test(ref[0]) || /用例|测试|分析需求|测试点/.test(text))) return story(ref[1]);
      // 只对完整的简短创建指令识别尾号。「参考用例 #23」等仍然是用例引用。
      const command = text.match(/^(?:请)?(?:帮我)?(?:编写|生成|创建|写)(?:测试)?用例\s*[#＃]\s*([1-9]\d*)$/);
      if (command) return story(command[1]);
      const number = text.match(/[#＃]([1-9]\d*)/);
      if (number && /(?:创建|生成|设计|编写|写).{0,14}(?:用例|测试点)/.test(text)
          && !/(?:用例|缺陷|任务|bug)\s*(?:编号|号|ID)?\s*[:：]?\s*$/i.test(text.slice(0, number.index)))
        return story(number[1]);
      return null;
    }
    async function selfTest(){
      if(aiHome.busy || !canQA.value || !aiHome.optionsOpen)return;
      const source=aiHome.pendingSource;
      if(!source)return;
      if(source.kind==='bug'){
        if(employeeLocked.value)return;
        aiHome.optionsOpen=false;
        reserveHomeChat();
        enterQA('analysis');
        aiHome.input='';
        await nextTick();
        return readZentaoStory(source,true);
      }
      const account=user.value, library=libraryId.value, bind=contextBinding();
      let result;
      aiHome.busy=true;
      aiHome.error='';
      try {
        // 只锁定提交动作。加载资料卡、补读语雀时，首页已可以继续接收其他任务。
        result=await api('/api/zentao/story',{method:'POST',quiet:true,json:{
          url:source.url, note:source.note || '', design_sources:[], library_id:libraryId.value, request_id:aiHome.requestId,...homeMethods()
        }});
      } catch(e){
        if(user.value===account)aiHome.error=e.message;
        return;
      } finally {
        if(user.value===account)aiHome.busy=false;
      }
      if(user.value!==account || libraryId.value!==library)return;
      if(bind && result.job_id)void bind('job:'+result.job_id);
      else aiHome.contextVersion++;
      aiHome.optionsOpen=false;
      finishHandoff();
      aiHome.pendingText='';
      aiHome.pendingSource=null;
      aiHome.personalVersion++;
      if(result.status==='queued' || employeeLocked.value || !inHub.value || area.value!=='work'){
        ElMessage.success(result.status==='queued'?'读取任务已排队，可在首页查看进度。':'已提交，可从首页打开任务。');
        return;
      }
      if(result.story){
        // 兼容升级期间仍同步返回资料的服务端。
        const owner=reserveHomeChat();
        enterQA('analysis');
        displayStory(result,source,[],owner);
      } else {
        try { await openReportTask(result.job_id); }
        catch { if(user.value===account)ElMessage.warning('任务已提交，请从首页重新打开。'); }
      }
    }
    const assignableWorkers = computed(() => aiHome.workers.filter(w=>!w.temporary));
    async function chooseWorker(){
      aiHome.step='assign';
      const owner=user.value;
      if(aiHome.workers.length)return;
      // A new account can open the assignment dialog before the first report arrives.
      try {
        const result=await api('/api/platform/workers?role=kasiqa',{quiet:true});
        if(user.value===owner && !aiHome.workers.length) aiHome.workers=result.workers || [];
      } catch { /* automatic assignment remains available */ }
    }
    async function delegateStory(retryId=''){
      if(aiHome.busy || !canQA.value)return;
      const owner=user.value, library=libraryId.value, bind=retryId?null:contextBinding();
      const url=aiHome.pendingSource?.url;
      if(!retryId && (!url || aiHome.step!=='assign' || !aiHome.optionsOpen))return;
      const path='/api/zentao/delegate'+(retryId?'/'+encodeURIComponent(retryId)+'/retry':'');
      const json=retryId?{}:{url,note:aiHome.pendingText,request_id:aiHome.requestId,library_id:libraryId.value,
        sources:[...aiHome.sources],include_tasks:aiHome.includeTasks,...homeMethods()};
      if(!retryId && aiHome.workerId) {
        if (!assignableWorkers.value.some(w=>w.id===aiHome.workerId)) {
          aiHome.error='请选择常驻员工或自动分配。';
          return;
        }
        json.worker_id=aiHome.workerId;
      }
      if(!retryId && aiHome.priority!==1) json.priority=aiHome.priority;
      aiHome.busy=true;
      aiHome.error='';
      try {
        const result=await api(path,{method:'POST',json});
        if(user.value!==owner || libraryId.value!==library)return;
        if(bind && result.job_id)void bind('job:'+result.job_id);
        else aiHome.contextVersion++;
        if(!retryId){
          aiHome.optionsOpen=false;
          finishHandoff();
          aiHome.pendingText='';
          aiHome.pendingSource=null;
        }
        aiHome.reportVersion++;
        const name=aiHome.workers.find(w=>w.id===result.worker_id)?.name || '小卡';
        if(result.status==='queued') ElMessage.success(result.worker_id ? '已排队，等待'+name+'接单。' : '任务已排队，将自动分配给空闲员工。');
        else if(result.status==='failed') ElMessage.warning('任务已保存，请在待办中重试读取。');
        else ElMessage.success(name+'已接单，可在「今日工作概览」查看进度。');
        return result.job_id;
      } catch(error){
        if(user.value===owner) aiHome.error=error.message;
      } finally {
        if(user.value===owner) aiHome.busy=false;
      }
    }
    const deliveryRef = ref(null);
    const insightTab = ref('pool');
    async function openInsightTeam({project_id,page,focus}) {
      const account=user.value?.id;
      area.value='delivery';
      await nextTick();
      if (account && user.value?.id===account) await deliveryRef.value?.selectProject(project_id,page,focus);
    }
    function navigate(id, fromTop=false) {
      if (id==='knowledgeAccess' && user.value?.role==='admin') {
        switchWorkspace('knowledge');
        return nextTick(()=>window.dispatchEvent(new Event('kone:knowledge-access')));
      }
      if (id==='rules' && (canQA.value || user.value.jobs?.includes('PM'))) {
        navigate('knowledge');
        knowledge.rulesOpen=true;
        return;
      }
      if (['cockpit','efficiency','links'].includes(id)) {
        insightTab.value=id==='links'?'pool':id;
        area.value='links';
        return;
      }
      if (id==='delivery' && area.value==='delivery') return deliveryRef.value?.home('我的产品');
      if(id==='knowledge'){
        knowledge.rulesOpen=false;
        if(fromTop && user.value.agents?.product) knowledge.productOpen=true;
        if(canQA.value)return switchWorkspace('knowledge');
      }
      if (id==='manage') return onUserCmd('metrics');
      area.value=id;
      if (id==='work') goHome();
    }
    const showFilters = ref(false);
    const treeOpen = ref(false);
    const taskBusy = employeeRef('taskBusy', false);
    const accepting = employeeRef('accepting', false);
    const removingJob = ref(false);
    const jobs = ref([]);
    const jobWorkerId = ref('');
    const jobWorkers = computed(() => {
      const names = new Map(aiHome.workers.map(w=>[w.id, w.name]));
      for (const job of jobs.value) {
        if (job.worker_id && job.worker_name) names.set(job.worker_id, job.worker_name);
      }
      const temp = new Set(aiHome.workers.filter(w=>w.temporary).map(w=>w.id));
      return Array.from(names, ([id,name]) => ({id,name,temporary:temp.has(id)}));
    });
    const jobNameQuery = ref(''), jobZentaoQuery = ref(''), jobSort = ref('date-desc');
    function jobZentaoId(job) {
      const match = String(job.title || '').match(/^\s*#(\d+)(?:\s|$)/);
      return match ? Number(match[1]) : null;
    }
    const matrixJobs = computed(() => jobs.value.filter(job => job.status === 'completed'));
    const filteredJobs = computed(() => {
      const name = jobNameQuery.value.trim().toLocaleLowerCase();
      const rawId = jobZentaoQuery.value.trim().replace(/^#/, '');
      const baseList = matrixMode.value ? matrixJobs.value : jobs.value;
      const rows = baseList.filter(job => {
        const assignee = job.delegated ? (job.worker_id || (job.status==='queued'?'pending':'legacy')) : 'self';
        if (jobWorkerId.value && jobWorkerId.value !== assignee) return false;
        const title = String(job.title || '').replace(/^\s*#\d+\s*/, '').toLocaleLowerCase();
        return (!name || title.includes(name)) && (!rawId || (/^\d+$/.test(rawId) && jobZentaoId(job) === Number(rawId)));
      });
      const date = job => {const time = Date.parse(job.updated_at); return Number.isFinite(time) ? time : 0;};
      return rows.sort((a,b) => {
        if (jobSort.value.startsWith('id-')) {
          const x=jobZentaoId(a), y=jobZentaoId(b);
          if (x===null && y!==null) return 1;
          if (y===null && x!==null) return -1;
          if (x!==y) return jobSort.value==='id-asc' ? x-y : y-x;
        }
        return (jobSort.value==='date-asc' ? date(a)-date(b) : date(b)-date(a)) || String(a.id).localeCompare(String(b.id));
      });
    });
    const jobId = employeeRef('jobId', null);
    const activeJob = computed(() => jobs.value.find(job => job.id === jobId.value));
    const supportJobs = computed(() => canQA.value ? jobs.value.filter(job => jobZentaoId(job)) : []);
    const canRetry = employeeRef('canRetry', false);
    const assignment = employeeRef('assignment', null);
    const inProgress = status => ['queued','reading','analysis','generating','reviewing'].includes(status);
    const statusLabels = {
      queued: '排队中', reading: '读取中', tasks: '确认任务', analysis: '分析中', decision: '确认信息', coverage: '确认测试点',
      generating: '生成中', reviewing: '自检中', drafts: '待审核', partial: '部分完成', completed: '已完成', failed: '失败', interrupted: '已中断',
    };
    // Unsaved PRDs live in this login session only, and never go to browser storage.
    const featureDrafts = new Map();
    window.addEventListener('beforeunload', e => {
      if (featureDrafts.size) { e.preventDefault(); e.returnValue = ''; }
    });
    const featureTreeRef = ref(null);
    const archiveRef = ref(null);
    const featureState = reactive({
      id: null,
      scope: null,
      createOpen: false,
      creating: false,
      options: null,
      optionsError: '',
      files: [],
      form: { product: '', module_name: '', archive_id: null, name: '', project: '', version: '', summary: '' },
    });
    const prdModules = computed(() => featureState.options?.product_modules[featureState.form.product] || []);
    watch(() => featureState.createOpen && libraryId.value, async (id, _, cleanup) => {
      featureState.options = null;
      featureState.optionsError = '';
      if (!id) return;
      let active = true;
      cleanup(() => { active = false; });
      try {
        const options = await api('/api/enterprise/features/file-options?library_id=' + id);
        if (!active) return;
        const form = featureState.form;
        if (!Object.hasOwn(options.product_modules, form.product)) form.product = '';
        featureState.options = options;
        if (!prdModules.value.includes(form.module_name)) form.module_name = '';
      } catch (e) {
        if (active) featureState.optionsError = '无法加载产品目录，请关闭后重试。';
      }
    });
    function editArchivePrd(doc) {
      const existing = featureState.files.find(file => file.archive_id === doc.id);
      if (existing) {
        featureState.id = existing.id;
        return;
      }
      openCreateFeature({
        archive_id: doc.id, name: doc.title, project: doc.project,
        product: doc.product || knowledge.product,
        module_name: doc.module_name || doc.module_names?.[0] || (!doc.product || doc.product===knowledge.product ? knowledge.module : ''),
      });
    }
    function openCreateFeature(preset = {}) {
      if(area.value!=='knowledge'){
        const useCase=area.value==='work' && !inHub.value && workspace.value==='cases';
        if(useCase && caseScope.value.product && !preset?.product){
          preset={...preset,product:caseScope.value.product,module_name:caseScope.value.module_name};
        }
        navigate('knowledge');
      }
      Object.assign(featureState.form, {
        product: preset?.product || knowledge.product || '',
        module_name: preset?.module_name || (preset?.product ? '' : knowledge.module) || '',
        archive_id: preset?.archive_id || null,
        template_id: null,
        name: (preset?.name || '').slice(0, 256),
        project: preset?.project || '',
        version: '',
        summary: (preset?.summary || '').slice(0,500),
      });
      featureState.createOpen = true;
    }
    async function submitCreateFeature() {
      if (featureState.creating || !featureState.options) return;
      if (!featureState.form.product?.trim() || !featureState.form.name.trim()) {
        return ElMessage.warning('请选择所属产品并填写文档标题');
      }
      featureState.creating = true;
      try {
        const created = await api('/api/enterprise/features/files', {
          method: 'POST',
          json: { library_id: libraryId.value, ...featureState.form },
        });
        featureState.createOpen = false;
        if (canQA.value && (featureState.scope || knowledge.product)) {
          onSelectFeatureScope({product: created.product, module_name: created.module_name || ''});
        }
        featureState.id = created.id;
        ElMessage.success(featureState.form.archive_id ? '已打开可编辑的 PRD，原归档保持不变' : '已新建 PRD');
        featureTreeRef.value?.reload?.();
      } catch (e) {
        ElMessage.error(e.message || '创建失败');
      } finally {
        featureState.creating = false;
      }
    }

    const knowledge = reactive({ rulesOpen:false, productOpen:false, q: '', kind: 'all', product: '', module: '', file: null, busy: false, items: [], warnings: [], searched: false });
    const knowledgeProductGroups = computed(() => {
      const pg = archiveRef.value?.stats?.product_groups;
      if (pg && Object.values(pg).some(arr => arr?.length)) {
        return ['标准产品', '定制', '其他']
          .filter(k => (pg[k] || []).length)
          .map(k => ({ label: k, options: pg[k] }));
      }
      const fallback = [...new Set((tree.value || []).map(n => n.name).filter(Boolean))].sort();
      return fallback.length ? [{ label: '全部产品', options: fallback }] : [];
    });
    const knowledgeProducts = computed(() => knowledgeProductGroups.value.flatMap(g => g.options));
    const knowledgeModules = computed(() => {
      const pm = archiveRef.value?.stats?.product_modules || {};
      if (knowledge.product) {
        const fromArchive = pm[knowledge.product] || [];
        const hit = (tree.value || []).find(n => n.name === knowledge.product);
        const fromTree = (hit?.children || []).map(c => c.name).filter(Boolean);
        return [...new Set([...fromArchive, ...fromTree])].sort();
      }
      const all = new Set();
      for (const arr of Object.values(pm)) for (const m of arr || []) if (m) all.add(m);
      for (const n of tree.value || []) for (const c of n.children || []) if (c.name) all.add(c.name);
      return [...all].sort();
    });
    // Persist explicit choices only. A remembered selection is offered again
    // only after checking it against the current library's live directory.
    function rememberKnowledgeScope(){
      restoreScope=false;
      window.AssistMemory.set('knowledgeScope',knowledge.product
        ? {product:knowledge.product,module:knowledge.module || ''} : null);
    }
    function onArchiveScopeChange({product,module}){
      knowledge.product=product || '';
      knowledge.module=module || '';
      onKnowledgeProductChange();
    }
    function widenKnowledge(){
      featureState.scope=null;
      knowledge.product=knowledge.module='';
      rememberKnowledgeScope();
    }
    async function findKnowledge(text){
      if(knowledge.busy)return ElMessage.info('正在检索，请稍后再试');
      featureState.id=featureState.scope=null;
      switchWorkspace('knowledge');
      knowledge.file=null;
      knowledge.kind='all';
      knowledge.q=text;
      await nextTick();
      return searchKnowledge();
    }
    function onSelectFeatureScope(sc) {
      featureState.id = null;
      featureState.scope = sc;
      knowledge.product = sc?.product || '';
      knowledge.module = sc?.module_name || '';
      rememberKnowledgeScope();
    }
    function clearFeatureSelection() {
      knowledge.rulesOpen=false;
      featureState.id = null;
      featureState.scope = null;
      knowledge.product = '';
      knowledge.module = '';
      rememberKnowledgeScope();
    }
    function onKnowledgeProductChange() {
      if (knowledge.product && knowledge.module && !knowledgeModules.value.includes(knowledge.module)) {
        knowledge.module = '';
      }
      if (featureState.scope) {
        featureState.scope = knowledge.product ? { product: knowledge.product, module_name: knowledge.module, module_id: null } : null;
      }
      rememberKnowledgeScope();
    }
    function onKnowledgeModuleChange() {
      if (!knowledge.product && knowledge.module) {
        const pm = archiveRef.value?.stats?.product_modules || {};
        const matches=knowledgeProducts.value.filter(p=>(pm[p]||[]).includes(knowledge.module) ||
          tree.value.some(t=>t.name===p && t.children?.some(n=>n.name===knowledge.module)));
        if (matches.length===1) knowledge.product=matches[0];
      }
      if (featureState.scope && knowledge.product) {
        featureState.scope = { product: knowledge.product, module_name: knowledge.module, module_id: null };
      }
      rememberKnowledgeScope();
    }
    const filePicker = ref(null);
    const knowledgeInput = ref(null);
    const searchKinds = { all: '全部', case: '用例', document: '文档', image: '图片' };

    const token = ref(localStorage.getItem('tc_token') || '');
    const user = ref(null);
    const patrolItems = ref([]);
    watch(() => user.value?.id, () => {patrolItems.value = []});
    async function openPatrol(item) {
      const account = user.value?.id;
      if (!account || item.owner !== account) return;
      area.value = 'delivery';
      await nextTick();
      if (user.value?.id === account) await deliveryRef.value?.selectProject(item.project_id, '数字员工巡检', item.key);
    }
    const guideOpen = ref(false), openGuideDeferred = ref(false), memoryOpen = ref(false);
    const platformMode = ref(null), personalMode = ref('');
    const modelMode = computed(() => platformMode.value==='local' ? 'local' : personalMode.value || platformMode.value || 'hybrid');
    Vue.provide('modelMode', modelMode);
    Vue.provide('modelRevision', ref(0));
    const modelModeKey = computed(() => user.value?.role==='admin' ? 'kasi.modelMode.' + (user.value.id ?? user.value.username) : '');
    let issued=0, applied=0;
    function observeMode(mode, request) {
      if (request < applied || !Object.hasOwn(modelModes, mode)) return;
      applied=request;
      platformMode.value=mode;
    }
    // Restore the account's preference before the first API calls in init().
    watch(modelModeKey, key => {
      let saved;
      try { saved = key && localStorage.getItem(key); } catch {}
      personalMode.value = Object.hasOwn(modelModes, saved) ? saved : '';
      applied=++issued;
      if (!key) platformMode.value=null;
      else observeMode(user.value.default_ai_mode,applied);
    }, {flush:'sync'});
    function rememberMode(mode) {
      personalMode.value=mode;
      try {
        if (mode) localStorage.setItem(modelModeKey.value, mode);
        else localStorage.removeItem(modelModeKey.value);
      } catch { ElMessage.warning('已切换模式，但浏览器无法保存本次选择。'); }
    }
    // Switching the platform default clears this administrator’s previous override.
    Vue.provide('followNewModelDefault', mode => {
      observeMode(mode,++issued);
      rememberMode('');
    });
    async function setModelMode(mode) {
      const key=modelModeKey.value, previous=personalMode.value, platform=platformMode.value;
      if (!key || mode===previous || (mode && (!Object.hasOwn(modelModes,mode) || platform==='local'))) return;
      const next=mode || platform || 'hybrid';
      const source=mode?'个人指定':'跟随平台设置';
      const impact=next==='local'?'本地模式不会自动转到云端。':'部分资料可能发送到云端，并产生费用。';
      const detail=modelModes[modelMode.value].label+' → '+modelModes[next].label+'（'+source+'）'
        +'\n'+impact+'\n仅对当前账号在此浏览器的新请求生效。';
      try {
        await ElMessageBox.confirm(detail, '切换个人 AI 模式', {
          confirmButtonText:'确认切换', cancelButtonText:'取消', closeOnClickModal:false,
          customClass:'models-confirm', autofocus:false,
        });
      } catch { return; }
      if (key!==modelModeKey.value) return;
      if (platform!==platformMode.value || previous!==personalMode.value) {
        ElMessage.warning('模式已更新，请重新选择。');
        return;
      }
      rememberMode(mode);
    }
    const supportSection = ref(''), supportTicket = ref(null);
    watch(supportSection, section => {
      if (!section) supportTicket.value=null;
      if (section === 'new' && canQA.value && !jobs.value.length) loadJobs().catch(()=>{});
    });
    Vue.provide('paneAccount',computed(()=>user.value?.id ?? user.value?.username));
    const canDownloadOriginal = computed(()=>user.value?.role==='admin'||user.value?.transfer?.download===true);
    Vue.provide('canDownloadOriginal',canDownloadOriginal);
    const control = ref(null), inHub = ref(false);
    const canQA = computed(()=>Boolean(user.value && (!user.value.agents || (user.value.agents.kasiqa && !user.value.agents.kasiqa.planned))));
    const rolePage=ref(false), platformTab=ref('metrics');
    const activityRef=ref(null), templatesRef=ref(null), homeActionsRef=ref(null);
    const prdListRef=ref(null), enterpriseRef=ref(null);
    const clientExcel=ref(null);
    const canPool=computed(()=>window.canOpenPool(user.value));
    const mainNav=computed(()=>{
      const account=user.value;
      if(!account)return [];
      const a=account.agents;
      const items=[{id:'work',label:'首页',tags:['工作台','我的工作台','返回工作台','首页概览','返回首页']}];
      if(a)items.push({id:'links',label:'需求中心',tags:canPool.value?['需求池']:[]});
      if(a)items.push({id:'delivery',label:'研发管理',tags:['项目交付']});
      if(canQA.value || account.jobs?.includes('PM') || (a?.product && !a.product.planned))
        items.push({id:'knowledge',label:'企业知识中心',tags:['知识库','知识搜索']});
      if(a)items.push({id:'manage',label:'平台管理',tags:['管理后台']});
      return items;
    });
    const downloadsOpen=ref(false);
    const personalItems=[
      {id:'devices',label:'设备管理',tags:['本地助手','绑定','安装','解绑']},
      {id:'toolDownloads',label:'工具下载',tags:['本地助手','Windows','Mac','语雀助手','Chrome','安装包']},
      {id:'localMemory',label:'本地记忆',tags:['清空','浏览器','提示','偏好','补全']},
      {id:'memories',label:'我的记忆'},
      {id:'mySupport',label:'我的意见'},
      {id:'traditional',label:'传统风格',style:'traditional',divided:true,tags:['界面风格']},
      {id:'ai',label:'AI Native 风格',style:'ai',tags:['界面风格']}
    ];
    function showHub(id){
      const view=hub.value;
      if(!view)return;
      if(Object.hasOwn(view.panels,id))view.mine(id);
      else if(view.list.some(a=>a.id===id))view.pick(id);
      else return;
      rolePage.value=true;
      area.value='work';inHub.value=true;
    }
    async function openDeliveryEntry(label){
      area.value='delivery';
      await nextTick();
      return deliveryRef.value?.openEntry(label);
    }
    const {reader, header:readerHeader} = useYuqueReader(computed(()=>canQA.value && !window.KOneDemo ? user.value : null), token);
    const loginForm = reactive({ username: '', password: '' });
    const loggingIn = ref(false);
    const meta = ref({ case_types: [], stages: [], statuses: {}, sources: {} });
    const libraryId = ref(1);
    Vue.provide('activityAccess',{api,libraryId,canQA});
    watch(libraryId,()=>homeQuestion?.abort());
    const tree = ref([]);
    const treeRef = ref(null);
    const treeFilter = ref('');
    watch(treeFilter, val => treeRef.value?.filter(val));
    const taskProject = employeeRef('taskProject', '');
    const designSources = employeeRef('designSources', []);
    // An absent flag preserves the existing case search for saved jobs.
    const referenceCases = computed({
      get:()=>!designSources.value.includes('no_database'),
      set:enabled=>{
        const sources=designSources.value.filter(s=>s!=='no_database');
        designSources.value=enabled?sources:[...sources,'no_database'];
      }
    });
    const designLocked = computed(() => !!jobId.value && activeJob.value?.status !== 'tasks');
    const bugIntake = ref(null);
    const filterTreeNode = (val, data) => !val || data.name.toLowerCase().includes(val.trim().toLowerCase());
    const moduleId = ref(null);

    const cases = ref([]); const total = ref(0); const page = ref(1); const pageSize = ref(20);
    const loading = ref(false); const selected = ref([]);
    const defaultFilters = {
      status: 'active,draft,investigate', priority: null, case_type: null,
      stage: null, source: null, version: '', requirement_ids: '',
      created_by: '', updated_by: '', created_range: null, updated_range: null, step_gap: '', environment: '',
    };
    const filters = reactive({...defaultFilters, project:'', customer:'', tags:[]});
    const scopeCatalog = reactive({projects:[], customers:[], environments:[], tags:[], creators:[], updaters:[]});
    const projectLabel = key => key === '*' ? '标准通用' : key === '?' ? '待归类' : key;
    const scopedProjects = computed(() => scopeCatalog.projects.filter(p =>
      !filters.customer || p.startsWith(filters.customer + '/')));
    const stepGapOptions = {incomplete:'步骤或预期待补充', no_steps:'没有步骤', no_action:'操作内容缺失',
      no_expected:'全部预期为空', some_expected:'部分预期为空'};
    const activeClassifications = computed(() => [
      filters.project ? projectLabel(filters.project) : filters.customer, filters.environment, ...filters.tags, stepGapOptions[filters.step_gap]
    ].filter(Boolean).join(' · '));
    function changeCustomer() {
      filters.project = '';
      reloadList();
    }
    const batchScope = reactive({open:false, key:'', title:'', values:[]});
    const scopeCommands = {projects:'批量设置项目',add_tags:'批量添加标签',remove_tags:'批量移除标签'};
    function validProjectSelection(values) {
      if (values?.some(v => v === '*' || v === '标准通用') && values.length > 1) {
        ElMessage.warning('标准通用与指定项目不能同时选择');
        return false;
      }
      return true;
    }
    async function submitScope() {
      if (batchScope.key === 'projects' && !validProjectSelection(batchScope.values)) return;
      const values = [...batchScope.values];
      const target = batchScope.title + ' → ' + values.map(v =>
        batchScope.key === 'projects' ? projectLabel(v) : v).join('、');
      if (await batch({[batchScope.key]:values}, target)) batchScope.open = false;
    }

    // ---------- 统一搜索状态（语义 / 关键词 / 高级，列表直出） ----------
    const searchMode = ref('fuzzy');
    const modes = { fuzzy: '智能语义搜索', exact: '关键词搜索', advanced: '高级搜索' };
    const fields = { title:'用例标题', projects:'适用项目', tags:'标签', keywords:'关键词', precondition:'前置条件', step:'操作步骤',
      expected:'预期结果', requirement_ids:'需求 ID', priority:'优先级', case_type:'用例类型',
      version:'版本', product:'产品', module_name:'模块', menu_l1:'一级菜单', menu_l2:'二级菜单',
      id:'用例 ID', zentao_id:'禅道 ID', bug_ids:'Bug ID', caption:'附件描述', prd_doc:'PRD 文档', design_doc:'设计文档' };
    const operators = { contains:'包含', not_contains:'不包含', eq:'等于', ne:'不等于' };
    const newRule = () => ({field:'title', op:'contains', value:''});
    const rules = ref([newRule()]);
    const appliedSearch = ref(null);
    function changeField(rule) {
      rule.value = '';
      rule.op = rule.field === 'priority' ? 'eq' : 'contains';
    }
    function resetRules() { rules.value = [newRule()]; clearSearch(); }
    const searchQ = ref('');
    const activeQuery = ref('');
    const searchHits = ref([]);
    const searchInput = ref(null);
    const inSearchMode = computed(() => Boolean(activeQuery.value));
    function validColumnWidth(width) {
      return Number.isFinite(width) && width >= 40 && width <= 4000 ? Math.round(width) : undefined;
    }
    function saveColumnWidth(group,width,column) {
      const rows=group==='cases'?caseColumns.value:listLayouts[group];
      const row=rows?.find(c=>c.key===column.columnKey);
      const value=validColumnWidth(width);
      if(!row || value===undefined)return;
      row.width=value;
      if(group==='cases')saveCaseColumns();else listSave();
    }
    const listDefaults = {"list0": [{"key": "0", "label": "操作时间", "visible": true}, {"key": "1", "label": "账号", "visible": true}, {"key": "2", "label": "操作", "visible": true}, {"key": "3", "label": "对象", "visible": true}, {"key": "4", "label": "变更说明", "visible": true}, {"key": "5", "label": "操作明细", "visible": true}], "list1": [{"key": "0", "label": "参数名称", "visible": true}, {"key": "1", "label": "说明", "visible": true}, {"key": "2", "label": "当前值", "visible": true}, {"key": "3", "label": "设置值", "visible": true}, {"key": "4", "label": "操作", "visible": true}], "list2": [{"key": "0", "label": "ID", "visible": true}, {"key": "1", "label": "用例标题", "visible": true}, {"key": "2", "label": "修改前", "visible": true}, {"key": "3", "label": "修改后", "visible": true}, {"key": "4", "label": "当前值", "visible": true}, {"key": "5", "label": "状态", "visible": true}, {"key": "6", "label": "单条操作", "visible": true}], "list3": [{"key": "0", "label": "归属菜单", "visible": true}, {"key": "1", "label": "标题", "visible": true}, {"key": "2", "label": "项目与标签", "visible": true}, {"key": "3", "label": "步骤数", "visible": true}, {"key": "4", "label": "优先级", "visible": true}]};
    let listStored={};try {listStored=JSON.parse(localStorage.getItem('kasi.listColumns.v1')||'{}')||{};}catch(_){}
    const listLayouts=reactive(Object.fromEntries(Object.entries(listDefaults).map(([k,defs])=>{
      const stored=Array.isArray(listStored[k])?listStored[k]:[];
      return [k,[...stored.filter((c,i)=>c&&defs.some(d=>d.key===c.key)&&stored.findIndex(x=>x?.key===c.key)===i).map(c=>({...defs.find(d=>d.key===c.key),visible:c.visible!==false,fixed:['left','right'].includes(c.fixed)?c.fixed:'',width:validColumnWidth(c.width)})),...defs.filter(d=>!stored.some(c=>c?.key===d.key)).map(d=>({...d}))]];
    })));
    const listDrag=ref('');
    function listSave(){try{localStorage.setItem('kasi.listColumns.v1',JSON.stringify(listLayouts));}catch(_){ElMessage.warning('无法保存列设置');}}
    function listVisible(k){return listLayouts[k].filter(c=>c.visible);}
    function listMove(k,target){const rows=listLayouts[k],a=rows.findIndex(c=>c.key===listDrag.value),b=rows.findIndex(c=>c.key===target);if(a<0||b<0||a===b)return;rows.splice(b,0,rows.splice(a,1)[0]);listSave();}
    function listReset(k){listLayouts[k]=listDefaults[k].map(c=>({...c}));listSave();}
    function listCompare(a,b,key){const x=a[key],y=b[key];if(typeof x==='number'&&typeof y==='number')return x-y;const text=v=>Array.isArray(v)?(key==='steps'?v.length:JSON.stringify(v)):typeof v==='object'?JSON.stringify(v):String(v??'');return String(text(x)).localeCompare(String(text(y)),'zh-CN',{numeric:true});}
    const defaultCaseColumns = Object.entries({
      id:'ID', priority:'优先级', title:'用例名称', similarity:'相关度 / 匹配字段', module_path:'产品 / 模块 / 菜单',
      case_type:'用例类型', stage:'适用阶段', version:'版本', requirement_ids:'研发需求ID', keywords:'关键字',
      status:'状态', created_by:'创建人', created_at:'创建日期', updated_by:'更新人', updated_at:'更新日期',
    }).map(([key,label])=>({key,label,visible:true}));
    let storedCaseColumns;
    try { storedCaseColumns=JSON.parse(localStorage.getItem('kasi.caseColumns.v1') || 'null'); } catch (_) {}
    if (Array.isArray(storedCaseColumns)) {
      // The old 维护人 column already contained the original author. Keep its layout preferences.
      const previous = new Set(storedCaseColumns.map(c => c?.key));
      storedCaseColumns = storedCaseColumns.filter(Boolean).flatMap(c => {
        if (c.key === 'owner') return [{...c, key:'created_by'}, ...(!previous.has('created_at') ? [{key:'created_at'}] : [])];
        if (c.key === 'updated_at' && !previous.has('updated_by')) return [{key:'updated_by'}, c];
        return [c];
      });
    }
    const caseColumns = ref(Array.isArray(storedCaseColumns) ? [
      ...storedCaseColumns.filter((c,i,all)=>defaultCaseColumns.some(d=>d.key===c.key) && all.findIndex(x=>x.key===c.key)===i).map(c=>({...defaultCaseColumns.find(d=>d.key===c.key),visible:c.visible!==false,fixed:['left','right'].includes(c.fixed)?c.fixed:'',width:validColumnWidth(c.width)})),
      ...defaultCaseColumns.filter(d=>!storedCaseColumns.some(c=>c.key===d.key))
    ] : defaultCaseColumns.map(c=>({...c})));
    const visibleCaseColumns = computed(()=>caseColumns.value.filter(c=>c.visible));
    const dragCaseColumn = ref('');
    function saveCaseColumns() { try {localStorage.setItem('kasi.caseColumns.v1',JSON.stringify(caseColumns.value));} catch (_) {ElMessage.warning('浏览器未允许保存列设置');} }
    function setCaseColumnVisible(column,visible) {
      column.visible=visible;
      saveCaseColumns();
    }
    function moveCaseColumn(key) {
      const from=caseColumns.value.findIndex(c=>c.key===dragCaseColumn.value), to=caseColumns.value.findIndex(c=>c.key===key);
      if(from<0 || to<0 || from===to)return;
      caseColumns.value.splice(to,0,caseColumns.value.splice(from,1)[0]); saveCaseColumns();
    }
    function isFreezeBoundary(rows,key) {
      return rows.filter(c=>c.fixed==='left').at(-1)?.key===key;
    }
    function freezeCaseColumns(key, enabled) {
      let boundary = enabled ? caseColumns.value.findIndex(c=>c.key===key) : -1;
      caseColumns.value.forEach((c,i)=>c.fixed=i<=boundary?'left':'');
      saveCaseColumns();
    }
    function freezeListColumns(group,key,enabled) {
      const rows=listLayouts[group],boundary=enabled?rows.findIndex(c=>c.key===key):-1;
      rows.forEach((c,i)=>c.fixed=i<=boundary?'left':'');listSave();
    }
    function resetCaseColumns(){caseColumns.value=defaultCaseColumns.map(c=>({...c}));saveCaseColumns();}
    function compareCaseColumn(a,b,key){
      const value=r=>key==='module_path'?formatHierarchy(r):key==='status'?(meta.value?.statuses?.[r.status] || r.status):r[key];
      const x=value(a),y=value(b);
      if(['id','priority','similarity'].includes(key))return Number(x||0)-Number(y||0);
      return String(x??'').localeCompare(String(y??''),'zh-CN',{numeric:true});
    }
    const pagedCases = computed(() => {
      if (!inSearchMode.value) return cases.value;
      if (searchMode.value !== 'fuzzy') return searchHits.value;
      const start = (page.value - 1) * pageSize.value;
      return searchHits.value.slice(start, start + pageSize.value);
    });

    const authHeader = computed(() => {
      const headers = {Authorization:'Bearer ' + token.value};
      // In follow mode omit the header, so the server applies its latest policy even before the UI catches up.
      if (modelModeKey.value && personalMode.value && platformMode.value!=='local')
        headers['X-AI-Mode']=modelMode.value;
      return headers;
    });

    async function confirmWrite(message, title='确认操作', confirmButtonText='确认执行') {
      try {
        await ElMessageBox.confirm(message, title, {
          type:'warning', confirmButtonText, cancelButtonText:'取消',
          closeOnClickModal:false, customClass:'write-confirm',
        });
        return true;
      } catch { return false; }
    }

    async function api(path, opts = {}) {
      const request=++issued;
      const headers = { ...(opts.headers || {}), ...authHeader.value };
      if ((path.startsWith('/api/zentao/') && !path.startsWith('/api/zentao/tasks/')) || path === '/api/documents/read' || path.endsWith('/read-yuque'))
        Object.assign(headers, await readerHeader());
      if (opts.json !== undefined) { headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(opts.json); }
      const res = await (window.workspaceFetch || window.fetch)(path, { ...opts, headers });
      observeMode(res.headers.get('X-AI-Default-Mode'),request);
      if (res.status === 401) {
        // A late response from a signed-out account must not clear a new session.
        if(token.value && headers.Authorization==='Bearer '+token.value)logout();
        throw new Error('请重新登录');
      }
      if (!res.ok) {
        let msg = res.statusText;
        try { const j = await res.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch (e) {}
        if (!opts.quiet) ElMessage.error(msg);
        throw Object.assign(new Error(msg), {status:res.status});
      }
      const ct = res.headers.get('content-type') || '';
      if (!ct.includes('application/json')) return res;
      const body=await res.json();
      window.AiActivity?.attach(body,res.headers.get('X-AI-Activity'));
      if (path==='/api/platform/model-modes') observeMode(body.default_mode,request);
      return body;
    }

    // ---------- 登录与初始化 ----------
    async function login() {
      if (loggingIn.value) return;
      loggingIn.value = true;
      try {
        const r = await api('/api/auth/login', { method: 'POST', json: loginForm });
        token.value = r.token; localStorage.setItem('tc_token', r.token); user.value = r.user; await init();
      } finally { loggingIn.value = false; }
    }
    function logout() {
      knowledge.productOpen=false;
      homeQuestion?.abort();
      closeImport();
      featureDrafts.clear();
      featureState.files = [];
      featureState.createOpen = false;
      featureState.id = featureState.scope = null;
      guideOpen.value = false;
      memoryOpen.value = false;
      downloadsOpen.value = false;
      supportSection.value = '';
      Object.assign(aiHome,newHome());
      employees.splice(0, employees.length, {id: ++employeeSequence, name: '测试助手1', state: {}, progress: '待命'});
      employeeId.value = employees[0].id;
      taskProject.value = '';
      token.value = ''; user.value = null; localStorage.removeItem('tc_token');
      matrixMode.value=false;area.value='work'; workspace.value = 'cases';
      resetChat();
      jobsRequest++;
      jobWorkerId.value = '';
      jobs.value = [];
      commentDrafts.clear();
      imageDrafts.clear();
      editorOpen.value = false;
      Object.assign(knowledge, { q: '', file: null, items: [], warnings: [], searched: false });
      loginForm.password = '';
    }
    const rulePoints=reactive({query:'',items:[],loading:false,error:''});
    async function loadRulePoints(){
      rulePoints.loading=true;rulePoints.error='';
      try{rulePoints.items=(await api('/api/platform/rule-points?requirement='+encodeURIComponent(rulePoints.query.trim()))).items;}
      catch(e){rulePoints.error=e.message;}
      finally{rulePoints.loading=false;}
    }
    function switchWorkspace(view) {
      knowledge.rulesOpen=false;
      if (!canQA.value) return;
      planOrigin.value=view==='plans' && area.value==='knowledge' ? caseScope.value : null;
      inHub.value = false;
      area.value=view==='knowledge'?'knowledge':'work';
      matrixMode.value=false; workspace.value = view;
      treeOpen.value = false;
      if (view === 'analysis') {
        loadIntegrations();
        return loadJobs();
      }
      if (view === 'rulePoints') loadRulePoints();
      if (view === 'knowledge') nextTick(() => knowledgeInput.value?.focus());
    }

    function pickKnowledge(file) {
      if (knowledge.busy || !file) return;
      knowledge.file = file;
      knowledge.searched = false;
    }
    function clearKnowledge() {
      knowledge.q = '';
      knowledge.searched = false;
      knowledge.items = [];
      knowledge.warnings = [];
    }

    async function searchKnowledge() {
      if (knowledge.busy) return;
      if (!knowledge.q.trim() && !knowledge.file) return ElMessage.warning('请输入关键词或选择文件');
      const data = new FormData();
      data.append('kind', knowledge.kind);
      data.append('project', filters.project || '');
      data.append('library_id', libraryId.value);
      data.append('q', knowledge.q.trim());
      data.append('limit', '30');
      if (knowledge.file) data.append('file', knowledge.file);
      const ticket=++knowledgeRequest;
      const term=knowledge.file?'':knowledge.q.trim();
      knowledge.busy = true;
      knowledge.searched = false;
      knowledge.items = [];
      knowledge.warnings = [];
      try {
        const result = await api('/api/knowledge/search', { method: 'POST', body: data });
        if(ticket!==knowledgeRequest)return;
        if(term)memory.remember('knowledge',term);
        knowledge.items = result.items || [];
        knowledge.warnings = result.warnings || [];
        knowledge.searched = true;
      } catch (error) {
        if(ticket===knowledgeRequest)knowledge.warnings = [error.message];
      } finally { if(ticket===knowledgeRequest)knowledge.busy = false; }
    }

    let jobsRequest = 0, ratingRevision = 0;
    const ratingPending = reactive(new Set());
    const commentDrafts = reactive(new Map());
    const ratingComment = computed({
      get() {
        const job = activeJob.value;
        return commentDrafts.get(job?.id) ?? job?.rating_comment ?? '';
      },
      set(text) {
        const job = activeJob.value;
        if (!job) return;
        if (text === (job.rating_comment || '')) commentDrafts.delete(job.id);
        else commentDrafts.set(job.id, text);
      }
    });
    const imageDrafts = reactive(new Map());
    const ratingPicker = ref(null);
    const imageChanges = computed(()=>imageDrafts.get(activeJob.value?.id));
    const ratingPhotos = computed(()=>{
      const draft=imageChanges.value, saved=activeJob.value?.rating_images || [];
      return draft ? saved.filter(id=>!draft.removed.includes(id)).concat(draft.files) : saved;
    });
    const hasReview = computed(()=>!!(activeJob.value?.rating_comment || activeJob.value?.rating_images?.length));
    const commentChanged = computed(()=>!!imageChanges.value || ratingComment.value.trim() !== (activeJob.value?.rating_comment || ''));
    function addPhotos(files) {
      const job=activeJob.value;
      if (!job || ratingPending.has(job.id) || !files?.length) return;
      const additions=Array.from(files);
      if (ratingPhotos.value.length+additions.length>5) return ElMessage.warning('每条评价最多上传 5 张图片。');
      for (const file of additions) {
        if (!['image/png','image/jpeg','image/webp'].includes(file.type)) return ElMessage.warning('请上传 PNG、JPG 或 WebP 图片。');
        if (!file.size || file.size>5*1024*1024) return ElMessage.warning('请选择非空且不超过 5 MB 的图片。');
      }
      const draft=imageChanges.value || {removed:[],files:[]};
      imageDrafts.set(job.id,{...draft,files:draft.files.concat(additions)});
    }
    function removePhoto(item) {
      const job=activeJob.value;
      if (!job || ratingPending.has(job.id)) return;
      const draft=imageChanges.value || {removed:[],files:[]};
      if (typeof item==='number') draft.removed.push(item);
      else draft.files=draft.files.filter(file=>file!==item);
      if (draft.files.length || draft.removed.length) imageDrafts.set(job.id,draft);
      else imageDrafts.delete(job.id);
    }
    function pastePhoto(event) {
      if (event.clipboardData?.files.length) {
        event.preventDefault();
        addPhotos(event.clipboardData.files);
      }
    }
    async function saveRating(job, change) {
      const {id}=job, account=user.value, isComment='rating_comment' in change;
      const photos=isComment && imageDrafts.get(id);
      if (ratingPending.has(id)) return;
      ratingPending.add(id);
      try {
        const path='/api/jobs/'+encodeURIComponent(id)+'/rating';
        const revision=id===jobId.value && latestCoverage.value?.feedback_revision;
        const options={method:'PUT',quiet:true};
        if (photos) {
          const body=new FormData();
          if (revision) body.append('expected_revision',revision);
          for (const file of photos.files) body.append('images',file);
          for (const key of photos.removed) body.append('removed',key);
          if (change.rating_comment !== (job.rating_comment || '')) {
            if (change.rating_comment) body.append('rating_comment',change.rating_comment);
            else body.append('clear_comment','true');
          }
          options.body=body;
        } else options.json=revision ? {...change,expected_revision:revision} : change;
        const saved=await api(path+(photos?'/images':''),options);
        if (account !== user.value) return;
        ratingRevision++;
        const entry = jobs.value.find(j => j.id === id);
        if (entry) Object.assign(entry, saved);
        if (isComment) {
          commentDrafts.delete(id);
          imageDrafts.delete(id);
        }
      } catch (error) {
        if (account !== user.value) return;
        if (error.status===409 || (photos && [413,422].includes(error.status))) ElMessage.error(error.message);
        else ElMessage.error(isComment?'评价保存失败，请重试。':'评分保存失败，请重试。');
      } finally {
        ratingPending.delete(id);
      }
    }
    function rateJob(job, rating) {
      if (rating !== (job.rating || 0)) return saveRating(job, {rating});
    }
    function saveComment(job) {
      if (commentChanged.value) return saveRating(job, {rating_comment:ratingComment.value.trim()});
    }
    let pollingTimer;
    async function loadJobs() {
      const requestId = ++jobsRequest, revision = ratingRevision;
      const list = await api('/api/jobs');
      if (requestId !== jobsRequest || !user.value) return;
      // A list requested before a successful rating change may still contain the previous score.
      if (revision !== ratingRevision) return loadJobs();
      jobs.value = list;
    }
    // Keep the history list current even when the queued task isn't selected.
    watch([jobs,workspace,area,inHub,jobId], (_,previous,cleanup) => {
      if (workspace.value!=='analysis' || area.value!=='work' || inHub.value ||
          inProgress(activeJob.value?.status) || !jobs.value.some(j=>inProgress(j.status))) return;
      const timer=setTimeout(() => loadJobs().catch(()=>{}), 4500);
      cleanup(() => clearTimeout(timer));
    });
    // Only a server-issued turn can be interrupted. A conversation ID is reused
    // on retry, so never borrow it or the previous turn's handle for a question.
    const interruptRequests = reactive(new Set());
    const interruptTurn = computed(() => {
      if (chatting.value) {
        const bot = messages.value.at(-1);
        return bot?.loading && bot.interrupt_id ? bot : null;
      }
      const job = activeJob.value;
      return inProgress(job?.status) && job.interrupt_id && !matrixRunning(latestCoverage.value) ? job : null;
    });
    const interruptPending = computed(() => interruptTurn.value?.interrupting ||
      interruptRequests.has(interruptTurn.value?.interrupt_id));
    async function interruptJob() {
      const owner = employee.value, id = jobId.value, turn = interruptTurn.value;
      if (!id || !turn || interruptPending.value) return;
      const key = turn.interrupt_id;
      interruptRequests.add(key);
      try {
        const result = await api('/api/jobs/' + encodeURIComponent(id) + '/interrupt', {
          method:'POST', json:{interrupt_id:key}, quiet:true,
        });
        if (!employees.includes(owner)) return;
        turn.interrupting = true;
        const entry = jobs.value.find(j=>j.id===id);
        if (entry?.interrupt_id === key) entry.interrupting = true;
        if (result.status === 'interrupted' && owner.state.jobId === id && !owner.state.chatting) {
          owner.state.awaitingResult = true;
          if (employee.value === owner) watchRunningJob(id, result.status);
        }
      } catch (error) {
        if (employee.value !== owner || jobId.value !== id || interruptTurn.value?.interrupt_id !== key) return;
        ElMessage.warning(error.status ? error.message : '未确认是否中断，请检查任务进度。');
        if (error.status===409 && !chatting.value) watchRunningJob(id, 'sync');
      } finally {
        interruptRequests.delete(key);
      }
    }
    function watchRunningJob(id, status=activeJob.value?.status) {
      clearTimeout(pollingTimer);
      const owner = employee.value;
      if (jobId.value !== id || matrixRunning(latestCoverage.value)) return;
      // A queued stream ends before the worker's answer. It may even finish before
      // our first list refresh or while the user has another conversation open.
      if (!inProgress(status) && !owner.state.awaitingResult) return;
      owner.state.awaitingResult = true;
      owner.progress = statusLabels[status] || '同步中';
      pollingTimer = setTimeout(async () => {
        if (employee.value !== owner || jobId.value !== id || !user.value) return;
        try {
          await loadJobs();
          if (employee.value !== owner || jobId.value !== id || !owner.state.awaitingResult) return;
          if (inProgress(activeJob.value?.status) && !busy.value) {
            // A delegated job outlives the SSE connection. Poll only its public progress.
            const data=await api('/api/jobs/'+encodeURIComponent(id)+'/process', {quiet:true,cache:'no-store'}).catch(()=>null);
            if(employee.value!==owner || jobId.value!==id || !owner.state.awaitingResult)return;
            if(!runningProcess.value)runningProcess.value={loading:true,process:[]};
            runningProcess.value.process=Array.isArray(data?.running_process)?data.running_process:[];
          }
          if (inProgress(activeJob.value?.status) || busy.value) watchRunningJob(id);
          else await resumeJob(id, null, true);
        } catch (e) {
          if (user.value) ElMessage.warning('暂时无法刷新任务，请稍后从任务历史重新打开');
        }
      }, inProgress(status) || busy.value ? 3500 : 0);
    }
    async function selectJob(id) {
      if (!id) return;
      const existing = employees.find(e => e.state.jobId === id);
      if (existing) {
        if (existing.id !== employeeId.value) {
          switchEmployee(existing.id);
          return;
        }
        if (!memberBusy(existing)) return resumeJob(id);
        return;
      }
      if (busy.value || memberReading(employee.value)) {
        const idle = employees.find(idleAssistant);
        switchEmployee((idle || createEmployee()).id);
      }
      return resumeJob(id);
    }
    async function resumeJob(id, loadedJob=null, keepInput=false) {
      if (busy.value) return;
      const owner = employee.value;
      owner.state.taskBusy = true;
      try {
        const revision = ratingRevision;
        const job = loadedJob || await api('/api/jobs/' + encodeURIComponent(id));
        if (owner !== employee.value) return;
        // Polling a completed job replaces its saved turns. Keep follow-ups made
        // while it ran only in this assistant's open conversation.
        const followUps = keepInput && id === jobId.value && owner.state.awaitingResult
          ? messages.value.filter(m => m.followUpFor === id) : [];
        resetChat(keepInput);
        owner.progress = statusLabels[job.status] || '待命';
        jobId.value = job.id;
        assignment.value = job.delegation ? {...job.delegation,libraryId:job.library_id} : null;
        taskProject.value = job.project || '';
        designSources.value = (job.design_sources || []).filter(s => s === 'knowledge' || s === 'no_database');
        canRetry.value = !!job.retryable;
        owner.state.personalRead = !!job.personal_read;
        const entry = jobs.value.find(j => j.id === job.id);
        if (entry) {
          Object.assign(entry, {status:job.status, worker_id:job.worker_id, worker_name:job.worker_name,
            interrupt_id:job.interrupt_id, interrupting:job.interrupting, retryable:job.retryable});
          if (!loadedJob && revision === ratingRevision) {
            entry.rating = job.rating || 0;
            entry.rating_comment = job.rating_comment || '';
            entry.rating_images = job.rating_images || [];
          }
        } else {
          loadJobs().catch(()=>ElMessage.warning('对话列表暂时无法刷新。'));
        }
        messages.value = (job.messages || []).map(m => ({
          ...m, loading: false, cards: (m.cards || []).map(hydrateCard),
        }));
        messages.value.push(...followUps);
        if (job.status==='queued' && matrixRunning(latestCoverage.value)) latestCoverage.value.queued=true;
        if (matrixRunning(latestCoverage.value)) {
          latestCoverage.value.batch_current = job.running_process || [];
          runningProcess.value = null;
        } else runningProcess.value = {loading:true, process:job.running_process || []};
        watchRunningJob(job.id,job.status);
        treeOpen.value = false;
        if(matrixMode.value){ matrixFilter.value='全部'; matrixSearch.value=''; }
        else if (job.status==='coverage' && latestCoverage.value?.refinement && !latestCoverage.value._submitted) {
          nextTick(()=>Array.from(msgBox.value?.querySelectorAll('.cr-refine')||[]).at(-1)?.scrollIntoView({block:'start'}));
        } else if (!job.retryable && !messages.value.at(-1)?.followUpFor) {
          nextTick(()=>{
            if (job.id===jobId.value && !window.JobProcess.locate(msgBox.value,caseFlow.value?.current)) scrollDown();
          });
        } else scrollDown();
        if (job.retryable) showRecovery();
        if (job.status === 'tasks') {
          const card = messages.value.flatMap(m=>m.cards).find(c=>c.type==='zentao_story');
          if (card?.home_note && !chatInput.value) chatInput.value=card.home_note;
          if (card && card._phase!=='reading' && [...card.sources,...card.taskSources].some(s=>s.source_type==='yuque' &&
              (canFill(s) || (!s.scan && !s.method)))) {
            await readerHeader();
            if (reader.id || integrations.value?.yuque) await syncYuque(card);
          }
        }
      } finally { owner.state.taskBusy = false; }
    }
    function showRecovery() {
      nextTick(() => msgBox.value?.querySelector('.generation-recovery')?.scrollIntoView({block:'center'}));
    }

    async function skipMissing(card) {
      const id = card.job_id;
      const missing = card.recovery.missing;
      if (busy.value || !await confirmWrite(
        `跳过 ${missing.join('、')}？本次任务将停止补生成，跳过项不计入正式覆盖，已有草稿和审核结果保留。`,
        '跳过失败项', '确认跳过')) return;
      if (busy.value || jobId.value !== id) return;
      const owner = employee.value;
      owner.state.taskBusy = true;
      try {
        await api('/api/jobs/' + encodeURIComponent(id) + '/skip-missing', {method:'POST', json:{missing}});
        await loadJobs();
      } finally { owner.state.taskBusy = false; }
      if (employee.value === owner && jobId.value === id) {
        await resumeJob(id, null, true);
        msgBox.value?.querySelector('[data-draft-id]')?.scrollIntoView({block:'center'});
      }
    }

    async function retryJob() {
      if (busy.value || !jobId.value) return;
      if(employee.value.state.personalRead){
        const id=jobId.value, owner=employee.value;
        owner.state.taskBusy=true;
        try {
          await api('/api/zentao/story/'+encodeURIComponent(id)+'/retry',{method:'POST',json:{}});
          aiHome.personalVersion++;
        } finally { owner.state.taskBusy=false; }
        if(owner===employee.value && id===jobId.value) await resumeJob(id,null,true);
        return;
      }
      if(!draftCard.value?.recovery && assignment.value && !assignment.value.delivery && !currentStory.value){
        const id=await delegateStory(jobId.value);
        if(id && id===jobId.value){await loadJobs();await resumeJob(id);}
        return;
      }
      const recovery = draftCard.value?.recovery;
      const id = jobId.value;
      if (!await confirmWrite(recovery ? '仅补生成 ' + recovery.missing.join('、') + '，保留已有草稿和审核结果？' : '继续上次分析并更新任务？')) return;
      if (busy.value || jobId.value !== id) return;
      if (recovery) {
        for (const m of messages.value) m.cards = m.cards.filter(c => c.type!=='case_drafts' || !c.recovery);
      }
      streamChatRequest({ job_id: jobId.value, card_action: { type: 'retry' } },
        { role: 'user', text: recovery ? '继续生成剩余测试点' : '继续上次分析', cards: [] });
    }

    async function openSharedPrd() {
      const qs = new URLSearchParams(window.location.search);
      const prdId = Number(qs.get('prd'));
      if (!prdId || !Number.isInteger(prdId) || prdId <= 0) return;
      const lib = Number(qs.get('lib'));
      if (lib && Number.isInteger(lib) && lib > 0) libraryId.value = lib;
      inHub.value = false;
      area.value = 'knowledge';
      workspace.value = 'knowledge';
      featureState.id = prdId;
    }

    async function init() {
      rolePage.value=false;
      inHub.value = !!user.value.agents && (uiStyle.value==='ai' || user.value.role==='admin' || !canQA.value || Object.keys(user.value.agents).length>1);
      if(!canQA.value) {
        await openSharedPrd();
        return;
      }
      meta.value = await api('/api/meta');
      const libs = await api('/api/libraries');
      libraryId.value = libs[0]?.id || 1;
      await loadTree();
      await loadCases(1);
      await refreshTotalAll();
      loadGovBanner();
      await openGuideImpact();
      await openSharedPrd();
    }

    async function openGuideImpact() {
      const match = location.hash.match(/^#guide-impact\/([a-zA-Z0-9_-]{1,32})\/(\d+)$/);
      if (!match) return;
      const [,id,version] = match;
      try {
        const job = await api('/api/jobs/' + id);
        const card = job.messages.flatMap(m=>m.cards || []).filter(c=>c.type==='coverage').at(-1);
        if (job.id!==id || job.status==='tasks' || card?.revision!==Number(version) ||
            !card.scenarios?.flows?.risk?.impact || !card.refinement || card.refinement.stale ||
            card.items.some(r=>!r.refinement || r.refinement.stale)) {
          return ElMessage.warning('审核记录已变化，请在系统操作指引中重新查询暂缓项。');
        }
        await switchWorkspace('analysis');
        openGuideDeferred.value = true;
        await resumeJob(id,job);
        await nextTick();
      } catch {
        ElMessage.warning('无法打开暂缓明细，请核对当前账号和任务是否可用。');
      } finally {
        openGuideDeferred.value = false;
      }
    }

    // ---------- 4 级菜单树（产品 - 模块 - 一级菜单 - 二级菜单） ----------
    const totalAll = ref(0);
    // The sidebar and the four selectors share a single node ID. A name can occur under several parents.
    const scopeLabels = ['产品', '模块', '一级菜单', '二级菜单'];
    const scopePaths = computed(() => {
      const paths = new Map();
      function walk(nodes, ancestors) {
        for (const node of nodes) {
          const trail = [...ancestors, node];
          paths.set(node.id, trail);
          walk(node.children || [], trail);
        }
      }
      walk(tree.value, []);
      return paths;
    });
    const activeScope = computed(() => scopePaths.value.get(moduleId.value) || []);
    const currentModulePath = computed(() => activeScope.value.map(n => '/' + n.name).join(''));
    // A leaf label is not a unique ID. Require the complete selected path.
    const knowledgeDirectory=computed(()=>{
      if(!knowledge.product)return null;
      const names=[knowledge.product,knowledge.module].filter(Boolean);
      const matches=Array.from(scopePaths.value).filter(([,path])=>path.length===names.length &&
        path.every((node,i)=>node.name===names[i]));
      return matches.length===1?matches[0][0]:null;
    });
    const caseScope=computed(()=>{
      const useKnowledge=area.value==='knowledge';
      const id=useKnowledge ? knowledgeDirectory.value : moduleId.value;
      const path=scopePaths.value.get(id) || [];
      return {library_id:libraryId.value,module_id:id || null,product:path[0]?.name || '',
        module_name:path[1]?.name || '',path:path.map(n=>'/'+n.name).join(''),
        version:useKnowledge?'':String(filters.version || '').trim(),requirement_ids:useKnowledge?'':String(filters.requirement_ids || '').trim(),
        project:!useKnowledge && filters.project!=='?'?filters.project || '':'',
        environment:useKnowledge?'':filters.environment || ''};
    });
    const planOrigin=ref(null);
    const planScope=computed(()=>planOrigin.value || caseScope.value);
    function showCases(id){
      switchWorkspace('cases');
      Object.assign(filters,defaultFilters,{project:'',customer:'',tags:[]});
      searchHits.value=[];appliedSearch.value=null;searchQ.value=activeQuery.value=treeFilter.value='';
      selectModule(scopePaths.value.has(id)?id:null);
    }
    function viewDirectory(id){ closeImport(); showCases(id); }
    const scopeOptions = computed(() => {
      const levels = scopeLabels.map(() => []);
      for (const trail of scopePaths.value.values()) {
        const depth = Math.min(trail.length, 4) - 1;
        const prefix = activeScope.value.slice(0, depth);
        if (!prefix.every((node, i) => trail[i].id === node.id)) continue;
        const name = trail.slice(depth).map(n => n.name).join(' / ');
        const parent = trail.slice(prefix.length, depth).map(n => n.name).join(' / ');
        levels[depth].push({id:trail.at(-1).id, name, parent});
      }
      return levels;
    });
    function scopeValue(level) {
      const trail = activeScope.value;
      return level === 3 && trail.length >= 4 ? moduleId.value : trail[level]?.id;
    }
    function changeScope(level, id) {
      selectModule(id || activeScope.value[level - 1]?.id || null);
    }
    function resetFilters() {
      Object.assign(filters, defaultFilters, {project:'', customer:'', tags:[]});
      selectModule(null);
    }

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
      const owner=user.value, library=libraryId.value;
      const r = await api(`/api/cases?library_id=${library}&size=1`);
      if(owner===user.value && library===libraryId.value)totalAll.value = r.total;
    }
    let treeRequest=0;
    async function loadTree() {
      const ticket=++treeRequest;
      const base = '/api/libraries/' + libraryId.value;
      const [nodes, catalog] = await Promise.all([api(base+'/modules'), api(base+'/scope')]);
      if(ticket!==treeRequest)return;
      tree.value = nodes;
      Object.assign(scopeCatalog, catalog);
    }
    function selectModule(id) {
      moduleId.value = id;
      treeOpen.value = false;
      if (id && treeFilter.value && treeRef.value?.getCurrentKey() !== id) treeFilter.value = '';
      treeRef.value?.setCurrentKey(id, true);
      reloadList();
    }
    async function addModule(parent) {
      const { value } = await ElMessageBox.prompt(parent ? `在「${parent.name}」下新建子模块/菜单` : '新建一级产品/系统', '新建节点', { inputPattern: /\S+/, inputErrorMessage: '请输入名称' });
      if (!await confirmWrite(`确认在「${parent?.name || "产品目录"}」下创建「${value.trim()}」？`)) return;
      await api('/api/modules', { method: 'POST', json: { library_id: libraryId.value, parent_id: parent ? parent.id : null, name: value.trim() } });
      await loadTree();
    }
    async function renameModule(node) {
      const { value } = await ElMessageBox.prompt('新名称', '重命名', { inputValue: node.name,
        inputPattern:/\S+/, inputErrorMessage:'请输入名称' });
      if (value.trim() === node.name) return;
      if (!await confirmWrite(`将「${node.name}」重命名为「${value.trim()}」？将同步下级路径及关联用例，保留原修订。`)) return;
      const result = await api(`/api/modules/${node.id}`, { method: 'PUT', json: { name: value.trim() } });
      ElMessage.success(`已重命名，同步 ${result.updated || 0} 条用例`);
      await loadTree(); reloadList();
    }

    // Only the destination tree changes while previewing. Keep the case selection and revisions fixed.
    const moveTree = ref(null);
    const moving = reactive({open:false, node:null, rows:[], id:null, manual:false, text:'', busy:false});
    const pathFor = id => (scopePaths.value.get(id) || []).map(n => '/' + n.name).join('');
    function openMove(node = null) {
      Object.assign(moving, {open:true, node, rows:node ? [] : [...selected.value],
                             id:null, manual:false, text:'', busy:false});
    }
    const moveTargets = computed(() => {
      if (!moving.node) return tree.value;
      const prune = nodes => nodes.filter(n => n.id !== moving.node.id)
        .map(n => ({...n, children:prune(n.children || [])}));
      return prune(tree.value);
    });
    const movePath = computed(() => {
      if (moving.manual) return moving.text.split('/').map(v => v.trim()).filter(Boolean).map(v => '/' + v).join('');
      const base = pathFor(moving.id);
      if (!base && moving.id !== 0) return '';
      return moving.node ? base + '/' + moving.node.name : base;
    });
    const moveRows = computed(() => moving.rows.filter(row => row.module_path !== movePath.value));
    async function submitMove() {
      const {node, id, manual} = moving, path = movePath.value;
      if (moving.busy || !path || (node ? pathFor(node.id) === path : !moveRows.value.length)) return;
      moving.busy = true;
      try {
        if (node) {
          if (!await confirmWrite(`将「${pathFor(node.id)}」及所有下级目录移至「${path}」？关联用例同步更新，保留原修订。`, '确认移动目录')) return;
          const result = await api('/api/modules/'+node.id, {method:'PUT', json:{parent_id:id || null}});
          ElMessage.success(`已移动目录，同步 ${result.updated} 条用例`);
          await loadTree(); reloadList();
        } else {
          if (manual && /[>＞]|\(#\d+\)/.test(path)) return ElMessage.warning('请使用 / 分隔目录，不含禅道编号');
          const [product, module_name, menu_l1, menu_l2] = splitPath(path);
          const body = manual ? {product, module_name, menu_l1, menu_l2}
            : {module_id:id, expected_module_path:path};
          body.expected_revisions = Object.fromEntries(moveRows.value.map(r => [r.id, r.revision]));
          if (!await batch(body, '移动到 ' + path, moveRows.value)) return;
        }
        moving.open = false;
      } finally { moving.busy = false; }
    }
    async function deleteModule(node) {
      if (!await confirmWrite(`删除「${node.name}」及其下级节点？`)) return;
      await api(`/api/modules/${node.id}`, { method: 'DELETE' });
      await loadTree();
      if (moduleId.value && !scopePaths.value.has(moduleId.value)) selectModule(null);
    }

    // ---------- 列表与搜索 ----------
    let requestVersion = 0;
    function activityFilters() {
      const values = {};
      if (filters.step_gap) values.step_gap = filters.step_gap;
      for (const key of ['created', 'updated']) {
        const person = filters[key + '_by'];
        const range = filters[key + '_range'];
        if (person) values[key + '_by'] = person;
        if (range?.length === 2) {
          values[key + '_from'] = range[0];
          values[key + '_to'] = range[1];
        }
      }
      return values;
    }
    function listParams() {
      const qs = new URLSearchParams({ library_id: libraryId.value, status: filters.status || '', ...activityFilters() });
      if (moduleId.value) qs.set('module_id', moduleId.value);
      filters.tags.forEach(tag => qs.append('tags', tag));
      ['priority', 'case_type', 'stage', 'source', 'version', 'requirement_ids', 'project', 'customer', 'environment'].forEach(k => {
        if (filters[k]) qs.set(k, filters[k]);
      });
      return qs;
    }
    async function loadCases(p) {
      if (p) page.value = p;
      const request = ++requestVersion;
      loading.value = true;
      const qs = listParams();
      qs.set('page', page.value);
      qs.set('size', pageSize.value);
      try {
        const r = await api('/api/cases?' + qs);
        if (request !== requestVersion) return;
        cases.value = r.items;
        total.value = r.total;
      } finally { if (request === requestVersion) loading.value = false; }
    }

    function runSearch() {
      const mode = searchMode.value;
      const query = mode === 'advanced' ? '' : searchQ.value.trim();
      const conditions = mode === 'advanced' ? rules.value.map(r => ({...r, value:r.value.trim()})) : [];
      if (conditions.some(r => !r.value)) return ElMessage.warning('请填写每一项搜索条件或移除空行');
      if (!conditions.length && !query) return clearSearch();
      if (mode === 'exact' && query.split(/\s+/).length > 20) return ElMessage.warning('关键词最多 20 个');
      const label = query || conditions.map(r => fields[r.field] + operators[r.op] +
        (r.field === 'priority' ? 'P' : '') + r.value).join(' 且 ');
      return fetchSearch({mode, query, rules:conditions}, label, 1);
    }
    async function fetchSearch(criteria, label, targetPage) {
      const request = ++requestVersion;
      loading.value = true;
      const status = (filters.status || '').split(',').filter(Boolean);
      const body = { ...criteria, top_k:criteria.mode === 'fuzzy' ? 200 : pageSize.value,
        offset: (targetPage - 1) * pageSize.value,
        filters: {library_id:libraryId.value, module_id:moduleId.value, ...activityFilters(),
          project:filters.project || '', customer:filters.customer || '', environment:filters.environment || '', tags:[...filters.tags],
          case_type:filters.case_type || null, stage:filters.stage || null, source:filters.source || null,
          version:filters.version || null, requirement_ids:filters.requirement_ids || null,
          priority:filters.priority ? [filters.priority] : null, status:status.length ? status : null} };
      try {
        const r = await api('/api/search', {method:'POST', json:body});
        if (request !== requestVersion) return;
        appliedSearch.value = body;
        activeQuery.value = label;
        page.value = targetPage;
        selected.value = [];
        searchHits.value = r.items || [];
        total.value = r.total ?? searchHits.value.length;
      } finally { if (request === requestVersion) loading.value = false; }
    }
    function clearSearch() {
      searchQ.value = '';
      if (!activeQuery.value && !loading.value) return;
      activeQuery.value = '';
      appliedSearch.value = null;
      searchHits.value = [];
      selected.value = [];
      loadCases(1);
    }
    function onModeChange() {
      if (searchMode.value === 'advanced' || appliedSearch.value?.mode === 'advanced') return clearSearch();
      if (searchQ.value.trim()) {
        activeQuery.value = '';
        appliedSearch.value = null;
        runSearch();
      } else clearSearch();
    }
    function reloadList() {
      selected.value = [];
      if (inSearchMode.value) fetchSearch(appliedSearch.value, activeQuery.value, 1);
      else loadCases(1);
    }
    function onPageChange(p) {
      if (!inSearchMode.value) return loadCases(p);
      if (searchMode.value === 'fuzzy') page.value = p;
      else fetchSearch(appliedSearch.value, activeQuery.value, p);
    }
    const hitLabel = h => fields[h] || ({
      keyword:'关键字', path:'模块路径', steps:'步骤/预期', exact:'文字匹配',
    }[h] || h);

    const removal = reactive({open:false, saving:false, job:null, rows:[], include:false, reason:''});
    function removeCases(rows){
      if(!rows.length) return;
      Object.assign(removal,{open:true,job:null,rows:[...rows],include:true,reason:''});
    }
    async function removeJob(job){
      if(removingJob.value || isJobBusy(job.id)) return;
      removingJob.value=true;
      try {
        const preview=await api('/api/jobs/'+encodeURIComponent(job.id)+'/deletion');
        Object.assign(removal,{open:true,job:{...job,...preview},rows:preview.cases,include:false,reason:''});
      } finally {removingJob.value=false;}
    }
    function markRemoved(ids,removed){
      for(const member of employees){
        for(const m of member.state.messages||[]) for(const card of m.cards||[]){
          if(card.type==='case_drafts') for(const d of card.items){
            if(ids.has(d.accepted_case_id)) d.case_deleted=removed;
          }
          if(card.type==='coverage') for(const point of card.items){
            if(point.references?.some(r=>ids.has(r.id))) point.stale_case=true;
          }
        }
      }
    }
    async function confirmRemoval(){
      const {job,include,rows}=removal;
      const reason=removal.reason.trim();
      if(removal.saving || (include && !reason)) return;
      const scope=include ? rows : [];
      const revisions=Object.fromEntries(scope.map(r=>[r.id,r.revision]));
      const warning=job ? '永久删除「'+job.title+'」的分析记录、草稿和覆盖矩阵，任务不支持恢复。' : '';
      const summary=include ? '删除 '+scope.length+' 条用例，删除理由为「'+reason+'」。用例可在操作日志中恢复。' : '保留所有已入库用例。';
      removal.saving=true;
      try{
        if(!await confirmWrite(warning+summary,job?'确认永久删除分析任务':'确认删除用例')) return;
        const result=job ? await api('/api/jobs/'+encodeURIComponent(job.id),{method:'DELETE',
          json:{version:job.version,delete_cases:include,revisions,reason:include?reason:''}})
          : await api('/api/cases/remove',{method:'POST',json:{revisions,reason}});
        removal.open=false;
        if(job){
          ++matrixRequest;
          matrixLoading.value=false;
          if(jobId.value===job.id) resetChat();
          for(const member of employees){
            if(member.state.jobId===job.id) member.state={};
          }
          commentDrafts.delete(job.id);
          imageDrafts.delete(job.id);
          jobs.value=jobs.value.filter(j=>j.id!==job.id);
          loadJobs();
        }
        if(include){
          markRemoved(new Set(scope.map(r=>r.id)),true);
          reloadList(); loadTree(); refreshTotalAll();
        }
        ElMessage.success((job?'分析任务已删除。':'')+(include?'已删除 '+result.deleted+' 条用例，可从操作日志 #'+result.operation_id+' 恢复。':'已保留正式用例。'));
      } finally {removal.saving=false;}
    }

    async function batch(cmd, label='', rows=selected.value) {
      if (cmd === 'addToPlan') return openQuickPlanModal(rows);
      if (cmd === 'startReview') return openQuickReviewModal(rows);
      if (cmd === 'move') return openMove();
      if (cmd==='remove') return removeCases(selected.value);
      if (scopeCommands[cmd]) {
        Object.assign(batchScope,{open:true, key:cmd, title:scopeCommands[cmd], values:[]});
        return;
      }
      const ids = rows.map(r => r.id);
      let body = cmd;
      if (cmd === 'version') {
        const { value } = await ElMessageBox.prompt('输入版本号（如 v2.4）', '批量设置版本');
        body = { version: (value || '').trim() };
      } else if (cmd === 'req') {
        const { value } = await ElMessageBox.prompt('输入研发需求ID（如 REQ-2026-108）', '批量设置研发需求ID');
        body = { requirement_ids: (value || '').trim() };
      }
      if (!ids.length) return;
      const target = label || (cmd === 'version' ? '业务版本 → ' + (body.version || '清空')
        : cmd === 'req' ? '需求 ID → ' + (body.requirement_ids || '清空')
        : body.priority ? '优先级 → P' + body.priority : '状态 → ' + meta.value.statuses[body.status]);
      if (!await confirmWrite(`将对选中的 ${ids.length} 条用例执行「${target}」。用例编号：${ids.slice(0,8).join('、')}${ids.length>8?' 等':''}。`, '确认批量修改')) return;
      const result = await api('/api/cases/batch', { method: 'POST', json: { ids, ...body } });
      ElMessage.success(`已更新 ${result.updated} 条`); reloadList(); loadTree(); refreshTotalAll();
      return true;
    }

    async function exportCases(layout = null, preview = false) {
      if (loading.value) return;
      const qs = listParams();
      if (selected.value.length) {
        qs.set('ids', selected.value.map(r => r.id).join(','));
      } else if (inSearchMode.value) {
        if (!searchHits.value.length) return ElMessage.warning('当前搜索结果为空，无可导出用例');
        qs.set('ids', searchHits.value.map(r => r.id).join(','));
      }
      if (preview) qs.set('preview', 'true');
      const res = !selected.value.length && inSearchMode.value && appliedSearch.value.mode !== 'fuzzy'
        ? await api('/api/search/export' + (preview ? '?preview=true' : ''), {method:'POST', json:{
            ...appliedSearch.value, ...(layout ? {layout} : {}), filters:{...appliedSearch.value.filters, project:filters.project || '',
              customer:filters.customer || '', environment:filters.environment || '', tags:[...filters.tags]}
          }})
        : await api('/api/cases/export?' + qs, layout ? {method:'POST', json:layout} : {});
      if (preview) return res;
      const blob = await res.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = layout ? layout.name.replace(/[\\/:*?"<>|]/g,'_') + '_用例.xlsx'
        : inSearchMode.value ? `用例搜索_${activeQuery.value.slice(0, 20)}.xlsx` : '用例导出.xlsx';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    }

    // ---------- 用例新建 / 编辑（含未保存前的图片与文档上传） ----------
    const expectationEditor = ref(null);
    const editorOpen = ref(false); const editorTab = ref('case');
    const editing = ref(emptyCase(1, '')); const history = ref([]);
    const similarCases = ref([]); let simTimer = null; const pendingDraft = ref(null);
    const assertionReview = ref({});
    const caseFileInput = ref(null), uploadingCase = ref(false);
    let uploadTarget = null;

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
      const scope=caseScope.value;
      const projects=scope.project && (scope.project==='*' || scopeCatalog.projects.includes(scope.project)) ? [scope.project] : [];
      simple.advanced=false;
      simple.savedCase=null;
      editing.value = { ...emptyCase(libraryId.value, scope.path), projects, version:scope.version,
        requirement_ids:/^#?\d+$/.test(scope.requirement_ids)?scope.requirement_ids.replace(/^#/,''):'',
        ...(prefill || {}) };
      editing.value.steps = editing.value.steps.map(editorStep);
      if (!editing.value.attachment_ids) editing.value.attachment_ids = [];
      if (!editing.value.attachments) editing.value.attachments = [];
      similarCases.value = []; editorTab.value = 'case'; editorOpen.value = true;
    }
    const logs = reactive({open:false, q:'', page:1, items:[], total:0, loading:false});
    const batchView = reactive({open:false, row:null, items:[], busy:false});
    async function inspectBatch(row) {
      batchView.items = await api('/api/operations/'+row.id+'/changes');
      batchView.row = row;
      batchView.open = true;
    }
    const readyItems = computed(() => batchView.items.filter(i=>i.state==='ready'));
    const conflictItems = computed(() => batchView.items.filter(i=>i.state==='conflict'));
    async function undoBatch(single=null) {
      const row = batchView.row;
      const chosen = single ? [single] : readyItems.value;
      if (!row || !chosen.length || batchView.busy) return;
      const skipped = !single && conflictItems.value.length ? `跳过 ${conflictItems.value.length} 条冲突用例，` : '';
      const target = single ? `用例 #${single.id}「${single.title}」` : `${chosen.length} 条用例`;
      const action=chosen[0].delete_again ? '将再次删除，之后仍可通过操作日志恢复。' : chosen[0].restore_deleted ? '将恢复原用例及其编号和历史，不会恢复已删除的分析任务。' : '仅恢复明细中列出的字段，回退记录可再次撤销。';
      if (!await confirmWrite(`${skipped}将${target}恢复至操作 #${row.id} 前的值？${action}`, '确认回退')) return;
      batchView.busy = true;
      try {
        const result = await api('/api/operations/'+row.id+'/undo', {method:'POST', json:{
          ids:chosen.map(i=>i.id), revisions:Object.fromEntries(chosen.map(i=>[i.id,i.revision]))}});
        if(chosen[0].restore_deleted || chosen[0].delete_again){
          markRemoved(new Set(chosen.map(i=>i.id)),chosen[0].delete_again);
        }
        batchView.open = false;
        ElMessage.success(`已恢复 ${result.updated} 条用例，可从操作 #${result.operation_id} 撤销`);
        reloadList(); loadTree(); refreshTotalAll();
      } catch {
        await inspectBatch(row);
      } finally {
        batchView.busy = false;
        await loadLogs(logs.page);
      }
    }
    let logRequest = 0;
    async function loadLogs(page=1) {
      const request = ++logRequest;
      logs.loading = true;
      try {
        const result = await api('/api/operations?' + new URLSearchParams({q:logs.q.trim(),page}));
        if (request === logRequest) Object.assign(logs, result, {page});
      } finally { if (request === logRequest) logs.loading = false; }
    }
    function openLogs() {
      Object.assign(logs, {open:true, q:'', items:[], total:0});
      loadLogs();
    }
    const leftRev = ref(null), rightRev = ref(null), restoring = ref(false);
    async function loadHistory(id) {
      const data = await api(`/api/cases/${id}/history`);
      if (editing.value.id !== id) return;
      history.value = data;
      leftRev.value = (data[1] || data[0])?.revision;
      rightRev.value = data[0]?.revision;
    }
    const revisions = computed(() => new Map(history.value.map(r=>[r.revision,r])));
    const differences = computed(() => {
      const a = revisions.value.get(leftRev.value)?.snapshot;
      const b = revisions.value.get(rightRev.value)?.snapshot;
      if (!a || !b) return [];
      const rows = [];
      const add = (label, old, current) => {
        if ((old ?? '') !== (current ?? '')) rows.push({label, old, current});
      };
      const labels = {...fields, environments:'适用环境', status:'状态', stage:'适用阶段', version:'业务版本', library_id:'用例库'};
      function show(key,val) {
        if (key==='projects') return (val || []).map(projectLabel).join('、');
        if (key==='tags' || key==='environments') return (val || []).join('、');
        if (key==='priority' && val) return 'P'+val;
        if (key==='status') return meta.value.statuses[val] || val;
        return val;
      }
      for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
        if (key === 'module_id') continue;
        if (key !== 'steps') {
          add(labels[key] || key, show(key,a[key]), show(key,b[key]));
          continue;
        }
        for (let i=0;i<Math.max(a.steps?.length || 0,b.steps?.length || 0);i++) {
          const x=a.steps?.[i], y=b.steps?.[i];
          add('步骤 '+(i+1),x?.step,y?.step);
          add('预期 '+(i+1),x?.expected,y?.expected);
          const overrides = step => (step?.expected_overrides || []).map(r =>
            [r.customer && '客户 '+r.customer, r.project && '项目 '+r.project, r.environment && '环境 '+r.environment]
              .filter(Boolean).join(' · ') + ' → ' + r.expected).join('\n');
          add('步骤 '+(i+1)+' 定制预期', overrides(x), overrides(y));
          add('层级 '+(i+1),x?.level ?? 0,y?.level ?? 0);
          const names = step => (step?.attachment_ids || []).map(id => {
            const file = editing.value.attachments.find(a => a.id === id);
            return '#' + id + ' ' + (file?.filename || '已删除');
          }).join('、');
          add('步骤 '+(i+1)+' 附件', names(x), names(y));
        }
      }
      return rows;
    });
    async function restoreRevision() {
      const id=editing.value.id, expected=editing.value.revision, revision=leftRev.value;
      if (restoring.value || !id || revision===expected) return;
      if (!await confirmWrite(`将用例 #${id} 从 R${expected} 回退到 R${revision}，并生成 R${expected+1}。当前未保存的修改将丢失，历史记录和现有附件会保留。`, '确认回退')) return;
      restoring.value = true;
      try {
        const result = await api(`/api/cases/${id}/restore`, {method:'POST',json:{revision,expected_revision:expected}});
        if (editing.value.id===id) {
          await openCase(id);
          editorTab.value = 'history';
        }
        reloadList(); loadTree(); refreshTotalAll();
        loadCaseGov(id); onGovernanceChanged(false);
        ElMessage.success('已回退，当前修订为 R'+result.revision);
      } finally { restoring.value = false; }
    }
    const plansViewRef = ref(null), reviewsViewRef = ref(null), reviewsInitialTab = ref('reviews');
    const govBanner = reactive({ visible: true, staleCount: 0, myReviewCount: 0 });
    const caseGov = reactive({ loading: false, reviews: [], plans: [], logs: [] });
    const quickPlanModal = reactive({
      open: false, saving: false, mode: 'existing', planId: null, newName: '', newVersion: '',
      assignee: '', caseIds: [], plans: [], users: [],
    });
    const quickReviewModal = reactive({
      open: false, saving: false, title: '', reviewers: [], dueDate: '', description: '', caseIds: [], users: [],
    });

    async function loadGovBanner() {
      if (!canQA.value || !user.value) return;
      try {
        const [staleRes, revRes] = await Promise.all([
          api(`/api/case-governance/stale?library_id=${libraryId.value}&size=1`, { quiet: true }),
          api(`/api/case-reviews?library_id=${libraryId.value}&reviewer=${encodeURIComponent(user.value.username)}`, { quiet: true }),
        ]);
        govBanner.staleCount = staleRes?.summary?.total_stale || 0;
        govBanner.myReviewCount = (revRes?.items || []).filter(r => ['open', 'in_progress'].includes(r.status)).length;
      } catch { /* ignore quiet banner errors */ }
    }

    async function loadCaseGov(id) {
      if (!id || !canQA.value) return;
      caseGov.loading = true;
      try {
        const res = await api(`/api/cases/${id}/governance`, { quiet: true });
        if (editing.value.id === id) {
          caseGov.reviews = res.reviews || [];
          caseGov.plans = res.plans || [];
          caseGov.logs = res.logs || [];
        }
      } catch {
        caseGov.reviews = []; caseGov.plans = []; caseGov.logs = [];
      } finally { caseGov.loading = false; }
    }

    function openReviewsCenter(tabName = 'reviews') {
      reviewsInitialTab.value = tabName;
      enterQA('reviews');
      nextTick(() => reviewsViewRef.value?.switchTab?.(tabName));
    }

    function jumpToReview(reviewId, caseId = null) {
      reviewsInitialTab.value = 'reviews';
      enterQA('reviews');
      nextTick(() => reviewsViewRef.value?.openReview?.(reviewId,caseId));
    }

    async function jumpToProductAsset(target, scope) {
      if (scope.kind !== 'product') return;
      const lid = scope.library_id || libraryId.value;
      const owner = user.value;
      const productScope = {product:scope.product,module_name:'',module_id:null};
      if (!canQA.value) {
        if (target !== '产品知识库' || !owner?.jobs?.includes('PM')) return;
        // PM-only document access is limited to the default library.
        libraryId.value = 1;
        onSelectFeatureScope(productScope);
        area.value = 'knowledge';
        return;
      }
      const base = '/api/libraries/' + lid;
      const [nodes, catalog] = await Promise.all([api(base+'/modules'), api(base+'/scope')]);
      if (area.value !== 'delivery' || user.value !== owner || deliveryRef.value?.atHome || deliveryRef.value?.project?.id !== scope.id) return;
      const root = nodes.find(r => r.id === scope.case_module_id || r.name === scope.product);
      if (target === '测试用例库' && !root) return ElMessage.warning('当前用例库还没有此产品的目录，请先核对产品名称和用例库。');
      libraryId.value = lid;
      treeRequest++;
      tree.value = nodes;
      Object.assign(scopeCatalog, catalog);
      Object.assign(filters, defaultFilters, {project:'', customer:'', tags:[]});
      treeFilter.value = activeQuery.value = searchQ.value = '';
      appliedSearch.value = null;
      searchHits.value = [];
      clearKnowledge();
      knowledge.file = null;
      knowledge.kind = 'all';
      onSelectFeatureScope(productScope);
      if (target === '产品知识库') return switchWorkspace('knowledge');
      switchWorkspace('cases');
      await nextTick();
      selectModule(root.id);
      refreshTotalAll();
    }

    function jumpToPlan(planId, targetLibrary) {
      if (targetLibrary && canQA.value) libraryId.value=targetLibrary;
      enterQA('plans');
      if (!planId) return;
      nextTick(() => plansViewRef.value?.openPlan?.(planId));
    }

    function onGovernanceChanged(refreshList = true) {
      loadGovBanner();
      if (refreshList) {
        reloadList();
        refreshTotalAll();
      }
      reviewsViewRef.value?.reloadActive?.();
    }

    async function openQuickPlanModal(rows = selected.value) {
      const ids = (rows || []).map(r => r.id).filter(Boolean);
      if (!ids.length) return ElMessage.warning('请先选择要加入测试计划的用例');
      const [planRes, userList] = await Promise.all([
        api(`/api/test-plans?library_id=${libraryId.value}`, { quiet: true }).catch(() => ({ items: [] })),
        api('/api/users', { quiet: true }).catch(() => []),
      ]);
      const activePlans = (planRes.items || []).filter(p => p.status !== 'archived');
      Object.assign(quickPlanModal, {
        open: true,
        saving: false,
        caseIds: ids,
        plans: activePlans,
        users: userList || [],
        mode: activePlans.length ? 'existing' : 'new',
        planId: activePlans[0]?.id || null,
        newName: '',
        newVersion: filters.version || '',
        customer:filters.customer || '',
        project:['*','?'].includes(filters.project) ? '' : filters.project,
        environment:filters.environment || '',
        assignee: user.value?.username || '',
      });
    }

    async function submitQuickPlan() {
      quickPlanModal.saving = true;
      try {
        let targetPlanId = quickPlanModal.planId;
        if (quickPlanModal.mode === 'new') {
          if (!quickPlanModal.newName.trim()) return ElMessage.warning('请输入新测试计划名称');
          const created = await api('/api/test-plans', {
            method: 'POST',
            json: {
              library_id: libraryId.value,
              name: quickPlanModal.newName.trim(),
              version: quickPlanModal.newVersion.trim(),
              customer:quickPlanModal.customer || '',
              project:quickPlanModal.project || '',
              environment:quickPlanModal.environment || '',
              case_ids: quickPlanModal.caseIds,
              default_assignee: quickPlanModal.assignee || '',
            },
          });
          targetPlanId = created.id;
          ElMessage.success(`已创建测试计划 #${created.id} 并加入 ${created.metrics.total} 条用例`
            + (created.inapplicable ? `（跳过不适用 ${created.inapplicable} 条）` : ''));
        } else {
          if (!targetPlanId) return ElMessage.warning('请选择目标测试计划');
          const res = await api(`/api/test-plans/${targetPlanId}/cases`, {
            method: 'POST',
            json: { case_ids: quickPlanModal.caseIds, assignee: quickPlanModal.assignee || '' },
          });
          ElMessage.success(`已加入 ${res.added} 条用例` + (res.skipped ? `（跳过已在计划中 ${res.skipped} 条）` : '')
            + (res.inapplicable ? `（跳过不适用 ${res.inapplicable} 条）` : ''));
        }
        quickPlanModal.open = false;
        if (editing.value.id) loadCaseGov(editing.value.id);
        reloadList();
        jumpToPlan(targetPlanId);
      } finally { quickPlanModal.saving = false; }
    }

    async function openQuickReviewModal(rows = selected.value) {
      const ids = (rows || []).map(r => r.id).filter(Boolean);
      if (!ids.length) return ElMessage.warning('请先选择要发起在线评审的用例');
      const userList = await api('/api/users', { quiet: true }).catch(() => []);
      const firstTitle = rows?.[0]?.title || '';
      Object.assign(quickReviewModal, {
        open: true,
        saving: false,
        caseIds: ids,
        users: userList || [],
        title: ids.length === 1 && firstTitle ? `用例评审：${firstTitle.slice(0, 48)}` : `${currentModulePath.value ? currentModulePath.value.replace(/^\/+/, '') + ' · ' : ''}用例在线评审（${ids.length} 条）`,
        reviewers: user.value?.username ? [user.value.username] : [],
        dueDate: '',
        description: '',
      });
    }

    async function submitQuickReview() {
      if (!quickReviewModal.title.trim()) return ElMessage.warning('请输入评审主题');
      if (!quickReviewModal.reviewers.length) return ElMessage.warning('请至少指定一位评审人');
      quickReviewModal.saving = true;
      try {
        const created = await api('/api/case-reviews', {
          method: 'POST',
          json: {
            library_id: libraryId.value,
            title: quickReviewModal.title.trim(),
            reviewers: quickReviewModal.reviewers,
            due_date: quickReviewModal.dueDate || '',
            description: quickReviewModal.description.trim(),
            case_ids: quickReviewModal.caseIds,
          },
        });
        quickReviewModal.open = false;
        ElMessage.success(`已创建在线评审单 #${created.id}`);
        if (editing.value.id) loadCaseGov(editing.value.id);
        onGovernanceChanged();
        jumpToReview(created.id);
      } finally { quickReviewModal.saving = false; }
    }

    async function openCase(id) {
      simple.savedCase=null;
      pendingDraft.value = null;
      const c = await api(`/api/cases/${id}`);
      c.steps = c.steps.length ? c.steps.map(editorStep) : [editorStep()];
      editing.value = { ...c, attachment_ids: [], note: '' };
      similarCases.value = []; editorTab.value = 'case'; editorOpen.value = true;
      history.value = []; caseGov.reviews = []; caseGov.plans = []; caseGov.logs = [];
      await Promise.all([loadHistory(id), loadCaseGov(id)]);
    }
    const quality = ref([]), trace = ref([]), editorRules = ref([]);
    let adviceRequest=0;
    watch(()=>[editorOpen.value,editing.value.id], async ([open,id])=>{
      trace.value=[];
      if (open && id) {
        const result=await api('/api/cases/'+id+'/trace');
        if (editorOpen.value && editing.value.id===id) trace.value=result;
      }
    });
    async function inspect(c) {
      return api('/api/cases/check',{method:'POST',json:{
        library_id:libraryId.value,exclude_id:c.id||null,projects:c.projects||[],environments:c.environments||[],product:c.product||'',
        module_name:c.module_name||'',version:c.version||'',title:c.title,precondition:c.precondition||'',steps:c.steps||[]
      }});
    }
    function checkSimilar() {
      clearTimeout(simTimer);
      const seq=++adviceRequest;
      quality.value=[]; similarCases.value=[]; editorRules.value=[];
      if (!editorOpen.value || !editing.value.title.trim()) return;
      simTimer=setTimeout(async()=>{
        const result=await inspect(editing.value);
        if (seq===adviceRequest) {quality.value=result.quality||[]; similarCases.value=result.similar||[]; editorRules.value=result.rules||[];}
      },500);
    }
    watch([editorOpen,editing],checkSimilar,{deep:true});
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

    function triggerCaseUpload(kind, step = null) {
      if (uploadingCase.value) return;
      uploadTarget = {kind, step, editor:editing.value};
      if (caseFileInput.value) { caseFileInput.value.value = ''; caseFileInput.value.click(); }
    }
    async function onCaseFilesSelected(e) {
      const files = Array.from(e.target.files || []);
      const target = uploadTarget;
      uploadTarget = null;
      if (target) await uploadCaseFiles(files,target);
    }
    async function onEditorPaste(e, step = null) {
      // Clipboard items are only readable during the paste event, before awaiting confirmation.
      const files = Array.from(e.clipboardData?.items || [])
        .filter(it => it.type.startsWith('image/')).map(it => it.getAsFile()).filter(Boolean);
      if (!files.length) return;
      e.preventDefault();
      await uploadCaseFiles(files, {kind:'image',step,editor:editing.value});
    }
    async function uploadCaseFiles(files,{editor,kind,step}) {
      if (!files.length || uploadingCase.value || editor !== editing.value) return;
      const target = step ? '，保存后关联到步骤 ' + stepNo(editor.steps.indexOf(step))
        : editor.id ? '并立即关联到用例 #' + editor.id : '';
      if (!await confirmWrite('上传 ' + files.length + ' 个附件' + target + '？')) return;
      uploadingCase.value = true;
      try {
        for (const file of files) {
          if (!editorOpen.value || editor !== editing.value) break;
          await attachFileToEditing(file, kind, editor, step);
        }
      } finally { uploadingCase.value = false; }
    }
    async function attachFileToEditing(file, kind, editor, step) {
      const att = await uploadOneFile(file, kind, step ? null : editor.id);
      if (editor !== editing.value || !editorOpen.value) return;
      if (att.document_revision) {
        if (att.document_revision === editor.revision + 1) editor.revision = att.document_revision;
        else ElMessage.warning('用例已有新修订，请重新打开后核对');
        await loadHistory(editor.id);
      }
      editor.attachments.push(att);
      if (!editor.id || step) editor.attachment_ids.push(att.id);
      if (step) step.attachment_ids.push(att.id);
      if (kind === 'prd' || kind === 'design') {
        const key = kind + '_doc';
        const lines = documentLines(editor[key]).split('\n').map(s => s.trim()).filter(Boolean);
        editor[key] = [...new Set([...lines, att.filename])].join('\n');
      }
      ElMessage.success(`已上传 ${att.filename}`);
    }
    async function deleteAttachment(a) {
      const c = editing.value;
      if (!await confirmWrite(`删除附件「${a.filename}」并解除所有步骤关联？版本回退无法恢复已删除的文件。`)) return;
      const query = c.revision ? '?expected_revision=' + c.revision : '';
      const result = await api(`/api/attachments/${a.id}` + query, { method: 'DELETE' });
      c.attachments = c.attachments.filter(x => x.id !== a.id);
      c.attachment_ids = c.attachment_ids.filter(id => id !== a.id);
      for (const step of c.steps) step.attachment_ids = step.attachment_ids.filter(id => id !== a.id);
      if (result.revision) {
        c.revision = result.revision;
        await loadHistory(c.id);
        reloadList();
      }
    }

    function normalizeDocuments(data) {
      for (const [field, label] of Object.entries(documentFields)) {
        const list = documentList(data[field], integrations.value?.zentao_base_url);
        if (list.error) {
          ElMessage.warning(label + ' ' + list.error);
          return false;
        }
        data[field] = list.text;
      }
      return true;
    }

    async function saveCase() {
      const c = editing.value;
      if (uploadingCase.value || accepting.value) return;
      const blank = c.steps.findIndex(s => s.attachment_ids.length && !s.step.trim());
      if (blank >= 0) return ElMessage.warning('请为第 ' + stepNo(blank) + ' 步的附件填写操作内容');
      if (!c.title.trim()) return ElMessage.error('请填写用例名称');
      if (!validProjectSelection(c.projects)) return;
      const incomplete = c.steps.findIndex(s => s.expected_overrides?.length && (!s.step.trim() || !s.expected.trim()));
      if (incomplete >= 0) return ElMessage.warning('第 ' + stepNo(incomplete) + ' 步已配置定制预期，请填写操作和标准预期');
      const body = { ...c };
      if (!normalizeDocuments(body)) return;
      ['id', 'attachments', 'module_path', 'created_at', 'updated_at', 'created_by', 'updated_by', 'owner', 'reviewer', 'revision', 'zentao_id','execution_reference', 'review_badge', 'exec_summary'].forEach(k => delete body[k]);
      if (pendingDraft.value && !c.id) {
        const draft = pendingDraft.value;
        const edited = { ...draft, ...body };
        const reviews = {};
        for (const proof of draft.assertions || []) {
          const review = assertionReview.value[proof.rule_id];
          if (!review?.basis.trim()) continue;
          const expected = c.steps[review.index]?.expected;
          if (!expected?.trim()) return ElMessage.warning('请核对等义条款对应的步骤和预期结果');
          reviews[proof.rule_id] = {revision:proof.revision, step_index:review.index, expected, basis:review.basis.trim()};
        }
        const result = await acceptDrafts([edited], body.attachment_ids, {[draft.draft_id]:reviews});
        if (result) {
          Object.assign(draft, body, {assertions:edited.assertions});
          draft._state = 'accepted';
          draft.accepted_case_id = result[0];
          editorOpen.value = false;
        }
        return;
      }
      const checks=await inspect(c);
      quality.value=checks.quality; similarCases.value=checks.similar;
      const notice=[...checks.quality, ...checks.similar.map(h=>'#'+h.id+' '+h.reason)].slice(0,4).join('。');
      const prompt=c.id ? `保存用例 #${c.id}「${c.title}」的修改？` : `创建用例「${c.title}」？`;
      if (!await confirmWrite(notice ? notice+'。确认继续？' : prompt, notice?'入库前请核对':'确认操作')) return;
      if (c.id) {
        body.expected_revision = c.revision;
        await api(`/api/cases/${c.id}`, { method: 'PUT', json: body });
        ElMessage.success('已保存');
      } else {
        const r = await api('/api/cases', { method: 'POST', json: body });
        editing.value.id = r.id;
        ElMessage.success('已创建');

      }
      const fresh = await api(`/api/cases/${editing.value.id}`);
      editing.value = { ...fresh, steps:fresh.steps.map(editorStep), attachment_ids: [], note: '' };
      simple.savedCase=fresh.id;
      await Promise.all([loadHistory(fresh.id), loadCaseGov(fresh.id)]);
      reloadList(); loadTree(); refreshTotalAll();
      onGovernanceChanged(false);
    }

    // ---------- 导入 ----------
    const importOpen = ref(false), importFile = ref(null);
    let fromHome = false;
    function openImport(file=null, home=false){
      if(!canQA.value || importOpen.value) return;
      fromHome=home;
      importFile.value=file;
      importOpen.value=true;
    }
    function closeImport(){
      importOpen.value=false;
      importFile.value=null;
      fromHome=false;
    }
    function finishImport({libraryId:id,file,result}){
      if(id===libraryId.value){ loadTree(); reloadList(); refreshTotalAll(); }
      if(fromHome) homeDesk.value?.receipt(file,result);
    }
    const homeDesk = ref(null), homeContext = ref(null);
    const contextFolder=computed(()=>homeContext.value?.folder?.(aiHome.folderId));
    watch(()=>aiHome.contextVersion,()=>{
      if(user.value && token.value)homeContext.value?.refresh();
    });
    function newContext(folderId=0){
      homeDesk.value?.clear();
      aiHome.folderId=folderId;
    }
    async function leaveContext(){
      if(aiHome.input.trim() && !await confirmWrite('退出会清除尚未发送的输入。','退出当前任务','退出'))return;
      newContext();
    }
    function updateContext(detail){
      if(detail.key!==aiHome.threadKey)return;
      aiHome.threadRevision=detail.revision;
      aiHome.folderId=detail.folder_id;
      const {title,progress,method,next_step,version,source_key,references,unavailable}=detail;
      aiHome.task={title,progress,method,next_step,version,source_key,references,unavailable,
        draft:detail.kind==='chat' && !!detail.draft,restored:aiHome.task?.restored};
    }
    function verifyReferences({references,unavailable}){
      if(aiHome.task)Object.assign(aiHome.task,{references,unavailable});
    }
    function applyReferences(detail){
      // Confirmation binds the draft. Keep the user's exact input and do not start the task.
      aiHome.threadKey=detail.key;
      updateContext(detail);
      aiHome.contextVersion++;
      homeDesk.value?.focus();
    }
    async function insertReference(item){
      if(aiHome.reuseSaving || desk.busy || !aiHome.threadKey)return;
      if(!aiHome.input.trim())return ElMessage.info('请先填写本次任务目标，再插入参考。');
      const owner=user.value, library=libraryId.value, key=aiHome.threadKey, revision=aiHome.threadRevision;
      const current=()=>owner===user.value && library===libraryId.value && aiHome.threadKey===key && aiHome.threadRevision===revision;
      aiHome.reuseSaving=true;
      aiHome.insertingReference=true;
      try{
        const detail=await api('/api/home/contexts/'+encodeURIComponent(key)+'?library_id='+library,{quiet:true});
        if(!current())return;
        if(detail.revision!==revision || detail.archived){
          aiHome.task.references=[];
          return ElMessage.warning('任务已变化，请从侧栏重新打开。');
        }
        updateContext(detail);
        const fresh=detail.references.find(r=>r.id===item.id && r.stamp===item.stamp);
        if(!fresh)return ElMessage.warning('参考已失效，请重新核对。');
        const input=aiHome.input+'\n\n【任务参考 · '+fresh.title+'】\n'+fresh.content;
        if(input.length>4000)return ElMessage.warning('插入后会超过 4000 字，请先精简输入内容。');
        aiHome.input=input;
        homeDesk.value?.focus();
      }catch(e){
        if(current()){
          if([403,404].includes(e.status))aiHome.task.references=[];
          ElMessage.warning('无法核对参考，请重新打开任务后再试。');
        }
      }finally{
        if(owner===user.value && library===libraryId.value)aiHome.reuseSaving=aiHome.insertingReference=false;
      }
    }
    function removeContext(key){
      if(key===aiHome.threadKey)newContext(aiHome.folderId);
    }
    function resumeContext(detail){
      if(detail.kind==='job')return openReportTask(detail.key.slice(4),detail.worker||'');
      newContext(detail.folder_id);
      aiHome.threadKey=detail.key;
      updateContext(detail);
      aiHome.turns=detail.turns;
      aiHome.skillIds=detail.skill_ids||[];
      aiHome.skillMode=detail.skill_mode||'auto';
      aiHome.task.restored=!!detail.turns.length;
      aiHome.input=detail.draft;
      desk.s.context={...detail.context};
      if(detail.turns.length)homeDesk.value?.showLatest();
      homeDesk.value?.focus();
    }
    // Capture the initiating account, library and draft before any asynchronous handoff.
    // A failed link never retries the business action or overwrites a newer grouping.
    function contextBinding(){
      const owner=user.value, library=libraryId.value, folder_id=aiHome.folderId;
      const key=aiHome.task?.draft ? aiHome.threadKey : '';
      const revision=key ? aiHome.threadRevision : 0;
      if(!folder_id&&!key)return null;
      const current=()=>owner===user.value && library===libraryId.value;
      return async source=>{
        if(!current() || !source)return;
        try{
          const saved=await api('/api/home/contexts/'+encodeURIComponent(source)+'/attach?library_id='+library,
            {method:'POST',quiet:true,json:{key,revision,folder_id}});
          if(!current())return;
          if(key && aiHome.threadKey===key && aiHome.threadRevision===revision){
            aiHome.threadKey=saved.key;
            updateContext(saved);
          }
        }catch(e){
          if(current())ElMessage.warning('任务已保存，请在侧栏核对项目归属。');
        }finally{if(current())aiHome.contextVersion++;}
      };
    }
    function contextTool(id){
      if(id==='all')return simple.show();
      if(id==='memory'){memoryOpen.value=true;return;}
      if(id==='assets'){
        executionTarget.value={assets:true};
        executionVisit.value++;
        enterQA('execution');
        nextTick(()=>{executionTarget.value=null});
        return;
      }
      homeDesk.value?.openTool(id);
    }

    // ---------- AI 助手：上传 PRD/UI图 + 交互式决策卡片 + 批量生成草稿 ----------
    const runningProcess = employeeRef('runningProcess', null);
    const messages = employeeRef('messages', []); const chatInput = employeeRef('chatInput', ''); const chatting = employeeRef('chatting', false);
    const pendingFiles = employeeRef('pendingFiles', []); const uploadingChat = employeeRef('uploadingChat', false); const chatFileInput = ref(null);
    const processingFiles = employeeRef('processingFiles', false);
    const busy = computed(() => memberBusy(employee.value));
    const allCards = computed(() => messages.value.flatMap(m => m.cards || []));
    const allDrafts = computed(() => allCards.value.filter(c => c.type === 'case_drafts').flatMap(c => c.items));
    const caseFlow = computed(() => window.JobProcess.plan(activeJob.value?.status, messages.value));
    const latestCoverage = computed(() => allCards.value.filter(c => c.type === 'coverage').at(-1));
    function linkedDrafts(point) {
      return allDrafts.value.filter(d => !d.case_deleted && !d.discarded && (d.point_ids || []).includes(point.id));
    }
    function coverageLabel(point) {
      if (point.exclusion) return '已排除';
      if (point.action==='待确认') return '待确认';
      if (!point.selected) return '未选择';
      if (point.action === '复用') return '复用已有';
      if (point.action === '待确认') return '待确认';
      const matches = linkedDrafts(point);
      if (!matches.length) return '待覆盖';
      return matches.some(d => d.accepted_case_id) ? '已入库' : matches.length + ' 条草稿';
    }
    // Count each point once, regardless of how many cases it produced.
    const matrixFinalized = computed(() => Boolean(activeJob.value?.status === 'completed' || latestCoverage.value?._submitted));
    const matrixRows = computed(()=>{
      const card=latestCoverage.value;
      const finalized=matrixFinalized.value;
      const byPoint=new Map();
      for(const d of allDrafts.value){
        if(d.case_deleted || d.discarded || d._state==='discarded') continue;
        for(const id of d.point_ids||[]){
          if(!byPoint.has(id)) byPoint.set(id,[]);
          byPoint.get(id).push(d);
        }
      }
      const rows=(card?.items||[]).map((p,idx)=>{
        const drafts=byPoint.get(p.id)||[];
        const ids=[...new Set([
          ...drafts.map(d=>d.accepted_case_id).filter(Boolean),
          ...(card._submitted && p.selected && p.action==='复用' ? (p.case_ids||[]) : []),
        ])];
        let state, tag='warning', note='', rank=idx;
        if(finalized){
          if(p.exclusion){
            state='已排除'; tag='info'; note=p.exclusion; rank=7;
          } else if(p.stale_case || p.stale_evidence){
            state='待复核'; tag='warning'; note='用例或依据已变化'; rank=2;
          } else if(p.action==='待确认'){
            state='未纳入（未澄清）'; tag='info'; note='提交时规则未澄清，未纳入本轮生成'; rank=6;
          } else if(!p.selected){
            state=p.action==='补充'?'未纳入（未选补充）':'未纳入（本轮未选）';
            tag='info';
            note=p.action==='补充'?'本轮未选择补充现有用例':'本轮人工未勾选生成';
            rank=p.action==='补充'?5:4;
          } else if(ids.length){
            state='已覆盖'; tag='success'; note=p.action==='复用'?'复用已有用例':'本轮已入库'; rank=0;
          } else if(drafts.length){
            state='仅有草稿'; tag='warning'; note='草稿待审核入库'; rank=1;
          } else {
            state='未生成用例'; tag='warning'; note=p.gap || '本轮未产出用例'; rank=3;
          }
        } else {
          if(p.exclusion){ state='已排除'; tag='info'; }
          else if(p.stale_case || p.stale_evidence){ state='待复核'; tag='warning'; }
          else if(p.action==='待确认'){ state='待确认'; tag='warning'; }
          else if(!p.selected){ state=p.action==='补充'?'补充未选':'未勾选'; tag='warning'; }
          else if(ids.length){ state='正式覆盖'; tag='success'; }
          else if(drafts.length){ state='仅有草稿'; tag='warning'; }
          else { state=card._submitted?'待覆盖':'待提交'; tag='warning'; }
          note=p.exclusion || (state==='待复核'?'用例或依据已变化':p.unclear && !p.clarification?'需澄清规则或补充依据':p.gap || '');
        }
        return {p,state,tag,ids,note,rank,idx};
      });
      if(finalized) rows.sort((a,b)=>(a.rank-b.rank)||(a.idx-b.idx));
      return rows;
    });
    const matrixStats=computed(()=>{
      const finalized=matrixFinalized.value;
      const counts={};
      for(const {state} of matrixRows.value) counts[state]=(counts[state]||0)+1;
      const allTotal=matrixRows.value.length;
      const excluded=counts['已排除']||0;
      const unselected=(counts['未纳入（未澄清）']||0)+(counts['未纳入（本轮未选）']||0)+(counts['未纳入（未选补充）']||0)
        +(counts['待确认']||0)+(counts['未勾选']||0)+(counts['补充未选']||0);
      const included=Math.max(0, allTotal-excluded-unselected);
      const total=allTotal-excluded;
      const formal=finalized ? (counts['已覆盖']||0) : (counts['正式覆盖']||0);
      const includedPercent=included ? Math.round(100*formal/included) : 0;
      const order=finalized
        ? ['已覆盖','仅有草稿','待复核','未生成用例','未纳入（本轮未选）','未纳入（未选补充）','未纳入（未澄清）','已排除']
        : ['正式覆盖','仅有草稿','待确认','补充未选','未勾选','待提交','待覆盖','待复核','已排除'];
      const alwaysShow=finalized ? ['已覆盖','已排除'] : ['正式覆盖','仅有草稿','已排除'];
      const groups=order
        .filter(k=>counts[k] || alwaysShow.includes(k))
        .map(name=>({name,count:counts[name]||0}));
      return {
        allTotal, included, unselected, excluded, total, formal, groups,
        includedPercent,
        percent: finalized ? includedPercent : (total ? Math.round(100*formal/total) : 0),
      };
    });
    const visibleMatrix=computed(()=>{
      const q=matrixSearch.value.trim().toLowerCase();
      return matrixRows.value.filter(({p,state,ids})=>
        (matrixFilter.value==='全部'||state===matrixFilter.value) &&
        (!q || [p.id,p.rule_id,p.point,p.source,p.dimension,p.refinement?.system,p.refinement?.kind,
          p.refinement?.priority,p.refinement?.necessity,p.refinement?.decision,...ids.map(i=>'#'+i)].join(' ').toLowerCase().includes(q)));
    });
    function needsNewConfirmation(p) {
      return p.selected && !p.exclusion && p.action==='新增' && p.unclear && !p.clarification?.trim();
    }
    function matrixPayload(card) {
      return card.items.map((row)=>{
        const {id,split_from,point,business_object,precondition,operation,expected,clarification,exclusion,gap,selected,
                              case_ids,evidence_ids,action,attachment_ids}=row;
        return {required_id:row._requiredId,regression_pick:row._regressionPick,confirm_new:!!needsNewConfirmation(row),id,split_from,point,business_object,precondition,operation,expected,
                                clarification,exclusion,gap,selected:!!selected && !exclusion,case_ids,evidence_ids,action,attachment_ids:attachment_ids||[]};
      });
    }
    const matrixUrl = card => '/api/jobs/' + encodeURIComponent(card.job_id) + '/matrix';
    const matrixRunning = card => ['running','pausing'].includes(card?.analysis?.status);

    function updateMatrix(card, result) {
      if (card !== latestCoverage.value || card.job_id !== jobId.value ||
          result.revision < card.revision) return;
      const changed = matrixRunning(card) !== matrixRunning(result);
      if (result.items) {
        delete card._refineError;
        if (!result.recovery) delete card.recovery;
        if (!result.required_coverage) delete card.required_coverage;
        if (!result.refinement) delete card.refinement;
        if (!result.scenarios) delete card.scenarios;
      }
      Object.assign(card, result.items ? hydrateCard(result) : result);
      if (!matrixRunning(result) || result.queued) delete card.batch_current;
      card.queued = !!result.queued;
      if (assignment.value && changed) aiHome.reportVersion++;
      const entry = activeJob.value;
      if (entry && !card._submitted) entry.status = card.queued ? 'queued' : matrixRunning(card) ? 'analysis' : 'coverage';
    }

    // One observer for the visible card. Switching assistants never stops a server job.
    watch([latestCoverage, () => latestCoverage.value?.analysis?.status, jobId, user],
      ([card,status,id,account], previous, cleanup) => {
        if (!account || !matrixRunning(card) || card.job_id !== id) return;
        clearTimeout(pollingTimer);
        let timer, stopped=false, failures=0;
        const controller = new AbortController();
        cleanup(() => { stopped=true; clearTimeout(timer); controller.abort(); });
        async function poll() {
          try {
            const result = await api(matrixUrl(card)+'/analysis', {
              signal:controller.signal, quiet:true, cache:'no-store'});
            if (stopped || status !== card.analysis.status) return;
            updateMatrix(card, result);
            failures=0;
            if (!matrixRunning(result)) {
              if (result.recovery?.reason) ElMessage.warning(result.recovery.reason);
              else if (result.analysis?.status==='completed') ElMessage.success('资料分析完成，请核对测试点');
              loadJobs().catch(()=>{});
              return;
            }
          } catch (error) {
            if (stopped || !user.value) return;
            if ([403,404,409].includes(error.status)) {
              ElMessage.warning(error.message);
              return;
            }
            if (++failures===2) ElMessage.warning('进度暂时无法同步，正在自动重连');
          }
          if (!stopped) timer=setTimeout(poll,failures ? 4000 : 1200);
        }
        timer=setTimeout(poll,400);
      });

    async function decideTogether(card,body) {
      if (busy.value || matrixRunning(card) || card.job_id!==jobId.value || card!==latestCoverage.value || card._submitted) return;
      const owner=employee.value;
      owner.state.taskBusy=true;
      try {
        const result=await api(matrixUrl(card)+'/decisions',{method:'POST',json:body});
        updateMatrix(card,result);
        aiHome.reportVersion++;
        ElMessage.success('已重新匹配 '+body.ids.length+' 项，请核对结果');
      } catch (error) {
        if (!error.status) ElMessage.warning('请重新打开任务核对保存结果');
      } finally {owner.state.taskBusy=false;}
    }

    async function recoverMatrix(card,body) {
      if (busy.value || matrixRunning(card) || card.job_id!==jobId.value || card!==latestCoverage.value ||
          card._submitted || card.example || card.recovery?.stale || !card.recovery?.reason) return;
      const owner=employee.value;
      owner.state.taskBusy=true;
      try {
        const result=await api(matrixUrl(card)+'/recovery',{method:'POST',json:{
          ...body,revision:card.revision||1,items:matrixPayload(card)}});
        if (card.job_id!==owner.state.jobId || result.revision<card.revision) return;
        updateMatrix(card,result);
        if (!matrixRunning(result)) {
          if (owner.state.assignment) aiHome.reportVersion++;
          if (result.recovery?.reason) ElMessage.warning(result.recovery.reason);
          else ElMessage.success(body.action==='ack'?'已记录人工核对，请确认测试范围':'本段已重试，请核对测试范围');
        }
      } catch (error) {
        if (!error.status) ElMessage.warning('请求结果未确认，请重新打开任务查看核对状态');
      } finally {owner.state.taskBusy=false;}
    }

    async function refreshMatrix(card,more) {
      if (busy.value || matrixRunning(card) || card.job_id!==jobId.value) return;
      const owner=employee.value;
      owner.state.taskBusy=true;
      try {
        const result=await api(matrixUrl(card)+(more?'/analysis':''),{method:'POST',json:{
          items:matrixPayload(card),revision:card.revision||1}});
        updateMatrix(card,result);
        if (!more) ElMessage.success('矩阵已保存，请核对候选和引用');
      } catch (error) {
        if (!error.status) ElMessage.warning('请求结果未确认，请重新打开任务查看进度');
      } finally {owner.state.taskBusy=false;}
    }

    async function refineMatrix(card, undo=false, operation='refine') {
      if (busy.value || card!==latestCoverage.value || card.job_id!==jobId.value ||
          card._submitted || card.example || matrixRunning(card) || (card.cursor||0)<(card.total_parts||0)) return;
      // Both views group saved data only. Never overwrite unsaved choices.
      const grouping=operation!=='refine';
      if (operation==='flows' && !card.scenarios) return;
      if (operation==='risk' && (!card.scenarios?.flows || card.scenarios.flows.risk?.impact)) return;
      if (operation==='impact' && !card.scenarios?.flows?.risk) return;
      if (grouping && (!card.refinement || card.refinement.stale ||
          card.items.some(r=>r._dirty || r._reviewChanged || !r.refinement || r.refinement.stale || r.id.startsWith('new-')))) return;
      const owner=employee.value;
      owner.state.taskBusy=true;
      card._refining=['risk','impact'].includes(operation) ? operation : grouping ? (undo?'ungroup':'group') : (undo?'undo':'refine');
      card._refineError='';
      try {
        const json={revision:card.revision||1,undo};
        if (!grouping) json.items=matrixPayload(card);
        const result=await api(matrixUrl(card)+'/'+operation,{method:'POST',quiet:true,json});
        updateMatrix(card,result);
      } catch (error) {
        card._refineError=error.status ? error.message : '请求结果未确认，请重新打开任务查看测试范围。';
      } finally {
        card._refining='';
        owner.state.taskBusy=false;
      }
    }

    async function pauseMatrix(card) {
      if (busy.value || card.job_id!==jobId.value || card.analysis?.status!=='running') return;
      const owner=employee.value;
      owner.state.taskBusy=true;
      try {
        const result=await api(matrixUrl(card)+'/analysis/pause',{
          method:'POST',json:{run_id:card.analysis.run_id}});
        if (matrixRunning(card)) updateMatrix(card,result);
      } catch (error) {
        if (!error.status) ElMessage.warning('暂停结果未确认，正在同步进度');
      } finally {owner.state.taskBusy=false;}
    }
    async function startBug(info) {
      if (busy.value) return;
      resetChat(false, true);
      await streamChatRequest({message:info.message,attachment_ids:info.attachment_ids,new_job:true,library_id:libraryId.value},
        {role:'user',text:info.message,cards:[]});
    }
    function citations(d) {
      return (latestCoverage.value?.items||[]).filter(p=>d.point_ids?.includes(p.id))
        .flatMap(p=>(p.sources||[]).filter(s=>p.evidence_ids?.includes(s.id)));
    }
    function selectedCount(card) {
      return card.items.filter(p => !p.exclusion && p.selected && p.action !== '待确认').length;
    }
    async function confirmCoverage(card) {
      if (busy.value || matrixRunning(card) || card._submitted || card.recovery?.reason || !selectedCount(card)) return;
      if (card.items.some(p => !p.point.trim() || (p.selected && p.action === '待确认'))) {
        return ElMessage.warning('请填写选中的测试点并确定处理方式');
      }
      if (card.items.some(p => p.selected && p.action === '复用' && !p.case_ids?.length)) {
        return ElMessage.warning('没有匹配用例的测试点无法复用');
      }
      const manual = card.items.filter(needsNewConfirmation);
      const notice = manual.length ? `其中 ${manual.length} 项尚未补充澄清依据，确认后将按当前描述新增草稿，请核对业务规则。` : '';
      // Guard the dialog itself, before the asynchronous submission sets _submitted.
      const owner=employee.value;
      owner.state.taskBusy=true;
      try {
        if (!await confirmWrite(`确认 ${selectedCount(card)} 个测试点？${notice}复用项将关联已有用例，Bug 回归任务会同步关联缺陷，其余选中项将生成草稿。`)) return;
      } finally { owner.state.taskBusy=false; }
      if (employee.value!==owner || card!==latestCoverage.value || card._submitted) return;
      card._submitted = true;
      const ok = await streamChatRequest({
        job_id: card.job_id || jobId.value, library_id: libraryId.value,
        card_action: { type: 'confirm_coverage', items: matrixPayload(card), revision:card.revision||1, skipped_reason:card.skipped_reason },
      }, { role: 'user', text: '已确认 ' + selectedCount(card) + ' 个测试点', cards: [] });
      if (!ok) card._submitted = false;
    }
    let chatUploadKind = 'prd';
    const msgBox = ref(null); const session = employeeRef('session', '');
    const chatSession = computed(() => session.value + '-' + modelMode.value);
    const currentStory = computed(() => messages.value.flatMap(m => m.cards || []).find(c => c.type === 'zentao_story'));
    const materialBusy = card => busy.value || card._phase === 'reading';
    const canSupplement = computed(() => activeJob.value?.status === 'tasks' && !!currentStory.value &&
      (currentStory.value._phase === 'done' || !currentStory.value.tasks?.length));
    const storyRequired = '请先在上方读取禅道研发需求，或在对话框输入「分析禅道需求：#4482，编写测试用例」。';

    // ---------- 禅道需求 → 关联文档 → 关联任务（确认后读取）→ 生成用例 ----------
    const ztUrl = employeeRef('ztUrl', ''); const ztLoading = employeeRef('ztLoading', false); const ztInput = ref(null);
    const ztReading = employeeRef('ztReading', '');
    const integrations = ref(null);
    async function loadIntegrations() {
      try { integrations.value = await api('/api/integrations/status'); } catch (e) { integrations.value = null; }
    }
    const srcIcon = t => ({ zentao_story: '📌', zentao_task: '🛠', zentao_file: '📎', yuque: '📗', yuque_file:'📎',
      feishu: '📘', figma: '🎨', upload: '📄', other: '🔗' }[t] || '📄');
    const okCount = list => (list || []).filter(s => s.status === 'ok' && !s.scan_error).length;

    const yuque = reactive({open:false, saving:false, url:'', title:'', text:''});
    const canFill = s => s.source_type === 'yuque' && (s.status === 'failed' || !!s.scan_error);
    const missingYuque = card => [...card.sources, ...card.taskSources].some(canFill);
    const fileGroups = card => [...card.sources, ...card.taskSources].filter(s=>s.files?.length);
    const openFile = f => f.status === 'pending' || f.status === 'failed';
    const pendingDownloads = card => fileGroups(card).flatMap(s=>s.files).filter(openFile);
    const hasPending = card => pendingDownloads(card).length > 0;
    const zentaoFiles = card => fileGroups(card).filter(s=>s.source_type!=='yuque').flatMap(s=>s.files).filter(openFile);
    const pickedFiles = card => zentaoFiles(card).filter(f=>f.checked && !f.blocked);
    const uploadingKey = ref('');
    const yuqueLink = url => /^https:\/\/(?:[a-z0-9-]+\.)*yuque\.com\//i.test(url) ? url : '';
    async function uploadYuqueFile(card, row, event) {
      const input = event.target;
      const file = input.files?.[0];
      input.value = '';
      const id = card.job_id;
      if (!file || materialBusy(card) || !id || id!==jobId.value || !openFile(row) || row.blocked) return;
      if (!await confirmWrite('上传「'+file.name+'」并解析到当前任务的「'+row.name+'」？')) return;
      if (materialBusy(card) || id!==jobId.value || !openFile(row)) return;
      const selected = new Set(pickedFiles(card).map(f=>f.key));
      const body = new FormData();
      body.append('file', file);
      const owner = employee.value;
      owner.state.taskBusy = true;
      uploadingKey.value = row.key;
      row.uploadError = '';
      try {
        const saved = await api('/api/jobs/'+encodeURIComponent(id)+'/review-files/'+encodeURIComponent(row.key)+'/upload',
          {method:'POST',body});
        if (owner.state.jobId!==id) return;
        for (const key of ['sources','taskSources','attachment_ids']) card[key]=saved[key];
        card._reviewError = '';
        for (const f of zentaoFiles(card)) f.checked=selected.has(f.key);
        ElMessage.success('已解析并关联到当前任务');
      } catch (e) {
        row.uploadError = e.message || '上传失败，请重试';
      } finally { uploadingKey.value=''; owner.state.taskBusy=false; }
    }
    function selectedSize(card) {
      const picked = pickedFiles(card);
      const bytes = picked.reduce((sum,f)=>sum+(f.bytes||0),0);
      const known = bytes >= 1e6 ? (bytes/1e6).toFixed(2)+' MB' : Math.ceil(bytes/1000)+' kB';
      return (bytes ? ' · 约 '+known : '') + (picked.some(f=>!f.bytes) ? ' · 含大小未知的文件' : '');
    }
    function materialBlocker(card) {
      if (missingYuque(card)) return '语雀正文尚未读取完整，请在需求卡中重试读取或手动补充。';
      if (card._materialLink?.trim()) return '链接尚未读取。请点击「读取补充资料」，或清空链接后继续。';
      const picked = pickedFiles(card).length;
      if (picked) return `已勾选 ${picked} 份禅道附件，请先下载并解析，或取消勾选后继续。`;
      return '';
    }
    function showReviewFiles(card) {
      document.getElementById('review-files-'+card.job_id)?.scrollIntoView({block:'center'});
    }
    async function reviewFiles(card, mode='download') {
      const id = card.job_id || jobId.value;
      if (materialBusy(card) || !id || id!==jobId.value || !hasPending(card)) return false;
      const analyze = mode === 'analyze';
      const skip = analyze || mode === 'skip';
      const selected = pickedFiles(card).map(f=>f.key);
      if (skip ? selected.length : !selected.length) return false;
      // Submit exactly the list the tester saw. The server rejects stale keys.
      const files = pendingDownloads(card);
      const pending = files.map(f=>f.key);
      if (analyze) {
        const message = Vue.h('div', [
          `本次将跳过以下 ${files.length} 份附件，不下载、不解析。仅用已读取的资料和本次补充内容分析测试范围。`,
          Vue.h('ul', {class:'material-skip-list'}, files.map(f=>Vue.h('li', f.name+'（'+(f.size || '大小未知')+'）'))),
        ]);
        if (!await confirmWrite(message, '跳过未处理的附件？', '跳过并分析')) return false;
        if (currentStory.value !== card || !canSupplement.value || materialBlocker(card)) return false;
      } else if (!await confirmWrite(skip ? '跳过剩余附件？' : `下载、解析并关联 ${selected.length} 个附件？`)) return false;
      if (materialBusy(card) || id !== jobId.value) return false;
      const owner = employee.value;
      owner.state.taskBusy = true;
      owner.state.processingFiles = !skip;
      card._reviewError = '';
      try {
        const saved = await api('/api/jobs/'+encodeURIComponent(id)+'/review-files',{method:'POST',
          json:{pending,selected,skip_rest:skip}});
        if (owner.state.jobId !== id) return false;
        for (const key of ['sources','taskSources','attachment_ids']) card[key]=saved[key];
        if (zentaoFiles(card).some(f=>f.status==='failed')) ElMessage.warning('部分禅道附件未读成功，请重试或跳过');
        else if (!analyze) ElMessage.success(skip ? '已跳过剩余附件' : '所选附件已解析并关联到当前任务');
        return !hasPending(card);
      } catch (e) {
        if (owner.state.jobId === id) card._reviewError = e.message || '附件处理失败，请重试。';
        return false;
      } finally { owner.state.taskBusy = false; owner.state.processingFiles = false; }
    }
    async function readSupplementLink(card){
      const url=(card._materialLink||'').trim();if(!url||busy.value)return;
      const owner=employee.value, id=jobId.value;
      owner.state.processingFiles=true;
      try{
        const {review}=await api('/api/documents/read',{method:'POST',json:{url,job_id:id}});
        if (owner.state.jobId !== id || !review) return;
        card.sources=review.sources;
        card.attachment_ids=review.attachment_ids;
        card._materialLink='';
        ElMessage.success('补充文档已关联到当前禅道需求');
      }finally{owner.state.processingFiles=false;}
    }
    async function syncYuque(card) {
      const id = card.job_id || jobId.value;
      if (!id || jobId.value !== id || card._phase==='reading' || !await confirmWrite('重新读取语雀并更新当前任务的资料？')) return;
      if (jobId.value !== id || card._phase==='reading') return;
      const owner = employee.value;
      owner.state.taskBusy = true;
      try {
        const saved = await api('/api/jobs/'+encodeURIComponent(id)+'/read-yuque',{method:'POST'});
        if (owner.state.jobId !== id) return;
        for (const key of ['sources','taskSources','attachment_ids','meta']) card[key] = saved[key];
        if (!missingYuque(card)) ElMessage.success(hasPending(card) ? '已获取附件清单，请处理所需附件' : '已自动补全语雀文档');
        if (employee.value === owner) scrollDown();
      } finally { owner.state.taskBusy = false; }
    }
    function openYuque(source, card) {
      Object.assign(yuque, {open:true,url:source.url,title:card.story.title,text:'',card,source,
        job:card.job_id || jobId.value});
    }
    async function saveYuque() {
      const {url, title, text, job, card, source} = yuque;
      if (yuque.saving || !job || job !== jobId.value) return;
      if (!await confirmWrite('保存语雀正文并关联到当前任务？')) return;
      yuque.saving = true;
      try {
        const doc = await api('/api/documents/from-chrome', {method:'POST', json:{url, title, text, job_id:job}});
        Object.assign(source, doc.source);
        delete source.scan_error;
        card.meta = doc.meta;
        card.attachment_ids.push(doc.id);
        yuque.open = false;
        ElMessage.success('已关联到当前需求');
      } finally { yuque.saving = false; }
    }
    function displayStory(r, {url,note}, design, owner,
                          request={role:'user', text:note || '🔗 禅道需求：' + url, files:[], cards:[]},
                          bot=reactive({role:'bot', text:'', cards:[], steps:[]})){
      // A slow Story response belongs to the initiating assistant, even if another
      // conversation is on screen. Keep that conversation's drafts and poller intact.
      resetChat(false,false,owner);
      Object.assign(owner.state,{designSources:design,chatInput:note,jobId:r.job_id,messages:[request,bot]});
      owner.progress=statusLabels.tasks;
      // A failed sidebar refresh must not turn a successful read into a duplicate task on retry.
      if (!jobs.value.some(job=>job.id===r.job_id)) jobs.value.unshift({id:r.job_id, title:'#' + r.story.id + ' ' + r.story.title, status:'tasks'});
      loadJobs().catch(() => ElMessage.warning('需求已读取，对话列表暂时无法刷新。'));
      const card = reactive({
        type: 'zentao_story', ...r, taskSources: [],
        _taskChecked: (r.tasks || []).map(t => t.id), _phase: (r.tasks || []).length ? 'confirm' : 'done',
      });
      const failed = r.sources.filter(s => s.status === 'failed').length;
      bot.text = `已读取禅道需求 #${r.story.id}「${r.story.title}」及 ${okCount(r.sources) - 1} 份关联文档`
        + (failed ? `，${failed} 个链接未能读取（见下方原因）` : '') + '。'
        + (r.tasks.length ? `\n发现 **${r.tasks.length}** 个关联研发任务，请确认是否继续读取任务描述与设计文档。` : '\n未发现关联研发任务。');
      bot.cards.push(card);
      bot.loading = false;
      if(owner===employee.value)scrollDown();
    }
    async function readZentaoStory(source = parseTestSource(ztUrl.value), confirmed = false) {
      if (busy.value || !canQA.value) return;
      if (!source) return ElMessage.warning('请输入禅道需求编号、详情链接，或带有需求编号的测试指令。');
      const {url, note} = source;
      if (source.kind === 'bug') {
        if (ztUrl.value.trim()) ztUrl.value = '';
        else chatInput.value = '';
        bugIntake.value.open(url);
        return;
      }
      const origin = employee.value;
      const hasExistingTask = Boolean(origin.state.jobId ||
        origin.state.messages?.some(m => m.cards?.length || (m.role === 'bot' && m.processState !== 'error')));
      const change = hasExistingTask ? '将在新助手页签中创建独立任务，当前任务不受影响。' : '';
      if (!confirmed && !await confirmWrite('读取禅道研发需求 ' + url + ' 并创建分析任务？' + change)) return;
      if (busy.value || employee.value !== origin) return;
      const design = hasExistingTask || designLocked.value || assignment.value ? [] : [...designSources.value];
      const typedUrl = (origin.state.ztUrl || '').trim();
      const typedChat = typedUrl ? '' : (origin.state.chatInput || '');
      let owner = origin;
      if (hasExistingTask) {
        origin.state.ztUrl = '';
        if (typedChat) origin.state.chatInput = '';
        const idle = employees.find(m => m !== origin && !memberBusy(m) && !memberReading(m) && !m.state.awaitingResult &&
          !m.state.jobId && !m.state.messages?.length && !m.state.chatInput && !m.state.pendingFiles?.length);
        owner = idle || createEmployee();
        switchEmployee(owner.id);
        owner.state.ztUrl = typedUrl;
        owner.state.chatInput = typedChat;
      } else {
        resetChat(false, false, owner);
        owner.state.ztUrl = typedUrl;
        owner.state.chatInput = typedChat;
      }
      const storyId = url.match(/(?:^#?|-(?:story)?view-|[?&]storyID=)([1-9]\d*)/i)?.[1];
      owner.state.ztReading = storyId ? '#' + storyId : '…';
      owner.state.ztLoading = true;
      owner.progress = statusLabels.reading;
      const request = {role:'user', text:note || '🔗 禅道需求：' + url, files:[], cards:[]};
      const bot = reactive({ role: 'bot', case_step:1, text: '', cards: [], steps: ['正在读取禅道需求及需求中的语雀 / 飞书 / Figma 文档'], loading: true });
      (owner.state.messages ||= []).push(request, bot);
      if (employee.value === owner) scrollDown();
      try {
        const r = await api('/api/zentao/story', { method: 'POST', json: { url, design_sources: design } });
        if (!employees.includes(owner) || !owner.state.messages?.includes(bot)) return;
        displayStory(r,source,design,owner,request,bot);
      } catch (e) {
        bot.processState='error';
        bot.text = '读取失败：' + e.message;
        owner.progress = statusLabels.failed;
      } finally { bot.loading = false; owner.state.ztLoading = false; owner.state.ztReading = ''; if (employee.value === owner) scrollDown(); }
    }

    const taskRead = reactive(window.ZentaoTaskRead.use({
      api,currentStory,activeJob,jobId,token,busy,missingYuque,pickedFiles,zentaoFiles,confirmWrite,msgBox,
    }));
    async function skipZentaoTasks(card) {
      if (!taskRead.canChoose(card)) return;
      if (!await confirmWrite('跳过关联任务，继续确认分析资料？') || !taskRead.canChoose(card)) return;
      card._taskChecked = [];
      card._phase = 'done';
      scrollDown();
    }
    async function confirmLocalPrd(card){
      if(busy.value || card.job_id!==jobId.value || activeJob.value?.status!=='tasks' || card._phase!=='confirm')return;
      const ok=await streamChatRequest({
        job_id:card.job_id, library_id:card.library_id, session_id:chatSession.value,
        message:card._note?.trim()||'', attachment_ids:card.attachment_ids,
      },{role:'user',text:'确认资料并分析「'+card.filename+'」',files:[],cards:[]});
      if(ok)card._phase='done';
    }
    async function confirmMaterials(card) {
      const ready = () => canSupplement.value && currentStory.value === card && !busy.value && !materialBlocker(card);
      if (!ready()) return;
      if (hasPending(card)) {
        const skipped = await reviewFiles(card, 'analyze');
        if (!skipped || !ready()) return;
      }
      card._phase = 'done';
      const s = card.story;
      const usedTasks = (card.taskSources || []).filter(x => x.source_type === 'zentao_task' && x.status === 'ok');
      const extra = [...pendingFiles.value];
      const note = chatInput.value.trim();
      const owner = employee.value;
      const ok = await streamChatRequest({
        job_id: card.job_id || jobId.value, message: note, session_id: chatSession.value, library_id: assignment.value?.libraryId || libraryId.value, module_id: assignment.value ? null : moduleId.value,
        attachment_ids: [...card.attachment_ids, ...extra.map(f => f.id)],
      }, { role: 'user', text: `开始分析禅道研发需求 #${s.id}` + (usedTasks.length ? ` 及 ${usedTasks.length} 个关联任务` : ''), files: extra, cards: [] });
      if (ok) {
        owner.state.pendingFiles = [];
        owner.state.chatInput = '';
      }
    }
    function resetChat(keepInput = false, keepDesign = keepInput, owner = employee.value) {
      const state=owner.state;
      if (!keepDesign || (owner===employee.value && designLocked.value)) state.designSources=[];
      if (keepInput!==true) Object.assign(state,{pendingFiles:[],chatInput:'',ztUrl:''});
      Object.assign(state,{messages:[],jobId:null,runningProcess:null,awaitingResult:false,personalRead:false,
        assignment:null,canRetry:false,session:newSession(),skillIds:[]});
      owner.progress='待命';
      if(owner===employee.value){
        clearTimeout(pollingTimer);
        treeOpen.value=false;
      }
    }
    const scrollDown = () => nextTick(() => {
      const box = msgBox.value;
      if (!box) return;
      // Keep the stop button visible even when the process timeline grows below it.
      const stop = box.querySelector('.job-progress button');
      if (stop) stop.scrollIntoView({block:'nearest'});
      else box.scrollTop = box.scrollHeight;
    });
    const kindIcon = k => ({ prd: '📄', design: '📐', image: '🖼', attachment: '📎' }[k] || '📎');
    const kindText = (k, source) => ({ zentao_story: '研发需求', zentao_task: '研发任务' }[source] ||
      { prd: 'PRD 文档', design: '研发设计', image: '图片', attachment: '附件' }[k] || '附件');

    function triggerChatUpload(kind) {
      chatUploadKind = kind;
      if (chatFileInput.value) { chatFileInput.value.value = ''; chatFileInput.value.click(); }
    }
    async function onChatFilesSelected(e, requestedKind = chatUploadKind) {
      const files = Array.from(e.target.files || []);
      if (busy.value || !files.length) return;
      if (!canSupplement.value) return ElMessage.warning(storyRequired);
      if (!await confirmWrite(`上传 ${files.length} 个文件到需求工作台？`)) return;
      const owner = employee.value;
      owner.state.uploadingChat = true;
      try {
        for (const f of files) {
          const ext = (f.name.split('.').pop() || '').toLowerCase();
          let k = requestedKind;
          if (['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp'].includes(ext) && k === 'prd') k = 'image';
          const att = await uploadOneFile(f, k, null);
          (owner.state.pendingFiles ||= []).push(att);
        }
      } finally { owner.state.uploadingChat = false; }
    }
    async function onAiPaste(e) {
      if (busy.value) return;
      const items = Array.from(e.clipboardData?.items || []);
      const imgItems = items.filter(it => it.type.startsWith('image/'));
      if (imgItems.length && !canSupplement.value) return ElMessage.warning(storyRequired);
      if (!imgItems.length || !await confirmWrite(`上传 ${imgItems.length} 张截图到需求工作台？`)) return;
      const owner = employee.value;
      owner.state.uploadingChat = true;
      try {
        for (const it of imgItems) {
          const blob = it.getAsFile();
          if (blob) {
            const f = new File([blob], `UI截图_${Date.now()}.png`, { type: blob.type || 'image/png' });
            const att = await uploadOneFile(f, 'image', null);
            (owner.state.pendingFiles ||= []).push(att);
          }
        }
      } finally { owner.state.uploadingChat = false; }
    }

    function hydrateCard(rawCard) {
      const c = reactive(rawCard);
      if (c.type === 'decision_card') {
        // An explicit empty list means a search found no matches. Old samples are not a search.
        if (c.design_references?.length) {
          const matches = c.design_references.filter(item => item.source === 'knowledge' && item.mock === false);
          c.design_references = matches.length ? matches : null;
        }
        c._submitted = !!c._submitted;
        c._note ??= '';
        c.hierarchy = c.hierarchy || { product: '', module_name: '', menu_l1: '', menu_l2: '' };
        c.meta = c.meta || { version: '', requirement_ids: '', prd_doc: '', design_doc: '', case_type: '功能测试', stage: '功能测试阶段' };
        for (const field of Object.keys(documentFields)) {
          c.meta[field] = documentList(c.meta[field], integrations.value?.zentao_base_url).text;
        }
        c._ignoredScopes ??= [];
        c._ignoredQuestionIds ??= [];
        c._uploadedDocs ??= { prd: [], design: [] };
        c._requiredAnswerIds = c._submitted ? (c._requiredAnswerIds || []) : [];
        c._restoreScopes ??= [];
        c._selectedScopes ??= [...(c.scope_options || [])];
        c._answers ??= {};
        (c.questions || []).forEach(q => {
          if (c._ignoredQuestionIds.includes(q.id)) return;
          if (q.multi && typeof c._answers[q.id] === 'string') {
            c._answers[q.id] = c._answers[q.id].split('、').filter(Boolean);
          }
          // A delegated question left open by the server needs an explicit choice.
          const first = c.pending_ids?.includes(q.id) ? '' : (q.options?.[0] || '');
          c._answers[q.id] ??= q.multi ? (first ? [first] : []) : first;
        });
      } else if (c.type === 'coverage') {
        c.items.forEach(p=>{p.case_ids??=p.case_id?[p.case_id]:[]; p.evidence_ids??=[];});
      } else if (c.type === 'case_drafts') {
        (c.items || []).forEach(d => {
          d._checked = true;
          d._open = false;
          d._state = d.accepted_case_id ? 'accepted' : (d.discarded ? 'discarded' : '');
        });
      } else if (c.type === 'zentao_story') {
        c.tasks ??= [];
        c.sources ??= [];
        c.taskSources ??= [];
        c._taskChecked ??= (c.tasks || []).map(t => t.id);
        if (c.task_read) c._phase = c.task_read.status === 'running' ? 'reading' : 'done';
        c._phase ??= 'confirm';
      }
      return c;
    }

    async function streamChatRequest(payload, userBubble, owner=employee.value) {
      // 等待阅读器和流式响应期间用户可能切换助手，参数和回复都绑定到发起会话。
      const project = owner.state.taskProject || '';
      if (payload.new_job || (!assignment.value && payload.job_id && !payload.card_action && !designLocked.value)) {
        payload.design_sources = [...designSources.value];
      }
      owner.state.chatting = true;
      owner.state.waiting = false;
      owner.state.phaseStarted = Date.now();
      owner.state.canRetry = false;
      owner.progress = '正在连接';
      let succeeded = false;
      let failed = false, interrupted = false;
      let queued = false;
      owner.state.messages ??= [];
      const history = owner.state.messages;
      const action=payload.card_action?.type;
      const caseStep=action==='retry' ? caseFlow.value?.current : action==='confirm_generation' ? 4 :
        action==='confirm_coverage' ? 6 : action==='question' ? 0 : 3;
      const bot = reactive({ role: 'bot', case_step:caseStep, text: '', cards: [], steps: [], process: [], loading: true, startedAt:Date.now() });
      if (owner.state.awaitingResult && payload.job_id && payload.card_action?.type === 'question') {
        userBubble.followUpFor = bot.followUpFor = payload.job_id;
      }
      const following = () => {
        const box=msgBox.value;
        return employee.value===owner && box && box.scrollHeight-box.scrollTop-box.clientHeight<60;
      };
      history.push(userBubble, bot);
      if(employee.value===owner) scrollDown();
      try {
        const request=++issued;
        const res = await (window.workspaceFetch || window.fetch)('/api/chat/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...authHeader.value, ...await readerHeader() },
          body: JSON.stringify({project, ...payload}),
        });
        observeMode(res.headers.get('X-AI-Default-Mode'),request);
        if (res.status === 401) logout();
        if (!res.ok) {
          failed = true;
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
            if (ev.type === 'job') {
              owner.state.jobId = ev.job_id;
              bot.interrupt_id = ev.interrupt_id;
              bot.interrupting = ev.interrupting;
            } else if (ev.type === 'interrupted') {
              interrupted = true;
              bot.interrupt_id = null;
              bot.text += ev.message || '已中断。';
            } else if (ev.type === 'done') succeeded = true;
            else if (ev.type === 'process') {
              window.JobProcess.update(bot,ev.event);
              if(ev.event?.label)owner.progress = window.JobProcess.plainLabel(ev.event.label);
            }
            else if (ev.type === 'step') {
              owner.progress = window.JobProcess.plainLabel(ev.label);
              bot.steps.push(owner.progress);
              if (typeof ev.waiting==='boolean' && ev.waiting!==owner.state.waiting) {
                owner.state.waiting=ev.waiting;
                owner.state.phaseStarted=Date.now();
              }
              if (ev.queued) {
                queued = true;
                owner.state.awaitingResult = true;
              }
            }
            else if (ev.type === 'token') bot.text += ev.text;
            else if (ev.type === 'card') bot.cards.push(hydrateCard(ev.card));
            else if (ev.type === 'matrix_reopened') {
              bot.case_step = 5;
              const target = owner.state.messages.flatMap(m=>m.cards || []).reverse()
                .find(c=>c.type==='coverage' && c.job_id===ev.card.job_id);
              if (target) Object.assign(target,hydrateCard(ev.card));
              else bot.cards.push(hydrateCard(ev.card));
            }
            else if (ev.type === 'error') { failed = true; bot.text += '\n[错误] ' + ev.message; }
            if (ev.type!=='heartbeat' && following()) scrollDown();
          }
        }
        if (!succeeded && !failed && !interrupted) bot.text += '\n连接中断，请从任务历史检查进度。';
      } catch (e) { bot.text += e.name==='TypeError' && /fetch|network|load failed/i.test(e.message)
          ? '\n浏览器与工作台连接中断，任务可能仍在执行。请先从对话列表查看进度，避免重复提交。'
          : '\n[请求失败] ' + e.message; }
      finally {
        bot.loading = false;
        bot.duration = Date.now()-bot.startedAt;
        bot.processState = interrupted ? 'stopped' : failed ? 'error' : !succeeded ? 'interrupted' : queued ? 'queued' : '';
        owner.state.chatting = owner.state.waiting = false;
        owner.progress = interrupted ? '已中断' : queued ? '排队中' : failed ? '执行失败，请查看原因' : succeeded ? '等待确认 / 已回复' : '请求中断，请检查任务';
        if (user.value && employees.includes(owner) && owner.state.jobId) {
          await loadJobs();
          if (employee.value === owner) watchRunningJob(owner.state.jobId);
          if(owner.state.assignment) aiHome.reportVersion++;
          else aiHome.personalVersion++;
          const entry = jobs.value.find(j => j.id === owner.state.jobId);
          owner.state.canRetry = !!entry?.retryable || entry?.status === 'failed' || interrupted;
        }
        if (employee.value !== owner) return succeeded && !failed;
        if (canRetry.value && (interrupted || ['confirm_coverage','retry','confirm_generation'].includes(payload.card_action?.type))) {
          await resumeJob(owner.state.jobId, null, true);
          return true;
        }
        if (bot.cards.some(c=>c.type==='coverage' && !c._submitted)) {
          await nextTick();
          window.JobProcess.locate(msgBox.value,caseFlow.value?.current);
        } else if (following()) scrollDown();
      }
      return (succeeded && !failed) || canRetry.value;
    }

    function needsStory(text){
      text=text.split('\n\n【任务参考',1)[0];
      if(/(?:如何|怎么|怎样|教我).{0,12}(?:用例|测试点)/.test(text))return false;
      return /(?:创建|生成|编写|设计|新增|补充|输出|写).{0,20}(?:用例|测试点)|^(?:测试)?用例(?:编写|生成)|^需求[：:]/.test(text);
    }
    const chatSource = computed(() => parseTestSource(chatInput.value));
    async function sendChat() {
      const text = chatInput.value.trim();
      if (!text || busy.value || ztUrl.value.trim() || activeJob.value?.status === 'tasks') return;
      if (chatSource.value) return readZentaoStory(chatSource.value);
      if (!jobId.value && needsStory(text)) return openTestPrompt(text,null,true);
      chatInput.value = '';
      await askAssistant(employee.value,text);
    }
    function askAssistant(member,text) {
      const state=member.state;
      if(!state.pendingFiles?.length) window.AssistMemory.remember('qa',text);
      state.session ??= newSession();
      return streamChatRequest({
        message: text, job_id: state.jobId || null, card_action: {type:'question'},
        ...(!state.jobId && state.skillIds?.length ? {skill_ids:state.skillIds}:{}),
        session_id: state.session+'-'+modelMode.value, library_id: libraryId.value, module_id: moduleId.value,
      }, { role: 'user', text, files: [], cards: [] },member);
    }

    function toggleDecisionIgnore(card, kind, value) {
      if (card._submitted) return;
      const list = kind === 'scope' ? card._ignoredScopes : card._ignoredQuestionIds;
      const index = list.indexOf(value);
      if (index === -1) {
        if (kind === 'question') card._requiredAnswerIds = card._requiredAnswerIds.filter(id=>id!==value);
        list.push(value);
        if (kind === 'scope' && card._selectedScopes.includes(value)) {
          card._restoreScopes.push(value);
          card._selectedScopes = card._selectedScopes.filter(s => s !== value);
        }
      } else {
        list.splice(index, 1);
        if (kind === 'scope' && card._restoreScopes.includes(value)) {
          card._restoreScopes = card._restoreScopes.filter(s => s !== value);
          card._selectedScopes.push(value);
        }
      }
    }

    function allScopesIgnored(card) {
      return card.scope_options?.length > 0 && card.scope_options.every(s => card._ignoredScopes.includes(s));
    }

    function unresolvedQuestion(card, id) {
      if (card._submitted || !card.pending_ids?.includes(id) || card._ignoredQuestionIds.includes(id)) return false;
      const answer=card._answers[id];
      return Array.isArray(answer) ? !answer.length : !answer?.trim();
    }
    function matchingQuestions(card, source) {
      if (card._submitted || !source.question?.trim() || !card.pending_ids?.includes(source.id)
          || card._ignoredQuestionIds.includes(source.id) || unresolvedQuestion(card,source.id)) return [];
      return card.questions.filter(q=>q.id!==source.id && unresolvedQuestion(card,q.id)
        && q.question?.trim()===source.question.trim() && !!q.multi===!!source.multi
        && JSON.stringify(q.options)===JSON.stringify(source.options));
    }
    function copyDecision(card,source) {
      const value=card._answers[source.id];
      for (const q of matchingQuestions(card,source)) card._answers[q.id]=Array.isArray(value)?[...value]:value;
    }
    const inputsBlocked=card=>Boolean(card.materials?.blocked || card.materials?.stale);
    function needsDecision(card) {
      return !allScopesIgnored(card) && card.questions?.some(q=>unresolvedQuestion(card, q.id));
    }
    async function uploadDecisionDocs(card, kind, files) {
      if (busy.value || card._submitted || !files?.length) return;
      const owner = employee.value;
      owner.state.uploadingChat = true;
      try {
        card._uploadedDocs ??= { prd: [], design: [] };
        card.attachment_ids = Array.isArray(card.attachment_ids) ? [...card.attachment_ids] : [];
        const field = kind === 'prd' ? 'prd_doc' : 'design_doc';
        for (const f of files) {
          const att = await uploadOneFile(f, kind, null);
          card._uploadedDocs[kind].push({ id: att.id, filename: att.filename });
          if (!card.attachment_ids.includes(att.id)) card.attachment_ids.push(att.id);
          const merged = [card.meta[field], att.filename].filter(Boolean).join('\n');
          card.meta[field] = documentList(merged, integrations.value?.zentao_base_url).text;
        }
      } finally { owner.state.uploadingChat = false; }
    }
    function removeDecisionDoc(card, kind, item) {
      if (busy.value || card._submitted || !item) return;
      const list = card._uploadedDocs?.[kind];
      if (!list) return;
      const idx = list.findIndex(x => x.id === item.id);
      if (idx === -1) return;
      list.splice(idx, 1);
      card.attachment_ids = (card.attachment_ids || []).filter(id => id !== item.id);
      if (!list.some(x => x.filename === item.filename)) {
        const field = kind === 'prd' ? 'prd_doc' : 'design_doc';
        const remaining = documentList(card.meta[field], integrations.value?.zentao_base_url).items
          .filter(name => name !== item.filename);
        card.meta[field] = remaining.join('；');
      }
    }
    async function submitDecisionCard(card) {
      if (busy.value || card._submitted) return;
      if (inputsBlocked(card)) return ElMessage.warning('请补齐资料后重新发起分析');
      if (needsDecision(card)) return ElMessage.warning('请回答或忽略待决策的问题');
      const skipAll = allScopesIgnored(card);
      if (!skipAll && card.show_hierarchy && !(card.hierarchy.product || '').trim()) {
        return ElMessage.warning('请选择或输入归属「产品」');
      }
      const meta = { ...card.meta };
      if (!normalizeDocuments(meta)) return;
      const excluded = card._ignoredScopes.length + card._ignoredQuestionIds.length;
      const question = skipAll ? '全部测试范围已忽略。本次将结束任务，不生成测试点或用例。确认继续？'
        : (excluded ? `本次忽略 ${excluded} 项。` : '') + '保存本次选择并开始分析测试点？';
      if (!await confirmWrite(question)) return;
      card.meta = meta;
      card._submitted = true;
      const answers = (card.questions || []).filter(q => !card._ignoredQuestionIds.includes(q.id)).map(q => ({
        id: q.id,
        question: q.question,
        answer: Array.isArray(card._answers[q.id]) ? card._answers[q.id].join('、') : (card._answers[q.id] || ''),
      }));
      const hPath = [card.hierarchy.product, card.hierarchy.module_name, card.hierarchy.menu_l1, card.hierarchy.menu_l2]
        .filter(Boolean).join(' / ');
      const summary = skipAll ? '确认本次不测试' : (hPath ? `已确认归属「${hPath}」` : '已确认选项') + '，开始分析测试点';
      const ok = await streamChatRequest({
        job_id: card.job_id || jobId.value,
        message: card._note || '',
        session_id: chatSession.value,
        library_id: libraryId.value,
        module_id: moduleId.value,
        attachment_ids: card.attachment_ids || [],
        card_action: {
          type: 'confirm_generation',
          hierarchy: card.hierarchy,
          meta: card.meta,
          selected_scopes: card._selectedScopes.filter(s => !card._ignoredScopes.includes(s)),
          ignored_scopes: card._ignoredScopes,
          ignored_question_ids: card._ignoredQuestionIds,
          required_answer_ids: skipAll ? [] : card._requiredAnswerIds,
          shortlist: card._shortlist || [],
          answers,
          custom_note: card._note || '',
          attachment_ids: card.attachment_ids || [],
        },
      }, { role: 'user', text: summary, cards: [] });
      if (!ok) card._submitted = false;
    }

    const draftCard = computed(() => allCards.value.filter(card=>card.type==='case_drafts').at(-1));
    function reviewRequired(card) {
      return card?.self_review?.status==='attention' && !card.self_review.acknowledged;
    }
    async function acknowledgeReview(card) {
      if (busy.value || !reviewRequired(card) || card.job_id!==jobId.value) return;
      const owner=employee.value;
      owner.state.taskBusy=true;
      try {
        const result=await api('/api/jobs/'+encodeURIComponent(card.job_id)+'/review-ack',{method:'POST',json:{}});
        if (result.acknowledged!==true) return ElMessage.warning('核对结果未保存，请重试');
        card.self_review.acknowledged=true;
        aiHome.reportVersion++;
      } catch (error) {
        // api() reports HTTP errors. A network failure also leaves admission blocked.
        if (error instanceof TypeError) ElMessage.error('核对结果未保存，请检查连接后重试');
      } finally { owner.state.taskBusy=false; }
    }
    async function acceptDrafts(drafts, attIds = [], assertionReviews = {}) {
      if (busy.value || !drafts.length) return;
      if (reviewRequired(draftCard.value)) return ElMessage.warning('请先核对小卡自检问题');
      const id=jobId.value, card=draftCard.value, owner=employee.value;
      const warnings = drafts.filter(d=>d.quality?.length || d.similar?.length).length;
      const tip=warnings ? `其中 ${warnings} 条存在质量或相似提示，请确认已经核对。` : '';
      if (!await confirmWrite(`将选中的 ${drafts.length} 条草稿写入用例库？`+tip)) return;
      if (busy.value || employee.value!==owner || id!==jobId.value || card!==draftCard.value) return;
      owner.state.accepting = true;
      try {
        const payload = drafts.map(d => Object.fromEntries(Object.entries(d).filter(([k]) => !k.startsWith('_'))));
        const r = await api('/api/drafts/accept', {
          method: 'POST',
          json: { job_id: id, library_id: owner.state.assignment?.libraryId || libraryId.value, drafts: payload, attachment_ids: attIds || [], assertion_reviews: assertionReviews },
        });
        const acceptedIds = r.accepted_ids || r.created;
        drafts.forEach((d, i) => {
          d._state = 'accepted';
          d.accepted_case_id = acceptedIds[i];
          if (r.proofs?.[d.draft_id]) d.assertions=r.proofs[d.draft_id];
        });
        if (card && r.assertion_coverage) card.assertion_coverage=r.assertion_coverage;
        ElMessage.success('已入库 ' + r.created.length + ' 条用例');
        loadTree(); reloadList(); refreshTotalAll(); loadJobs();
        return acceptedIds;
      } finally { owner.state.accepting = false; }
    }
    function invertDrafts(items) {
      if (busy.value) return;
      for (const draft of items) {
        if (!draft._state) draft._checked = !draft._checked;
      }
    }

    async function discardDraft(draft) {
      const id = jobId.value, owner = employee.value;
      if (busy.value || !await confirmWrite(`丢弃草稿「${draft.title}」？`)) return;
      if (busy.value || employee.value !== owner || id !== jobId.value) return;
      owner.state.accepting = true;
      try {
        if (id) {
          const saved=await api('/api/jobs/' + encodeURIComponent(id) + '/discard', {
            method: 'POST', json: { draft_id: draft.draft_id },
          });
          if (employee.value===owner && id===jobId.value && saved.assertion_coverage && draftCard.value)
            draftCard.value.assertion_coverage=saved.assertion_coverage;
          loadJobs();
        }
        draft.discarded = true;
        draft._state = 'discarded';
        draft._checked = false;
      } finally { owner.state.accepting = false; }
    }

    function editDraft(d, attIds = []) {

      const [p0, p1, p2, p3] = d.product ? [d.product, d.module_name, d.menu_l1, d.menu_l2] : splitPath(d.module_path);
      newCase({
        product: p0, module_name: p1, menu_l1: p2, menu_l2: p3,
        title: d.title, precondition: d.precondition, priority: d.priority,
        case_type: d.case_type, stage: d.stage || '功能测试阶段',
        keywords: d.keywords, version: d.version || '',
        projects:[...(d.projects || [])], environments:[...(d.environments || [])], tags:[...(d.tags || [])],
        requirement_ids: d.requirement_ids || '',
        prd_doc: d.prd_doc || '', design_doc: d.design_doc || '',
        attachment_ids: [...(attIds || []), ...(d.attachment_ids || [])],
        source: 'ai',
        steps: (d.steps || []).map(s => ({ step: s.step, expected: s.expected, expected_overrides:s.expected_overrides || [], level: s.level || 0 })),
      });
      assertionReview.value = Object.fromEntries((d.assertions || []).map(a=>[
        a.rule_id, {index:a.candidate_index ?? a.step_index ?? Math.max(0,d.steps.length-1),basis:''}
      ]));
      pendingDraft.value = d;
    }

    // ---------- 用户管理与排版 ----------
    const systemParameters = reactive({open:false, loading:false, saving:false, rows:[]});
    async function saveSystemParameter(row) {
      if (!Number.isInteger(row.value) || row.value < 1 || row.value > 1024) {
        ElMessage.error('请输入 1–1024 的整数'); return;
      }
      systemParameters.saving = true;
      try {
        const saved = await api('/api/system-parameters', {method:'PUT', json:{[row.key]:row.value}});
        row.current = saved[row.key];
        row.value = saved[row.key];
        ElMessage.success('系统参数已保存');
      } catch (e) { ElMessage.error(e.message || '保存失败'); }
      finally { systemParameters.saving = false; }
    }
    async function onUserCmd(cmd) {
      if(cmd==='toolDownloads'){downloadsOpen.value=true;return}
      if(cmd==='devices'){lan.s.open=true;return}
      if (cmd==='localMemory'){ simple.settings=true;return; }
      if (cmd === 'memories') {
        memoryOpen.value = true;
        return;
      }
      if(cmd==='mySupport'){supportSection.value='mine';return;}
      if(cmd==='logout')return logout();
      const style=personalItems.find(i=>i.id===cmd)?.style;
      if(style){
        if(style!==uiStyle.value)setUiStyle(style);
        return;
      }
      if(!window.platformEntries(user.value).some(i=>i.id===cmd))return;
      if(cmd==='templates')return templatesRef.value?.load(true);
      if (cmd === 'support') {
        if (user.value.role === 'admin') supportSection.value = 'all';
        return;
      }
      if (cmd === 'systemParameters') {
        systemParameters.open = true;
        systemParameters.loading = true;
        systemParameters.rows = [];
        try {
          const current = await api('/api/system-parameters');
          systemParameters.rows = [{key:'max_upload_mb', name:'单文件上传大小限制',
            description:'所有文件上传入口共用的单文件大小上限，保存后对后续上传立即生效。',
            unit:'MB', current:current.max_upload_mb, value:current.max_upload_mb}];
        } catch (e) { ElMessage.error(e.message || '读取系统参数失败'); }
        finally { systemParameters.loading = false; }
        return;
      }
      if (cmd === 'logs') return openLogs();
      platformTab.value=cmd;
      if(area.value==='manage' && control.value)return control.value.show(cmd);
      area.value='manage';
    }
    function enterQA(target) {
      if (!canQA.value) return;
      if(target==='home')return goHome();
      if(target==='overview')return showHub('kasiqa');
      if(target==='matrix'){showMatrix();return;}
      switchWorkspace(target);
      if(target==='analysis') nextTick(()=>ztInput.value?.focus());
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

    const deskPage=computed(()=>area.value==='delivery'?'delivery':area.value==='knowledge'?'prd':
      area.value==='work' && inHub.value?'home':area.value==='work' && workspace.value==='reviews'?'review':'');
    async function openAssistantView(item,action){
      if(action==='new_prd' || item?.kind==='prd'){
        if(!canQA.value && !user.value.jobs?.includes('PM'))return false;
        if(canQA.value) switchWorkspace('knowledge');
        else { libraryId.value=1;area.value='knowledge'; }
        clearFeatureSelection();
        knowledge.kind='document';
        if(action==='new_prd' && item?.kind==='requests'){
          const summary=['用户需求 #'+item.id,item.description,item.expected && '预期结果为'+item.expected].filter(Boolean).join(' · ');
          openCreateFeature({name:item.title,product:item.product,project:item.project,summary});
        }else if(item)featureState.id=item.id;
        else openCreateFeature();
        return true;
      }
      if(action==='new_review' || item?.kind==='review'){
        if(!canQA.value)return false;
        openReviewsCenter();
        await nextTick();
        if(!reviewsViewRef.value)return false;
        if(item)await reviewsViewRef.value.openReview(item.id);
        else reviewsViewRef.value.openCreateReview();
        return true;
      }
      if(!item?.project_id)return false;
      area.value='delivery';
      await nextTick();
      return await deliveryRef.value?.openAssistantItem(item);
    }
    const lan=window.WorkspaceLan.create({api,user,token});
    api.lan=lan;
    Vue.provide('workspaceLan',lan);
    const pw=window.ProductWorkspace.create({user,libraryId,api,token,
      async openAsset(asset,lid){
        if(asset.kind!=='cases')return openAssistantView(asset);
        if(!canQA.value||libraryId.value!==lid)return false;
        await openCase(asset.id);
        return true;
      }
    });
    Vue.provide('productWorkspace',pw);
    const personal=window.HomeLocal.create({user,libraryId,api,token,home:aiHome,page:deskPage});
    Vue.provide('homeLocal',personal);
    const desk=window.WorkspaceAssistant.useAssistant({personal,
      user,page:deskPage,home:aiHome,api,libraryId,parse:parseTestSource,
      handoff:handoffHome,openView:openAssistantView,goHome
    });
    const inboxOpened=computed(()=>!!(desk.story?.s.visible || desk.collab?.s.visible || supportSection.value));
    // The QA workspace stays mounted behind the homepage. Remount on explicit
    // deep links, even if the user just viewed another run in the same library.
    const executionTarget=ref(null), executionVisit=ref(0), governanceVisit=ref(0);
    async function openInbox(row) {
      // Open the source in its normal read mode. No acknowledgements or decisions on navigation.
      const {kind,target_id:id,project_id}=row;
      const stale=()=>ElMessage.warning('事项已变更或无权访问，请刷新待办。');
      if(kind==='support' && user.value.role==='admin'){
        supportTicket.value=id;
        supportSection.value='all';
        return;
      }
      if(kind==='collaboration') {
        if(!desk.collab.enabled) return stale();
        return desk.collab.show({id:row.flow_id,target_id:row.flow_target_id});
      }
      if(kind==='recheck' || row.evidence){
        if(!desk.story?.enabled) return stale();
        return desk.story.show({project_id,story_id:id},row.evidence?'criteria':'checks');
      }
      if(kind==='delivery' && row.retest_plan_id && canQA.value){
        return jumpToPlan(row.retest_plan_id,row.retest_library_id);
      }
      if(kind==='delivery' || kind==='missed_review'){
        if(!await openAssistantView({project_id,kind:row.target_kind,id})) stale();
        return;
      }
      if(!canQA.value) return stale();
      if(kind==='review') return jumpToReview(id,row.case_id);
      if(kind==='governance') {
        reviewsInitialTab.value='mine-stale';
        governanceVisit.value++;
        enterQA('reviews');
        return;
      }
      if(kind==='plan'){
        enterQA('plans');
        await nextTick();
        return plansViewRef.value?.openAssigned(row);
      }
      if(kind==='execution'){
        executionTarget.value=row;
        executionVisit.value++;
        enterQA('execution');
        await nextTick();
        executionTarget.value=null;
      }
    }
    Vue.provide('openRiskCollaboration',flow=>desk.collab.show(flow));
    Vue.provide('storyDesk',desk.story);
    watch(()=>reviewsViewRef.value?.activeReview?.id,id=>{
      if(deskPage.value==='review') desk.changeScope({kind:'review',id});
    });
    watch(()=>featureState.id,id=>{
      if(id)knowledge.rulesOpen=false;
      if(deskPage.value==='prd') desk.changeScope({kind:'prd',id});
    });
    // Preserve a useful product/module pair without carrying filters into another account.
    const memory=window.AssistMemory;
    let restoreScope=false, knowledgeRequest=0;
    const simple=window.SimpleWorkspace.create({user,libraryId,area,uiStyle,inHub,workspace,jobId,activeJob,canQA,
      aiHome,desk,navigate,enterQA,newCase,openImport,openCreateFeature,guideOpen,knowledge,findKnowledge,
      mainNav,personalItems,onUserCmd,activityRef,supportSection,hub,showHub,openDeliveryEntry,openAssistantView,
      homeDesk,homeActionsRef,aiCapabilities,enterpriseRef,archiveRef,prdListRef,chooseKind,clearFeatureSelection,
      plansViewRef,openReviewsCenter,clientExcel,addModule});
    watch([user,libraryId],([account,library],[,previous])=>{
      knowledgeRequest++;
      treeRequest++;
      planOrigin.value=null;
      restoreScope=!!account;
      Object.assign(knowledge,{rulesOpen:false,productOpen:false,product:'',module:'',kind:'all',q:'',busy:false,file:null,searched:false,items:[],warnings:[]});
      if(!account || library!==previous){
        desk.reset();
        Object.assign(aiHome,newHome());
        requestVersion++;
        loading.value=false;
        featureState.id=featureState.scope=null;
        moduleId.value=null; tree.value=[]; cases.value=[]; selected.value=[];
        totalAll.value=total.value=0;
        for(const key of Object.keys(scopeCatalog))scopeCatalog[key]=[];
        Object.assign(filters, defaultFilters, {project:'',customer:'',tags:[]});
        activeQuery.value=treeFilter.value=searchQ.value='';
        searchHits.value=[]; appliedSearch.value=null;
        // A project jump or login can supply its own tree in the same tick.
        // Shared document and plan links can also switch libraries directly.
        const ticket=treeRequest;
        if(account && canQA.value)nextTick(async()=>{
          if(ticket!==treeRequest)return;
          await loadTree();
          if(account===user.value && library===libraryId.value && !moduleId.value){
            await Promise.all([loadCases(1),refreshTotalAll()]);
          }
        });
      }
    },{flush:'sync'});
    watch([workspace,area,inHub,knowledgeProducts,()=>archiveRef.value?.stats?.product_modules],()=>{
      if(!restoreScope || !user.value || area.value!=='knowledge' || workspace.value!=='knowledge'
          || inHub.value || !knowledgeProducts.value.length || knowledge.product || featureState.scope || featureState.id)return;
      const saved=memory.get('knowledgeScope');
      if(!saved?.product)return;
      if(!knowledgeProducts.value.includes(saved.product))return;
      const modules=archiveRef.value?.stats?.product_modules?.[saved.product] || [];
      const nodes=tree.value.find(n=>n.name===saved.product)?.children || [];
      if(saved.module && !modules.includes(saved.module) && !nodes.some(n=>n.name===saved.module))return;
      knowledge.product=saved.product;
      knowledge.module=saved.module || '';
      restoreScope=false;
    },{flush:'post'});
    onMounted(async () => {
      if (token.value) { try { user.value = await api('/api/auth/me'); await init(); if(canQA.value) loadIntegrations(); } catch (e) { logout(); } }
    });

    return {
      demo: window.KOneDemo,
      personal,contextBinding,homeContext,contextFolder,verifyReferences,applyReferences,insertReference,newContext,resumeContext,leaveContext,contextTool,updateContext,removeContext,
      inboxOpened,openInbox,executionTarget,executionVisit,governanceVisit,supportTicket,
      lan, pw, simple, planScope, caseScope, knowledgeDirectory, showCases, viewDirectory, onArchiveScopeChange, widenKnowledge, desk, filteredJobs, matrixJobs, matrixFinalized, jobWorkers, jobWorkerId, inProgress, jobNameQuery, jobZentaoQuery, jobSort,
      employees, employeeId, employee, employeeLocked, memberBusy, memberReading, isJobBusy, liveTasks, openAssistant, switchEmployee, addEmployee, renameEmployee, deleteEmployee,
      mainNav,canPool,clientExcel,personalItems,platformTab,rolePage,activityRef,templatesRef,homeActionsRef,enterpriseRef,prdListRef,
      matrixLoading,exampleOpen,matrixExample:window.matrixExample,matrixMode,goHome,goJob,chooseKind,area, navigate, hub, control, inHub, enterQA, canQA, workspace, switchWorkspace, currentStory, canSupplement, showFilters, treeOpen, jobs, jobId, loadJobs, selectJob, resumeJob, statusLabels, activeJob, rateJob, ratingPending, ratingComment, commentChanged, saveComment,
      ratingPhotos, ratingPicker, addPhotos, removePhoto, pastePhoto, hasReview,
      caseFlow, latestCoverage, allDrafts, matrixRows, matrixStats, visibleMatrix, matrixFilter, matrixSearch, showMatrix, reviewPoints, coverageLabel, selectedCount, confirmCoverage,
      insightTab, openInsightTeam, decideTogether, refreshMatrix, recoverMatrix, refineMatrix, pauseMatrix, api, editorRules, taskProject, referenceCases, designSources, designLocked, bugIntake, startBug, quality, trace, citations,
      busy, interruptTurn, interruptPending, interruptJob, canRetry, retryJob, skipMissing, accepting, invertDrafts, discardDraft, pendingDraft, assertionReview,
      knowledge, knowledgeInput, filePicker, pickKnowledge, searchKnowledge, clearKnowledge, searchKinds,
      downloadsOpen, guideOpen, openGuideDeferred, memoryOpen, modelMode, platformMode, personalMode, setModelMode,
      token, user, canDownloadOriginal, loginForm, loggingIn, login, logout, meta, libraryId, tree, treeRef, treeFilter, filterTreeNode, moduleId, totalAll,
      currentModulePath, formatHierarchy, levelOptions, onHierarchyLevelChange, applyCandidatePath,
      selectModule, addModule, renameModule, deleteModule,
      moving, moveTree, openMove, moveTargets, moveRows, movePath, pathFor, submitMove,
      scopeLabels, scopeOptions, scopeValue, changeScope, resetFilters,
      scopeCatalog, projectLabel, scopedProjects, changeCustomer, activeClassifications, stepGapOptions,
      batchScope, scopeCommands, submitScope,
      openDeliveryJob, openReportTask, jobWorkerChanged, selfTest, chooseWorker, assignableWorkers, delegateStory, assignment, chatExpanded, uiStyle, setUiStyle, aiHome, aiCapabilities, submitAiHome, parseTestSource, startQuickStory, openPrdJob, confirmLocalPrd, rulePoints, loadRulePoints, saveColumnWidth, isFreezeBoundary, freezeCaseColumns, freezeListColumns, listLayouts, listDrag, listSave, listVisible, listMove, listReset, listCompare, caseColumns, visibleCaseColumns, dragCaseColumn, setCaseColumnVisible, moveCaseColumn, resetCaseColumns, compareCaseColumn, cases, pagedCases, total, page, pageSize, loading, selected, filters, loadCases, reloadList, onPageChange, batch, exportCases,
      modes, fields, operators, rules, newRule, resetRules, changeField, searchMode, searchQ, activeQuery, inSearchMode, searchInput, runSearch, clearSearch, onModeChange, hitLabel,
      removal, removingJob, removeJob, removeCases, confirmRemoval, readyItems, conflictItems, batchView, inspectBatch, undoBatch, logs, openLogs, loadLogs, leftRev, rightRev, differences, restoring, restoreRevision,
      expectationEditor, editorOpen, editorTab, editing, editingStages, caseImages, caseDocs, caseFileInput, history, similarCases,
      newCase, openCase, checkSimilar, onEditHierarchyChange, stepNo, moveStep, saveCase,
      triggerCaseUpload, onCaseFilesSelected, onEditorPaste, deleteAttachment, editorStep, uploadingCase,
      importOpen, importFile, confirmWrite, openImport, closeImport, finishImport, homeDesk,
      messages, runningProcess, chatInput, chatSource, chatting, pendingFiles, uploadingChat, chatFileInput,
      storyField, continueStory, editStory,
      ztUrl, ztLoading, ztReading, ztInput, integrations, reader, yuque, openYuque, syncYuque, saveYuque, canFill, missingYuque, readZentaoStory, taskRead, materialBusy, skipZentaoTasks,
      readSupplementLink, confirmMaterials, materialBlocker, showReviewFiles, srcIcon, okCount, taskBusy, fileGroups, openFile,
      pendingDownloads, hasPending, pickedFiles, selectedSize, reviewFiles, processingFiles,
      zentaoFiles, uploadingKey, uploadYuqueFile, yuqueLink,
      triggerChatUpload, onChatFilesSelected, onAiPaste, kindIcon, kindText, uploadDecisionDocs, removeDecisionDoc,
      toggleDecisionIgnore, allScopesIgnored, unresolvedQuestion, matchingQuestions, copyDecision, inputsBlocked, needsDecision,
      draftCard, reviewRequired, acknowledgeReview,
      msgBox, resetChat, sendChat, submitDecisionCard, acceptDrafts, editDraft,
      systemParameters, saveSystemParameter, supportSection, supportJobs, onUserCmd, fmt, statusTag, renderMd, onMdClick,
      featureDrafts, featureTreeRef, archiveRef, featureState, prdModules, openCreateFeature, editArchivePrd, submitCreateFeature,
      knowledgeProductGroups, knowledgeProducts, knowledgeModules, onKnowledgeProductChange, onKnowledgeModuleChange,
      onSelectFeatureScope, clearFeatureSelection,
      plansViewRef, reviewsViewRef, reviewsInitialTab, govBanner, loadGovBanner, caseGov, loadCaseGov,
      openReviewsCenter, jumpToReview, jumpToPlan, jumpToProductAsset, deliveryRef, openPatrol, patrolItems, onGovernanceChanged,
      quickPlanModal, openQuickPlanModal, submitQuickPlan, quickReviewModal, openQuickReviewModal, submitQuickReview,
    };
  },
 }).directive('column-drag', {
  mounted(el,binding) {
    const cell=el.closest('th'); if(!cell)return;
    cell.draggable=true;cell.style.cursor='grab';
    const state={value:binding.value};el._columnDrag=state;
    cell.addEventListener('dragstart',state.start=e=>{const rect=cell.getBoundingClientRect();if(e.clientX>=rect.right-10){e.preventDefault();return;}state.value.start();e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain','column');});
    cell.addEventListener('dragover',state.over=e=>{e.preventDefault();e.dataTransfer.dropEffect='move';});
    cell.addEventListener('drop',state.drop=e=>{e.preventDefault();e.stopPropagation();state.value.drop();});
    cell.addEventListener('dragend',state.end=()=>state.value.end());
    state.cell=cell;
  },
  updated(el,binding){if(el._columnDrag)el._columnDrag.value=binding.value;},
  beforeUnmount(el){const s=el._columnDrag;if(!s)return;for(const [event,fn] of [['dragstart',s.start],['dragover',s.over],['drop',s.drop],['dragend',s.end]])s.cell.removeEventListener(event,fn);}
}).component('RatingGallery',RatingGallery).component('SplitPane',window.SplitPane).use(ElementPlus, { locale: window.ElementPlusLocaleZhCn });

// Only explicitly paired fields handle Enter. Leave IME candidate selection,
// multiline editing and the keyboard controls of selects and dialogs alone.
workbenchApp.config.globalProperties.$enter = (event, action) => {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.target.composing) return;
  if (event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return;
  event.preventDefault();
  if (!event.repeat) return action();
};
workbenchApp.config.errorHandler = error => { window.reportVueError?.(error); console.error(error); };
workbenchApp.directive('ghost',window.AssistMemory.ghost);
workbenchApp.component('visual-reading',window.VisualReview);
workbenchApp.component('task-read',window.ZentaoTaskRead.Panel);
workbenchApp.component('ai-activity',window.AiActivity.Drawer);
workbenchApp.component('ai-related',window.AiActivity.Related);
workbenchApp.component('ai-sources',window.AiActivity.Sources);
workbenchApp.component('card-source',window.AiActivity.CardSource);
workbenchApp.component('ai-receipt',window.AiActivity.Receipt);
workbenchApp.component('product-answer',window.ProductAnswer.View);
workbenchApp.component('skill-receipt',window.WorkspaceAssistant.SkillReceipt);
workbenchApp.mount('#app');
