// 用例库在线评审（魏梦-2）与长期未使用/需求变更自动提醒复核（代保络-2）
(function () {
  const { ref, reactive, computed, watch, onMounted } = Vue;
  const { ElMessage, ElMessageBox } = ElementPlus;

  const ITEM_STATUS_LABELS = {
    pending: '待评审',
    approved: '评审通过',
    changes_requested: '需修改',
    modified: '已修改待复审',
    rejected: '驳回',
  };

  const ITEM_TAG_TYPES = {
    pending: 'warning',
    approved: 'success',
    changes_requested: 'danger',
    modified: 'primary',
    rejected: 'info',
  };

  const REVIEW_TAG_TYPES = {
    open: 'warning',
    in_progress: 'primary',
    completed: 'success',
    closed: 'info',
  };

  const RESOLUTION_LABELS = {
    open: '待修改',
    fixed: '已修改',
    verified: '已确认解决',
    wontfix: '无需修改',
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

  window.CaseReviewsView = {
    name: 'CaseReviewsView',
    components: { CaseStepFiles: window.CaseStepFiles },
    props: {
      token: { type: String, required: true },
      api: { type: Function, required: true },
      libraryId: { type: Number, default: 1 },
      tree: { type: Array, default: () => [] },
      user: { type: Object, default: () => ({}) },
      initialTab: { type: String, default: 'reviews' },
    },
    emits: ['open-case', 'changed'],
    setup(props, { emit, expose }) {
      const tab = ref(props.initialTab==='mine-stale' ? 'stale' : props.initialTab || 'reviews');
      const users = ref([]);
      const flatModules = computed(() => flattenTree(props.tree));

      // ==================== 在线评审单列表 ====================
      const reviewLoading = ref(false);
      const reviews = ref([]);
      const reviewScope = ref('all'); // 'all' | 'mine' | 'created'
      const reviewFilters = reactive({ status: '', q: '' });

      // 当前打开的评审单详情
      const activeReview = ref(null);
      const reviewClosed = computed(() => activeReview.value?.status === 'closed');
      const activeDetailLoading = ref(false);
      const itemFilter = ref('all');
      const selectedCaseId = ref(null);

      // 评论与结论草稿
      const commentTarget = reactive({ field: 'general', step_index: null, label: '整条用例' });
      const commentDraft = ref('');
      const postingComment = ref(false);
      const replyBox = reactive({ parentId: null, text: '', saving: false });
      const decisionForm = reactive({ conclusion: '', saving: false });

      // 发起在线评审弹窗
      const createModal = reactive({
        open: false,
        saving: false,
        title: '',
        reviewers: [],
        due_date: '',
        description: '',
        kw: '',
        module_id: null,
        idText: '',
        searching: false,
        candidates: [],
        pickedIds: [],
        presetIds: [],
      });

      // ==================== 活性监测与自动提醒复核（代保络-2） ====================
      const staleLoading = ref(false);
      const staleFilters = reactive({
        mine: props.initialTab==='mine-stale',
        inactive_days: 90,
        min_executions: 1,
        check_requirements: true,
        reason_filter: '',
        module_id: null,
        q: '',
        page: 1,
        size: 30,
      });
      const staleData = reactive({
        total: 0,
        summary: {
          total_stale: 0,
          req_cancelled: 0,
          req_changing: 0,
          req_closed_unexecuted: 0,
          never_executed: 0,
          long_unexecuted: 0,
          low_frequency: 0,
        },
        items: [],
      });
      const selectedStale = ref([]);

      const currentItem = computed(() => {
        if (!activeReview.value?.items?.length) return null;
        return activeReview.value.items.find(it => it.case_id === selectedCaseId.value) || activeReview.value.items[0];
      });

      const filteredReviewItems = computed(() => {
        const items = activeReview.value?.items || [];
        if (itemFilter.value === 'all') return items;
        return items.filter(it => it.review_status === itemFilter.value);
      });

      watch(currentItem, (item, previous) => {
        // A thread refresh on this item may finish after the reviewer starts typing.
        if (item?.id !== previous?.id || item?.conclusion !== previous?.conclusion || reviewClosed.value) {
          decisionForm.conclusion = item?.conclusion || '';
        }
        if (item?.id !== previous?.id || reviewClosed.value) commentDraft.value = '';
        setCommentTarget('general', null, '整条用例');
        replyBox.parentId = null;
        replyBox.text = '';
      });

      async function loadUsers() {
        try {
          users.value = await props.api('/api/users', { quiet: true });
        } catch {
          users.value = [];
        }
      }

      async function loadReviews() {
        reviewLoading.value = true;
        try {
          const qs = new URLSearchParams({ library_id: String(props.libraryId || 1) });
          if (reviewFilters.status) qs.set('status', reviewFilters.status);
          if (reviewFilters.q.trim()) qs.set('q', reviewFilters.q.trim());
          if (reviewScope.value === 'mine' && props.user?.username) qs.set('reviewer', props.user.username);
          if (reviewScope.value === 'created' && props.user?.username) qs.set('created_by', props.user.username);
          const res = await props.api('/api/case-reviews?' + qs.toString());
          reviews.value = res.items || [];
        } finally {
          reviewLoading.value = false;
        }
      }

      async function openReview(reviewId, keepCaseId = null) {
        activeDetailLoading.value = true;
        try {
          const detail = await props.api(`/api/case-reviews/${reviewId}`);
          activeReview.value = detail;
          tab.value = 'reviews';
          const targetId = keepCaseId || selectedCaseId.value;
          if (targetId && detail.items?.some(i => i.case_id === targetId)) {
            selectedCaseId.value = targetId;
          } else {
            selectedCaseId.value = detail.items?.[0]?.case_id || null;
          }
        } finally {
          activeDetailLoading.value = false;
        }
      }

      async function reloadActive() {
        if (activeReview.value?.id) {
          await openReview(activeReview.value.id, selectedCaseId.value);
        }
        await loadReviews();
        await loadStaleCases();
      }

      function setCommentTarget(field, stepIndex = null, label = '') {
        commentTarget.field = field;
        commentTarget.step_index = stepIndex;
        commentTarget.label = label || '整条用例';
      }

      function stepHasComment(idx) {
        return (currentItem.value?.comments || []).some(c => c.step_index === idx);
      }

      async function submitComment() {
        if (!activeReview.value || !currentItem.value) return;
        const text = commentDraft.value.trim();
        if (!text) return ElMessage.warning('请输入评审评论内容');
        postingComment.value = true;
        try {
          await props.api(`/api/case-reviews/${activeReview.value.id}/cases/${currentItem.value.case_id}/comments`, {
            method: 'POST',
            json: {
              content: text,
              target_field: commentTarget.field,
              step_index: commentTarget.step_index,
            },
          });
          commentDraft.value = '';
          ElMessage.success('评审评论已发布');
          await openReview(activeReview.value.id, currentItem.value.case_id);
          emit('changed');
        } finally {
          postingComment.value = false;
        }
      }

      async function submitReply(parentId) {
        if (!activeReview.value || !currentItem.value) return;
        const text = replyBox.text.trim();
        if (!text) return ElMessage.warning('请输入回复内容');
        replyBox.saving = true;
        try {
          await props.api(`/api/case-reviews/${activeReview.value.id}/cases/${currentItem.value.case_id}/comments`, {
            method: 'POST',
            json: {
              content: text,
              parent_id: parentId,
            },
          });
          replyBox.parentId = null;
          replyBox.text = '';
          ElMessage.success('已回复评审意见');
          await openReview(activeReview.value.id, currentItem.value.case_id);
          emit('changed');
        } finally {
          replyBox.saving = false;
        }
      }

      async function changeResolution(comment, resolution) {
        await props.api(`/api/case-reviews/comments/${comment.id}`, {
          method: 'PATCH',
          json: { resolution },
        });
        ElMessage.success(`意见状态已更新为「${RESOLUTION_LABELS[resolution]}」`);
        await openReview(activeReview.value.id, currentItem.value.case_id);
        emit('changed');
      }

      async function submitDecision(status) {
        if (!activeReview.value || !currentItem.value) return;
        if (status === 'changes_requested' && !decisionForm.conclusion.trim() && !currentItem.value.comment_count) {
          return ElMessage.warning('标记为「需修改」前，请填写修改结论或添加具体步骤评论');
        }
        decisionForm.saving = true;
        try {
          const updated = await props.api(
            `/api/case-reviews/${activeReview.value.id}/cases/${currentItem.value.case_id}/decision`,
            {
              method: 'PUT',
              json: {
                review_status: status,
                conclusion: decisionForm.conclusion.trim(),
              },
            }
          );
          activeReview.value = updated;
          ElMessage.success(`已提交评审结论：${ITEM_STATUS_LABELS[status]}`);
          emit('changed');
        } finally {
          decisionForm.saving = false;
        }
      }

      async function updateReviewStatus(status) {
        if (!activeReview.value) return;
        activeReview.value = await props.api(`/api/case-reviews/${activeReview.value.id}`, {
          method: 'PATCH',
          json: { status },
        });
        ElMessage.success('评审单状态已更新');
        emit('changed');
      }

      // 发起评审弹窗
      async function searchCreateCandidates() {
        createModal.searching = true;
        try {
          const qs = new URLSearchParams({
            library_id: String(props.libraryId || 1),
            status: 'active,draft,investigate',
            size: '50',
          });
          if (createModal.kw.trim()) qs.set('kw', createModal.kw.trim());
          if (createModal.module_id) qs.set('module_id', String(createModal.module_id));
          const res = await props.api('/api/cases?' + qs.toString());
          createModal.candidates = res.items || [];
        } finally {
          createModal.searching = false;
        }
      }

      function openCreateReview(presetCaseIds = [], defaultTitle = '') {
        Object.assign(createModal, {
          open: true,
          saving: false,
          title: defaultTitle || '',
          reviewers: props.user?.username ? [props.user.username] : [],
          due_date: '',
          description: '',
          kw: '',
          module_id: null,
          idText: '',
          candidates: [],
          pickedIds: [],
          presetIds: [...presetCaseIds],
        });
        if (!presetCaseIds.length) searchCreateCandidates();
      }

      async function submitCreateReview() {
        if (!createModal.title.trim()) return ElMessage.warning('请输入评审单主题');
        if (!createModal.reviewers.length) return ElMessage.warning('请至少指定一位评审人');
        const manualIds = (createModal.idText.match(/\d+/g) || []).map(Number).filter(Boolean);
        const ids = Array.from(new Set([...createModal.presetIds, ...createModal.pickedIds, ...manualIds]));
        if (!ids.length) return ElMessage.warning('请选择至少一条待评审用例');

        createModal.saving = true;
        try {
          const created = await props.api('/api/case-reviews', {
            method: 'POST',
            json: {
              library_id: props.libraryId || 1,
              title: createModal.title.trim(),
              reviewers: createModal.reviewers,
              due_date: createModal.due_date || '',
              description: createModal.description.trim(),
              case_ids: ids,
            },
          });
          ElMessage.success(`已发起在线评审 #${created.id}`);
          createModal.open = false;
          await loadReviews();
          await openReview(created.id);
          emit('changed');
        } finally {
          createModal.saving = false;
        }
      }

      // ==================== 长期未使用与关联需求变更自动复核 ====================
      let staleRequest=0;
      async function loadStaleCases(p) {
        const seq=++staleRequest;
        if (p) staleFilters.page = p;
        staleLoading.value = true;
        try {
          const qs = new URLSearchParams({
            library_id: String(props.libraryId || 1),
            inactive_days: String(staleFilters.inactive_days || 90),
            min_executions: String(staleFilters.min_executions ?? 1),
            check_requirements: String(staleFilters.check_requirements),
            page: String(staleFilters.page),
            size: String(staleFilters.size),
          });
          if (staleFilters.mine) qs.set('mine','true');
          if (staleFilters.reason_filter) qs.set('reason_filter', staleFilters.reason_filter);
          if (staleFilters.module_id) qs.set('module_id', String(staleFilters.module_id));
          if (staleFilters.q.trim()) qs.set('q', staleFilters.q.trim());
          const res = await props.api('/api/case-governance/stale?' + qs.toString());
          if(seq!==staleRequest) return;
          staleData.total = res.total || 0;
          Object.assign(staleData.summary, res.summary || {});
          staleData.items = res.items || [];
          selectedStale.value = [];
        } finally {
          if(seq===staleRequest) staleLoading.value = false;
        }
      }

      async function acknowledgeCases(caseIds, action) {
        if (!caseIds.length) return;
        const label = action === 'keep' ? '确认仍有效（完成复核，保留现行状态）' : '标记为已废弃（可在操作日志回退）';
        let note = '';
        try {
          const { value } = await ElMessageBox.prompt(
            `将对 ${caseIds.length} 条待复核用例执行「${label}」。可选填写复核备注：`,
            action === 'keep' ? '复核确认有效' : '批量废弃过期用例',
            {
              confirmButtonText: action === 'keep' ? '确认有效' : '确认废弃',
              cancelButtonText: '取消',
              inputPlaceholder: action === 'keep' ? '如：核心回归用例，下个大版本继续保留' : '如：关联需求已取消或功能下线',
            }
          );
          note = value || '';
        } catch {
          return;
        }
        const res = await props.api('/api/case-governance/acknowledge', {
          method: 'POST',
          json: {
            library_id: props.libraryId || 1,
            case_ids: caseIds,
            action,
            note,
          },
        });
        ElMessage.success(action === 'keep' ? `已完成 ${res.processed} 条用例复核确认` : `已废弃 ${res.processed} 条过期用例`);
        await loadStaleCases();
        emit('changed');
      }

      function sendStaleToReview(caseIds) {
        if (!caseIds.length) return;
        openCreateReview(caseIds, `长期未使用/需求变更用例有效性复核（${caseIds.length} 条）`);
      }

      function switchTab(next) {
        tab.value = next;
        if (next === 'stale') loadStaleCases(1);
        else loadReviews();
      }

      watch(() => props.initialTab, val => {
        staleFilters.mine=val==='mine-stale';
        if (val && val !== tab.value) switchTab(staleFilters.mine?'stale':val);
      });

      watch(() => props.libraryId, () => {
        activeReview.value = null;
        loadReviews();
        loadStaleCases(1);
      });

      onMounted(() => {
        loadUsers();
        loadReviews();
        loadStaleCases(1);
      });

      expose({ activeReview, reloadActive, openReview, openCreateReview, switchTab, loadStaleCases });

      return {
        tab,
        users,
        flatModules,
        reviewLoading,
        reviews,
        reviewScope,
        reviewFilters,
        activeReview,
        reviewClosed,
        activeDetailLoading,
        itemFilter,
        selectedCaseId,
        currentItem,
        filteredReviewItems,
        commentTarget,
        commentDraft,
        postingComment,
        replyBox,
        decisionForm,
        createModal,
        staleLoading,
        staleFilters,
        staleData,
        selectedStale,
        ITEM_STATUS_LABELS,
        ITEM_TAG_TYPES,
        REVIEW_TAG_TYPES,
        RESOLUTION_LABELS,
        fmtTime,
        loadReviews,
        openReview,
        reloadActive,
        setCommentTarget,
        stepHasComment,
        submitComment,
        submitReply,
        changeResolution,
        submitDecision,
        updateReviewStatus,
        openCreateReview,
        searchCreateCandidates,
        submitCreateReview,
        loadStaleCases,
        acknowledgeCases,
        sendStaleToReview,
        switchTab,
      };
    },
    template: `
      <div class="tg-page" aria-label="用例在线评审与活性复核">
        <header class="tg-head">
          <template v-if="tab==='reviews' && activeReview">
            <el-button @click="activeReview=null;loadReviews()">← 返回评审列表</el-button>
            <h1>#{{ activeReview.id }} {{ activeReview.title }}</h1>
            <el-tag :type="REVIEW_TAG_TYPES[activeReview.status] || 'info'">{{ activeReview.status_label }}</el-tag>
            <span class="tg-sub">评审人：{{ activeReview.reviewer_labels.join('、') }}</span>
          </template>
          <template v-else>
            <h1>用例在线评审与活性治理</h1>
            <span class="tg-sub">针对具体步骤在线评论、回复与跟踪修改闭环；自动识别长期未执行或需求变更用例提醒复核</span>
          </template>
          <div class="spacer"></div>
          <div class="tg-tabs" role="tablist" aria-label="评审与复核切换">
            <button type="button" :class="{active: tab==='reviews'}" @click="switchTab('reviews')">在线评审单</button>
            <button type="button" :class="{active: tab==='stale'}" @click="switchTab('stale')">
              长期未使用自动复核
              <span v-if="staleData.summary.total_stale" class="tg-badge-count">{{ staleData.summary.total_stale }}</span>
            </button>
          </div>
          <el-button v-if="tab==='reviews' && !activeReview" type="primary" @click="openCreateReview()">＋ 发起在线评审</el-button>
        </header>

        <!-- ==================== 视图 1A：在线评审单列表 ==================== -->
        <template v-if="tab==='reviews' && !activeReview">
          <div class="tg-card tg-toolbar">
            <div class="tg-tabs">
              <button type="button" :class="{active: reviewScope==='all'}" @click="reviewScope='all';loadReviews()">全部评审单</button>
              <button type="button" :class="{active: reviewScope==='mine'}" @click="reviewScope='mine';loadReviews()">指派给我</button>
              <button type="button" :class="{active: reviewScope==='created'}" @click="reviewScope='created';loadReviews()">我发起的</button>
            </div>
            <el-select v-model="reviewFilters.status" clearable placeholder="评审单状态" style="width:136px" @change="loadReviews">
              <el-option value="open" label="待评审" />
              <el-option value="in_progress" label="评审中" />
              <el-option value="completed" label="已完成" />
              <el-option value="closed" label="已关闭" />
            </el-select>
            <el-input v-model="reviewFilters.q" clearable placeholder="搜索评审主题或说明" style="width:230px"
                      @keydown.enter="loadReviews" @clear="loadReviews" />
            <el-button @click="loadReviews" :loading="reviewLoading">查询</el-button>
            <div class="spacer"></div>
            <span class="tg-sub">共 {{ reviews.length }} 个评审单</span>
          </div>

          <div class="tg-card" v-loading="reviewLoading">
            <el-table border :data="reviews" empty-text="暂无在线评审单，可在「用例管理」勾选多条用例发起评审，或点击右上角发起">
              <el-table-column prop="id" label="编号" width="74">
                <template #default="{row}"><b>#{{ row.id }}</b></template>
              </el-table-column>
              <el-table-column label="评审主题" min-width="230">
                <template #default="{row}">
                  <el-link type="primary" @click="openReview(row.id)"><b>{{ row.title }}</b></el-link>
                  <div v-if="row.description" class="tg-sub" style="font-size:12px">{{ row.description }}</div>
                </template>
              </el-table-column>
              <el-table-column label="评审状态" width="104">
                <template #default="{row}">
                  <el-tag size="small" :type="REVIEW_TAG_TYPES[row.status] || 'info'">{{ row.status_label }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="指定评审人" width="160">
                <template #default="{row}">{{ row.reviewer_labels.join('、') }}</template>
              </el-table-column>
              <el-table-column label="用例结论分布" min-width="240">
                <template #default="{row}">
                  <span style="margin-right:8px">共 <b>{{ row.counts.total }}</b></span>
                  <span style="color:#059669;margin-right:8px">通过 <b>{{ row.counts.approved }}</b></span>
                  <span v-if="row.counts.changes_requested" style="color:#dc2626;margin-right:8px">需修改 <b>{{ row.counts.changes_requested }}</b></span>
                  <span v-if="row.counts.modified" style="color:#2563eb;margin-right:8px">已改待审 <b>{{ row.counts.modified }}</b></span>
                  <span v-if="row.counts.pending" style="color:#d97706;margin-right:8px">待审 <b>{{ row.counts.pending }}</b></span>
                  <span v-if="row.counts.rejected" style="color:#64748b">驳回 <b>{{ row.counts.rejected }}</b></span>
                </template>
              </el-table-column>
              <el-table-column label="待闭环意见" width="108">
                <template #default="{row}">
                  <el-tag v-if="row.counts.open_comments" size="small" type="warning">{{ row.counts.open_comments }} 条待确认</el-tag>
                  <span v-else class="tg-sub">已全部闭环</span>
                </template>
              </el-table-column>
              <el-table-column label="发起人 / 更新时间" width="180">
                <template #default="{row}">{{ row.created_by_label }} · {{ fmtTime(row.updated_at) }}</template>
              </el-table-column>
              <el-table-column label="操作" width="100" fixed="right">
                <template #default="{row}">
                  <el-button type="primary" link @click="openReview(row.id)">进入评审</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </template>

        <!-- ==================== 视图 1B：在线评审交互工作台 ==================== -->
        <template v-else-if="tab==='reviews' && activeReview">
          <div class="tg-card tg-toolbar">
            <span>进度：已给出结论 <b>{{ activeReview.counts.decided }} / {{ activeReview.counts.total }}</b></span>
            <span>· 通过 <b style="color:#059669">{{ activeReview.counts.approved }}</b></span>
            <span>· 需修改 <b style="color:#dc2626">{{ activeReview.counts.changes_requested }}</b></span>
            <span>· 已修改待复审 <b style="color:#2563eb">{{ activeReview.counts.modified }}</b></span>
            <span>· 待闭环评论 <b style="color:#d97706">{{ activeReview.counts.open_comments }}</b></span>
            <div class="spacer"></div>
            <el-button size="small" @click="openReview(activeReview.id, selectedCaseId)">刷新最新内容</el-button>
            <span v-if="reviewClosed" class="tg-sub">评审单已关闭，仅供查看。如需修改请先重新开启。</span>
            <el-button v-if="!reviewClosed && activeReview.status!=='completed'" size="small" type="success" plain @click="updateReviewStatus('completed')">标记评审完成</el-button>
            <el-button v-if="!reviewClosed" size="small" @click="updateReviewStatus('closed')">关闭评审单</el-button>
            <el-button v-else size="small" @click="updateReviewStatus('in_progress')">重新开启</el-button>
          </div>

          <div class="tg-review-split" v-loading="activeDetailLoading">
            <!-- 左侧：送审用例列表 -->
            <aside class="tg-review-list" aria-label="送审用例列表">
              <div class="tg-review-list-head">
                <button v-for="opt in [
                  { k: 'all', l: '全部 ' + activeReview.counts.total },
                  { k: 'pending', l: '待审 ' + activeReview.counts.pending },
                  { k: 'changes_requested', l: '需修改 ' + activeReview.counts.changes_requested },
                  { k: 'modified', l: '已改待审 ' + activeReview.counts.modified },
                  { k: 'approved', l: '通过 ' + activeReview.counts.approved },
                ]" :key="opt.k" type="button" :class="['tg-pill', { active: itemFilter === opt.k }]" @click="itemFilter = opt.k">
                  {{ opt.l }}
                </button>
              </div>
              <div class="tg-review-items">
                <button v-for="it in filteredReviewItems" :key="it.id" type="button"
                        :class="['tg-review-item', { current: currentItem && currentItem.case_id === it.case_id }]"
                        @click="selectedCaseId = it.case_id">
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;width:100%">
                    <b style="font-size:13px;color:#0f172a">#{{ it.case_id }} {{ it.title }}</b>
                    <el-tag size="small" :type="ITEM_TAG_TYPES[it.review_status] || 'info'">{{ it.review_status_label }}</el-tag>
                  </div>
                  <div style="display:flex;align-items:center;gap:8px;font-size:11.5px;color:#64748b">
                    <span>R{{ it.current_revision }}</span>
                    <span v-if="it.revision_changed" style="color:#2563eb;font-weight:600">送审 R{{ it.initial_revision }} → 已改至 R{{ it.current_revision }}</span>
                    <span v-if="it.comment_count">💬 {{ it.comment_count }} 条（待确认 {{ it.open_comment_count }}）</span>
                  </div>
                  <div v-if="it.conclusion" style="font-size:12px;color:#475569;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
                    结论：{{ it.conclusion }}
                  </div>
                </button>
                <p v-if="!filteredReviewItems.length" style="padding:20px;text-align:center;color:#94a3b8;font-size:13px">该状态下暂无用例</p>
              </div>
            </aside>

            <!-- 右侧：当前用例内容定位评论 + 修改跟踪 + 结论提交 -->
            <section v-if="currentItem" class="tg-review-detail" aria-label="用例评审详情">
              <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap">
                <div>
                  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                    <span :class="'pri p'+currentItem.priority">P{{ currentItem.priority }}</span>
                    <h2 style="margin:0;font-size:17px;color:#0f172a">#{{ currentItem.case_id }} {{ currentItem.title }}</h2>
                    <el-tag :type="ITEM_TAG_TYPES[currentItem.review_status] || 'info'">{{ currentItem.review_status_label }}</el-tag>
                    <el-tag v-if="currentItem.revision_changed" type="primary" effect="plain">
                      送审 R{{ currentItem.initial_revision }} → 当前 R{{ currentItem.current_revision }}
                    </el-tag>
                  </div>
                  <div class="tg-sub" style="margin-top:4px">
                    目录：{{ currentItem.module_path || '未归类' }} · 类型：{{ currentItem.case_type }} · 维护人：{{ currentItem.owner || '—' }}
                    <span v-if="currentItem.requirement_ids"> · 关联需求：{{ currentItem.requirement_ids }}</span>
                  </div>
                </div>
                <div style="display:flex;gap:8px">
                  <el-button v-if="!reviewClosed" size="small" type="primary" plain @click="$emit('open-case', currentItem.case_id)">✎ 编辑修改此用例</el-button>
                </div>
              </div>

              <!-- 评审结论栏 -->
              <div class="tg-verdict-box">
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">
                  <strong style="font-size:13.5px;color:#1e293b">本条用例评审结论</strong>
                  <span v-if="currentItem.decided_by" class="tg-sub">
                    最近由 <b>{{ currentItem.decided_by_label }}</b> 于 {{ fmtTime(currentItem.decided_at) }} 判定为「{{ currentItem.review_status_label }}」（基于 R{{ currentItem.reviewed_revision }}）
                  </span>
                </div>
                <div v-if="reviewClosed" style="white-space:pre-wrap">{{ currentItem.conclusion || '暂无结论说明' }}</div>
                <div v-else style="display:flex;gap:8px;flex-wrap:wrap">
                  <el-input v-model="decisionForm.conclusion" placeholder="填写评审结论说明（如：异常分支已补齐，准予通过；或需补充并发锁票步骤）" style="flex:1;min-width:240px" />
                  <el-button type="success" :loading="decisionForm.saving" @click="submitDecision('approved')">✓ 评审通过</el-button>
                  <el-button type="warning" :loading="decisionForm.saving" @click="submitDecision('changes_requested')">✎ 需修改</el-button>
                  <el-button type="info" plain :loading="decisionForm.saving" @click="submitDecision('rejected')">✕ 驳回</el-button>
                </div>
              </div>

              <!-- 具体用例内容（可点任意区块或步骤发起精准定位评论） -->
              <div :class="['tg-section-block', { targeted: commentTarget.field === 'title' }]">
                <div class="tg-section-head">
                  <span>用例名称</span>
                  <el-button v-if="!reviewClosed" link type="primary" size="small" @click="setCommentTarget('title', null, '用例名称')">＋ 针对名称评论</el-button>
                </div>
                <div style="font-size:14px;color:#0f172a">{{ currentItem.title }}</div>
              </div>

              <div :class="['tg-section-block', { targeted: commentTarget.field === 'precondition' }]">
                <div class="tg-section-head">
                  <span>前置条件</span>
                  <el-button v-if="!reviewClosed" link type="primary" size="small" @click="setCommentTarget('precondition', null, '前置条件')">＋ 针对前置条件评论</el-button>
                </div>
                <div style="font-size:13px;color:#334155;white-space:pre-wrap">{{ currentItem.precondition || '（未填写前置条件）' }}</div>
              </div>

              <div class="tg-section-block">
                <div class="tg-section-head">
                  <span>操作步骤与预期结果<template v-if="!reviewClosed">（点击右侧按钮可定位到具体步骤评论）</template></span>
                </div>
                <table class="tg-steps-table">
                  <thead>
                    <tr><th width="44">#</th><th>操作步骤</th><th>预期结果</th><th v-if="!reviewClosed" width="144">精准评论</th></tr>
                  </thead>
                  <tbody v-for="(st, idx) in currentItem.steps" :key="st.step_id || idx">
                    <tr :class="{ 'has-comment': stepHasComment(idx) }">
                      <td><b>{{ idx + 1 }}</b></td>
                      <td style="white-space:pre-wrap">{{ st.step || '—' }}</td>
                      <td style="white-space:pre-wrap">{{ st.expected || '—' }}</td>
                      <td v-if="!reviewClosed">
                        <el-button link type="primary" size="small" @click="setCommentTarget('step', idx, '步骤 #' + (idx + 1) + ' · 操作步骤')">评步骤</el-button>
                        <el-button link type="primary" size="small" @click="setCommentTarget('expected', idx, '步骤 #' + (idx + 1) + ' · 预期结果')">评预期</el-button>
                      </td>
                    </tr>
                    <tr v-if="st.attachment_ids?.length">
                      <td :colspan="reviewClosed ? 3 : 4">
                        <span class="tg-sub">步骤 {{ idx + 1 }} 附件</span>
                        <case-step-files :step="st" :files="currentItem.attachments || []" :token="token" readonly />
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <!-- 发表评论区 -->
              <div v-if="!reviewClosed" class="tg-section-block" style="background:#f8fafc">
                <div class="tg-section-head">
                  <span>
                    发表评审意见 · 当前定位：<el-tag size="small" type="primary">{{ commentTarget.label }}</el-tag>
                    <el-button v-if="commentTarget.field!=='general'" link size="small" @click="setCommentTarget('general', null, '整条用例')">切换为整条用例</el-button>
                  </span>
                </div>
                <div style="display:flex;gap:8px;align-items:flex-end">
                  <el-input v-model="commentDraft" type="textarea" :rows="2"
                            :placeholder="'针对「' + commentTarget.label + '」提出具体评审意见或修改建议…'" />
                  <el-button type="primary" :loading="postingComment" @click="submitComment">发表评论</el-button>
                </div>
              </div>

              <!-- 评论列表、多级回复与修改跟踪闭环 -->
              <div style="display:flex;flex-direction:column;gap:10px">
                <strong style="font-size:14px;color:#0f172a">评论与修改跟踪记录（{{ currentItem.comments.length }}）</strong>
                <article v-for="cm in currentItem.comments" :key="cm.id" :class="['tg-thread', 'is-' + cm.resolution]">
                  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                    <b>{{ cm.author_label }}</b>
                    <el-tag size="small" effect="plain">{{ cm.target_label }}</el-tag>
                    <el-tag size="small" :type="cm.resolution==='verified' ? 'success' : cm.resolution==='fixed' ? 'primary' : cm.resolution==='open' ? 'warning' : 'info'">
                      {{ cm.resolution_label }}<template v-if="cm.resolved_revision"> (R{{ cm.resolved_revision }})</template>
                    </el-tag>
                    <span class="tg-sub">{{ fmtTime(cm.created_at) }}</span>
                    <div class="spacer"></div>
                    <template v-if="!reviewClosed">
                      <el-button v-if="cm.resolution==='open'" size="small" link type="primary" @click="changeResolution(cm, 'fixed')">标记已修改</el-button>
                      <el-button v-if="cm.resolution==='open' || cm.resolution==='fixed'" size="small" link type="success" @click="changeResolution(cm, 'verified')">确认已解决</el-button>
                      <el-button v-if="cm.resolution==='open'" size="small" link @click="changeResolution(cm, 'wontfix')">无需修改</el-button>
                      <el-button v-if="cm.resolution!=='open'" size="small" link type="warning" @click="changeResolution(cm, 'open')">重开待修改</el-button>
                      <el-button size="small" link type="primary" @click="replyBox.parentId = replyBox.parentId === cm.id ? null : cm.id; replyBox.text = ''">回复</el-button>
                    </template>
                  </div>

                  <blockquote v-if="cm.target_snapshot" class="tg-quote">原文快照：{{ cm.target_snapshot }}</blockquote>
                  <div style="font-size:13.5px;color:#1e293b;white-space:pre-wrap">{{ cm.content }}</div>

                  <div v-if="cm.replies?.length" class="tg-replies">
                    <div v-for="rep in cm.replies" :key="rep.id" class="tg-reply">
                      <b>{{ rep.author_label }}</b> <span class="tg-sub">{{ fmtTime(rep.created_at) }}</span>：
                      <span style="white-space:pre-wrap">{{ rep.content }}</span>
                    </div>
                  </div>

                  <div v-if="!reviewClosed && replyBox.parentId === cm.id" style="display:flex;gap:8px;margin-left:16px">
                    <el-input v-model="replyBox.text" size="small" placeholder="输入回复说明（例如：已在 R2 补充该异常分支）…"
                              @keydown.enter="submitReply(cm.id)" />
                    <el-button size="small" type="primary" :loading="replyBox.saving" @click="submitReply(cm.id)">发送回复</el-button>
                  </div>
                </article>
                <p v-if="!currentItem.comments.length" class="tg-sub">暂无评论意见<template v-if="!reviewClosed">，可点击上方字段或步骤添加评论，或直接给出评审结论</template>。</p>
              </div>
            </section>
          </div>
        </template>

        <!-- ==================== 视图 2：长期未使用与关联需求变更自动复核（代保络-2） ==================== -->
        <template v-else>
          <div class="tg-card" style="display:flex;flex-direction:column;gap:12px">
            <div class="tg-toolbar">
              <strong style="font-size:13.5px;color:#1e293b">自动识别条件：</strong>
              <span class="tg-sub">超期未执行阈值</span>
              <el-input-number v-model="staleFilters.inactive_days" size="small" :min="7" :max="730" :step="30" style="width:116px" @change="loadStaleCases(1)" />
              <span class="tg-sub">天 · 窗口内最低执行频次</span>
              <el-input-number v-model="staleFilters.min_executions" size="small" :min="0" :max="20" style="width:104px" @change="loadStaleCases(1)" />
              <span class="tg-sub">次 · 联动禅道需求状态</span>
              <el-switch v-model="staleFilters.check_requirements" @change="loadStaleCases(1)" />
              <el-checkbox v-model="staleFilters.mine" @change="loadStaleCases(1)">仅看我维护的用例</el-checkbox>
              <div class="spacer"></div>
              <el-select v-model="staleFilters.module_id" size="small" clearable filterable placeholder="按目录筛选" style="width:190px" @change="loadStaleCases(1)">
                <el-option v-for="m in flatModules" :key="m.id" :value="m.id" :label="m.path" />
              </el-select>
              <el-input v-model="staleFilters.q" size="small" clearable placeholder="搜标题或需求ID" style="width:180px"
                        @keydown.enter="loadStaleCases(1)" @clear="loadStaleCases(1)" />
              <el-button size="small" type="primary" plain :loading="staleLoading" @click="loadStaleCases(1)">重新检测</el-button>
            </div>

            <div class="tg-toolbar">
              <button v-for="chip in [
                { k: '', l: '全部待复核 ' + staleData.summary.total_stale },
                { k: 'req_cancelled', l: '关联需求已取消/不做 ' + staleData.summary.req_cancelled, danger: true },
                { k: 'req_changing', l: '关联需求变更中 ' + staleData.summary.req_changing },
                { k: 'req_closed_unexecuted', l: '需求已关闭未执行 ' + staleData.summary.req_closed_unexecuted },
                { k: 'never_executed', l: '超期从未执行 ' + staleData.summary.never_executed },
                { k: 'long_unexecuted', l: '长期未执行 ' + staleData.summary.long_unexecuted },
                { k: 'low_frequency', l: '近期低频执行 ' + staleData.summary.low_frequency },
              ]" :key="chip.k" type="button"
                 :class="['tg-pill', { active: staleFilters.reason_filter === chip.k, danger: chip.danger }]"
                 @click="staleFilters.reason_filter = chip.k; loadStaleCases(1)">
                {{ chip.l }}
              </button>
            </div>

            <div v-if="selectedStale.length" class="tg-batch-bar">
              <strong>已选 {{ selectedStale.length }} 条待复核用例：</strong>
              <el-button size="small" type="success" @click="acknowledgeCases(selectedStale.map(r => r.case_id), 'keep')">✓ 确认仍有效（完成复核）</el-button>
              <el-button size="small" type="primary" plain @click="sendStaleToReview(selectedStale.map(r => r.case_id))">转入在线评审…</el-button>
              <el-button size="small" type="danger" plain @click="acknowledgeCases(selectedStale.map(r => r.case_id), 'deprecate')">批量标记废弃</el-button>
            </div>

            <el-table border :data="staleData.items" v-loading="staleLoading" @selection-change="s => selectedStale = s"
                      empty-text="太棒了！当前阈值下没有积压的过期、长期未执行或关联已取消需求的用例">
              <el-table-column type="selection" width="42" />
              <el-table-column prop="case_id" label="ID" width="72">
                <template #default="{row}"><b>#{{ row.case_id }}</b></template>
              </el-table-column>
              <el-table-column label="用例名称 / 模块目录" min-width="240">
                <template #default="{row}">
                  <el-link type="primary" @click="$emit('open-case', row.case_id)">{{ row.title }}</el-link>
                  <div class="tg-sub" style="font-size:12px">{{ row.module_path || '未归类' }}</div>
                </template>
              </el-table-column>
              <el-table-column label="触发自动复核原因" min-width="220">
                <template #default="{row}">
                  <div style="display:flex;flex-wrap:wrap;gap:4px">
                    <el-tag v-for="(r, i) in row.reasons" :key="i" size="small"
                            :type="r.severity === 'danger' ? 'danger' : r.severity === 'warning' ? 'warning' : 'info'">
                      {{ r.label }}
                    </el-tag>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="最后执行时间 / 执行频率" width="195">
                <template #default="{row}">
                  <div>{{ row.last_executed_at ? fmtTime(row.last_executed_at) : '从未执行' }}</div>
                  <div class="tg-sub" style="font-size:12px">累计 {{ row.execution_count }} 次 · 近窗口 {{ row.recent_execution_count }} 次</div>
                </template>
              </el-table-column>
              <el-table-column label="关联禅道需求状态" min-width="190">
                <template #default="{row}">
                  <template v-if="row.linked_requirements?.length">
                    <div v-for="ur in row.linked_requirements" :key="ur.external" style="font-size:12px">
                      <b>#{{ ur.external }}</b> {{ ur.title }}
                      <el-tag size="small" :type="ur.closed_reason ? 'danger' : ur.status === 'changing' ? 'warning' : 'info'" style="margin-left:4px">
                        {{ ur.closed_reason || ur.status }}
                      </el-tag>
                    </div>
                  </template>
                  <span v-else class="tg-sub">{{ row.requirement_ids || '未关联需求' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="190" fixed="right">
                <template #default="{row}">
                  <el-button link type="success" size="small" @click="acknowledgeCases([row.case_id], 'keep')">确认有效</el-button>
                  <el-button link type="primary" size="small" @click="sendStaleToReview([row.case_id])">转评审</el-button>
                  <el-button link type="danger" size="small" @click="acknowledgeCases([row.case_id], 'deprecate')">废弃</el-button>
                </template>
              </el-table-column>
            </el-table>

            <el-pagination v-if="staleData.total > staleFilters.size" layout="total, prev, pager, next"
                           :total="staleData.total" :page-size="staleFilters.size" :current-page="staleFilters.page"
                           @current-change="p => loadStaleCases(p)" />
          </div>
        </template>

        <!-- ==================== 发起在线评审弹窗 ==================== -->
        <el-dialog v-model="createModal.open" title="发起用例在线评审" width="min(94vw, 740px)" append-to-body>
          <el-form label-width="100px" @submit.prevent="submitCreateReview">
            <el-form-item label="评审主题" required>
              <el-input v-model="createModal.title" maxlength="256" placeholder="如：次卡转赠与渠道分销新增用例评审" />
            </el-form-item>
            <el-row :gutter="12">
              <el-col :span="14">
                <el-form-item label="指定评审人" required>
                  <el-select v-model="createModal.reviewers" multiple filterable placeholder="选择一位或多位评审人" style="width:100%">
                    <el-option v-for="u in users" :key="u.username" :value="u.username" :label="(u.display_name || u.username) + ' (' + u.username + ')'" />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :span="10">
                <el-form-item label="截止日期">
                  <el-input v-model="createModal.due_date" placeholder="可选 YYYY-MM-DD" />
                </el-form-item>
              </el-col>
            </el-row>
            <el-form-item label="评审说明">
              <el-input v-model="createModal.description" type="textarea" :rows="2" placeholder="重点关注的业务规则、边界场景或评审背景" />
            </el-form-item>

            <el-form-item label="送审用例" required>
              <div v-if="createModal.presetIds.length" style="width:100%">
                <el-tag type="primary">已选定 {{ createModal.presetIds.length }} 条用例：#{{ createModal.presetIds.slice(0, 15).join(', #') }}{{ createModal.presetIds.length > 15 ? '…' : '' }}</el-tag>
                <el-button link size="small" style="margin-left:8px" @click="createModal.presetIds=[];searchCreateCandidates()">重新检索选择</el-button>
              </div>
              <div v-else style="width:100%">
                <div class="tg-toolbar" style="margin-bottom:8px">
                  <el-select v-model="createModal.module_id" size="small" clearable filterable placeholder="按目录过滤" style="width:190px" @change="searchCreateCandidates">
                    <el-option v-for="m in flatModules" :key="m.id" :value="m.id" :label="m.path" />
                  </el-select>
                  <el-input v-model="createModal.kw" size="small" clearable placeholder="搜索用例标题" style="width:190px"
                            @keydown.enter="searchCreateCandidates" @clear="searchCreateCandidates" />
                  <el-button size="small" @click="searchCreateCandidates" :loading="createModal.searching">检索</el-button>
                  <el-input v-model="createModal.idText" size="small" clearable placeholder="或填ID，如 10, 12" style="width:160px" />
                </div>
                <el-table border size="small" max-height="260" :data="createModal.candidates" v-loading="createModal.searching"
                          @selection-change="rows => createModal.pickedIds = rows.map(r => r.id)">
                  <el-table-column type="selection" width="40" />
                  <el-table-column prop="id" label="ID" width="68" />
                  <el-table-column prop="title" label="用例名称" min-width="210" show-overflow-tooltip />
                  <el-table-column prop="module_path" label="目录" width="170" show-overflow-tooltip />
                </el-table>
              </div>
            </el-form-item>
          </el-form>
          <template #footer>
            <el-button @click="createModal.open=false">取消</el-button>
            <el-button type="primary" :loading="createModal.saving" @click="submitCreateReview">确认发起评审</el-button>
          </template>
        </el-dialog>
      </div>
    `,
  };
})();
