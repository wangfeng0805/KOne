// Only the server determines the visible employees and the current account.
// Keep worker identity separate from the browser's temporary conversation tabs.
function workerStatus(worker) {
  return worker.running.length ? '忙碌' : worker.queued.length ? '待接单' : '空闲';
}
const WorkerRoster = {
  props: {api:Function, role:String, team:Object, selected:Object},
  emits: ['select','changed'],
  setup(props,{emit}) {
    const {computed, ref, nextTick} = Vue;
    const editing = ref(null), input = ref(null), saving = ref(false), error = ref('');
    const entries = computed(() => [{...props.team, id:'', name:'全部'}, ...props.team.workers]);
    function edit(worker) {
      editing.value = {id:worker?.id || '', name:worker?.name || ''};
      error.value = '';
      nextTick(() => input.value?.select());
    }
    async function save() {
      if (saving.value || !editing.value) return;
      const id = editing.value.id, name = editing.value.name.trim();
      if (!name || [...name].length>32) {
        error.value='请输入 1 至 32 个字符';
        return;
      }
      saving.value = true;
      error.value = '';
      try {
        const path = '/api/platform/workers' + (id ? '/' + encodeURIComponent(id) : '');
        const worker = await props.api(path, {method:id?'PATCH':'POST', json:{role:props.role,name}, quiet:true});
        editing.value = null;
        emit('changed', worker.id);
      } catch(e) { error.value = e.message || '保存失败，请稍后重试'; }
      finally { saving.value = false; }
    }
    return {entries,editing,input,saving,error,edit,save,workerStatus};
  },
  template: `
    <div class="wr-roster">
      <div class="wr-members" role="group" aria-label="按数字员工查看">
        <button type="button" v-for="w in entries" :key="w.id" :disabled="saving"
                :aria-label="'查看'+w.name" :aria-pressed="w.id===(selected.id || '')"
                :title="w.name+' · 今日接单 '+w.assigned+' 项，已完成 '+w.completed.length+' 项，待办 '+w.tasks.length+' 项'"
                @click="editing=null; $emit('select', w.id)">
          <span><strong>{{w.name}}</strong>
            <small v-if="w.id" class="wr-state" :class="{working:w.running.length,waiting:!w.running.length && w.queued.length}">
              {{workerStatus(w)}}
            </small>
            <small v-else>{{team.workers.length}} 人</small>
          </span>
          <span>接单 {{w.assigned}} · 待办 {{w.tasks.length}}</span>
        </button>
      </div>
      <div class="wr-roster-tools">
        <span><b v-if="selected.id">{{selected.name}} · </b>今日接单 {{selected.assigned}} 项 · 已完成 {{selected.completed.length}} 项</span>
        <template v-if="!editing">
          <el-button v-if="selected.id" link type="primary" @click="edit(selected)">重命名</el-button>
          <el-button link type="primary" aria-label="添加员工" @click="edit()">＋ 添加员工</el-button>
        </template>
      </div>
      <form v-if="editing" class="wr-roster-form" @submit.prevent="save" @keydown.esc="!saving && (editing=null)">
        <label>{{editing.id?'重命名':'添加员工'}}
          <input ref="input" v-model="editing.name" aria-label="员工名称" :disabled="saving" placeholder="输入员工名称" />
        </label>
        <el-button native-type="submit" type="primary" size="small" :loading="saving">保存</el-button>
        <el-button size="small" :disabled="saving" @click="editing=null">取消</el-button>
        <span v-if="error" role="alert">{{error}}</span>
      </form>
    </div>`
};

window.WorkReport = {
  components:{WorkerRoster},
  props: {api: Function, busy: Boolean, version: Number, productVersion: Number},
  emits: ['resume', 'retry-read', 'roster', 'worker-changed'],
  setup(props,{emit}) {
    const {ref, computed, watch, onMounted, onUnmounted} = Vue;
    const report = ref(null), loading = ref(false), error = ref(false), active = ref('delegated');
    const employees = computed(() => [
      {key:'delegated', name:'测试数字员工 · 小卡'},
      {key:'kasiqa', name:report.value?.delegated ? '我自己测试' : '测试数字员工 · 小卡'},
      {key:'product', name:'产品数字员工'}
    ].filter(item => report.value?.[item.key]));
    const selectedId = ref('');
    const qa = computed(() => {
      if (active.value==='product') return null;
      const team = report.value?.[active.value];
      return team?.workers?.find(w => w.id===selectedId.value) || team;
    });
    function rosterChanged(id) {
      selectedId.value=id;
      refresh();
    }
    const handoff = Vue.reactive({open:false, item:null, workerId:'', saving:false, error:''});
    const candidates = computed(() => (report.value?.delegated?.workers || [])
      .filter(w => w.id !== handoff.item?.worker_id));
    function chooseOwner(item) {
      // Keep the original owner while polling updates the report behind the dialog.
      Object.assign(handoff, {open:true, item, workerId:'', error:''});
    }
    async function saveOwner() {
      const {item, workerId} = handoff;
      if (props.busy || handoff.saving || !candidates.value.some(w => w.id===workerId)) return;
      handoff.saving = true;
      handoff.error = '';
      try {
        const worker = await props.api('/api/jobs/'+encodeURIComponent(item.id)+'/worker', {
          method:'PUT', quiet:true, json:{worker_id:workerId, expected_worker_id:item.worker_id || null}
        });
        handoff.open = false;
        emit('worker-changed', item.id, worker);
        ElementPlus.ElMessage.success((item.worker_id?'已转派给':'已分配给')+worker.worker_name);
        await refresh();
      } catch(e) {
        if (e.status===409 || e.status===404) {
          handoff.open = false;
          ElementPlus.ElMessage.warning(e.message);
          await refresh();
        } else {
          handoff.error = e.status ? e.message : '暂时无法确认分配结果，请刷新待办后重试。';
        }
      } finally { handoff.saving = false; }
    }
    const groups = computed(() => {
      if (active.value === 'product' && report.value?.product) {
        const {model, extract, empty} = report.value.product;
        return [{title:'今日产品问答', values:[['生成回答',model,'次'],['提供原文',extract,'次'],['未匹配资料',empty,'次']]}];
      }
      if (!qa.value) return [];
      const {analyses, generated, reused, conflicts, clarifications, reviews} = qa.value;
      return [
        {title:'今日工作', values:[['新增需求分析',analyses,'项'],['生成用例草稿',generated,'条'],['复用历史用例',reused,'条']]},
        {title:'当前待办', values:[['疑似规则冲突',conflicts,'项'],['待澄清',clarifications,'项'],['待审核用例',reviews,'条']]}
      ];
    });
    function taskOwner(item) {
      if (active.value!=='delegated') return '';
      if (item.worker_name) return item.worker_name;
      return report.value?.delegated?.workers?.length && item.status!=='queued' ? '历史未分配' : '';
    }
    function taskSummary(task) {
      if (task.retry_read) return '读取失败，重新读取';
      if (task.status === 'tasks') return '确认关联资料';
      if (task.status === 'failed') return '处理失败，待重试';
      const items = [];
      if (task.status==='decision' || task.status==='coverage') items.push('待决策');
      if (task.self_review) {
        const check=task.self_review;
        if (check.status==='attention') items.push(check.acknowledged?'自检问题已核对':'自检有 '+check.issue_count+' 项需核对');
        else if (check.status==='unavailable') items.push('仅基础检查');
        else if (check.status==='passed') items.push('自检通过');
      }
      if (task.conflicts) items.push(task.conflicts+' 项疑似冲突');
      if (task.clarifications) items.push(task.clarifications+' 项待澄清');
      if (task.reviews) items.push(task.reviews+' 条待审核');
      return items.join(' · ') || (task.status==='coverage' ? '确认测试范围' : '确认需求');
    }
    const phases = {reading:'正在读取需求', analysis:'正在分析需求', generating:'正在生成草稿', reviewing:'用例自检中'};
    function elapsed(seconds) {
      if (seconds>=3600) return Math.floor(seconds/3600)+' 小时 '+Math.floor(seconds%3600/60)+' 分';
      if (seconds>=60) return Math.floor(seconds/60)+' 分 '+seconds%60+' 秒';
      return seconds+' 秒';
    }
    function progressText(item,queued=false) {
      const parts=[];
      if (Number.isInteger(item.priority)) {
        const promoted=Number.isInteger(item.effective_priority) && item.effective_priority<item.priority;
        parts.push('P'+item.priority+(promoted?' → P'+item.effective_priority:''));
      }
      const seconds=queued?item.wait_seconds:item.run_seconds;
      if (Number.isFinite(seconds)) parts.push((queued?'已等待 ':'已运行 ')+elapsed(Math.floor(seconds)));
      if (queued) parts.push(item.reason || (item.worker_id?'等待该员工接单':'等待自动分配'));
      else parts.push(phases[item.status] || '处理中');
      return parts.join(' · ');
    }
    let request = 0, timer;
    async function refresh(poll=false) {
      clearTimeout(timer);
      const seq = ++request;
      loading.value = !poll;
      error.value = false;
      try {
        const data = await props.api('/api/platform/work-report', {cache:'no-store'});
        if (seq !== request) return;
        report.value = data;
        const workers=data.delegated?.workers || [];
        emit('roster', workers.map(w=>({id:w.id,name:w.name,number:w.number,status:workerStatus(w)})));
        if (!workers.some(w=>w.id===selectedId.value)) selectedId.value='';
        if (!data[active.value]) active.value = employees.value[0]?.key || 'delegated';
        if ((data.delegated?.running?.length || data.delegated?.queued?.length) && !document.hidden)
          timer=setTimeout(() => refresh(true),4000);
      } catch {
        if (seq === request) { error.value = true; report.value = null; }
      } finally {
        if (seq === request) loading.value = false;
      }
    }
    const onVisible = () => { if (document.hidden) clearTimeout(timer); else refresh(); };
    watch(() => props.version, () => {active.value='delegated';selectedId.value='';refresh();});
    watch(() => props.productVersion, () => {active.value='product';refresh();});
    onMounted(() => {
      refresh();
      document.addEventListener('visibilitychange', onVisible);
    });
    onUnmounted(() => {
      request++;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisible);
    });
    return {report, employees, active, selectedId, rosterChanged, qa, groups, loading, error, refresh, taskOwner, taskSummary, progressText, phases,
      handoff, candidates, workerStatus, chooseOwner, saveOwner};
  },
  template: `
  <section v-if="employees.length || loading || error" class="work-report" aria-label="今日工作概览" :aria-busy="loading">
    <header class="wr-heading">
      <strong>今日工作概览</strong>
      <span>{{report?.date}} · 仅本人记录</span>
      <el-button link type="primary" :loading="loading" @click="refresh()">刷新</el-button>
    </header>
    <div v-if="error" class="wr-note" role="alert">暂时无法获取工作概览，请刷新重试。</div>
    <div v-else-if="!report" class="wr-note">正在获取工作概览…</div>
    <template v-else>
      <div class="wr-people" v-if="employees.length>1" role="group" aria-label="查看工作概览">
        <button v-for="item in employees" :key="item.key" :aria-pressed="active===item.key" @click="active=item.key">
          {{item.name}}<small v-if="report[item.key]?.tasks?.length" aria-hidden="true">{{report[item.key].tasks.length}}</small>
        </button>
      </div>
      <div v-else class="wr-person">{{employees[0]?.name}}</div>
      <worker-roster v-if="active==='delegated' && report.delegated?.workers?.length"
          :api="api" role="kasiqa" :team="report.delegated" :selected="qa"
          @select="selectedId=$event" @changed="rosterChanged"></worker-roster>
      <div v-if="qa?.running?.length" class="wr-progress" aria-live="polite">
        <strong>进行中（{{qa.running.length}}）</strong>
        <button v-for="item in qa.running" :key="item.id" :disabled="busy" @click="$emit('resume',item.id,qa.id)">
          <span><b v-if="taskOwner(item)" class="wr-owner">{{taskOwner(item)}}</b>{{item.title}}</span>
          <span>{{progressText(item)}}</span>
        </button>
      </div>
      <div v-if="qa?.queued?.length" class="wr-progress wr-queue" aria-live="polite">
        <strong>排队中（{{qa.queued.length}}）</strong>
        <button v-for="item in qa.queued" :key="item.id" :disabled="busy" @click="$emit('resume',item.id,qa.id)">
          <span><b v-if="taskOwner(item)" class="wr-owner">{{taskOwner(item)}}</b>{{item.title}}</span>
          <span>{{progressText(item,true)}}</span>
        </button>
      </div>
      <div class="wr-grid">
        <div class="wr-group" v-for="group in groups" :key="group.title">
          <strong>{{group.title}}</strong>
          <dl><div v-for="[label,count,unit] in group.values" :key="label">
            <dt>{{label}}</dt><dd :class="{attention:group.title==='当前待办' && count>0}">{{count}}<small>{{unit}}</small></dd>
          </div></dl>
        </div>
      </div>
      <template v-if="qa">
        <details v-if="qa.tasks.length" :key="active" class="wr-tasks" open>
          <summary>{{active==='delegated'?'我的待办':'待处理任务'}}（{{qa.tasks.length}}）</summary>
          <div v-for="item in qa.tasks" :key="item.id" class="wr-task-row">
            <button type="button" class="wr-open" :disabled="busy || handoff.saving" @click="$emit(item.retry_read?'retry-read':'resume',item.id,qa.id)">
              <span><b v-if="taskOwner(item)" class="wr-owner">{{taskOwner(item)}}</b><strong>{{item.title}}</strong><small v-if="item.reason">{{item.reason}}</small></span>
              <span>{{taskSummary(item)}}　→</span>
            </button>
            <button v-if="active==='delegated' && report.delegated?.workers?.length" type="button" class="wr-assign"
                    :disabled="busy || handoff.saving" aria-haspopup="dialog"
                    :aria-label="(item.worker_id?'转派':'分配')+' '+item.title" @click="chooseOwner(item)">
              {{item.worker_id?'转派':'分配'}}
            </button>
          </div>
        </details>
        <div v-else class="wr-note">{{active==='delegated'?'小卡暂无需要你处理的事项':'暂无待处理任务'}}</div>
        <details v-if="qa.completed?.length" class="wr-tasks">
          <summary>今日已完成（{{qa.completed.length}}）</summary>
          <button v-for="item in qa.completed" :key="item.id" class="wr-open" :disabled="busy" @click="$emit('resume',item.id,qa.id)">
            <span><b v-if="taskOwner(item)" class="wr-owner">{{taskOwner(item)}}</b><strong>{{item.title}}</strong></span><span>查看结果　→</span>
          </button>
        </details>
      </template>
    </template>
    <el-dialog v-if="handoff.item" v-model="handoff.open" append-to-body destroy-on-close class="wr-handoff"
               :title="handoff.item.worker_id?'转派任务':'分配任务'" width="min(94vw,520px)" align-center
               :close-on-click-modal="!handoff.saving" :close-on-press-escape="!handoff.saving" :show-close="!handoff.saving">
      <div class="assign-goal">
        <strong>{{handoff.item.title}}</strong>
        <small>{{handoff.item.worker_name || '历史未分配'}} · {{taskSummary(handoff.item)}}</small>
      </div>
      <div class="wr-options" role="radiogroup" aria-label="选择接手的小卡">
        <label v-for="w in candidates" :key="w.id">
          <input type="radio" name="handoff-worker" v-model="handoff.workerId" :value="w.id" :aria-label="w.name" :disabled="handoff.saving" />
          <span><b>{{w.name}}</b><small>{{workerStatus(w)}} · 待办 {{w.tasks.length}} 项</small></span>
        </label>
      </div>
      <small v-if="!candidates.length">暂无其他小卡，请先添加员工。</small>
      <small v-else>保留对话和分析进度，下次由所选小卡接手。</small>
      <div v-if="handoff.error" role="alert">{{handoff.error}}</div>
      <template #footer>
        <el-button :disabled="handoff.saving" @click="handoff.open=false">取消</el-button>
        <el-button type="primary" :disabled="busy || !handoff.workerId" :loading="handoff.saving" @click="saveOwner">
          {{handoff.item.worker_id?'确认转派':'确认分配'}}
        </el-button>
      </template>
    </el-dialog>
  </section>`
};
