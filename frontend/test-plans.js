// 测试计划引用、独立执行结果工作台与多维统计报告（张晶雅-1 & 张晶雅-2）
(function () {
  const { ref, reactive, computed, watch, onMounted } = Vue;
  const { ElMessage, ElMessageBox } = ElementPlus;

  const EXEC_LABELS = {
    unexecuted: '未执行',
    passed: '通过',
    failed: '失败',
    blocked: '阻塞',
    skipped: '跳过',
  };

  const PLAN_STATUS_TYPES = {
    draft: 'info',
    active: 'primary',
    completed: 'success',
    archived: 'info',
  };

  const EXEC_TAG_TYPES = {
    unexecuted: 'info',
    passed: 'success',
    failed: 'danger',
    blocked: 'warning',
    skipped: 'info',
  };

  function flattenTree(nodes, prefix = '') {
    const out = [];
    for (const n of nodes || []) {
      const path = prefix ? `${prefix} / ${n.name}` : n.name;
      out.push({ id: n.id, name: n.name, path, count: n.count || 0 });
      if (n.children?.length) out.push(...flattenTree(n.children, path));
    }
    return out;
  }

  function fmtTime(iso) {
    return iso ? String(iso).replace('T', ' ').slice(0, 16) : '—';
  }

  window.TestPlansView = {
    name: 'TestPlansView',
    components: { CaseStepFiles: window.CaseStepFiles },
    props: {
      token: { type: String, required: true },
      api: { type: Function, required: true },
      libraryId: { type: Number, default: 1 },
      tree: { type: Array, default: () => [] },
      user: { type: Object, default: () => ({}) },
      suggestedScope: { type: Object, default: () => ({}) },
    },
    emits: ['open-case', 'changed', 'execution'],
    setup(props, { emit, expose }) {
      const mode = ref('plans'); // 'plans' | 'stats'
      const loading = ref(false);
      const users = ref([]);

      // 计划列表与筛选
      const plans = ref([]);
      const planVersions = ref([]);
      const planProducts = ref([]);
      const planStatuses = ref({ draft: '草稿', active: '进行中', completed: '已完成', archived: '已归档' });
      const listFilters = reactive({ version: '', product: '', status: '', q: '' });

      // 当前打开的计划详情
      const activePlan = ref(null);
      const detailLoading = ref(false);
      const detailFilters = reactive({ exec_status: '', assignee: '', module_id: null, q: '', page: 1, size: 50 });
      const selectedRows = ref([]);
      const batchAssignee = ref('');

      // 新建/编辑计划弹窗
      const scopeOptions = ref({});
      let scopeRequest = 0, libraryEpoch = 0;
      async function loadScope() {
        const ticket = ++scopeRequest;
        const options = await props.api('/api/libraries/' + props.libraryId + '/scope', { quiet:true }).catch(() => ({}));
        if (ticket === scopeRequest) scopeOptions.value = options || {};
      }

      function suggestScope(field, text, reply) {
        const term = text.trim().toLowerCase();
        reply((scopeOptions.value[field] || []).filter(v => v.toLowerCase().includes(term)).map(value => ({value})));
      }

      function rangeLabel(context) {
        return [context?.project || context?.customer, context?.environment].filter(Boolean).join(' · ') || '未限定客户、项目或环境';
      }

      const planModal = reactive({
        scopeLocked: false,
        preparing: false,
        advanced: false,
        defaults: null,
        directory: null,
        open: false,
        saving: false,
        editingId: null,
        form: {
          name: '',
          version: '',
          product: '',
          project: '',
          customer: '',
          environment: '',
          owner: '',
          status: 'active',
          description: '',
          start_date: '',
          end_date: '',
          module_id: null,
          default_assignee: '',
        },
      });

      // 添加用例弹窗
      const addModal = reactive({
        open: false,
        saving: false,
        tab: 'search', // 'search' | 'module'
        module_id: null,
        assignee: '',
        kw: '',
        idText: '',
        searching: false,
        candidates: [],
        pickedIds: [],
      });

      // 单条分步执行抽屉
      const execDrawer = reactive({
        open: false,
        saving: false,
        row: null,
        exec_status: 'passed',
        assignee: '',
        bug_ids: '',
        actual_result: '',
        step_results: [],
      });

      // 多维统计看板状态
      const statsLoading = ref(false);
      const statsDim = ref('all'); // 'all' | 'version' | 'module' | 'executor'
      const statsFilters = reactive({ plan_id: null, version: '', product: '' });
      const statsData = reactive({
        summary: { total: 0, executed: 0, unexecuted: 0, passed: 0, failed: 0, blocked: 0, skipped: 0, pass_rate: 0, exec_pass_rate: 0, fail_rate: 0, block_rate: 0, progress_rate: 0 },
        by_version: [],
        by_module: [],
        by_executor: [],
        plans: [],
        versions: [],
      });

      const flatModules = computed(() => flattenTree(props.tree));
      const topProducts = computed(() => (props.tree || []).map(n => n.name));

      async function loadUsers() {
        try {
          users.value = await props.api('/api/users', { quiet: true });
        } catch {
          users.value = [];
        }
      }

      async function loadPlans() {
        const epoch = libraryEpoch;
        loading.value = true;
        try {
          const qs = new URLSearchParams({ library_id: String(props.libraryId || 1) });
          if (listFilters.version) qs.set('version', listFilters.version);
          if (listFilters.product) qs.set('product', listFilters.product);
          if (listFilters.status) qs.set('status', listFilters.status);
          if (listFilters.q.trim()) qs.set('q', listFilters.q.trim());
          const res = await props.api('/api/test-plans?' + qs.toString());
          if (epoch !== libraryEpoch) return;
          plans.value = res.items || [];
          planVersions.value = res.versions || [];
          planProducts.value = res.products || [];
          if (res.statuses) planStatuses.value = res.statuses;
        } finally {
          if (epoch === libraryEpoch) loading.value = false;
        }
      }

      async function openPlan(planId, resetFilter = true) {
        const epoch = libraryEpoch;
        if (resetFilter) {
          Object.assign(detailFilters, { exec_status: '', assignee: '', module_id: null, q: '', page: 1 });
        }
        detailLoading.value = true;
        try {
          const qs = new URLSearchParams({
            page: String(detailFilters.page),
            size: String(detailFilters.size),
          });
          if (detailFilters.exec_status) qs.set('exec_status', detailFilters.exec_status);
          if (detailFilters.assignee) qs.set('assignee', detailFilters.assignee);
          if (detailFilters.module_id) qs.set('module_id', String(detailFilters.module_id));
          if (detailFilters.q.trim()) qs.set('q', detailFilters.q.trim());
          const plan = await props.api(`/api/test-plans/${planId}?` + qs.toString());
          if (epoch !== libraryEpoch) return;
          activePlan.value = plan;
          selectedRows.value = [];
          mode.value = 'plans';
        } finally {
          if (epoch === libraryEpoch) detailLoading.value = false;
        }
      }

      function backToPlans() {
        activePlan.value = null;
        loadPlans();
      }

      const filtered = computed(() => Object.values(listFilters).some(Boolean));
      function clearFilters() {
        Object.assign(listFilters, { q: '', status: '', product: '', version: '' });
        loadPlans();
      }
      const nextCase = computed(() => activePlan.value?.status === 'active' &&
        activePlan.value.items?.find(r => r.applicable && r.exec_status === 'unexecuted'));

      // Never infer a directory from a leaf label alone or bulk-add cases without confirmation.
      function suggestedDirectory(scope) {
        if (scope?.library_id !== props.libraryId || !scope.product) return null;
        const candidates = flatModules.value.filter(node => {
          const names = node.path.split(' / ');
          return names[0] === scope.product && (names[1] || '') === (scope.module_name || '') &&
            (!scope.module_id || node.id === scope.module_id) &&
            (!scope.path || '/' + names.join('/') === scope.path);
        });
        return candidates.length === 1 ? candidates[0] : null;
      }

      function clearDefaults(keepProduct = false) {
        const f = planModal.form;
        for (const [key, value] of Object.entries(planModal.defaults || {})) {
          if (f[key] === value && !(keepProduct && key === 'product')) f[key] = '';
        }
        if (planModal.directory?.id === f.module_id) f.module_id = null;
        planModal.defaults = planModal.directory = null;
      }

      function proposedName(directory, version) {
        const name = [...directory.path.split(' / ').slice(0, 2), version.trim(), '测试计划'].filter(Boolean).join(' ');
        return name.length <= 256 && !plans.value.some(plan => plan.name === name) ? name : '';
      }
      function reviseName(version) {
        const { form, directory, defaults } = planModal;
        if (directory && defaults.name && form.name === defaults.name) {
          defaults.name = form.name = proposedName(directory, version);
        }
      }

      async function openCreatePlan() {
        if (planModal.preparing) return;
        const scope = props.suggestedScope;
        const directory = suggestedDirectory(scope);
        planModal.preparing = true;
        const options = loadScope();
        const ticket = scopeRequest;
        // Version filters are free text. Validate against an actual case in this directory.
        let version = '';
        if (directory && scope.version && scope.version.length <= 64) {
          const qs = new URLSearchParams({ library_id: props.libraryId, module_id: directory.id,
            version: scope.version, size: 1 });
          const cases = await props.api('/api/cases?' + qs, { quiet:true }).catch(() => null);
          if (cases?.items?.[0]?.version === scope.version) version = scope.version;
        }
        await options;
        if (ticket !== scopeRequest) return;
        planModal.preparing = false;
        planModal.defaults = planModal.directory = null;
        planModal.advanced = false;
        planModal.scopeLocked = false;
        planModal.editingId = null;
        Object.assign(planModal.form, {
          name: '',
          version: '',
          product: '',
          project: '',
          customer: '',
          environment: '',
          owner: props.user?.username || '',
          status: 'active',
          description: '',
          start_date: '',
          end_date: '',
          module_id: null,
          default_assignee: props.user?.username || '',
        });
        if (directory && scope === props.suggestedScope && suggestedDirectory(scope)?.id === directory.id) {
          const { projects = [], environments = [] } = scopeOptions.value;
          planModal.defaults = {
            product: scope.product, version,
            name: proposedName(directory, version),
            project: projects.includes(scope.project) ? scope.project : '',
            environment: environments.includes(scope.environment) ? scope.environment : '',
          };
          Object.assign(planModal.form, planModal.defaults);
          planModal.directory = directory;
        }
        planModal.open = true;
      }

      function openEditPlan(p) {
        loadScope();
        planModal.preparing = false;
        planModal.defaults = planModal.directory = null;
        planModal.advanced = true;
        planModal.scopeLocked = p.metrics.executed > 0;
        planModal.editingId = p.id;
        Object.assign(planModal.form, {
          name: p.name || '',
          version: p.version || '',
          product: p.product || '',
          project: p.project || '',
          customer: p.customer || '',
          environment: p.environment || '',
          owner: p.owner || '',
          status: p.status || 'active',
          description: p.description || '',
          start_date: p.start_date || '',
          end_date: p.end_date || '',
          module_id: null,
          default_assignee: '',
        });
        planModal.open = true;
      }

      async function savePlan() {
        if (planModal.saving) return;
        const epoch = libraryEpoch;
        const f = planModal.form;
        if (!f.name.trim()) return ElMessage.warning('请输入测试计划名称');
        planModal.saving = true;
        try {
          if (planModal.editingId) {
            const updated = await props.api(`/api/test-plans/${planModal.editingId}`, {
              method: 'PATCH',
              json: {
                name: f.name.trim(),
                version: f.version.trim(),
                product: f.product.trim(),
                project: (f.project || '').trim(),
                customer: (f.customer || '').trim(),
                environment: (f.environment || '').trim(),
                owner: f.owner.trim(),
                status: f.status,
                description: f.description.trim(),
                start_date: f.start_date || '',
                end_date: f.end_date || '',
              },
            });
            if (epoch !== libraryEpoch) return;
            ElMessage.success('测试计划已更新');
            planModal.open = false;
            if (activePlan.value?.id === updated.id) await openPlan(updated.id, false);
            await loadPlans();
          } else {
            const created = await props.api('/api/test-plans', {
              method: 'POST',
              json: {
                library_id: props.libraryId || 1,
                name: f.name.trim(),
                version: f.version.trim(),
                product: f.product.trim(),
                project: (f.project || '').trim(),
                customer: (f.customer || '').trim(),
                environment: (f.environment || '').trim(),
                owner: f.owner.trim(),
                status: f.status,
                description: f.description.trim(),
                start_date: f.start_date || '',
                end_date: f.end_date || '',
                module_id: f.module_id || null,
                default_assignee: f.default_assignee || '',
              },
            });
            if (epoch !== libraryEpoch) return;
            if (created.inapplicable) ElMessage.warning('计划已创建，已跳过不适用的 ' + created.inapplicable + ' 条用例');
            else ElMessage.success('测试计划已创建');
            planModal.open = false;
            await loadPlans();
            if (epoch !== libraryEpoch) return;
            await openPlan(created.id);
          }
          emit('changed');
        } finally {
          if (epoch === libraryEpoch) planModal.saving = false;
        }
      }

      async function removePlan(p) {
        try {
          await ElMessageBox.confirm(
            `确认删除测试计划「#${p.id} ${p.name}」？删除后本计划不再计入统计。用例及历史执行记录会保留，可在用例的「评审与执行」中查看。`,
            '删除测试计划',
            { type: 'warning', confirmButtonText: '确认删除', cancelButtonText: '取消' }
          );
        } catch {
          return;
        }
        await props.api(`/api/test-plans/${p.id}`, { method: 'DELETE' });
        ElMessage.success('已删除测试计划');
        if (activePlan.value?.id === p.id) activePlan.value = null;
        await loadPlans();
        emit('changed');
      }

      async function quickPlanStatus(status) {
        if (!activePlan.value) return;
        await props.api(`/api/test-plans/${activePlan.value.id}`, { method: 'PATCH', json: { status } });
        ElMessage.success('计划状态已更新');
        await openPlan(activePlan.value.id, false);
      }

      // 添加用例到测试计划
      function canSelectCandidate(row) {
        const { customer, project } = activePlan.value || {};
        const projects = row.projects || [];
        // Unclassified legacy cases can still be referenced by a scoped plan.
        if (!projects.length || projects.includes('*')) return true;
        if (project) return projects.includes(project);
        return !customer || projects.some(p => p.startsWith(customer + '/'));
      }

      async function searchCandidateCases() {
        addModal.searching = true;
        try {
          const qs = new URLSearchParams({
            library_id: String(props.libraryId || 1),
            status: 'active,draft,investigate',
            size: '50',
          });
          if (activePlan.value?.environment) qs.set('environment', activePlan.value.environment);
          if (addModal.kw.trim()) qs.set('kw', addModal.kw.trim());
          if (addModal.module_id && addModal.tab === 'search') qs.set('module_id', String(addModal.module_id));
          const res = await props.api('/api/cases?' + qs.toString());
          addModal.candidates = res.items || [];
        } finally {
          addModal.searching = false;
        }
      }

      function openAddCasesModal() {
        Object.assign(addModal, {
          open: true,
          saving: false,
          tab: 'search',
          module_id: null,
          assignee: props.user?.username || '',
          kw: '',
          idText: '',
          candidates: [],
          pickedIds: [],
        });
        searchCandidateCases();
      }

      async function submitAddCases() {
        if (!activePlan.value) return;
        let payload = { assignee: addModal.assignee || '' };
        if (addModal.tab === 'module') {
          if (!addModal.module_id) return ElMessage.warning('请选择要引入的产品或模块目录');
          payload.module_id = addModal.module_id;
        } else {
          const manualIds = (addModal.idText.match(/\d+/g) || []).map(Number).filter(Boolean);
          const merged = Array.from(new Set([...addModal.pickedIds, ...manualIds]));
          if (!merged.length) return ElMessage.warning('请勾选要加入的用例或输入用例编号');
          payload.case_ids = merged;
        }
        addModal.saving = true;
        try {
          const res = await props.api(`/api/test-plans/${activePlan.value.id}/cases`, {
            method: 'POST',
            json: payload,
          });
          const message = '已加入 ' + res.added + ' 条用例' + (res.skipped ? '，已存在 ' + res.skipped + ' 条' : '');
          if (res.inapplicable) ElMessage.warning(message + '，范围不适用 ' + res.inapplicable + ' 条');
          else ElMessage.success(message);
          addModal.open = false;
          await openPlan(activePlan.value.id, false);
          emit('changed');
        } finally {
          addModal.saving = false;
        }
      }

      async function quickExecute(row, status) {
        if (!activePlan.value) return;
        await props.api(`/api/test-plans/${activePlan.value.id}/cases/${row.case_id}/execute`, {
          method: 'PUT',
          json: { exec_status: status, expectation_key: row.expectation_key },
        });
        ElMessage.success(`用例 #${row.case_id} 已标记为「${EXEC_LABELS[status]}」`);
        await openPlan(activePlan.value.id, false);
        emit('changed');
      }

      async function quickAssign(row, assignee) {
        if (!activePlan.value) return;
        await props.api(`/api/test-plans/${activePlan.value.id}/cases/batch`, {
          method: 'POST',
          json: { case_ids: [row.case_id], assignee: assignee || '' },
        });
        row.assignee = assignee || '';
        ElMessage.success('指派人已更新');
      }

      function openExecDrawer(row) {
        execDrawer.row = row;
        execDrawer.exec_status = row.exec_status === 'unexecuted' ? 'passed' : row.exec_status;
        execDrawer.assignee = row.assignee || props.user?.username || '';
        execDrawer.bug_ids = row.bug_ids || '';
        execDrawer.actual_result = row.actual_result || '';
        const existing = !row.has_newer_revision && row.exec_status !== 'unexecuted' ? row.step_results : [];
        const existingMap = new Map((existing || []).map((s, idx) => [s.index ?? idx, s]));
        execDrawer.step_results = (row.steps || []).map((st, idx) => ({
          index: idx,
          step: st.step,
          attachment_ids: st.attachment_ids,
          expected: st.expected,
          standard: st.standard_expected,
          override: st.matched_override,
          status: existingMap.get(idx)?.status || 'passed',
          actual: existingMap.get(idx)?.actual || '',
        }));
        execDrawer.open = true;
      }

      async function saveExecDrawer() {
        if (!activePlan.value || !execDrawer.row) return;
        execDrawer.saving = true;
        try {
          await props.api(`/api/test-plans/${activePlan.value.id}/cases/${execDrawer.row.case_id}/execute`, {
            method: 'PUT',
            json: {
              exec_status: execDrawer.exec_status,
              expectation_key: execDrawer.row.expectation_key,
              assignee: execDrawer.assignee,
              bug_ids: execDrawer.bug_ids,
              actual_result: execDrawer.actual_result,
              step_results: execDrawer.step_results.map(s => ({
                index: s.index,
                status: s.status,
                actual: s.actual,
              })),
            },
          });
          ElMessage.success('执行结果已独立记录');
          execDrawer.open = false;
          await openPlan(activePlan.value.id, false);
          emit('changed');
        } finally {
          execDrawer.saving = false;
        }
      }

      async function runBatchExec(status) {
        if (!activePlan.value || !selectedRows.value.length) return;
        const ids = selectedRows.value.map(r => r.case_id);
        await props.api(`/api/test-plans/${activePlan.value.id}/cases/batch`, {
          method: 'POST',
          json: { case_ids: ids, exec_status: status,
            expectation_keys: Object.fromEntries(selectedRows.value.map(r => [r.case_id, r.expectation_key])) },
        });
        ElMessage.success(`已批量标记 ${ids.length} 条用例为「${EXEC_LABELS[status]}」`);
        await openPlan(activePlan.value.id, false);
        emit('changed');
      }

      async function runBatchAssign() {
        if (!activePlan.value || !selectedRows.value.length) return;
        const ids = selectedRows.value.map(r => r.case_id);
        await props.api(`/api/test-plans/${activePlan.value.id}/cases/batch`, {
          method: 'POST',
          json: { case_ids: ids, assignee: batchAssignee.value || '' },
        });
        ElMessage.success(`已指派 ${ids.length} 条用例`);
        await openPlan(activePlan.value.id, false);
      }

      async function runBatchRemove() {
        if (!activePlan.value || !selectedRows.value.length) return;
        const ids = selectedRows.value.map(r => r.case_id);
        try {
          await ElMessageBox.confirm(`从本计划移出选中的 ${ids.length} 条用例？历史执行记录会保留，重新加入后从未执行开始。`, '移出测试计划', {
            type: 'warning',
            confirmButtonText: '确认移出',
            cancelButtonText: '取消',
          });
        } catch {
          return;
        }
        await props.api(`/api/test-plans/${activePlan.value.id}/cases/remove`, {
          method: 'POST',
          json: { case_ids: ids },
        });
        ElMessage.success(`已移出 ${ids.length} 条用例`);
        await openPlan(activePlan.value.id, false);
        emit('changed');
      }

      // 多维统计
      async function loadStats() {
        const epoch = libraryEpoch;
        statsLoading.value = true;
        try {
          const qs = new URLSearchParams({ library_id: String(props.libraryId || 1) });
          if (statsFilters.plan_id) qs.set('plan_id', String(statsFilters.plan_id));
          if (statsFilters.version) qs.set('version', statsFilters.version);
          if (statsFilters.product) qs.set('product', statsFilters.product);
          const res = await props.api('/api/test-plans/stats?' + qs.toString());
          if (epoch !== libraryEpoch) return;
          Object.assign(statsData.summary, res.summary || {});
          statsData.by_version = res.by_version || [];
          statsData.by_module = res.by_module || [];
          statsData.by_executor = res.by_executor || [];
          statsData.plans = res.plans || [];
          statsData.versions = res.versions || [];
        } finally {
          if (epoch === libraryEpoch) statsLoading.value = false;
        }
      }

      function jumpToPlanStats(planId) {
        statsFilters.plan_id = planId || null;
        mode.value = 'stats';
        loadStats();
      }

      function switchMode(next) {
        mode.value = next;
        if (next === 'stats') loadStats();
        else if (!activePlan.value) loadPlans();
      }

      function pct(n, total) {
        return total ? ((n * 100) / total).toFixed(1) + '%' : '0%';
      }

      watch(() => props.libraryId, () => {
        libraryEpoch++;
        scopeRequest++;
        planModal.saving = detailLoading.value = statsLoading.value = false;
        plans.value = planProducts.value = planVersions.value = [];
        Object.assign(statsFilters, { plan_id: null, version: '', product: '' });
        scopeOptions.value = {};
        planModal.open = planModal.preparing = addModal.open = execDrawer.open = false;
        activePlan.value = null;
        clearFilters();
        if (mode.value === 'stats') loadStats();
      });

      onMounted(() => {
        loadUsers();
        loadPlans();
      });

      expose({ reload: loadPlans, openPlan, jumpToPlanStats, openCreatePlan,
        openAssigned({target_id,assignee,exec_status}){
          Object.assign(detailFilters, {assignee,exec_status,module_id:null,q:'',page:1});
          return openPlan(target_id,false);
        },
        showPlans(){
          if(mode.value!=='plans'||activePlan.value){
            mode.value='plans';
            backToPlans();
          }
        }
      });

      return {
        mode,
        loading,
        users,
        plans,
        planVersions,
        planProducts,
        planStatuses,
        listFilters, filtered, clearFilters,
        clearDefaults, reviseName, nextCase,
        activePlan,
        detailLoading,
        detailFilters,
        selectedRows,
        batchAssignee,
        planModal,
        suggestScope,
        rangeLabel,
        addModal,
        execDrawer,
        statsLoading,
        statsDim,
        statsFilters,
        statsData,
        flatModules,
        topProducts,
        EXEC_LABELS,
        PLAN_STATUS_TYPES,
        EXEC_TAG_TYPES,
        fmtTime,
        pct,
        loadPlans,
        openPlan,
        backToPlans,
        openCreatePlan,
        openEditPlan,
        savePlan,
        removePlan,
        quickPlanStatus,
        openAddCasesModal,
        canSelectCandidate,
        searchCandidateCases,
        submitAddCases,
        quickExecute,
        quickAssign,
        openExecDrawer,
        saveExecDrawer,
        runBatchExec,
        runBatchAssign,
        runBatchRemove,
        loadStats,
        jumpToPlanStats,
        switchMode,
      };
    },
    template: `
      <div class="tg-page" aria-label="测试计划与多维执行统计">
        <header class="tg-head">
          <template v-if="mode==='plans' && activePlan">
            <el-button @click="backToPlans">← 返回计划列表</el-button>
            <h1>#{{ activePlan.id }} {{ activePlan.name }}</h1>
            <el-tag v-if="activePlan.version" type="primary" effect="plain">{{ activePlan.version }}</el-tag>
            <el-tag :type="PLAN_STATUS_TYPES[activePlan.status] || 'info'">{{ activePlan.status_label }}</el-tag>
          </template>
          <template v-else>
            <h1>测试计划与执行统计</h1>
            <span class="tg-sub">同一条用例可被多个测试计划同时引用，各计划执行结果、执行人与关联缺陷相互独立</span>
          </template>
          <div class="spacer"></div>
          <div class="tg-tabs" role="tablist" aria-label="测试计划与统计切换">
            <button type="button" :class="{active: mode==='plans'}" @click="switchMode('plans')">测试计划与执行</button>
            <button type="button" :class="{active: mode==='stats'}" @click="switchMode('stats')">多维统计报告（版本 / 模块 / 执行人）</button>
          </div>
          <el-button v-if="mode==='plans' && !activePlan" type="primary" :loading="planModal.preparing" @click="openCreatePlan">＋ 新建测试计划</el-button>
        </header>

        <div class="tg-notice">
          <span>计划执行进度含阻塞和跳过。分批核验、查看实际验证覆盖率和证据，请到测试执行中心。批次结果默认不写回计划。</span>
          <div class="spacer"></div>
          <el-button size="small" type="primary" plain @click="$emit('execution')">打开测试执行中心</el-button>
        </div>

        <!-- ==================== 视图 1A：测试计划列表 ==================== -->
        <template v-if="mode==='plans' && !activePlan">
          <div class="tg-card tg-toolbar">
            <el-input v-model="listFilters.q" clearable placeholder="搜索计划、客户、项目或环境" style="width:260px"
                      @keydown.enter="loadPlans" @clear="loadPlans" />
            <el-select v-model="listFilters.version" clearable filterable placeholder="版本 · 全部" style="width:140px" @change="loadPlans">
              <el-option v-for="v in planVersions" :key="v" :value="v" :label="v" />
            </el-select>
            <el-select v-model="listFilters.product" clearable filterable placeholder="产品 · 全部" style="width:165px" @change="loadPlans">
              <el-option v-for="p in planProducts" :key="p" :value="p" :label="p" />
            </el-select>
            <el-select v-model="listFilters.status" clearable placeholder="状态 · 全部" style="width:130px" @change="loadPlans">
              <el-option v-for="(label, k) in planStatuses" :key="k" :value="k" :label="label" />
            </el-select>
            <el-button type="primary" plain :loading="loading" @click="loadPlans">查询</el-button>
            <div class="spacer"></div>
            <span class="tg-sub">共 {{ plans.length }} 个测试计划</span>
          </div>

          <div v-if="plans.length" class="tg-plan-grid" v-loading="loading">
            <article v-for="p in plans" :key="p.id" class="tg-plan-card">
              <div class="tg-plan-top">
                <div>
                  <div class="tg-plan-title" @click="openPlan(p.id)">#{{ p.id }} {{ p.name }}</div>
                  <div class="tg-plan-meta" style="margin-top:4px">
                    <span v-if="p.version">版本：<b>{{ p.version }}</b></span>
                    <span v-if="p.product">产品：{{ p.product }}</span>
                    <span v-if="p.project || p.customer">{{ p.project || p.customer }}</span>
                    <el-tag v-if="p.environment" size="small">{{ p.environment }}</el-tag>
                    <span>负责人：{{ p.owner || p.created_by }}</span>
                  </div>
                </div>
                <el-tag size="small" :type="PLAN_STATUS_TYPES[p.status] || 'info'">{{ p.status_label }}</el-tag>
              </div>

              <div class="tg-meter" :title="'通过 '+p.metrics.passed+' / 失败 '+p.metrics.failed+' / 阻塞 '+p.metrics.blocked+' / 跳过 '+p.metrics.skipped+' / 未执行 '+p.metrics.unexecuted">
                <i class="seg-passed" :style="{width: pct(p.metrics.passed, p.metrics.total)}"></i>
                <i class="seg-failed" :style="{width: pct(p.metrics.failed, p.metrics.total)}"></i>
                <i class="seg-blocked" :style="{width: pct(p.metrics.blocked, p.metrics.total)}"></i>
                <i class="seg-skipped" :style="{width: pct(p.metrics.skipped, p.metrics.total)}"></i>
              </div>

              <div class="tg-plan-stats-line">
                <span>总计 <b>{{ p.metrics.total }}</b></span>
                <span>已执行 <b>{{ p.metrics.executed }}</b></span>
                <span>未执行 <b>{{ p.metrics.unexecuted }}</b></span>
                <span>通过率 <b class="pass">{{ p.metrics.pass_rate }}%</b></span>
                <span v-if="p.metrics.failed">失败 <b class="fail">{{ p.metrics.failed }} ({{ p.metrics.fail_rate }}%)</b></span>
                <span v-if="p.metrics.blocked">阻塞 <b class="block">{{ p.metrics.blocked }}</b></span>
              </div>

              <div class="tg-toolbar" style="margin-top:auto;padding-top:6px;border-top:1px solid #f1f5f9">
                <el-button size="small" type="primary" @click="openPlan(p.id)">进入执行</el-button>
                <el-button size="small" @click="jumpToPlanStats(p.id)">统计报表</el-button>
                <el-button size="small" link @click="openEditPlan(p)">编辑</el-button>
                <div class="spacer"></div>
                <el-button size="small" link type="danger" @click="removePlan(p)">删除</el-button>
              </div>
            </article>
          </div>
          <el-empty v-else-if="!loading" :description="filtered ? '没有匹配的测试计划' : '暂无测试计划，可先创建计划，再从用例库选取用例。'">
            <el-button v-if="filtered" @click="clearFilters">清空筛选</el-button>
            <el-button v-else type="primary" :loading="planModal.preparing" @click="openCreatePlan">创建首个计划</el-button>
          </el-empty>
        </template>

        <!-- ==================== 视图 1B：单个测试计划独立执行工作台 ==================== -->
        <template v-else-if="mode==='plans' && activePlan">
          <div class="tg-notice">
            <span><b>{{ rangeLabel(activePlan) }}</b> · 执行结果仅属于当前计划</span>
            <div class="spacer"></div>
            <el-select :model-value="activePlan.status" size="small" style="width:116px" @change="quickPlanStatus" aria-label="切换计划状态">
              <el-option v-for="(label, k) in planStatuses" :key="k" :value="k" :label="label" />
            </el-select>
            <el-button size="small" @click="openEditPlan(activePlan)">编辑计划信息</el-button>
            <el-button size="small" @click="jumpToPlanStats(activePlan.id)">查看本计划多维统计</el-button>
            <el-button size="small" :type="nextCase ? 'default' : 'primary'" @click="openAddCasesModal">
              {{ activePlan.metrics.total ? '＋ 添加引用用例' : '下一步：添加引用用例' }}
            </el-button>
            <el-button v-if="nextCase" size="small" type="primary" :title="nextCase.title"
              @click="openExecDrawer(nextCase)">下一步：开始执行</el-button>
          </div>

          <div class="tg-kpis">
            <div class="tg-kpi">
              <small>计划用例总数</small>
              <strong>{{ activePlan.metrics.total }}</strong>
              <span>执行进度 {{ activePlan.metrics.progress_rate }}%</span>
            </div>
            <div class="tg-kpi tone-exec">
              <small>已执行 / 未执行</small>
              <strong>{{ activePlan.metrics.executed }} / {{ activePlan.metrics.unexecuted }}</strong>
              <span>跳过 {{ activePlan.metrics.skipped }} 条</span>
            </div>
            <div class="tg-kpi tone-pass">
              <small>通过数 / 总通过率</small>
              <strong>{{ activePlan.metrics.passed }} ({{ activePlan.metrics.pass_rate }}%)</strong>
              <span>已执行通过率 {{ activePlan.metrics.exec_pass_rate }}%</span>
            </div>
            <div class="tg-kpi tone-fail">
              <small>失败数 / 失败率</small>
              <strong>{{ activePlan.metrics.failed }} ({{ activePlan.metrics.fail_rate }}%)</strong>
              <span>需登记或跟踪关联 Bug</span>
            </div>
            <div class="tg-kpi tone-block">
              <small>阻塞数 / 阻塞率</small>
              <strong>{{ activePlan.metrics.blocked }} ({{ activePlan.metrics.block_rate }}%)</strong>
              <span>环境或前置依赖受阻</span>
            </div>
          </div>

          <div class="tg-card" style="display:flex;flex-direction:column;gap:10px">
            <div class="tg-toolbar">
              <el-select v-model="detailFilters.exec_status" clearable placeholder="执行状态 · 全部" style="width:146px"
                         @change="detailFilters.page=1;openPlan(activePlan.id, false)">
                <el-option v-for="(label, k) in EXEC_LABELS" :key="k" :value="k" :label="label" />
              </el-select>
              <el-select v-model="detailFilters.assignee" clearable filterable placeholder="执行人 · 全部" style="width:155px"
                         @change="detailFilters.page=1;openPlan(activePlan.id, false)">
                <el-option value="__unassigned__" label="未指派" />
                <el-option v-for="a in activePlan.assignees" :key="a" :value="a" :label="a" />
                <el-option v-for="u in users" :key="'u-'+u.username" :value="u.username" :label="(u.display_name || u.username) + ' (' + u.username + ')'" />
              </el-select>
              <el-select v-model="detailFilters.module_id" clearable filterable placeholder="模块目录 · 全部" style="width:220px"
                         @change="detailFilters.page=1;openPlan(activePlan.id, false)">
                <el-option v-for="m in flatModules" :key="m.id" :value="m.id" :label="m.path" />
              </el-select>
              <el-input v-model="detailFilters.q" clearable placeholder="搜索用例#ID、标题、需求号或Bug号" style="width:240px"
                        @keydown.enter="detailFilters.page=1;openPlan(activePlan.id, false)"
                        @clear="detailFilters.page=1;openPlan(activePlan.id, false)" />
              <el-button @click="detailFilters.page=1;openPlan(activePlan.id, false)">筛选</el-button>
              <div class="spacer"></div>
              <span class="tg-sub">当前匹配 {{ activePlan.filtered_total }} 条</span>
            </div>

            <div v-if="selectedRows.length" class="tg-batch-bar">
              <strong>已选 {{ selectedRows.length }} 条：</strong>
              <el-button size="small" type="success" plain @click="runBatchExec('passed')">批量通过</el-button>
              <el-button size="small" type="danger" plain @click="runBatchExec('failed')">批量失败</el-button>
              <el-button size="small" type="warning" plain @click="runBatchExec('blocked')">批量阻塞</el-button>
              <el-button size="small" @click="runBatchExec('skipped')">批量跳过</el-button>
              <el-button size="small" @click="runBatchExec('unexecuted')">重置未执行</el-button>
              <el-select v-model="batchAssignee" size="small" filterable allow-create default-first-option clearable
                         placeholder="选择指派执行人" style="width:150px">
                <el-option v-for="u in users" :key="u.username" :value="u.username" :label="u.display_name || u.username" />
              </el-select>
              <el-button size="small" type="primary" plain @click="runBatchAssign">批量指派</el-button>
              <div class="spacer"></div>
              <el-button size="small" type="danger" link @click="runBatchRemove">移出本计划</el-button>
            </div>

            <el-table border :data="activePlan.items" v-loading="detailLoading" @selection-change="s => selectedRows = s" :empty-text="activePlan.metrics.total ? '未找到匹配用例，可调整上方筛选条件' : '请先添加引用用例。'">
              <el-table-column type="selection" width="42" />
              <el-table-column prop="case_id" label="ID" width="72">
                <template #default="{row}"><b>#{{ row.case_id }}</b></template>
              </el-table-column>
              <el-table-column label="优先级" width="72">
                <template #default="{row}"><span :class="'pri p'+row.priority">P{{ row.priority }}</span></template>
              </el-table-column>
              <el-table-column label="用例名称" min-width="250">
                <template #default="{row}">
                  <el-link type="primary" @click="openExecDrawer(row)">{{ row.title }}</el-link>
                  <el-tag v-if="!row.applicable" size="small" type="warning">范围不适用</el-tag>
                  <el-tag v-else-if="row.steps.some(s=>s.matched_override)" size="small">定制预期</el-tag>
                  <el-tag v-if="row.has_newer_revision" size="small" type="warning" style="margin-left:6px"
                          :title="'加入时为 R'+row.case_revision+'，用例库已更新至 R'+row.latest_case_revision">
                    新修订 R{{ row.latest_case_revision }}
                  </el-tag>
                  <div class="tg-sub" style="font-size:12px">{{ row.module_path || '未归类目录' }}</div>
                </template>
              </el-table-column>
              <el-table-column label="执行人" width="145">
                <template #default="{row}">
                  <el-select :model-value="row.executed_by || row.assignee" size="small" filterable allow-create default-first-option clearable
                             placeholder="指派执行人" @change="val => quickAssign(row, val)">
                    <el-option v-for="u in users" :key="u.username" :value="u.username" :label="u.display_name || u.username" />
                  </el-select>
                </template>
              </el-table-column>
              <el-table-column label="当前执行结果" width="238">
                <template #default="{row}">
                  <div class="tg-exec-pills">
                    <button v-for="st in ['passed','failed','blocked','skipped']" :key="st" type="button"
                            :class="['tg-exec-btn', row.exec_status===st ? 'is-'+st : '']"
                            :disabled="!row.applicable" @click="quickExecute(row, st)">{{ EXEC_LABELS[st] }}</button>
                    <button v-if="row.exec_status!=='unexecuted'" type="button" class="tg-exec-btn"
                            title="重置为未执行" @click="quickExecute(row, 'unexecuted')">重置</button>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="实际结果 / 缺陷" min-width="170" show-overflow-tooltip>
                <template #default="{row}">
                  <span v-if="row.bug_ids" style="color:#dc2626;font-weight:600;margin-right:6px">Bug: {{ row.bug_ids }}</span>
                  <span>{{ row.actual_result || '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="最近执行" width="148">
                <template #default="{row}">{{ fmtTime(row.executed_at) }}</template>
              </el-table-column>
              <el-table-column label="操作" width="136" fixed="right">
                <template #default="{row}">
                  <el-button link type="primary" size="small" @click="openExecDrawer(row)">分步执行</el-button>
                  <el-button link size="small" @click="$emit('open-case', row.case_id)">编辑用例</el-button>
                </template>
              </el-table-column>
            </el-table>

            <el-pagination v-if="activePlan.filtered_total > detailFilters.size" layout="total, prev, pager, next"
                           :total="activePlan.filtered_total" :page-size="detailFilters.size" :current-page="detailFilters.page"
                           @current-change="p => { detailFilters.page = p; openPlan(activePlan.id, false); }" />
          </div>
        </template>

        <!-- ==================== 视图 2：多维度执行统计看板（张晶雅-2） ==================== -->
        <template v-else>
          <div class="tg-card tg-toolbar">
            <el-select v-model="statsFilters.plan_id" clearable filterable placeholder="测试计划 · 全部汇总" style="width:240px" @change="loadStats">
              <el-option v-for="p in statsData.plans" :key="p.id" :value="p.id" :label="'#'+p.id+' '+p.name+(p.version?' ('+p.version+')':'')" />
            </el-select>
            <el-select v-model="statsFilters.version" title="优先按计划目标版本统计，未填写时按每条用例的版本统计" clearable filterable placeholder="版本 · 全部" style="width:150px" @change="loadStats">
              <el-option v-for="v in statsData.versions" :key="v" :value="v" :label="v" />
            </el-select>
            <el-select v-model="statsFilters.product" clearable filterable placeholder="产品 · 全部" style="width:170px" @change="loadStats">
              <el-option v-for="p in topProducts" :key="p" :value="p" :label="p" />
            </el-select>
            <el-button type="primary" plain :loading="statsLoading" @click="loadStats">刷新统计</el-button>
            <div class="spacer"></div>
            <div class="tg-tabs">
              <button type="button" :class="{active: statsDim==='all'}" @click="statsDim='all'">全部维度</button>
              <button type="button" :class="{active: statsDim==='version'}" @click="statsDim='version'">按版本 ({{ statsData.by_version.length }})</button>
              <button type="button" :class="{active: statsDim==='module'}" @click="statsDim='module'">按模块 ({{ statsData.by_module.length }})</button>
              <button type="button" :class="{active: statsDim==='executor'}" @click="statsDim='executor'">按执行人 ({{ statsData.by_executor.length }})</button>
            </div>
          </div>

          <div class="tg-kpis" v-loading="statsLoading">
            <div class="tg-kpi">
              <small>统计用例总数</small>
              <strong>{{ statsData.summary.total }}</strong>
              <span>执行覆盖率 {{ statsData.summary.progress_rate }}%</span>
            </div>
            <div class="tg-kpi tone-exec">
              <small>已执行 / 未执行</small>
              <strong>{{ statsData.summary.executed }} / {{ statsData.summary.unexecuted }}</strong>
              <span>跳过 {{ statsData.summary.skipped }}</span>
            </div>
            <div class="tg-kpi tone-pass">
              <small>通过数 / 通过率</small>
              <strong>{{ statsData.summary.passed }} ({{ statsData.summary.pass_rate }}%)</strong>
              <span>已执行通过率 {{ statsData.summary.exec_pass_rate }}%</span>
            </div>
            <div class="tg-kpi tone-fail">
              <small>失败数 / 失败率</small>
              <strong>{{ statsData.summary.failed }} ({{ statsData.summary.fail_rate }}%)</strong>
              <span>占总计划用例比例</span>
            </div>
            <div class="tg-kpi tone-block">
              <small>阻塞数 / 阻塞率</small>
              <strong>{{ statsData.summary.blocked }} ({{ statsData.summary.block_rate }}%)</strong>
              <span>阻塞情况汇总</span>
            </div>
          </div>

          <div class="tg-stats-grid" v-loading="statsLoading">
            <section v-for="sec in [
              { key: 'version', title: '按版本统计执行情况', col: '版本', rows: statsData.by_version },
              { key: 'module', title: '按模块统计执行情况', col: '产品 / 模块', rows: statsData.by_module },
              { key: 'executor', title: '按执行人统计执行情况', col: '执行人 / 指派人', rows: statsData.by_executor },
            ].filter(s => statsDim === 'all' || statsDim === s.key)" :key="sec.key" class="tg-card">
              <h3 style="margin:0 0 10px;font-size:15px;color:#0f172a">{{ sec.title }}</h3>
              <el-table border size="small" :data="sec.rows" empty-text="当前筛选条件下暂无测试计划执行数据">
                <el-table-column prop="label" :label="sec.col" min-width="180">
                  <template #default="{row}"><b>{{ row.label }}</b></template>
                </el-table-column>
                <el-table-column prop="total" label="用例总数" width="96" sortable />
                <el-table-column prop="executed" label="已执行数" width="96" sortable />
                <el-table-column prop="unexecuted" label="未执行数" width="96" sortable />
                <el-table-column label="通过数 / 通过率" width="146" sortable :sort-method="(a,b)=>a.pass_rate-b.pass_rate">
                  <template #default="{row}">
                    <span style="color:#059669;font-weight:600">{{ row.passed }} ({{ row.pass_rate }}%)</span>
                  </template>
                </el-table-column>
                <el-table-column label="失败数 / 失败率" width="146" sortable :sort-method="(a,b)=>a.fail_rate-b.fail_rate">
                  <template #default="{row}">
                    <span :style="{color: row.failed ? '#dc2626' : '#64748b', fontWeight: row.failed ? '600' : '400'}">
                      {{ row.failed }} ({{ row.fail_rate }}%)
                    </span>
                  </template>
                </el-table-column>
                <el-table-column label="阻塞数 / 阻塞率" width="146" sortable :sort-method="(a,b)=>a.block_rate-b.block_rate">
                  <template #default="{row}">
                    <span :style="{color: row.blocked ? '#d97706' : '#64748b', fontWeight: row.blocked ? '600' : '400'}">
                      {{ row.blocked }} ({{ row.block_rate }}%)
                    </span>
                  </template>
                </el-table-column>
                <el-table-column prop="skipped" label="跳过" width="76" />
                <el-table-column label="执行进度分布" min-width="160">
                  <template #default="{row}">
                    <div class="tg-meter">
                      <i class="seg-passed" :style="{width: pct(row.passed, row.total)}"></i>
                      <i class="seg-failed" :style="{width: pct(row.failed, row.total)}"></i>
                      <i class="seg-blocked" :style="{width: pct(row.blocked, row.total)}"></i>
                      <i class="seg-skipped" :style="{width: pct(row.skipped, row.total)}"></i>
                    </div>
                  </template>
                </el-table-column>
              </el-table>
            </section>
          </div>
        </template>

        <!-- ==================== 新建 / 编辑测试计划弹窗 ==================== -->
        <el-dialog v-model="planModal.open" :title="planModal.editingId ? '编辑测试计划' : '新建测试计划'" width="min(94vw, 580px)" append-to-body>
          <el-form label-width="106px" @submit.prevent="savePlan">
            <div v-if="planModal.defaults" class="tg-toolbar" style="margin-bottom:12px">
              <span class="tg-sub">根据当前用例目录及筛选预填，可修改</span>
              <el-button link type="primary" @click="clearDefaults()">清除预填</el-button>
            </div>
            <el-form-item label="计划名称" required>
              <el-input v-model="planModal.form.name" maxlength="256" placeholder="如：V3.2 营销与会员全量回归计划" />
            </el-form-item>
            <el-row :gutter="12">
              <el-col :xs="24" :sm="12">
                <el-form-item label="所属产品">
                  <el-select v-model="planModal.form.product" @change="clearDefaults(true)" filterable allow-create default-first-option clearable placeholder="选择或输入产品" style="width:100%">
                    <el-option v-for="p in topProducts" :key="p" :value="p" :label="p" />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :xs="24" :sm="12">
                <el-form-item label="目标版本">
                  <el-input v-model="planModal.form.version" @input="reviseName" maxlength="64" placeholder="如：V3.2" />
                </el-form-item>
              </el-col>
            </el-row>
            <div v-if="planModal.directory && !planModal.form.module_id" class="tg-toolbar" style="margin-bottom:12px">
              <span class="tg-sub">{{ planModal.directory.path }}</span>
              <el-button type="primary" link @click="planModal.form.module_id=planModal.directory.id">选用此目录</el-button>
            </div>
            <template v-if="!planModal.editingId">
              <el-form-item label="初始引入目录">
                <el-select v-model="planModal.form.module_id" clearable filterable placeholder="可选：直接将该目录及子目录用例加入计划" style="width:100%">
                  <el-option v-for="m in flatModules" :key="m.id" :value="m.id" :label="m.path + ' (' + m.count + '条)'" />
                </el-select>
              </el-form-item>
              <p v-if="planModal.form.module_id" class="tg-sub" style="margin:-8px 0 12px">创建时会引入该目录及子目录下的适用用例，不限版本和需求号。</p>
              <el-form-item v-if="planModal.form.module_id" label="默认执行人">
                <el-select v-model="planModal.form.default_assignee" filterable allow-create default-first-option clearable style="width:100%">
                  <el-option v-for="u in users" :key="u.username" :value="u.username" :label="u.display_name || u.username" />
                </el-select>
              </el-form-item>
            </template>
            <el-button v-if="!planModal.editingId" link type="primary" style="margin-bottom:14px"
              :aria-expanded="planModal.advanced" @click="planModal.advanced=!planModal.advanced">
              {{ planModal.advanced ? '收起高级设置' : '高级设置' }}
            </el-button>
            <span v-if="!planModal.advanced" class="tg-sub" style="margin-left:10px">
              {{ rangeLabel(planModal.form) }} · {{ planStatuses[planModal.form.status] }} · {{ planModal.form.owner || user.username }}
            </span>
            <div v-show="planModal.advanced">
              <el-row :gutter="12">
                <el-col :xs="24" :sm="12">
                  <el-form-item label="关联项目">
                    <el-autocomplete v-model="planModal.form.project" clearable :disabled="planModal.scopeLocked"
                      :fetch-suggestions="(text, reply) => suggestScope('projects', text, reply)"
                      placeholder="客户/项目" style="width:100%" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :sm="12">
                  <el-form-item label="适用客户">
                    <el-autocomplete v-model="planModal.form.customer" clearable :disabled="planModal.scopeLocked"
                      :fetch-suggestions="(text, reply) => suggestScope('customers', text, reply)"
                      placeholder="可从项目推导" style="width:100%" />
                  </el-form-item>
                </el-col>
              </el-row>
              <el-row :gutter="12">
                <el-col :xs="24" :sm="12">
                  <el-form-item label="测试环境">
                    <el-autocomplete v-model="planModal.form.environment" clearable :disabled="planModal.scopeLocked"
                      :fetch-suggestions="(text, reply) => suggestScope('environments', text, reply)"
                      placeholder="如 UAT" style="width:100%" />
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :sm="12">
                  <el-form-item label="计划状态">
                    <el-select v-model="planModal.form.status" style="width:100%">
                      <el-option v-for="(label, k) in planStatuses" :key="k" :value="k" :label="label" />
                    </el-select>
                  </el-form-item>
                </el-col>
              </el-row>
              <p style="margin:-6px 0 16px 106px;font-size:12px;color:#536987">{{ planModal.scopeLocked
                ? '已有执行结果。切换客户、项目或环境请新建计划，或先重置为未执行。'
                : '留空表示不限。分步执行按所填范围匹配定制预期，未匹配时沿用标准预期。' }}</p>
              <el-row :gutter="12">
                <el-col :xs="24" :sm="12">
                  <el-form-item label="负责人">
                    <el-select v-model="planModal.form.owner" filterable allow-create default-first-option clearable style="width:100%">
                      <el-option v-for="u in users" :key="u.username" :value="u.username" :label="(u.display_name || u.username) + ' (' + u.username + ')'" />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :xs="24" :sm="12">
                  <el-form-item label="起止日期">
                    <div style="display:flex;gap:6px;width:100%">
                      <el-input v-model="planModal.form.start_date" placeholder="开始 YYYY-MM-DD" />
                      <el-input v-model="planModal.form.end_date" placeholder="结束 YYYY-MM-DD" />
                    </div>
                  </el-form-item>
                </el-col>
              </el-row>
              <el-form-item label="计划说明">
                <el-input v-model="planModal.form.description" type="textarea" :rows="2" maxlength="4000" placeholder="测试范围、准出标准或注意事项" />
              </el-form-item>
            </div>
          </el-form>
          <template #footer>
            <el-button @click="planModal.open=false">取消</el-button>
            <el-button type="primary" :loading="planModal.saving" @click="savePlan">{{ planModal.editingId ? '保存修改' : '创建计划' }}</el-button>
          </template>
        </el-dialog>

        <!-- ==================== 添加引用用例弹窗 ==================== -->
        <el-dialog v-model="addModal.open" title="向测试计划添加引用用例" width="min(94vw, 760px)" append-to-body>
          <div class="tg-toolbar" style="margin-bottom:12px">
            <div class="tg-tabs">
              <button type="button" :class="{active: addModal.tab==='search'}" @click="addModal.tab='search'">检索勾选 / 输入编号</button>
              <button type="button" :class="{active: addModal.tab==='module'}" @click="addModal.tab='module'">按产品目录整批引入</button>
            </div>
            <div class="spacer"></div>
            <span class="tg-sub">默认指派给：</span>
            <el-select v-model="addModal.assignee" size="small" filterable allow-create default-first-option clearable placeholder="执行人（可选）" style="width:150px">
              <el-option v-for="u in users" :key="u.username" :value="u.username" :label="u.display_name || u.username" />
            </el-select>
          </div>

          <template v-if="addModal.tab==='module'">
            <el-form label-width="110px">
              <el-form-item label="选择产品目录" required>
                <el-select v-model="addModal.module_id" filterable clearable placeholder="选择目录（自动包含下级子目录全部未废弃用例）" style="width:100%">
                  <el-option v-for="m in flatModules" :key="m.id" :value="m.id" :label="m.path + ' (' + m.count + '条)'" />
                </el-select>
              </el-form-item>
            </el-form>
          </template>
          <template v-else>
            <div class="tg-toolbar" style="margin-bottom:8px">
              <el-select v-model="addModal.module_id" size="small" clearable filterable placeholder="按目录过滤" style="width:200px" @change="searchCandidateCases">
                <el-option v-for="m in flatModules" :key="m.id" :value="m.id" :label="m.path" />
              </el-select>
              <el-input v-model="addModal.kw" size="small" clearable placeholder="输入用例标题或关键字检索" style="width:220px"
                        @keydown.enter="searchCandidateCases" @clear="searchCandidateCases" />
              <el-button size="small" @click="searchCandidateCases" :loading="addModal.searching">检索</el-button>
              <el-input v-model="addModal.idText" size="small" clearable placeholder="或直接填用例ID，如 12, 15" style="width:190px" />
            </div>
            <el-table border size="small" max-height="320" :data="addModal.candidates" v-loading="addModal.searching"
                      @selection-change="rows => addModal.pickedIds = rows.map(r => r.id)">
              <el-table-column type="selection" width="40" :selectable="canSelectCandidate" />
              <el-table-column prop="id" label="ID" width="70" />
              <el-table-column prop="title" label="用例名称" min-width="220" show-overflow-tooltip>
                <template #default="{row}">
                  <el-tag v-if="!canSelectCandidate(row)" size="small" type="warning">客户或项目不适用</el-tag>
                  {{ row.title }}
                </template>
              </el-table-column>
              <el-table-column prop="module_path" label="目录" width="180" show-overflow-tooltip />
              <el-table-column label="已引用计划" width="96">
                <template #default="{row}">{{ row.exec_summary?.plan_count || 0 }} 个</template>
              </el-table-column>
            </el-table>
          </template>
          <template #footer>
            <el-button @click="addModal.open=false">取消</el-button>
            <el-button type="primary" :loading="addModal.saving" @click="submitAddCases">加入当前计划</el-button>
          </template>
        </el-dialog>

        <!-- ==================== 分步执行详情抽屉 ==================== -->
        <el-drawer v-model="execDrawer.open" :title="execDrawer.row ? ('记录执行结果 · #' + execDrawer.row.case_id + ' ' + execDrawer.row.title) : '记录执行结果'"
                   size="min(100%, 780px)" append-to-body destroy-on-close>
          <div v-if="execDrawer.row" style="display:flex;flex-direction:column;gap:14px">
            <div class="tg-notice">
              <strong>{{ rangeLabel(activePlan) }}</strong>
              <span v-if="!execDrawer.row.applicable">用例不适用于当前范围。请核对计划和用例配置。</span>
              <span v-else>未命中定制规则的步骤沿用标准预期。</span>
            </div>
            <details v-if="execDrawer.row.last_expectation" style="font-size:13px;overflow-wrap:anywhere">
              <summary style="cursor:pointer">上次执行预期 · {{ rangeLabel(execDrawer.row.last_expectation) }}</summary>
              <ol>
                <li v-for="step in execDrawer.row.last_expectation.steps" :key="step.step_id">
                  {{ step.step }} → {{ step.expected }}
                </li>
              </ol>
            </details>
            <div class="tg-section-block" v-if="execDrawer.row.precondition">
              <div class="tg-section-head"><span>前置条件</span></div>
              <div style="white-space:pre-wrap;font-size:13px">{{ execDrawer.row.precondition }}</div>
            </div>

            <div>
              <div class="tg-section-head"><span>分步执行核对</span></div>
              <table class="tg-steps-table">
                <thead>
                  <tr><th width="42">#</th><th>操作步骤</th><th>预期结果</th><th width="130">步骤结果</th><th width="170">步骤实际备注</th></tr>
                </thead>
                <tbody v-for="(s, idx) in execDrawer.step_results" :key="idx">
                  <tr>
                    <td>{{ idx + 1 }}</td>
                    <td style="white-space:pre-wrap">{{ s.step }}</td>
                    <td style="overflow-wrap:anywhere">
                      <el-tag v-if="s.override" size="small">{{ rangeLabel(s.override) }}</el-tag>
                      <div style="white-space:pre-wrap">{{ s.expected }}</div>
                      <details v-if="s.override" style="font-size:12px;color:#536987;margin-top:4px">
                        <summary style="cursor:pointer">标准预期</summary>
                        <div style="white-space:pre-wrap">{{ s.standard || '未填写' }}</div>
                      </details>
                    </td>
                    <td>
                      <el-select v-model="s.status" size="small">
                        <el-option v-for="(label, k) in EXEC_LABELS" :key="k" :value="k" :label="label" />
                      </el-select>
                    </td>
                    <td><el-input v-model="s.actual" size="small" placeholder="可选备注" /></td>
                  </tr>
                  <tr v-if="s.attachment_ids?.length">
                    <td colspan="5">
                      <span class="tg-sub">步骤 {{ idx + 1 }} 附件</span>
                      <case-step-files :step="s" :files="execDrawer.row.attachments || []" :token="token" readonly />
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <el-form label-width="96px">
              <el-form-item label="整体结论" required>
                <el-radio-group v-model="execDrawer.exec_status">
                  <el-radio-button v-for="(label, k) in EXEC_LABELS" :key="k" :value="k">{{ label }}</el-radio-button>
                </el-radio-group>
              </el-form-item>
              <el-row :gutter="12">
                <el-col :span="12">
                  <el-form-item label="指派执行人">
                    <el-select v-model="execDrawer.assignee" filterable allow-create default-first-option clearable style="width:100%">
                      <el-option v-for="u in users" :key="u.username" :value="u.username" :label="u.display_name || u.username" />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :span="12">
                  <el-form-item label="关联缺陷号">
                    <el-input v-model="execDrawer.bug_ids" placeholder="失败/阻塞时填写，如 BUG-1024" />
                  </el-form-item>
                </el-col>
              </el-row>
              <el-form-item label="实际结果">
                <el-input v-model="execDrawer.actual_result" type="textarea" :rows="3" placeholder="记录本次测试观察到的实际表现、环境信息或阻塞原因" />
              </el-form-item>
              <el-form-item>
                <el-button type="primary" :loading="execDrawer.saving" :disabled="!execDrawer.row.applicable" @click="saveExecDrawer">保存本计划执行结果</el-button>
                <el-button @click="execDrawer.open=false">取消</el-button>
              </el-form-item>
            </el-form>
          </div>
        </el-drawer>
      </div>
    `,
  };
})();
