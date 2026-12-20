// Isolate monitoring and its refresh timer to the active admin tab.
const SchedulerPanel = {
  props:['api','agents'],
  setup(props) {
    const {ref,computed,onMounted,onBeforeUnmount} = Vue;
    const endpoint='/api/platform/scheduler';
    const fields=[
      {key:'global_limit',label:'全局并发上限',unit:'个',max:32},
      {key:'user_limit',label:'单账号并发上限',unit:'个',max:32},
      {key:'queue_limit',label:'单账号排队上限',unit:'项',max:500},
      {key:'aging_minutes',label:'优先级提升间隔',unit:'分钟',max:120},
    ];
    const stages={question:'测试问答',reading:'读取需求',analysis:'需求分析',generating:'生成用例',reviewing:'用例自检'};
    const priorities=['交互续办','常规委派','批量或低优先级','后台任务'];
    const snapshot=ref(null), updated=ref(''), loading=ref(false), refreshError=ref('');
    const form=ref(null), saving=ref(false), conflict=ref(false), saveError=ref('');
    const filter=ref('all'), actor=ref('');
    const tasks=computed(()=>(snapshot.value?.tasks || []).filter(t=>
      (!actor.value || actor.value===t.actor) && (filter.value==='all'||filter.value===t.status)));
    const config=computed(()=>snapshot.value?.config);
    const summary=computed(()=>snapshot.value?.summary);
    const valid=(v,max)=>Number.isInteger(v) && v>=1 && v<=max;
    const canSave=computed(()=>form.value && !saving.value && !conflict.value &&
      fields.every(f=>valid(form.value[f.key],f.max)) && fields.some(f=>form.value[f.key]!==config.value[f.key]));
    function duration(seconds) {
      if(seconds>0 && seconds<1) return '不足1秒';
      const s=Math.round(seconds);
      if(s>=3600) return Math.floor(s/3600)+'小时'+Math.floor(s%3600/60)+'分';
      return (s>=60?Math.floor(s/60)+'分':'')+(s%60)+'秒';
    }
    function edit(open) {
      form.value=open?{...config.value}:null;
      conflict.value=false; saveError.value='';
    }
    function display(data) {
      snapshot.value=data;
      if(actor.value && !data.users.some(u=>u.actor===actor.value)) actor.value='';
      updated.value=new Date().toLocaleTimeString('zh-CN',{hour12:false});
      refreshError.value='';
    }
    // Invalidate older GETs before a write, so a slow poll cannot undo a successful save.
    let ticket=0, timer;
    function lostAccess(error) {
      if(error.status!==403) return false;
      clearInterval(timer); timer=null;
      snapshot.value=null; updated.value=''; actor.value='';
      edit(false);
      refreshError.value='当前账号没有查看调度数据的权限。';
      return true;
    }
    async function refresh(reset=false) {
      if(saving.value || loading.value) return;
      const request=++ticket;
      loading.value=true;
      try {
        const data=await props.api(endpoint,{quiet:true});
        if(ticket!==request) return;
        display(data);
        if(!timer) timer=setInterval(poll,5000);
        if(reset && form.value) edit(true);
        else if(form.value && data.config.revision!==form.value.revision) conflict.value=true;
      } catch(e) {
        if(ticket===request && !lostAccess(e)) refreshError.value='获取调度数据失败，请重试。'+(snapshot.value?'当前显示上次成功刷新的数据。':'');
      } finally { if(ticket===request) loading.value=false; }
    }
    async function save() {
      if(!canSave.value) return;
      const request=++ticket;
      saving.value=true; loading.value=false; saveError.value='';
      try {
        const data=await props.api(endpoint,{method:'PUT',json:{...form.value},quiet:true});
        if(ticket!==request) return;
        display(data); edit(false);
        ElementPlus.ElMessage.success('调度配置已生效');
      } catch(e) {
        if(ticket!==request || lostAccess(e)) return;
        if(e.status===409) conflict.value=true;
        else saveError.value='保存失败，请检查配置后重试。';
      } finally { saving.value=false; }
    }
    function poll() { if(!document.hidden) refresh(); }
    onMounted(()=>{
      refresh();
      timer=setInterval(poll,5000);
    });
    onBeforeUnmount(()=>{clearInterval(timer);ticket++;});
    return {fields,stages,priorities,snapshot,updated,loading,refreshError,form,saving,conflict,saveError,
      filter,actor,tasks,config,summary,valid,canSave,duration,edit,refresh,save};
  },
  template:`
    <div class="ap-scheduler">
      <div class="aps-row aps-heading">
        <h1>数字员工调度</h1>
        <small v-if="updated">{{updated}} 更新 · 每 5 秒刷新</small>
        <el-button :disabled="loading || saving" @click="refresh()">刷新数据</el-button>
        <el-button v-if="snapshot && !form" type="primary" @click="edit(true)">调度配置</el-button>
      </div>
      <p v-if="refreshError" role="alert">{{refreshError}}</p>
      <p v-if="!snapshot && loading">正在读取资源占用…</p>
      <template v-if="snapshot">
        <section class="aps-metrics">
          <div>全局并发<strong>{{summary.running}} <span>/ {{config.global_limit}}</span></strong>
            <small class="aps-wait" v-if="summary.running>config.global_limit">已降限，等待运行中的任务释放资源</small>
            <small v-else>空闲 {{summary.available}} · 活跃账号 {{summary.active_users}}</small></div>
          <div>排队任务<strong :class="{'aps-wait':summary.queued}">{{summary.queued}}</strong>
            <small>{{summary.queued?'最长等待 '+duration(summary.max_wait_seconds):'暂无等待'}}</small></div>
          <div>平均等待<strong>{{summary.finished_today?duration(summary.avg_wait_seconds):'—'}}</strong>
            <small>今日已结束 {{summary.finished_today}} 轮</small></div>
          <div>平均处理耗时<strong>{{summary.finished_today?duration(summary.avg_run_seconds):'—'}}</strong>
            <small>按今日已结束轮次统计</small></div>
        </section>
        <form v-if="form" class="aps-config" @submit.prevent="save">
          <h2>调度配置</h2>
          <div class="aps-fields">
            <label v-for="f in fields" :key="f.key">{{f.label}}<small>1–{{f.max}} {{f.unit}}</small>
              <input type="number" :aria-label="f.label" required min="1" :max="f.max" :disabled="saving"
                :aria-invalid="!valid(form[f.key],f.max)" v-model.number="form[f.key]">
            </label>
          </div>
          <p>保存后生效。调低上限不会中断运行中的任务，也不会清空队列。每个账号默认 5 名小卡，提高并发上限不会自动新增员工。</p>
          <div v-if="conflict" class="aps-row" role="alert">其他管理员已修改配置，请刷新配置后重新编辑。刷新会放弃当前修改。
            <el-button size="small" :disabled="loading" @click="refresh(true)">刷新配置</el-button>
          </div>
          <div v-else-if="saveError" role="alert">{{saveError}}</div>
          <div class="aps-row aps-actions">
            <el-button :disabled="saving" @click="edit(false)">取消</el-button>
            <el-button native-type="submit" type="primary" :loading="saving" :disabled="!canSave">保存配置</el-button>
          </div>
        </form>
        <p class="aps-note">优先为运行任务少的账号分配空闲资源。测试问答、个人生成和数字员工共用额度。单账号最多并发 {{config.user_limit}} 个、排队 {{config.queue_limit}} 项，等待每满 {{config.aging_minutes}} 分钟优先级提升一级。</p>
        <article>
          <div class="aps-row aps-bar">
            <h2>账号占用</h2>
            <small>仅显示运行或排队中的账号</small>
          </div>
          <div class="aps-scroll aps-users" v-if="snapshot.users.length">
            <table aria-label="账号占用">
              <thead><tr><th>账号</th><th>运行中 / 上限</th><th>排队中</th><th>最长等待</th></tr></thead>
              <tbody>
                <tr v-for="u in snapshot.users" :key="u.actor">
                  <td data-label="账号">{{u.display_name}} <small v-if="u.display_name!==u.actor">{{u.actor}}</small></td>
                  <td data-label="运行中 / 上限"><progress aria-hidden="true" :value="u.running" :max="config.user_limit"></progress>{{u.running}} / {{config.user_limit}}</td>
                  <td data-label="排队中">{{u.queued}}</td>
                  <td data-label="最长等待">{{u.queued?duration(u.max_wait_seconds):'—'}}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="aps-empty" v-else>当前没有账号占用资源或排队。</div>
        </article>
        <article>
          <div class="aps-row aps-bar">
            <h2>任务明细</h2>
            <select aria-label="筛选账号" v-model="actor">
              <option value="">全部账号</option>
              <option v-for="u in snapshot.users" :key="u.actor" :value="u.actor">{{u.display_name}} · {{u.actor}}</option>
            </select>
            <div class="aps-tabs">
              <button v-for="(name,key) in {all:'全部任务',running:'运行中',queued:'排队中'}"
                :key="key" :aria-pressed="filter===key" @click="filter=key">{{name}}</button>
            </div>
          </div>
          <div class="aps-scroll aps-task-scroll" v-if="tasks.length">
            <table class="aps-tasks" aria-label="任务明细">
              <thead><tr><th>状态 / 编号</th><th>账号 / 数字员工</th><th>角色 / 阶段</th><th>优先级</th><th>等待</th><th>已运行</th><th>排队原因</th></tr></thead>
              <tbody>
                <tr v-for="t in tasks" :key="t.id+':'+t.status">
                  <td data-label="状态 / 编号"><span class="aps-state" :class="t.status">{{t.status==='queued'?'排队中':'运行中'}}</span>
                    <small class="aps-sub" :title="t.id">#{{t.id.slice(0,8)}}</small></td>
                  <td data-label="账号 / 数字员工">{{t.display_name}} <small v-if="t.actor!==t.display_name">{{t.actor}}</small><small class="aps-sub">{{t.worker_name || '待分配'}}</small></td>
                  <td data-label="角色 / 阶段">{{agents[t.role]?.name || t.role}}<small class="aps-sub">{{stages[t.stage] || t.stage}}</small></td>
                  <td data-label="优先级"><small v-if="t.priority!==t.effective_priority">P{{t.priority}} → </small><b>P{{t.effective_priority}}</b>
                    <small class="aps-sub">{{priorities[t.priority]}}</small></td>
                  <td data-label="等待">{{duration(t.wait_seconds)}}</td>
                  <td data-label="已运行">{{t.status==='running'?duration(t.run_seconds):'—'}}</td>
                  <td data-label="排队原因">{{t.reason || '—'}}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="aps-empty">{{actor || filter!=='all'?'没有符合筛选条件的任务。':'当前没有运行或排队中的任务。'}}</div>
        </article>
      </template>
    </div>`
};

window.PlatformPanel = {
  components: { RequirementPool: window.RequirementPool, SchedulerPanel },
  props: ['api','user','embedded','requirements','cases','libraryId','jobBusy'], emits:['logs','view-case','home','resume'],
  setup(props) {
    const {ref, reactive, computed, onMounted, nextTick} = Vue;
    const base='/api/platform', cfg=ref(null), tab=ref('metrics');
    const spaces=ref(''), question=ref(''), turns=ref([]), busy=ref(false), history=ref(null);
    const staff=ref(null), stats=ref(null), error=ref(''), query=ref(''), links=ref(null);
    const fields={project:'项目',product:'产品',version:'版本',domain:'业务领域',knowledge_type:'知识类型'};
    const form=reactive({username:'',display_name:'',password:'',jobs:[]});
    const saving=ref(false);
    async function createUser(){
      if(saving.value || !form.jobs.length) return;
      saving.value=true;error.value='';
      try {
        await props.api('/api/users',{method:'POST',json:{...form,username:form.username.trim(),display_name:form.display_name.trim()}});
        Object.assign(form,{username:'',display_name:'',password:'',jobs:[]});
        ElementPlus.ElMessage.success('账号已创建');
        tab.value='staff'; await change('staff');
      }catch(e){error.value=e.message;}finally{saving.value=false;}
    }
    const groups=computed(()=>{
      const menus={};
      if(props.user.role==='admin'){
        menus['组织与权限']={users:'用户管理',staff:'角色管理',newUser:'新建用户',permissions:'权限管理'};
        menus['Agent 管理']={agents:'Agent 列表',scheduler:'数字员工调度',toggle:'Agent 启停',model:'模型配置',prompt:'Prompt 管理',tools:'工具授权'};
      }
      menus['AI 使用分析']={metrics:'调用统计',tokens:'Token 消耗',cost:'成本统计',feedback:'用户反馈',rate:'采纳率'};
      if(props.user.role==='admin') menus['集成管理']={yuque:'语雀',feishu:'飞书',zentao:'禅道',git:'Git',ci:'CI/CD'};
      if(props.user.agents.kasiqa) menus['系统管理']={logs:'操作日志',...(props.user.role==='admin'?{settings:'系统配置',backup:'数据备份'}:{})};
      return menus;
    });
    const titles=computed(()=>Object.assign({},...Object.values(groups.value)));
    const planned={permissions:'细分角色权限与授权范围',toggle:'按环境启用或停用助手',model:'配置各助手的模型和参数',prompt:'管理提示词的版本和发布',tools:'控制助手可用的业务工具',yuque:'统一管理语雀连接。当前文档导入位于企业知识中心。',feishu:'统一管理飞书连接。当前文档导入位于企业知识中心。',zentao:'统一管理禅道连接。当前 Bug 导入位于小卡助手。',git:'关联代码仓库与提交',ci:'关联流水线和发布记录',settings:'统一维护运行参数',backup:'配置备份和恢复策略'};
    const accepted=computed(()=>(stats.value?.feedback.accepted||0)+(stats.value?.feedback.edited||0));
    const decided=computed(()=>accepted.value+(stats.value?.feedback.rejected||0));
    const agentName={product:'产品助手',kasiqa:'小卡'};
    const filters=reactive({});
    const advanced=ref(false), reqTab=ref('pool'), reqInput=ref(null);
    const selectedFilters=computed(()=>Object.keys(fields).filter(k=>filters[k]));
    const options=computed(()=>{
      const active=(cfg.value?.spaces || []).filter(s=>spaces.value==='*'||s.id===spaces.value);
      return Object.fromEntries(Object.keys(fields).map(k=>[k,[...new Set(active.flatMap(s=>s.options[k]))].sort()]));
    });
    async function lookup(code=''){
      reqTab.value='links';
      await nextTick();
      if(code){query.value=code;await find();}
      else reqInput.value?.focus();
    }
    let conversation='', ticket=0;
    function reset(clear=false) {
      ticket++; conversation=''; turns.value=[]; error.value=''; busy.value=false;
      if(clear) Object.keys(fields).forEach(k=>filters[k]='');
    }
    async function reload(){
      cfg.value=await props.api(base);
      const available=cfg.value.spaces;
      spaces.value=available.length>1?'*':available[0]?.id || '';
    }
    onMounted(()=>{if(props.embedded)reload().catch(e=>error.value=e.message);});
    async function show(name='metrics'){
      error.value='';
      tab.value=name;
      await change(name);
    }
    async function change(name){
      error.value='';
      if(name!=='newUser') form.password='';
      try {
        if(['metrics','tokens','cost','feedback','rate'].includes(name)) stats.value=await props.api(base+'/metrics');
        if(['staff','newUser','users'].includes(name)) staff.value=await props.api(base+'/jobs');
      } catch(e){error.value=e.message;}
    }
    async function save(u){
      try{
        await props.api(base+'/jobs',{method:'PUT',json:{user_id:u.id,jobs:u.jobs}});
        ElementPlus.ElMessage.success('角色已更新，成员刷新工作台后可见');
      } catch(e){error.value=e.message;}
    }
    const searching=ref(false), searched=ref('');
    const matches=ref(null), cursor=ref(1);
    const ids=computed(()=>[...new Set((props.cases||[]).flatMap(c=>(c.requirement_ids||'').split(/[,，、;；]+/).map(k=>k.trim().replace(/^#+/,''))).filter(Boolean))].slice(0,8));
    async function fetchPage(n){
      const params=new URLSearchParams({library_id:props.libraryId,requirement_ids:searched.value.replace(/^#/,''),page:n,size:10});
      matches.value=await props.api('/api/cases?'+params);
      cursor.value=n;
    }
    async function more(n){
      if(searching.value) return;
      searching.value=true;error.value='';
      try{await fetchPage(n);}catch(e){error.value=e.message;}finally{searching.value=false;}
    }
    async function find(){
      if(searching.value || !query.value.trim()) return;
      searched.value=query.value.trim();searching.value=true;
      links.value=null;matches.value=null;error.value='';
      try { links.value=(await props.api(base+'/requirements?external='+encodeURIComponent(searched.value))).items; await fetchPage(1); }
      catch(e){error.value=e.message;}
      finally {searching.value=false;}
    }
    async function ask(){
      const q=question.value.trim();
      if(!q || !spaces.value || busy.value) return;
      const id=++ticket;
      busy.value=true; error.value='';
      try{
        const result=await props.api(base+'/product',{method:'POST',
          json:{question:q,space_id:spaces.value,conversation,...filters}});
        if(ticket!==id) return;
        conversation=result.conversation;
        turns.value.push({...result,q});
        question.value='';
        await nextTick();
        history.value?.lastElementChild?.scrollIntoView({block:'start'});
      }catch(e){if(ticket===id) error.value=e.message;}
      finally{if(ticket===id) busy.value=false;}
    }
    return {groups,titles,planned,accepted,decided,cfg,ids,matches,cursor,more,searching,searched,tab,spaces,question,turns,busy,history,staff,stats,error,query,links,
      fields,form,saving,createUser,agentName,filters,advanced,options,selectedFilters,
      reqTab,reqInput,lookup,reset,show,change,save,find,ask};
  },
  template:`
    <section v-if="embedded" class="antank-panel ap-product">
          <div class="ap-toolbar">
            <el-select v-if="cfg?.spaces.length>1" v-model="spaces" aria-label="知识空间" title="切换知识空间将开启新对话" @change="reset(true)">
              <el-option value="*" label="全部知识空间"/>
              <el-option v-for="s in cfg.spaces" :key="s.id" :value="s.id" :label="s.name"/>
            </el-select>
            <small v-else-if="cfg && !spaces">暂无知识空间，请联系管理员</small>
            <small v-else-if="cfg && !selectedFilters.length">全部已授权产品知识</small>
            <span class="ap-selected" v-for="k in selectedFilters" :key="k">{{fields[k]}} · {{filters[k]}}</span>
            <div class="ap-actions">
              <el-button text type="primary" :aria-expanded="advanced" aria-controls="product-scopes"
                @click="advanced=!advanced">{{advanced?'收起筛选':'高级筛选'}}</el-button>
              <el-button v-if="selectedFilters.length" text @click="reset(true)">清空筛选</el-button>
              <el-button @click="reset();question=''">新对话</el-button>
            </div>
          </div>
          <div v-if="advanced" id="product-scopes">
            <div class="ap-scopes">
              <el-select v-for="(label,k) in fields" :key="k" :aria-label="label" v-model="filters[k]"
                :placeholder="label" filterable clearable :value-on-clear="''" @change="reset()">
                <el-option v-for="v in options[k]" :key="v" :value="v" :label="v"/>
              </el-select>
            </div>
            <small>留空不限。选择项目、产品或版本后，同时检索适用的通用资料。更改范围将开启新对话。</small>
          </div>
          <div v-if="!turns.length" class="ap-welcome">
            <strong>想了解哪条产品规则？</strong>
            <p>例如，次卡转赠后可以退款吗？</p>
          </div>
          <section v-show="turns.length" ref="history" class="ap-history" aria-live="polite">
            <article v-for="(t,i) in turns" :key="i">
              <strong>{{t.q}}</strong>
              <div class="ap-answer">{{t.answer}}</div>
              <small v-if="t.mode==='model'">AI 归纳，请核对引用原文</small>
              <small v-if="t.mode==='empty' && user.role==='admin'">可在「企业知识中心 → 管理语雀与飞书文档」检查产品助手授权。</small>
              <details v-for="(s,j) in t.sources" :key="s.id" :open="j===0 && t.mode==='extract'">
                <summary>[{{j+1}}] {{s.title}} · {{[s.project,s.product,s.version].filter(Boolean).join(' / ') || '通用'}} · R{{s.revision}}</summary>
                <a :href="s.url" target="_blank" rel="noreferrer">{{s.location || '查看原文'}} ↗</a>
                <div class="ap-answer">{{s.text}}</div>
              </details>
            </article>
          </section>
          <div class="ap-line">
            <el-input v-model="question" :disabled="busy" size="large" maxlength="1600" aria-label="产品问题" placeholder="输入产品问题，可继续追问" @keydown.enter="$enter($event, ask)"/>
            <el-button type="primary" size="large" @click="ask" :loading="busy" :disabled="!question.trim() || !spaces">提问</el-button>
          </div>
      <p v-if="error" role="alert">{{error}}</p>
    </section>
    <section v-else-if="requirements" class="ks-layout">
      <split-pane name="requirements">
        <nav class="ks-menu" aria-label="需求中心菜单">
          <button aria-label="返回工作台" class="ks-back" @click="$emit('home')">返回工作台</button>
          <strong>需求中心</strong>
          <button :class="{current:reqTab==='pool'}" @click="reqTab='pool'">需求池</button>
          <small>规划中</small><button v-for="t in ['产品与技术设计','缺陷跟踪','发布与验收']" disabled>{{t}}</button>
        </nav>
      </split-pane>
      <main class="ka-page antank-panel">
      <requirement-pool v-if="user.agents.kasiqa || user.agents.project || user.agents.product" :user="user" :api="api" :library-id="libraryId" :busy="jobBusy"
        @view-case="$emit('view-case',$event)" @resume="$emit('resume',$event)"/>
      <div v-else><h1>需求池</h1><p>当前角色无权查看需求池。</p>      </div></main>
    </section>
    <section v-else class="ks-layout">
      <split-pane name="management">
        <nav class="ks-menu" aria-label="平台管理菜单">
          <strong>平台管理</strong>
          <template v-for="(entries,group) in groups" :key="group">
            <small>{{group}}</small>
            <button v-for="(label,key) in entries" :key="key" :aria-label="label" :class="{current:tab===key}" @click="key==='logs'?$emit('logs'):show(key)">{{label}}<em v-if="planned[key]">规划中</em></button>
          </template>
        </nav>
      </split-pane>
      <main class="ka-page antank-panel" :key="tab"><div>
        <p>平台管理　/　{{titles[tab]}}</p>
        <scheduler-panel v-if="user.role==='admin' && tab==='scheduler'" :api="api" :agents="user.agents"/>
        <h1 v-else>{{titles[tab]}}</h1>
        <article v-if="planned[tab]"><b>规划中</b><p>{{planned[tab]}}</p></article>
        <template v-else-if="tab==='agents'">
          <p>当前工作台注册的研发协作角色</p>
          <article v-for="a in Object.entries(user.agents).filter(([k])=>!['customer','operation'].includes(k)).map(([,v])=>v)">
            <b>{{a.name}}</b>　{{a.planned?'规划中':a.readonly?'已启用 · 只读':'已启用'}}
          </article>
        </template>
        <template v-else-if="tab==='users'">
          <p><el-button type="primary" @click="show('newUser')">创建账号</el-button></p>
          <article v-for="u in staff?.users" :key="u.id"><b>{{u.name}} · {{u.username}}</b>　{{u.role==='admin'?'管理员':u.jobs.map(k=>staff.labels[k]).join('、')}}</article>
        </template>
        <template v-else-if="['metrics','tokens','cost','feedback','rate'].includes(tab)">
          <template v-if="stats">
            <p>{{user.role==='admin'?'全团队':'仅本人'}} · 仅统计升级后记录的模型请求，未计价不代表免费。</p>
            <article v-if="tab==='rate'"><strong>{{decided?((accepted/decided)*100).toFixed(1)+'%':'暂无已处理记录'}}</strong><p>直接采纳与修改采纳共 {{accepted}} 条，已处理 {{decided}} 条（含丢弃）。</p></article>
            <p v-if="!Object.keys(stats.agents).length && !['feedback','rate'].includes(tab)">暂无模型调用记录</p>
            <article v-show="!['feedback','rate'].includes(tab)" v-for="(a,k) in stats.agents"  :key="k">
              <strong>{{agentName[k]}} · {{a.calls}} 次调用</strong>
              <p v-if="tab!=='cost'">输入 {{a.input??'—'}} / 输出 {{a.output??'—'}} Token</p><p v-if="tab!=='tokens'">估算费用 {{a.cost==null?'未计价':a.cost.toFixed(6)}}（已计价 {{a.priced}} 次）</p>
            </article>
            <p v-if="['metrics','feedback','rate'].includes(tab)">直接采纳 {{stats.feedback.accepted||0}}　修改采纳 {{stats.feedback.edited||0}}　丢弃 {{stats.feedback.rejected||0}}</p>
            <h4 v-if="tab==='metrics'">最近调用</h4>
            <details v-show="tab==='metrics'" v-for="r in stats.recent"  :key="r.id">
              <summary>{{agentName[r.agent]}} · {{r.task}} · {{r.status}} · {{r.elapsed_ms}} ms</summary>
              <p>{{r.actor}} · {{r.created_at}} · {{r.model}} · {{r.prompt}}</p>
              <p>追踪编号 {{r.trace}} · 引用 {{r.citations.length}} 段</p>
            </details>
          </template>
        </template>
        <template v-if="user.role==='admin' && tab==='staff'">
          <p>一个账号可以拥有多个角色。管理员可查看全部 Agent。更改后，请成员刷新页面。</p>
          <div class="kw-staff" v-for="u in staff?.users" :key="u.id">
            <div><strong>{{u.name}}</strong><br><small>{{u.username}}</small></div>
            <span v-if="u.role==='admin'">管理员 · 全部 Agent</span>
            <template v-else>
              <el-select v-model="u.jobs" multiple :aria-label="u.username+'的角色'">
                <el-option v-for="k in staff.options" :key="k" :value="k" :label="staff.labels[k]"/>
              </el-select>
              <el-button @click="save(u)" :disabled="!u.jobs.length">保存</el-button>
            </template>
          </div>
        </template>
        <template v-if="user.role==='admin' && tab==='newUser'">
          <el-form label-position="top" class="kw-account" @submit.prevent="createUser">
            <el-form-item label="用户名"><el-input v-model="form.username" maxlength="64" placeholder="至少 2 个字符" autocomplete="off"/></el-form-item>
            <el-form-item label="显示名称"><el-input v-model="form.display_name" maxlength="128" placeholder="例如 王小明"/></el-form-item>
            <el-form-item label="初始密码"><el-input v-model="form.password" type="password" autocomplete="new-password" maxlength="256" show-password placeholder="至少 6 个字符"/></el-form-item>
            <el-form-item label="业务角色（可多选）">
              <el-checkbox-group v-model="form.jobs" class="kw-checks">
                <el-checkbox v-for="k in staff?.options" :key="k" :value="k" :label="k" border>{{staff.labels[k]}}</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <p>测试角色可维护共享用例。产品与需求分析角色可查询已授权的产品文档。项目、研发、运维提供流程预览。运营、客服为保留角色，暂无独立工作区。</p>
            <el-button type="primary" native-type="submit" :loading="saving" :disabled="form.username.trim().length<2 || form.password.length<6 || !form.jobs.length">创建账号</el-button>
          </el-form>
        </template>
      
      <p v-if="error" role="alert">{{error}}</p>
    </div></main></section>`
};
