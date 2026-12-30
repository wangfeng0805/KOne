// Only the server determines the visible employees and the current account.
// Keep worker identity separate from the browser's temporary conversation tabs.
function workerStatus(worker) {
  if (worker.running.some(t=>t.reclaiming)) return '待回收';
  if (worker.running.some(t=>t.borrowed)) return '借用中';
  if (worker.temporary) return worker.running.length ? '处理中' : worker.queued.length ? '待续办' : '已回收';
  return worker.running.length ? '忙碌' : worker.queued.length ? '待接单' : '空闲';
}
const WorkerCards = {
  props:{entries:Array, selected:Object, saving:Boolean, temporary:Boolean},
  emits:['select'],
  setup(){ return {workerStatus}; },
  template:`
      <div class="wr-members" role="group" :aria-label="temporary?'按临时员工查看':'按数字员工查看'">
        <button type="button" v-for="w in entries" :key="w.id" :disabled="saving"
                :aria-label="'查看'+w.name" :aria-pressed="w.id===(selected.id || '')"
                :title="w.name+' · 今日接单 '+w.assigned+' 项，已完成 '+w.completed.length+' 项，待办 '+w.tasks.length+' 项'"
                @click="$emit('select', w.id)">
          <span><strong>{{w.name}}</strong>
            <small v-if="w.id" class="wr-state"
                   :class="{working:w.running.length,waiting:(!w.running.length && w.queued.length) || w.running.some(t=>t.reclaiming),
                            released:w.temporary && !w.running.length && !w.queued.length}">
              {{workerStatus(w)}}
            </small>
            <small v-else>常驻 {{entries.length-1}} 人</small>
          </span>
          <span>接单 {{w.assigned}} · 待办 {{w.tasks.length}}</span>
        </button>
      </div>
`
};

const WorkerRoster = {
  components:{WorkerCards},
  props: {api:Function, role:String, team:Object, selected:Object},
  emits: ['select','changed'],
  setup(props,{emit}) {
    const {computed, ref, nextTick} = Vue;
    const editing = ref(null), input = ref(null), saving = ref(false), error = ref('');
    const residents = computed(() => [{...props.team, id:'', name:'全部'}, ...props.team.workers.filter(w=>!w.temporary)]);
    const temporary = computed(() => props.team.workers.filter(w=>w.temporary));
    const working = computed(() => temporary.value.filter(w=>w.running.length).length);
    const showTemporary = computed(() => !!props.selected.temporary || temporary.value.some(w=>w.running.length || w.queued.length));
    const capacity = computed(() => props.team.capacity);
    const limit = computed(() => {
      const c = capacity.value;
      return c && Math.min(c.global_limit, c.borrowing_enabled ? c.burst_limit : c.user_limit);
    });
    function select(id) {
      editing.value=null;
      emit('select', id);
    }
    function edit(worker) {
      if (worker?.temporary) return;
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
    return {residents,temporary,working,showTemporary,capacity,limit,select,editing,input,saving,error,edit,save};
  },
  template: `
    <div class="wr-roster">
      <worker-cards :entries="residents" :selected="selected" :saving="saving" @select="select"/>
      <details v-if="temporary.length" class="wr-elastic" :open="showTemporary">
        <summary>
          <strong>临时员工</strong> {{temporary.length}} 人 · {{working}} 人处理中
          <span>按需启用，本轮结束后回收，保留任务和历史</span>
        </summary>
        <worker-cards temporary :entries="temporary" :selected="selected" :saving="saving" @select="select"/>
      </details>
      <div class="wr-roster-tools">
        <span><b v-if="selected.id">{{selected.name}} · </b>今日接单 {{selected.assigned}} 项 · 已完成 {{selected.completed.length}} 项</span>
        <div v-if="capacity" class="wr-capacity"
             :title="'各角色和本人操作共享额度。基础并发 '+capacity.user_limit+'，弹性上限 '+capacity.burst_limit+'，全局上限 '+capacity.global_limit+'。其他账号有任务时，借用的名额会在本轮完成后逐步归还。'">
          <span>账号并发 <b>{{capacity.running}} / {{limit}}</b></span>
          <span v-if="capacity.borrowed">借用 {{capacity.borrowed}}</span>
          <span v-if="capacity.reclaiming" class="wr-reclaim">待回收 {{capacity.reclaiming}}</span>
          <span v-if="!capacity.borrowing_enabled">借用已关闭</span>
          <span v-else-if="!capacity.borrowed && limit>capacity.user_limit">基础 {{capacity.user_limit}} · 可自动借用</span>
          <span v-else-if="limit<=capacity.user_limit">暂无额外额度</span>
        </div>
        <template v-if="!editing">
          <el-button v-if="selected.id && !selected.temporary" link type="primary" @click="edit(selected)">重命名</el-button>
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

const PendingList = {
  props:{rows:Array,busy:Boolean,label:String},
  emits:['open'],
  setup(props) {
    const open = Vue.ref(false), selected = Vue.ref('');
    const sources = {patrol:'巡检决策',review:'用例评审',job:'需求分析',delivery:'研发管理',
      collaboration:'任务协作',recheck:'变更复核',support:'意见反馈',missed_review:'小卡补派',plan:'测试计划',
      execution:'测试执行',governance:'用例复核'};
    const source = row => sources[row.kind==='inbox'?row.item.kind:row.kind] || '其他';
    const counts = Vue.computed(()=>{
      const result = new Map();
      for(const row of props.rows) result.set(source(row),(result.get(source(row))||0)+1);
      return result;
    });
    Vue.watch(counts, value=>{
      if(!value.has(selected.value) || value.size<2) selected.value='';
      if(props.rows.length<=3) open.value=false;
    });
    const visible = Vue.computed(()=>!open.value ? props.rows.slice(0,3) :
      selected.value ? props.rows.filter(row=>source(row)===selected.value) : props.rows);
    return {open,selected,visible,counts};
  },
  template:`
    <div v-if="open && counts.size>1" class="nw-filters" role="group" aria-label="按待办来源筛选">
      <button type="button" :aria-pressed="!selected" @click="selected=''">全部 {{rows.length}}</button>
      <button type="button" v-for="[name,count] in counts" :key="name" :aria-pressed="selected===name"
              @click="selected=name">{{name}} {{count}}</button>
    </div>
    <ul class="nw-list" :aria-label="label">
      <li v-for="row in visible" :key="row.key">
        <button type="button" :disabled="busy" @click="$emit('open',row)">
          <span><strong :title="row.title">{{row.title}}</strong><small :title="row.summary">{{row.summary}}</small></span>
          <b>{{row.action}} →</b>
        </button>
        <button v-if="row.item.flow_id && row.item.kind!=='collaboration'" type="button" class="nw-flow"
                :disabled="busy" :aria-label="'查看协作 · '+row.title"
                @click="$emit('open',{kind:'inbox',item:{...row.item,kind:'collaboration'}})">看协作</button>
      </li>
    </ul>
    <div v-if="rows.length>3" class="nw-foot">
      <button class="nw-link" type="button" :aria-expanded="open" @click="open=!open;selected=''">
        {{open?'收起待办':'查看全部待办（'+rows.length+'）'}}
      </button>
    </div>`
};

window.WorkReport = {
  components:{WorkerRoster, PendingList, PlatformPanel:window.PlatformPanel, PatrolInbox:window.PatrolInbox},
  props: {api: Function, user: Object, libraryId:{type:Number,default:1}, busy: Boolean, todoOnly:Boolean, inboxOpened:Boolean, patrolOnly: Boolean, simple:Boolean, activeJobId:[String,Number], version: Number, personalVersion:Number, productVersion: Number, liveTasks:Array},
  emits: ['assistant', 'resume', 'retry-read', 'roster', 'worker-changed', 'patrol-update', 'patrol', 'review','inbox-open'],
  setup(props,{emit}) {
    const {ref, computed, watch, onMounted, onUnmounted} = Vue;
    const report = ref(null), loading = ref(false), error = ref(false);
    const section = ref('personal'), productOpen = ref(false);
    // One inbox entry per assigned review, separate from the count of draft cases awaiting approval.
    const reviewRows = computed(() => (report.value?.case_reviews || []).map(item => {
      const {pending,total,modified,open_comments} = item.counts;
      const parts = [item.status_label, '待审 '+pending+'/'+total];
      if (modified) parts.push('待复审 '+modified);
      if (open_comments) parts.push('待确认意见 '+open_comments);
      return {key:'review-'+item.id,kind:'review',item,title:'评审单 #'+item.id+' '+item.title,
        summary:parts.join(' · '),action:'去评审'};
    }));
    const assignedRows = computed(() => (report.value?.inbox || []).map(item => ({
      key:'inbox-'+item.key,kind:'inbox',item,title:item.title,summary:item.summary,action:item.action
    })));
    const standaloneRows = computed(()=>[...reviewRows.value,...assignedRows.value]);
    // The report supplies separate QA data for each section and one authorized product assistant.
    const selectedRole = Vue.reactive({personal:'kasiqa', delegated:'delegated'});
    const sections = computed(() => [
      {key:'personal', name:'本人工作', qaKey:'kasiqa'},
      {key:'delegated', name:'数字人管理', qaKey:'delegated'}
    ].map(({key,name,qaKey}) => {
      const roles = [{key:qaKey, name:'测试'}, {key:'product', name:'产品'}]
        .filter(role => report.value?.[role.key]);
      const count = (report.value?.[qaKey]?.tasks?.length || 0) + (key==='personal' ? reviewRows.value.length : 0);
      return {key, name, roles, count};
    }).filter(tab => tab.roles.length));
    const current = computed(() => sections.value.find(tab => tab.key===section.value));
    const active = computed(() => selectedRole[section.value]);
    const digitalProduct = computed(() => section.value==='delegated' && active.value==='product');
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
      .filter(w => !w.temporary && w.id !== handoff.item?.worker_id));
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
    const temporaryIds = computed(()=>new Set((report.value?.delegated?.workers || []).filter(w=>w.temporary).map(w=>w.id)));
    function taskOwner(item) {
      if (active.value!=='delegated') return '';
      if (item.worker_name) return item.worker_name + (temporaryIds.value.has(item.worker_id) ? ' · 临时' : '');
      return report.value?.delegated?.workers?.length && item.status!=='queued' ? '历史未分配' : '';
    }
    function taskSummary(task) {
      if (task.status === 'interrupted') return '已中断，可继续处理';
      if (task.retry_read) return '读取失败，重新读取';
      if (task.status === 'tasks') return '确认关联资料';
      if (task.status === 'failed') return '处理失败，待重试';
      const items = [];
      if (task.status==='decision' || task.status==='coverage') items.push('待决策');
      if (task.self_review) {
        const check=task.self_review;
        if (check.status==='attention') {
          if (check.acknowledged) items.push('自检问题已核对');
          else if (check.group_count) items.push('自检待核对 '+check.group_count+' 组（'+check.issue_count+' 条提示）');
          else items.push('自检有 '+check.issue_count+' 项需核对');
        }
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
      if (item.reclaiming) parts.push('待回收');
      else if (item.borrowed) parts.push('借用中');
      const seconds=queued?item.wait_seconds:item.run_seconds;
      if (Number.isFinite(seconds)) parts.push((queued?'已等待 ':'已运行 ')+elapsed(Math.floor(seconds)));
      if (queued) parts.push(item.reason || (item.worker_id?'等待该员工接单':'等待自动分配'));
      else parts.push(phases[item.status] || '处理中');
      return parts.join(' · ');
    }
    const expanded = ref(false), allOpen = ref(false), showAllProgress=ref(false);
    const now=ref(Date.now());
    // 即时问答随当前页面的连接更新。持久任务由工作概览轮询，按任务编号去重。
    watch(()=>!!props.liveTasks?.length, (active,previous,cleanup)=>{
      if(!active)return;
      now.value=Date.now();
      const clock=setInterval(()=>{now.value=Date.now()},1000);
      cleanup(()=>clearInterval(clock));
    },{immediate:true});
    const progress=computed(()=>{
      const rows=[], seen=new Set();
      if(props.simple && !expanded.value){
        for(const group of ['queued','running']){
          const waiting=group==='queued';
          for(const team of [report.value?.kasiqa,report.value?.delegated]){
            for(const item of team?.[group] || []){
              if(seen.has(item.id))continue;
              seen.add(item.id);
              const owner=team===report.value?.kasiqa?'本人':item.worker_name || (waiting?'自动分配':'小卡');
              rows.push({key:'job-'+item.id,item,owner,waiting,detail:progressText(item,waiting)});
            }
          }
        }
      }
      for(const item of props.liveTasks || []){
        if(item.jobId && seen.has(item.jobId))continue;
        const time=elapsed(Math.max(0,Math.floor((now.value-item.since)/1000)));
        rows.push({key:'assistant-'+item.assistant,item,waiting:item.waiting,
          detail:(item.waiting?'已等待 ':'已运行 ')+time+' · '+item.label});
      }
      rows.sort((a,b)=>Number(b.waiting)-Number(a.waiting));
      return {rows,queued:rows.filter(r=>r.waiting).length};
    });
    // Only resolve the remembered id against jobs that are visible in the current report.
    const nextWork = computed(() => {
      const data = report.value || {};
      const last = props.activeJobId || window.AssistMemory?.get('lastWorkJob','');
      const mine = data.kasiqa, team = data.delegated;
      const jobs = [mine,team].flatMap(group =>
        [group?.tasks, group?.completed].flatMap(items => items || []));
      const previous = last && jobs.find(item => String(item.id) === String(last));
      const pending = [], seen = new Set(previous ? [String(previous.id)] : []);
      const addJob = (item,owner) => {
        if (!item || seen.has(String(item.id))) return;
        seen.add(String(item.id));
        const detail = item.retry_read && item.status !== 'interrupted' ? '读取失败' : taskSummary(item);
        pending.push({key:'job-'+item.id,kind:'job',item,title:item.title,summary:owner+' · '+detail,
          action:item.retry_read?'重新读取':'去处理'});
      };
      // Interleave queues so a large job backlog can't bury an assigned review or delivery decision.
      const patrol = data.patrol || [], reviews = reviewRows.value, personal = mine?.tasks || [], delegated = team?.tasks || [];
      const assigned = assignedRows.value;
      for (let i=0; i<Math.max(patrol.length,reviews.length,personal.length,delegated.length,assigned.length); i++) {
        const item = patrol[i];
        if (item) pending.push({key:'patrol-'+item.key,kind:'patrol',item,title:item.title,
          summary:(item.project_name || '巡检')+' · '+item.reason,action:'去决策'});
        if (reviews[i]) pending.push(reviews[i]);
        if (assigned[i]) pending.push(assigned[i]);
        addJob(personal[i],'本人');
        addJob(delegated[i],delegated[i]?.worker_name || '小卡');
      }
      return {previous,pending};
    });
    function openJob(item) {
      emit(item.retry_read?'retry-read':'resume',item.id,item.worker_id || '');
    }
    function openPending(row) {
      if (row.kind==='inbox') return emit('inbox-open',row.item);
      if (row.kind==='review') return emit('review',row.item.id);
      if (row.kind==='patrol') return emit('patrol',row.item);
      openJob(row.item);
    }
    let request = 0, timer, disposed = false, retries = 0;
    async function refresh(poll=false) {
      if (disposed) return;
      clearTimeout(timer);
      const seq = ++request;
      loading.value = !poll;
      error.value = false;
      try {
        const scope = props.libraryId===1 ? '' : '?library_id='+encodeURIComponent(props.libraryId);
        const data = await props.api('/api/platform/work-report'+scope, {cache:'no-store',quiet:poll});
        if (seq !== request) return;
        retries=0;
        report.value = data;
        emit('patrol-update',data.patrol || []);
        const workers=data.delegated?.workers || [];
        emit('roster', workers.map(w=>({id:w.id,name:w.name,number:w.number,status:workerStatus(w),temporary:!!w.temporary})));
        if (!workers.some(w=>w.id===selectedId.value)) selectedId.value='';
        for (const tab of sections.value) {
          if (!tab.roles.some(role=>role.key===selectedRole[tab.key]))
            selectedRole[tab.key] = tab.roles[0].key;
        }
        if (!current.value) section.value = sections.value[0]?.key || 'personal';
        if (!data.product) productOpen.value = false;
      } catch {
        if (seq === request) {
          retries=Math.min(retries+1,5);
          error.value = true;
          report.value = null;
          emit('patrol-update',[]);
        }
      } finally {
        if (seq === request) {
          loading.value = false;
          // Delivery decisions can arrive while no conversation or QA job is active.
          const team = report.value?.delegated;
          const mine = report.value?.kasiqa;
          const progressing = mine?.running?.length || mine?.queued?.length ||
            team?.running?.length || team?.queued?.length || team?.capacity?.running;
          const delay = retries ? Math.min(60000,4000*2**(retries-1)) : progressing ? 4000 : 60000;
          if (!document.hidden) timer = setTimeout(() => refresh(true), delay);
        }
      }
    }
    const onVisible = () => { if (document.hidden) clearTimeout(timer); else refresh(); };
    watch(() => props.libraryId, () => {report.value=null;allOpen.value=false;refresh();});
    watch(() => props.version, () => {section.value='delegated';selectedRole.delegated='delegated';selectedId.value='';refresh();});
    watch(() => props.personalVersion, () => {section.value='personal';selectedRole.personal='kasiqa';selectedId.value='';refresh();});
    watch(() => props.productVersion, () => {section.value='personal';selectedRole.personal='product';refresh();});
    watch(() => props.inboxOpened, (open,previous) => { if(previous && !open) refresh(); });
    watch(() => props.todoOnly, () => refresh());
    onMounted(() => {
      refresh();
      document.addEventListener('visibilitychange', onVisible);
    });
    onUnmounted(() => {
      disposed = true;
      request++;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisible);
    });
    return {report, assignedRows, standaloneRows, expanded, allOpen, progress, showAllProgress, nextWork, openJob, reviewRows, openPending, sections, section, current, selectedRole, active, digitalProduct, productOpen, selectedId, rosterChanged, qa, groups, loading, error, refresh, taskOwner, taskSummary, progressText, phases,
      handoff, candidates, workerStatus, chooseOwner, saveOwner};
  },
  template: `
  <template v-if="todoOnly || patrolOnly">
    <div v-if="error" class="wr-note" role="alert">待办加载失败，<button type="button" class="nw-link" @click="refresh()">刷新重试</button></div>
    <section v-else-if="standaloneRows.length" class="work-report" aria-label="指派与审核">
      <header class="wr-heading">
        <strong>指派与审核（{{standaloneRows.length}}）</strong>
        <el-button link type="primary" :loading="loading" @click="refresh()">刷新</el-button>
      </header>
      <pending-list label="指派与审核" :rows="standaloneRows" :busy="busy" @open="openPending"/>
    </section>
    <template v-if="!todoOnly">
    <patrol-inbox :items="simple && !allOpen ? report?.patrol?.slice(0,3) : report?.patrol" :busy="busy" @patrol="$emit('patrol',$event)"/>
    <button type="button" v-if="simple && report?.patrol?.length>3" class="nw-link" :aria-expanded="allOpen"
            @click="allOpen=!allOpen">{{allOpen?'收起':'查看全部巡检待办（'+report.patrol.length+'）'}}</button>
    </template>
  </template>
  <section v-else-if="sections.length || assignedRows.length || report?.patrol?.length || liveTasks?.length || loading || error" class="work-report" aria-label="今日工作概览" :aria-busy="loading">
    <header class="wr-heading">
      <strong>{{simple && !expanded ? '今天需要你处理' : '今日工作概览'}}</strong>
      <el-button link type="primary" :loading="loading" @click="refresh()">刷新</el-button>
      <button v-if="simple && report" class="nw-link" type="button" :aria-expanded="expanded"
              @click="expanded=!expanded">{{expanded?'收起工作概览':'展开工作概览'}}</button>
    </header>
    <section v-if="progress.rows.length" class="nw-progress" aria-label="任务进度">
      <div class="nw-count" aria-live="polite">
        <strong>任务进度</strong>
        <span>进行中 {{progress.rows.length-progress.queued}}</span>
        <span v-if="progress.queued">排队中 {{progress.queued}}</span>
      </div>
      <button type="button" v-for="row in (showAllProgress ? progress.rows : progress.rows.slice(0,4))"
              :key="row.key" :disabled="busy || handoff.saving"
              @click="row.item.assistant ? $emit('assistant',row.item.assistant) : openJob(row.item)">
        <span class="nw-state" :class="{waiting:row.waiting}">{{row.waiting?'排队中':'进行中'}}</span>
        <span class="nw-task"><b :title="row.item.title">{{row.item.title}}</b><small v-if="row.owner">{{row.owner}}</small></span>
        <span class="nw-detail">{{row.detail}}</span><span aria-hidden="true">→</span>
      </button>
      <button type="button" v-if="progress.rows.length>4" class="nw-link" :aria-expanded="showAllProgress"
              @click="showAllProgress=!showAllProgress">{{showAllProgress?'收起进度':'查看全部进度（'+progress.rows.length+'）'}}</button>
    </section>
    <template v-if="simple && !expanded && report">
      <button v-if="nextWork.previous" class="nw-continue" type="button" :disabled="busy || handoff.saving"
              @click="openJob(nextWork.previous)">
        <b>继续上次</b><strong :title="nextWork.previous.title">{{nextWork.previous.title}}</strong><span aria-hidden="true">→</span>
      </button>
      <pending-list v-if="nextWork.pending.length" label="优先待办" :rows="nextWork.pending"
                    :busy="busy || handoff.saving" @open="openPending"/>
      <div v-else-if="!nextWork.previous && !progress.rows.length" class="wr-note">暂无待处理事项</div>
    </template>
    <template v-else>
    <patrol-inbox :items="report?.patrol" :busy="busy || handoff.saving" @patrol="$emit('patrol',$event)"/>
    <details v-if="assignedRows.length" class="wr-tasks" open>
      <summary>指派与审核（{{assignedRows.length}}）</summary>
      <pending-list label="指派与审核" :rows="assignedRows" :busy="busy || handoff.saving" @open="openPending"/>
    </details>
    <div v-if="error" class="wr-note" role="alert">暂时无法获取工作概览，请刷新重试。</div>
    <div v-else-if="!report" class="wr-note">正在获取工作概览…</div>
    <template v-else-if="current">
      <div class="wr-people" v-if="sections.length>1" role="group" aria-label="查看工作概览">
        <button v-for="tab in sections" type="button" :key="tab.key" :aria-pressed="section===tab.key" @click="section=tab.key">
          {{tab.name}}<small v-if="tab.count" aria-hidden="true">{{tab.count}}</small>
        </button>
      </div>
      <div v-else class="wr-person">{{current.name}}</div>
      <div v-if="current.roles.length>1" class="wr-roles" role="group" :aria-label="current.name+'角色'">
        <button type="button" v-for="role in current.roles" :key="role.key" :aria-pressed="active===role.key"
                @click="selectedRole[section]=role.key">{{role.name}}</button>
      </div>
      <span v-else class="wr-roles">{{current.roles[0].name}}</span>
      <div v-if="digitalProduct" class="wr-product">
        <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round">
          <path d="M12 5C9 3 5 3 2 4v15c3-1 7-1 10 1 3-2 7-2 10-1V4c-3-1-7-1-10 1v15"/>
        </svg>
        <div>
          <strong>产品知识助手</strong><el-tag size="small" type="success">只读</el-tag>
          <p>查询已授权的产品规则，支持追问和核对文档原文。</p>
        </div>
        <el-button type="primary" aria-haspopup="dialog" @click="productOpen=true">打开产品问答</el-button>
      </div>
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
      <div v-if="!digitalProduct" class="wr-grid">
        <div class="wr-group" v-for="group in groups" :key="group.title">
          <strong>{{group.title}}</strong>
          <dl><div v-for="[label,count,unit] in group.values" :key="label">
            <dt>{{label}}</dt><dd :class="{attention:group.title==='当前待办' && count>0}">{{count}}<small>{{unit}}</small></dd>
          </div></dl>
        </div>
      </div>
      <template v-if="qa">
        <details v-if="active==='kasiqa' && reviewRows.length" class="wr-tasks" open>
          <summary>指派给我的评审单（{{reviewRows.length}}）</summary>
          <button v-for="row in reviewRows" :key="row.key" type="button" class="wr-open"
                  :disabled="busy || handoff.saving" @click="openPending(row)">
            <span><strong>{{row.title}}</strong><small>{{row.summary}}</small></span>
            <span>{{row.action}} →</span>
          </button>
        </details>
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
        <div v-else-if="active==='delegated' || !reviewRows.length" class="wr-note">{{active==='delegated'?'小卡暂无需要你处理的事项':'暂无待处理任务'}}</div>
        <details v-if="qa.completed?.length" class="wr-tasks">
          <summary>今日已完成（{{qa.completed.length}}）</summary>
          <button v-for="item in qa.completed" :key="item.id" class="wr-open" :disabled="busy" @click="$emit('resume',item.id,qa.id)">
            <span><b v-if="taskOwner(item)" class="wr-owner">{{taskOwner(item)}}</b><strong>{{item.title}}</strong></span><span>查看结果　→</span>
          </button>
        </details>
      </template>
    </template>
    </template>
    <el-dialog v-if="report?.product" v-model="productOpen" append-to-body align-center class="wr-product-dialog"
               title="产品知识问答" width="min(96vw,1120px)" @closed="refresh(true)">
      <platform-panel :api="api" :user="user" :embedded="true"></platform-panel>
    </el-dialog>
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
      <small v-if="!candidates.length">暂无其他常驻小卡，请先添加员工。</small>
      <small v-else>仅可转给常驻小卡。保留对话和分析进度，下次由所选小卡接手。</small>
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
