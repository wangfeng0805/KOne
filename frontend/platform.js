// Isolate monitoring and its refresh timer to the active admin tab.
const SchedulerPanel = {
  props:['api','agents'],
  setup(props) {
    const {ref,computed,onMounted,onBeforeUnmount} = Vue;
    const endpoint='/api/platform/scheduler';
    const stages={question:'测试问答',reading:'读取需求',analysis:'需求分析',generating:'生成用例',reviewing:'用例自检'};
    const priorities=['交互续办','常规委派','批量或低优先级','后台任务'];
    const snapshot=ref(null), updated=ref(''), loading=ref(false), refreshError=ref('');
    const form=ref(null), saving=ref(false), conflict=ref(false), saveError=ref('');
    const filter=ref('all'), actor=ref('');
    const tasks=computed(()=>(snapshot.value?.tasks || []).filter(t=>
      (!actor.value || actor.value===t.actor) && (filter.value==='all'||filter.value===t.status)));
    const config=computed(()=>snapshot.value?.config);
    const summary=computed(()=>snapshot.value?.summary);
    // Old servers expose a single hard limit. Never invent burst values in their PUTs.
    const elastic=computed(()=>typeof config.value?.borrowing_enabled==='boolean' && Number.isInteger(config.value.burst_limit));
    const fields=computed(()=>[
      {key:'global_limit',label:'全局并发上限',unit:'个',max:32},
      ...(Number.isInteger(config.value?.resident_count)?[{key:'resident_count',label:'每账号常驻小卡',unit:'名',max:32}]:[]),
      {key:'user_limit',label:elastic.value?'单账号基础并发':'单账号并发上限',unit:'个',max:32},
      ...(elastic.value?[{key:'burst_limit',label:'单账号弹性上限',unit:'个',max:32}]:[]),
      {key:'queue_limit',label:'单账号排队上限',unit:'项',max:500},
      {key:'aging_minutes',label:'优先级提升间隔',unit:'分钟',max:120},
    ]);
    const ceiling=computed(()=>Math.min(config.value.global_limit,
      elastic.value && config.value.borrowing_enabled?config.value.burst_limit:config.value.user_limit));
    const valid=(v,max)=>Number.isInteger(v) && v>=1 && v<=max;
    const invalidPair=computed(()=>elastic.value && form.value && valid(form.value.user_limit,32) &&
      valid(form.value.burst_limit,32) && form.value.burst_limit<form.value.user_limit);
    const canSave=computed(()=>form.value && !saving.value && !conflict.value && !invalidPair.value &&
      fields.value.every(f=>valid(form.value[f.key],f.max)) && (fields.value.some(f=>form.value[f.key]!==config.value[f.key]) ||
      (elastic.value && form.value.borrowing_enabled!==config.value.borrowing_enabled)));
    const timeFormat=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',
      hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
    function eventTime(at) {
      const timestamp=Date.parse(at);
      return Number.isFinite(timestamp)?timeFormat.format(timestamp):'—';
    }
    function eventLabel(e) {
      if(e.action==='recover') return '重启回收';
      if(e.action==='borrow') return e.borrowed?'借用':'启用临时员工';
      if(e.action==='return') return e.borrowed?'归还':'回收临时员工';
      return '—';
    }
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
      filter,actor,tasks,config,summary,elastic,ceiling,invalidPair,eventTime,eventLabel,
      valid,canSave,duration,edit,refresh,save};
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
        <section v-if="elastic" class="aps-capacity" aria-label="并发使用情况">
          <div class="aps-meter">
            <span>资源利用率 <b>{{summary.utilization}}%</b></span>
            <div aria-hidden="true">
              <i :style="{flex:summary.base_running}"></i>
              <i :style="{flex:summary.borrowed}"></i>
              <i :style="{flex:summary.available}"></i>
            </div>
          </div>
          <span class="aps-key">基础占用 <b>{{summary.base_running}}</b></span>
          <span class="aps-key aps-borrow">借用中 <b>{{summary.borrowed}}</b></span>
          <span :class="{'aps-reclaim':summary.reclaiming}">待回收 <b>{{summary.reclaiming}}</b></span>
          <span>临时员工 <b>{{summary.temporary_running}}</b></span>
        </section>
        <form v-if="form" class="aps-config" @submit.prevent="save">
          <div class="aps-row">
            <h2>调度配置</h2>
            <label v-if="elastic" class="aps-switch">
              <input type="checkbox" role="switch" v-model="form.borrowing_enabled" :disabled="saving">
              自动借用空闲资源
            </label>
          </div>
          <div class="aps-fields" :class="{'aps-elastic':fields.length===5,'aps-resident':fields.length===6}">
            <label v-for="f in fields" :key="f.key">{{f.label}}<small>1–{{f.max}} {{f.unit}}</small>
              <input type="number" :aria-label="f.label" required min="1" :max="f.max" :disabled="saving"
                :aria-invalid="!valid(form[f.key],f.max) || (f.key==='burst_limit' && invalidPair)" v-model.number="form[f.key]">
            </label>
          </div>
          <div v-if="invalidPair" role="alert">单账号弹性上限不能低于基础并发。弹性上限包含基础额度。</div>
          <p v-if="config.resident_count">常驻人数独立于并发额度。调整只影响系统创建的小卡，手工新增员工不受影响。忙碌的小卡在本轮完成后切换，历史记录保留。</p>
          <p v-if="elastic">借用时按需启用临时员工。弹性上限包含基础额度，实际并发受全局上限约束。关闭借用或调低上限后，运行中的任务会正常完成。</p>
          <p v-else>保存后生效。调低上限不会中断运行中的任务，也不会清空队列。</p>
          <div v-if="conflict" class="aps-row" role="alert">其他管理员已修改配置，请刷新配置后重新编辑。刷新会放弃当前修改。
            <el-button size="small" :disabled="loading" @click="refresh(true)">刷新配置</el-button>
          </div>
          <div v-else-if="saveError" role="alert">{{saveError}}</div>
          <div class="aps-row aps-actions">
            <el-button :disabled="saving" @click="edit(false)">取消</el-button>
            <el-button native-type="submit" type="primary" :loading="saving" :disabled="!canSave">保存配置</el-button>
          </div>
        </form>
        <p class="aps-note">
          <template v-if="elastic">
            <b>{{config.borrowing_enabled?'自动借用已开启':'自动借用已关闭'}}</b> · 每账号<template v-if="config.resident_count">默认常驻小卡 {{config.resident_count}} 名，</template>基础并发 {{config.user_limit}} 个，当前最多 {{ceiling}} 个。
            <template v-if="config.borrowing_enabled">空闲时按需借用，优先分给运行数少的账号。</template>
            <template v-if="summary.reclaiming">任务完成后释放待回收名额。</template>
          </template>
          <template v-else>优先为运行任务少的账号分配空闲资源。每账号最多并发 {{ceiling}} 个。</template>
          测试问答、个人生成和数字员工共享额度。每账号最多排队 {{config.queue_limit}} 项，等待每满 {{config.aging_minutes}} 分钟优先级提升一级。
        </p>
        <article>
          <div class="aps-row aps-bar">
            <h2>账号占用</h2>
            <small>仅显示运行或排队中的账号</small>
          </div>
          <div class="aps-scroll aps-users" v-if="snapshot.users.length">
            <table aria-label="账号占用">
              <thead><tr><th>账号</th><th>运行中 / 上限</th>
                <template v-if="elastic"><th>基础占用</th><th>借用中</th><th>待回收</th><th>临时员工</th></template>
                <th>排队中</th><th>最长等待</th></tr></thead>
              <tbody>
                <tr v-for="u in snapshot.users" :key="u.actor">
                  <td data-label="账号">{{u.display_name}} <small v-if="u.display_name!==u.actor">{{u.actor}}</small></td>
                  <td data-label="运行中 / 上限"><progress aria-hidden="true" :value="u.running" :max="ceiling"></progress>{{u.running}} / {{ceiling}}</td>
                  <template v-if="elastic">
                    <td data-label="基础占用">{{u.base_running}}</td>
                    <td data-label="借用中" :class="{'aps-borrow':u.borrowed}">{{u.borrowed}}</td>
                    <td data-label="待回收" :class="{'aps-reclaim':u.reclaiming}">{{u.reclaiming}}</td>
                    <td data-label="临时员工">{{u.temporary_running}}</td>
                  </template>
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
              <thead><tr><th>状态 / 编号</th><th>账号 / 数字员工</th><th>角色 / 阶段</th><th>优先级</th><th>等待</th><th>已运行</th><th>{{elastic?'额度 / 排队原因':'排队原因'}}</th></tr></thead>
              <tbody>
                <tr v-for="t in tasks" :key="t.id+':'+t.status">
                  <td data-label="状态 / 编号"><span class="aps-state" :class="t.status">{{t.status==='queued'?'排队中':'运行中'}}</span>
                    <small class="aps-sub" :title="t.id">#{{t.id.slice(0,8)}}</small></td>
                  <td data-label="账号 / 数字员工">{{t.display_name}} <small v-if="t.actor!==t.display_name">{{t.actor}}</small><small class="aps-sub">{{t.worker_name || '待分配'}}<span v-if="t.temporary"> · 临时</span></small></td>
                  <td data-label="角色 / 阶段">{{agents[t.role]?.name || t.role}}<small class="aps-sub">{{stages[t.stage] || t.stage}}</small></td>
                  <td data-label="优先级"><small v-if="t.priority!==t.effective_priority">P{{t.priority}} → </small><b>P{{t.effective_priority}}</b>
                    <small class="aps-sub">{{priorities[t.priority]}}</small></td>
                  <td data-label="等待">{{duration(t.wait_seconds)}}</td>
                  <td data-label="已运行">{{t.status==='running'?duration(t.run_seconds):'—'}}</td>
                  <td :data-label="elastic?'额度 / 排队原因':'排队原因'">
                    <template v-if="elastic && t.status==='running'">
                      <span :class="{'aps-borrow':t.borrowed}">{{t.borrowed?'借用中':'基础额度'}}</span>
                      <small class="aps-sub aps-reclaim" v-if="t.reclaiming">待回收</small>
                    </template>
                    <template v-else>{{t.reason || '—'}}</template>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="aps-empty">{{actor || filter!=='all'?'没有符合筛选条件的任务。':'当前没有运行或排队中的任务。'}}</div>
        </article>
        <article v-if="elastic">
          <div class="aps-row aps-bar">
            <h2>资源借用与归还记录</h2>
            <small>最近 50 条 · 北京时间</small>
          </div>
          <div class="aps-scroll aps-events" v-if="snapshot.events?.length">
            <table aria-label="资源借用与归还记录">
              <thead><tr><th>时间</th><th>操作</th><th>账号</th><th>角色</th><th>数字员工</th><th>任务编号</th></tr></thead>
              <tbody>
                <tr v-for="e in snapshot.events" :key="e.job_id+':'+e.at+':'+e.action">
                  <td data-label="时间"><time :datetime="e.at">{{eventTime(e.at)}}</time></td>
                  <td data-label="操作" :class="{'aps-borrow':e.action==='borrow'}">{{eventLabel(e)}}</td>
                  <td data-label="账号">{{e.display_name}} <small v-if="e.actor!==e.display_name">{{e.actor}}</small></td>
                  <td data-label="角色">{{agents[e.role]?.name || e.role}}</td>
                  <td data-label="数字员工">{{e.worker_name || '—'}}<small v-if="e.temporary"> · 临时</small></td>
                  <td data-label="任务编号" :title="e.job_id">#{{e.job_id.slice(0,8)}}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="aps-empty">暂无资源借用与归还记录。</div>
        </article>
      </template>
    </div>`
};

// All four views use the same server-side aggregates, including the current user's scope.
const UsagePanel = {
  props:['api','tab','admin'],
  setup(props) {
    const {ref,computed,onMounted}=Vue;
    const data=ref(null),group=ref('models'),loading=ref(false),updated=ref(''),error=ref('');
    const labels={models:'按模型',scenes:'按场景',agents:'按助手'};
    const providers={local:'本地',deepseek:'云端 · DeepSeek',cloud:'云端',vision:'云端 · 视觉',embed:'云端 · 向量',openai:'云端 · OpenAI',unknown:'来源未知'};
    const agents={kasiqa:'小卡',product:'产品助手',guide:'系统操作指引',platform:'平台'};
    const tasks={chat:'小卡对话',analyze:'需求分析',generate:'用例生成',coverage:'测试点提取',resolve:'规则澄清',
      review:'用例自检',repair:'草稿修复',vision:'附件图片识别',answer:'产品问答',embedding:'向量检索'};
    const prices={free:'本地免费',history_estimate:'历史补估',deepseek_peak:'高峰时段',deepseek_offpeak:'空闲时段',
      openai_standard:'OpenAI 标准估算',openai_long:'OpenAI 长上下文估算',
      configured:'配置费率',legacy:'历史价格',unpriced:'未计价'};
    const modes={hybrid:'混合模式',local:'本地模式',cloud:'云端模式',chatgpt:'ChatGPT 模式'};
    const n=v=>v==null?'—':v.toLocaleString('zh-CN');
    const money=v=>v==null?'未计价':(v>0 && v<.000001?'低于 ¥0.000001':
      '¥'+v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:6}));
    const tokens=({input,output})=>input==null && output==null?null:(input||0)+(output||0);
    const source=r=>providers[r.provider] || r.provider || '来源未知';
    const agent=r=>agents[r.agent] || r.agent;
    const scene=r=>r.prompt==='model-evaluation.v1'?'模型对比评测':
      r.agent==='guide'?(r.task==='image'?'操作指引截图':'操作指引问答'):tasks[r.task] || r.task;
    const timeFormat=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',
      hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
    function time(s){
      if(!s) return '—';
      // Older SQLite timestamps omit the UTC suffix.
      const ms=Date.parse(/(?:[Zz]|[+-]\d\d:\d\d)$/.test(s)?s:s+'Z');
      return Number.isFinite(ms)?timeFormat.format(ms):'—';
    }
    async function refresh(){
      if(loading.value) return;
      error.value='';loading.value=true;
      try{
        const result=await props.api('/api/platform/metrics',{quiet:true});
        data.value=result;
        if(!result[group.value]) group.value='agents';
        updated.value=new Date().toLocaleTimeString('zh-CN',{hour12:false});
      }catch(e){
        if(e.status===403 || e.status===401){
          data.value=null;updated.value='';error.value='没有查看统计数据的权限。';
        }else error.value='获取统计数据失败，请重试。'+(data.value?'当前显示上次刷新的结果。':'');
      }finally{loading.value=false;}
    }
    onMounted(refresh);
    const rows=computed(()=>group.value==='agents'?
      Object.entries(data.value.agents || {}).map(([agent,r])=>({agent,...r})):data.value[group.value]);
    const feedback=computed(()=>data.value?.feedback || {});
    const accepted=computed(()=>(feedback.value.accepted||0)+(feedback.value.edited||0));
    const decided=computed(()=>accepted.value+(feedback.value.rejected||0));
    const cards=computed(()=>{
      const s=data.value.summary;
      if(!s?.calls) return [];
      if(props.tab==='tokens') return [['总 Token',n(tokens(s))],['输入 Token',n(s.input)],
        ['输出 Token',n(s.output)],['缓存命中 Token',n(s.cached_input)]];
      if(props.tab==='cost') return [['已计价费用估算',money(s.cost)],['本地调用费',s.local_calls?'¥0.00':'—'],
        ['历史补估次数',n(s.estimated_history)],['未计价次数',n(s.unpriced)]];
      return [['累计调用',n(s.calls)],['云端调用',n(s.cloud_calls)],['本地调用',n(s.local_calls)],['失败次数',n(s.errors)]];
    });
    return {data,group,loading,updated,error,labels,prices,modes,n,money,tokens,source,agent,scene,time,refresh,rows,cards,
      feedback,accepted,decided};
  },
  template:`
    <section class="ap-usage" :aria-busy="loading">
      <div class="apu-bar">
        <span>{{admin?'全团队':'仅本人'}} · 累计记录 <template v-if="updated">· {{updated}} 更新</template></span>
        <el-button @click="refresh" :loading="loading">刷新</el-button>
      </div>
      <p role="alert" v-if="error">{{error}}</p>
      <template v-if="data">
        <article v-if="tab==='feedback'" class="apu-adoption">
          <h2>用例采纳率</h2>
          <strong>{{decided?((accepted/decided)*100).toFixed(1)+'%':'暂无已处理记录'}}</strong>
          <p>直接采纳与修改采纳共 {{accepted}} 条，已处理 {{decided}} 条（含丢弃）。</p>
          <div>直接采纳 {{feedback.accepted||0}}　修改采纳 {{feedback.edited||0}}　丢弃 {{feedback.rejected||0}}</div>
        </article>
        <article v-else-if="!rows.length" class="apu-empty">暂无模型调用记录</article>
        <template v-else>
          <div class="apu-cards" v-if="cards.length">
            <div v-for="[label,value] in cards" :key="label">{{label}}<strong>{{value}}</strong></div>
          </div>
          <article class="apu-sheet">
            <div class="apu-bar">
              <h2>用量明细 <small v-if="data.summary?.unknown_calls">来源未知 {{n(data.summary.unknown_calls)}} 次</small></h2>
              <div class="apu-toggle" role="group" aria-label="统计维度">
                <template v-for="(name,key) in labels" :key="key">
                  <button v-if="data[key]" type="button" :aria-pressed="group===key" @click="group=key">{{name}}</button>
                </template>
              </div>
            </div>
            <table aria-label="用量明细">
              <thead><tr>
                <th>{{group==='scenes'?'场景 / 模型':group==='agents'?'助手':'模型'}}</th>
                <th v-if="group!=='agents'">来源</th>
                <th>调用次数</th>
                <th v-if="tab==='calls'">失败次数</th>
                <th v-if="tab==='cost'">已计价</th>
                <th v-if="tab==='cost'">未计价</th>
                <th v-if="tab==='tokens'">输入</th>
                <th v-if="tab==='tokens'">缓存命中</th>
                <th v-if="tab==='tokens'">输出</th>
                <th v-if="tab!=='cost'">总 Token</th>
                <th v-if="tab!=='tokens'">估算费用</th>
              </tr></thead>
              <tbody><tr v-for="(r,i) in rows" :key="i">
                <th scope="row">
                  <template v-if="group==='scenes'">{{scene(r)}}<small>{{agent(r)}} · {{r.model}}</small></template>
                  <template v-else>{{group==='agents'?agent(r):r.model}}</template>
                </th>
                <td v-if="group!=='agents'" data-label="来源"><span class="apu-tag" :class="{local:r.provider==='local'}">{{source(r)}}</span></td>
                <td data-label="调用次数">{{n(r.calls)}}</td>
                <td v-if="tab==='calls'" data-label="失败次数" :class="{'apu-warn':r.errors}">{{n(r.errors)}}</td>
                <td v-if="tab==='cost'" data-label="已计价">{{n(r.priced)}}</td>
                <td v-if="tab==='cost'" data-label="未计价" :class="{'apu-warn':r.unpriced}">{{n(r.unpriced??r.calls-r.priced)}}</td>
                <td v-if="tab==='tokens'" data-label="输入">{{n(r.input)}}</td>
                <td v-if="tab==='tokens'" data-label="缓存命中">{{n(r.cached_input)}}</td>
                <td v-if="tab==='tokens'" data-label="输出">{{n(r.output)}}</td>
                <td v-if="tab!=='cost'" data-label="总 Token">{{n(tokens(r))}}</td>
                <td v-if="tab!=='tokens'" data-label="估算费用">
                  <div :class="{'apu-free':r.provider==='local','apu-warn':r.cost==null}">{{money(r.cost)}}
                    <small v-if="r.provider==='local' && r.cost===0">本地免费</small>
                    <small v-else-if="r.estimated_history">含历史补估 {{n(r.estimated_history)}} 次</small>
                    <small v-else-if="r.unpriced && r.priced">已计价 {{n(r.priced)}} 次</small>
                  </div>
                </td>
              </tr></tbody>
            </table>
            <div class="apu-note" v-if="tab==='tokens'">缓存命中已包含在输入中。仅汇总已返回的 Token 数量，缺少数据时显示「—」。</div>
            <div class="apu-note" v-else>
              仅合计已计价的请求。本地推理免 API 费用，云端按人民币估算，实际费用以服务商账单为准。
              OpenAI 按配置汇率折算，未扣除赠送额度。
              <div v-if="tab==='cost'">DeepSeek 预设费率区分高峰与空闲时段，缺少缓存记录时按未命中计算。</div>
              <div v-if="data.summary?.estimated_history">历史请求按当前费率补估，deepseek-chat 默认采用 Flash 费率。</div>
            </div>
          </article>
        </template>
        <div v-if="tab==='calls' && data.feedback" class="apu-feedback">
          用例反馈　直接采纳 {{data.feedback.accepted||0}}　修改采纳 {{data.feedback.edited||0}}　丢弃 {{data.feedback.rejected||0}}
        </div>
        <article v-if="tab!=='feedback' && data.recent?.length" class="apu-sheet">
          <div class="apu-bar"><h2>最近调用</h2><small>最近 {{data.recent.length}} 条 · 北京时间</small></div>
          <details v-for="r in data.recent" :key="r.id">
            <summary>
              <span class="apu-entry">
                <span>{{scene(r)}}<small>{{time(r.created_at)}}</small></span>
                <span>{{r.model}}<small>{{source(r)}}{{modes[r.mode]?' · '+modes[r.mode]:''}}</small></span>
                <span :class="{'apu-warn':r.status!=='ok'}">{{r.status==='ok'?'成功':'失败'}} · {{n(r.elapsed_ms)}} ms</span>
                <span v-if="tab==='tokens'">{{n(tokens({input:r.input_tokens,output:r.output_tokens}))}} Token<small>缓存命中 {{n(r.cached_tokens)}}</small></span>
                <span v-else>{{money(r.cost)}}<small v-if="r.cost!=null">{{prices[r.pricing]}}</small></span>
              </span>
            </summary>
            <div class="apu-extra">
              <div>{{agent(r)}} · {{r.actor}} · {{r.prompt}} · 引用 {{r.citations?.length||0}} 段</div>
              <div>输入 {{n(r.input_tokens)}} Token · 缓存命中 {{n(r.cached_tokens)}} Token · 输出 {{n(r.output_tokens)}} Token</div>
              <div v-if="tab==='tokens'">估算费用 {{money(r.cost)}}<template v-if="r.cost!=null && prices[r.pricing]"> · {{prices[r.pricing]}}</template></div>
              <div>追踪编号 {{r.trace}}</div>
            </div>
          </details>
        </article>
      </template>
    </section>`
};

// Shared by the platform sidebar, direct navigation and the full feature directory.
window.canOpenPool = user=>Boolean(user?.agents?.kasiqa || user?.agents?.project || user?.agents?.product);
window.platformEntries = function(user) {
  if(!user) return [];
  const admin=user.role==='admin', qa=user.agents?.kasiqa;
  const entries=[];
  if(admin) entries.push(
    {id:'model',label:'模型配置',group:'AI 配置与调度',tags:['AI 服务','模型模式','本地模型','云端模型','ChatGPT 模式','个人 AI 模式','推荐搭配','模型对比评测','模型密钥']},
    {id:'scheduler',label:'数字员工调度',group:'AI 配置与调度',tags:['AI 服务','并发','排队','调度配置']},
    {id:'agents',label:'数字员工列表',group:'AI 配置与调度',tags:['AI 服务','Agent 列表','助手','Agent 管理']}
  );
  entries.push(
    {id:'metrics',label:'AI 调用与反馈',group:'AI 观测与安全',tags:['AI 服务','AI 使用分析','模型用量']},
    {id:'calls',label:'调用统计',group:'AI 观测与安全',parent:'metrics',tags:['AI 服务','调用次数','调用记录']},
    {id:'tokens',label:'Token 消耗',group:'AI 观测与安全',parent:'metrics',tags:['AI 服务','用量','缓存命中']},
    {id:'cost',label:'成本统计',group:'AI 观测与安全',parent:'metrics',tags:['AI 服务','费用','计费']},
    {id:'feedback',label:'反馈与采纳率',group:'AI 观测与安全',parent:'metrics',tags:['AI 服务','用户反馈','用例反馈','采纳率']},
    {id:'efficiency',label:'AI 效能评估',group:'AI 观测与安全',tags:['AI 服务','需求中心','周期对比','矩阵样本评测']}
  );
  if(admin) entries.push(
    {id:'traces',label:'AI 执行追踪',group:'AI 观测与安全',tags:['AI 服务','执行记录','追踪编号']},
    {id:'security',label:'AI 安全事件',group:'AI 观测与安全',tags:['安全事件','成员与权限','AI 安全治理','拦截记录']},
    {id:'staff',label:'用户与角色',group:'系统管理',tags:['成员与权限','用户管理','角色管理','账号','岗位']},
    {id:'newUser',label:'新建用户',group:'系统管理',parent:'staff',tags:['成员与权限','创建账号','新增用户']},
    {id:'permissions',label:'文件与导出授权',group:'系统管理',tags:['权限管理','成员与权限','文件授权','下载原件','导出用例']},
    {id:'systemParameters',label:'系统参数配置',group:'系统管理',tags:['系统配置','上传大小限制']},
    {id:'templates',label:'PRD 模板管理',group:'系统管理',tags:['需求模板']},
    {id:'support',label:'意见管理',group:'系统管理',tags:['意见反馈']}
  );
  if(qa && !qa.planned) entries.push({id:'logs',label:'操作日志',group:'系统管理',tags:['明细与恢复','回退']});
  if(admin) entries.push({id:'runtime',label:'系统运行日志',group:'系统管理',tags:['运行记录']});
  return entries;
};

window.PlatformPanel = {
  components: { AiSecurity:window.AiSecurity, TeamInsights:window.TeamInsights, RuntimeLogs:window.RuntimeLogs, ExecutionTrace: window.ExecutionTrace, UsagePanel, RequirementPool: window.RequirementPool, SchedulerPanel, ModelSettings: window.ModelSettings },
  props: ['api','user','embedded','learning','requirements','cases','libraryId','jobBusy','section','initialTab'], emits:['update:section','open-job','open-team','action','view-case','home','resume','knowledge-access'],
  setup(props, {emit}) {
    const {ref, reactive, computed, onMounted, nextTick} = Vue;
    const base='/api/platform', cfg=ref(null), tab=ref(''), menu=ref(null);
    const spaces=ref(''), question=ref(''), turns=ref([]), busy=ref(false), history=ref(null);
    const staff=ref(null), error=ref(''), query=ref(''), links=ref(null);
    const fields={product:'产品',module:'模块',project:'项目',version:'版本',environment:'环境',domain:'业务领域',knowledge_type:'知识类型'};
    const form=reactive({username:'',display_name:'',password:'',jobs:[]});
    const saving=ref(false);
    async function createUser(){
      if(current.value?.id!=='newUser' || saving.value || !form.jobs.length) return;
      saving.value=true;error.value='';
      try {
        await props.api('/api/users',{method:'POST',json:{...form,username:form.username.trim(),display_name:form.display_name.trim()}});
        Object.assign(form,{username:'',display_name:'',password:'',jobs:[]});
        ElementPlus.ElMessage.success('账号已创建');
        if(tab.value==='newUser') await show('staff');
      }catch(e){error.value=e.message;}finally{saving.value=false;}
    }
    const entries=computed(()=>window.platformEntries(props.user));
    const entry=id=>entries.value.find(item=>item.id===id);
    const current=computed(()=>entry(tab.value));
    const activePage=computed(()=>current.value?.parent?entry(current.value.parent):current.value);
    const needsStaff=computed(()=>['staff','permissions'].includes(activePage.value?.id));
    const usageTabs=computed(()=>entries.value.filter(item=>item.parent==='metrics'));
    const groups=computed(()=>{
      const menus={};
      for(const item of entries.value) {
        if(!item.parent) (menus[item.group] ||= []).push(item);
      }
      return menus;
    });
    const filters=reactive({});
    const story=Vue.inject('storyDesk',null);
    const advanced=ref(false), reqInput=ref(null);
    const canPool=computed(()=>window.canOpenPool(props.user));
    const reqTab=computed({
      get:()=>['cockpit','efficiency'].includes(props.section)?props.section:(canPool.value?'pool':'cockpit'),
      set:value=>emit('update:section',value)
    });
    const selectedFilters=computed(()=>Object.keys(fields).filter(k=>filters[k]));
    const options=computed(()=>{
      const active=(cfg.value?.spaces || []).filter(s=>spaces.value==='*'||s.id===spaces.value);
      return Object.fromEntries(Object.keys(fields).map(k=>[k,[...new Set(active.flatMap(s=>s.options[k] || []))].sort()]));
    });
    async function lookup(code=''){
      reqTab.value='links';
      await nextTick();
      if(code){query.value=code;await find();}
      else reqInput.value?.focus();
    }
    const modelMode=Vue.inject('modelMode',ref('hybrid'));
    const saved=ref([]), savedOpen=ref(false), storageError=ref(false);
    const savedKey=computed(()=>props.user?.id!=null && props.embedded
      ? 'kone.product.qa.v1:'+props.user.id+':'+(props.learning?'learn':'product') : '');
    function readSaved(){
      if(!savedKey.value)return [];
      try{
        const rows=JSON.parse(localStorage.getItem(savedKey.value)||'[]');
        return Array.isArray(rows)?rows.filter(r=>typeof r?.q==='string' && typeof r.answer==='string' && Number.isFinite(r.at)).slice(0,30):[];
      }catch{storageError.value=true;return []}
    }
    function writeSaved(rows){
      if(!savedKey.value)return;
      try{
        if(rows.length)localStorage.setItem(savedKey.value,JSON.stringify(rows));
        else localStorage.removeItem(savedKey.value);
        saved.value=rows;
        storageError.value=false;
      }catch{storageError.value=true}
    }
    function toggleSaved(){
      savedOpen.value=!savedOpen.value;
      saved.value=savedOpen.value?readSaved():[];
    }
    function removeSaved(row){
      writeSaved(readSaved().filter(r=>r.at!==row.at || r.q!==row.q));
    }
    function reuse(q){
      question.value=q;
      savedOpen.value=false;
      nextTick(()=>productInput.value?.focus());
    }
    const productInput=ref(null), picker=ref(null), files=ref([]), reading=ref(false);
    const contextText=computed(()=>files.value.map(f=>f.text.trim()).join('\n\n'));
    const ready=computed(()=>!busy.value && !reading.value && spaces.value &&
      (question.value.trim() || files.value.length) && files.value.every(f=>f.text.trim()) && contextText.value.length<=12000);
    function discard(f){
      if(f.url) URL.revokeObjectURL(f.url);
      files.value=files.value.filter(item=>item!==f);
    }
    function clearFiles(){files.value.forEach(discard)}
    Vue.onBeforeUnmount(clearFiles);
    async function attach(list){
      if(reading.value || busy.value || !list?.length)return;
      const batch=Array.from(list), id=ticket;
      error.value='';
      reading.value=true;
      try{
        for(const file of batch){
          if(files.value.length>=5)throw Error('每轮最多添加 5 个附件。');
          if(file.size>10*1024*1024)throw Error(file.name+' 超过 10 MB。');
          const body=new FormData();
          body.append('file',file);
          const data=await props.api('/api/platform/product/attachment?learning='+!!props.learning,{method:'POST',body,quiet:true});
          if(id!==ticket)return;
          files.value.push({name:file.name,text:data.text,length:data.length,
            url:/\.(png|jpe?g|webp)$/i.test(file.name)?URL.createObjectURL(file):''});
        }
      }catch(e){if(id===ticket)error.value=e.message}
      finally{reading.value=false}
    }
    function pasteFiles(e){
      if(e.clipboardData?.files.length){e.preventDefault();attach(e.clipboardData.files)}
    }
    Vue.watch(savedKey,()=>{reset(true);saved.value=[];question.value='';storageError.value=false});
    const conversations=new Map();
    let ticket=0, request;
    Vue.onBeforeUnmount(()=>{ticket++;request?.abort()});
    function reset(clear=false) {
      request?.abort();
      clearFiles();
      savedOpen.value=false;
      ticket++; conversations.clear(); turns.value=[]; error.value=''; busy.value=false;
      if(clear) Object.keys(fields).forEach(k=>filters[k]='');
    }
    async function reload(){
      if(props.learning){spaces.value='*';return;}
      cfg.value=await props.api(base);
      const available=cfg.value.spaces;
      spaces.value=available.length>1?'*':available[0]?.id || '';
    }
    Vue.watch(()=>activePage.value?.id,()=>{
      menu.value?.querySelector('[aria-current="page"]')?.scrollIntoView({block:'nearest',inline:'nearest'});
    },{flush:'post'});
    onMounted(()=>{
      if(props.embedded) reload().catch(e=>error.value=e.message);
      else if(!props.requirements) show(props.initialTab || 'metrics');
    });
    const groupKey=computed(()=>`kasi.mgmtGroups:${props.user?.id||''}`);
    const collapsedGroups=reactive({});
    function loadGroups(){
      Object.keys(collapsedGroups).forEach(k=>delete collapsedGroups[k]);
      try{
        const saved=JSON.parse(localStorage.getItem(groupKey.value)||'{}');
        if(saved && typeof saved==='object') Object.entries(saved).forEach(([k,v])=>{if(v)collapsedGroups[k]=true;});
      }catch{}
    }
    function toggleGroup(group){
      collapsedGroups[group]=!collapsedGroups[group];
      try{localStorage.setItem(groupKey.value,JSON.stringify(collapsedGroups));}catch{}
    }
    loadGroups();
    Vue.watch(groupKey,loadGroups);
    let staffRequest=0;
    async function show(name='metrics'){
      const id=({users:'staff',rate:'feedback',metrics:'calls'})[name] || name;
      const target=entry(id);
      if(!target) return;
      if(target.group && collapsedGroups[target.group]) toggleGroup(target.group);
      if(['systemParameters','templates','support','logs'].includes(id)) return emit('action',id);
      error.value='';
      tab.value=id;
      if(id!=='newUser') form.password='';
      if(!needsStaff.value) return;
      const request=++staffRequest;
      staff.value=null;
      try {
        const result=await props.api(base+'/jobs');
        if(staffRequest===request && current.value?.id===id) staff.value=result;
      } catch(e){if(staffRequest===request && current.value?.id===id) error.value=e.message;}
    }
    async function save(u){
      if(current.value?.id!=='staff' || u.role==='admin' || !u.jobs.length) return;
      try{
        await props.api(base+'/jobs',{method:'PUT',json:{user_id:u.id,jobs:u.jobs}});
        ElementPlus.ElMessage.success('角色已更新，请成员刷新页面');
      } catch(e){error.value=e.message;}
    }
    async function saveTransfer(u){
      if(current.value?.id!=='permissions' || u.saving || u.role==='admin' || !u.jobs.includes('QA')) return;
      u.saving=true;
      error.value='';
      try{
        u.transfer=await props.api(base+'/transfer',{method:'PUT',json:{user_id:u.id,...u.transfer}});
        ElementPlus.ElMessage.success('权限已保存，成员刷新页面后可见');
      }catch(e){
        if(current.value?.id==='permissions') await show('permissions');
        if(current.value?.id==='permissions') error.value=e.message;
      }finally{u.saving=false;}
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
      if(!ready.value)return;
      const q=question.value.trim()||'请根据附件查找相关产品规则并说明适用范围。';
      savedOpen.value=false;
      const id=++ticket, mode=modelMode.value;
      busy.value=true; error.value='';
      const turn=window.ProductAnswer.start(q);
      request=new AbortController();
      turn.attachments=files.value.map(f=>f.name);
      turns.value.push(turn);
      question.value='';
      const scroll=()=>nextTick(()=>{if(id===ticket)history.value?.lastElementChild?.scrollIntoView({block:'start'})});
      scroll();
      try{
        const result=await window.ProductAnswer.ask(props.api,turn,
          {question:q,...(files.value.length?{attachment_text:contextText.value}:{}),space_id:spaces.value,conversation:conversations.get(mode)||'',...filters},request,props.learning);
        if(ticket!==id)return;
        clearFiles();
        conversations.set(mode,result.conversation);
        // 仅保存完成的问答文本，引用原文、会话凭据和处理事件不落盘。
        const answer=String(result.answer||result.text||'');
        writeSaved([{q,answer,at:Date.now()},...readSaved()].slice(0,30));
        scroll();
      }catch(e){
        if(ticket===id){
          if(e.status===404)conversations.delete(mode);
          error.value=e.message;
          question.value=q;
        }
      }finally{if(ticket===id)busy.value=false;}
    }
    return {picker,files,reading,contextText,attach,pasteFiles,discard,ready,saved,savedOpen,storageError,toggleSaved,removeSaved,reuse,productInput,menu,groups,collapsedGroups,toggleGroup,current,activePage,needsStaff,usageTabs,cfg,ids,matches,cursor,more,searching,searched,tab,spaces,question,turns,busy,history,staff,error,query,links,
      fields,form,saving,createUser,saveTransfer,filters,advanced,options,selectedFilters,
      story,canPool,reqTab,reqInput,lookup,reset,show,save,find,ask};
  },
  template:`
    <section v-if="embedded" class="antank-panel ap-product">
          <div class="ap-toolbar">
            <small v-if="learning">员工学习 · 已公开的标准产品知识</small>
            <el-select v-else-if="cfg?.spaces.length>1" v-model="spaces" aria-label="知识空间" title="切换知识空间将开启新对话" @change="reset(true)">
              <el-option value="*" label="全部知识空间"/>
              <el-option v-for="s in cfg.spaces" :key="s.id" :value="s.id" :label="s.name"/>
            </el-select>
            <small v-else-if="cfg && !spaces">暂无知识空间，请联系管理员</small>
            <small v-else-if="cfg && !selectedFilters.length">全部已授权产品知识</small>
            <span class="ap-selected" v-for="k in selectedFilters" :key="k">{{fields[k]}} · {{filters[k]}}</span>
            <div class="ap-actions">
              <el-button v-if="!learning" text type="primary" :aria-expanded="advanced" aria-controls="product-scopes"
                @click="advanced=!advanced">{{advanced?'收起筛选':'高级筛选'}}</el-button>
              <el-button v-if="selectedFilters.length" text @click="reset(true)">清空筛选</el-button>
              <el-button text type="primary" :aria-expanded="savedOpen" @click="toggleSaved">历史对话</el-button>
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
            <small>请选定一个知识空间和产品以匹配已上线规则。未选项目、模块、版本或环境时只匹配对应维度通用的规则。指定环境时仅查已上线规则，普通文档不含环境信息。更改范围将开启新对话。</small>
          </div>
          <small v-if="storageError" role="alert">浏览器存储不可用或已满，历史对话可能未保存。</small>
          <div class="pq-feed">
          <section v-if="savedOpen" class="ap-saved" aria-label="本机历史对话">
            <small>本浏览器保留最近 30 轮问答。点击问题回填，按当前范围重新提问。历史回答可能已过期。</small>
            <p v-if="!saved.length">暂无历史对话</p>
            <article v-for="row in saved" :key="row.at">
              <small>{{new Date(row.at).toLocaleString()}}</small>
              <el-button text type="danger" size="small" @click="removeSaved(row)">删除</el-button>
              <button class="ap-reuse" :disabled="busy" @click="reuse(row.q)">{{row.q}}</button>
              <div>{{row.answer}}</div>
            </article>
          </section>
          <div v-if="!savedOpen && !turns.length" class="ap-welcome">
            <strong>想了解哪条产品规则？</strong>
            <p>例如，次卡转赠后可以退款吗？</p>
          </div>
          <section v-show="!savedOpen && turns.length" ref="history" class="ap-history" aria-live="polite">
            <article v-for="(t,i) in turns" :key="i">
              <strong>{{t.q}}</strong><small v-if="t.attachments?.length">附件 · {{t.attachments.join('、')}}</small>
              <product-answer :turn="t" :api="api"></product-answer>
              <el-button v-if="!busy && t.retryable && i===turns.length-1 && question===t.q" @click="ask()">重新生成</el-button>
              <small v-if="t.mode==='empty' && learning">仅搜索已向员工公开的标准资料，可联系产品负责人核对公开范围。</small>
              <small v-if="t.mode==='empty' && user.role==='admin'">可在「企业知识中心 → 管理语雀与飞书文档」检查产品助手授权。</small>
            </article>
          </section>
          </div>
          <div class="pq-compose" @dragover.prevent @drop.prevent="attach($event.dataTransfer.files)" @paste="pasteFiles">
            <div v-if="files.length" class="pq-files">
              <details v-for="(f,i) in files" :key="i">
                <summary><img v-if="f.url" :src="f.url" alt="预览">{{f.name}} · {{f.text.length}} 字
                  {{f.length>12000?'（仅截取前 12000 字）':''}} · 查看或编辑
                  <el-button text type="danger" :disabled="busy" @click.stop.prevent="discard(f)">移除</el-button>
                </summary>
                <textarea v-model="f.text" :disabled="busy" rows="4" aria-label="附件文字"></textarea>
              </details>
              <small :style="{color:contextText.length>12000?'#b42318':''}">附件文字 {{contextText.length}} / 12000 字 · 仅本轮使用，可能随问题发送到云端模型。{{contextText.length>12000?'请删减后发送。':''}}</small>
            </div>
            <textarea ref="productInput" v-model="question" :disabled="busy" maxlength="1600" rows="3" aria-label="产品问题"
              placeholder="输入产品问题，或粘贴截图、拖入文档…" @keydown.enter="$enter($event, ask)"></textarea>
            <div class="pq-tools">
              <input ref="picker" hidden type="file" multiple accept=".png,.jpg,.jpeg,.webp,.pdf,.docx,.txt,.md" @change="attach($event.target.files);$event.target.value=''">
              <el-button :disabled="busy || reading || files.length>=5" @click="picker.click()">{{reading?'正在提取文字…':'＋ 图片或文档'}}</el-button>
              <small>截图识字 · PDF / DOCX / TXT / MD · 最多 5 份，每份 10 MB</small>
              <span>Shift + Enter 换行</span>
              <el-button type="primary" size="large" @click="ask" :disabled="!ready">{{busy?'处理中':'提问'}}</el-button>
            </div>
          </div>
      <p v-if="error" role="alert">{{error}}</p>
    </section>
    <section v-else-if="requirements" class="ks-layout">
      <split-pane name="requirements">
        <nav class="ks-menu" aria-label="需求中心菜单">
          <button aria-label="返回首页" class="ks-back" @click="$emit('home')">返回首页</button>
          <strong>需求中心</strong>
          <button v-if="canPool" :class="{current:reqTab==='pool'}" :aria-current="reqTab==='pool'?'page':null" @click="reqTab='pool'">需求池</button>
          <template v-if="story?.enabled">
            <small>需求与交付</small>
            <button v-for="(label,key) in {overview:'需求全景',changes:'变更与评审',criteria:'验收依据',checks:'协同复核'}" :key="key" @click="story.show(null,key)">{{label}}</button>
          </template>
          <small>决策与度量</small>
          <button v-for="(label,key) in {cockpit:'研发决策驾驶舱',efficiency:'AI 效能评估'}" :key="key" :class="{current:reqTab===key}" :aria-current="reqTab===key?'page':null" @click="reqTab=key">{{label}}</button>
        </nav>
      </split-pane>
      <main class="ka-page antank-panel">
      <team-insights v-if="['cockpit','efficiency'].includes(reqTab)" :key="reqTab" :mode="reqTab" :api="api" :user="user" :busy="jobBusy"
        @open-team="$emit('open-team',$event)" @open-job="$emit('open-job',$event)"/>
      <requirement-pool v-else-if="canPool" :user="user" :api="api" :library-id="libraryId" :busy="jobBusy"
        @view-case="$emit('view-case',$event)" @resume="$emit('resume',$event)"/>
      </main>
    </section>
    <section v-else class="ks-layout">
      <split-pane name="management">
        <nav ref="menu" class="ks-menu ap-menu" aria-label="平台管理菜单">
          <button aria-label="返回首页" class="ks-back" @click="$emit('home')">返回首页</button>
          <strong>平台管理</strong>
          <div v-for="(entries,group) in groups" :key="group" class="ap-group">
            <button type="button" class="ap-group-toggle" :class="{collapsed:collapsedGroups[group],hasCurrent:collapsedGroups[group] && activePage?.group===group}"
              :aria-expanded="!collapsedGroups[group]" @click="toggleGroup(group)">
              <span class="ap-group-label"><small>{{group}}</small><i v-if="collapsedGroups[group] && activePage?.group===group" class="ap-group-dot" aria-hidden="true"></i></span>
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 6l3.5 3.5L11.5 6"/></svg>
            </button>
            <div v-if="!collapsedGroups[group]" class="ap-group-items">
              <button v-for="item in entries" :key="item.id" :class="{current:activePage?.id===item.id}"
                :aria-current="activePage?.id===item.id?'page':null" @click="show(item.id)">{{item.label}}</button>
            </div>
          </div>
        </nav>
      </split-pane>
      <main class="ka-page antank-panel" :key="activePage?.id"><div v-if="activePage">
        <p>平台管理　/　{{activePage.group}}　/　{{activePage.label}}</p>
        <team-insights v-if="tab==='efficiency'" mode="efficiency" :api="api" :user="user"/>
        <ai-security v-else-if="tab==='security'" :api="api" @open-permissions="show('permissions')" @open-knowledge="$emit('knowledge-access')"/>
        <scheduler-panel v-else-if="tab==='scheduler'" :api="api" :agents="user.agents"/>
        <model-settings v-else-if="tab==='model'" :api="api"/>
        <runtime-logs v-else-if="tab==='runtime'" :api="api"/>
        <execution-trace v-else-if="tab==='traces'" :api="api"/>
        <header v-else class="ap-page-title">
          <h1>{{activePage.id==='metrics'?activePage.label:current.label}}</h1>
          <el-button v-if="tab==='staff'" type="primary" @click="show('newUser')">新建用户</el-button>
          <el-button v-if="tab==='newUser'" @click="show('staff')">返回用户与角色</el-button>
        </header>
        <slot v-if="tab==='model'" name="model"></slot>
        <template v-else-if="tab==='agents'">
          <p>平台已注册的研发协作角色</p>
          <article v-for="a in Object.entries(user.agents).filter(([k])=>!['customer','operation'].includes(k)).map(([,v])=>v)">
            <b>{{a.name}}</b>　{{a.planned?'规划中':a.readonly?'已启用 · 只读':'已启用'}}
          </article>
        </template>
        <template v-else-if="activePage.id==='metrics'">
          <div class="ap-usage-tabs" role="group" :aria-label="activePage.label">
            <button v-for="item in usageTabs" :key="item.id" type="button"
              :aria-pressed="tab===item.id" @click="show(item.id)">{{item.label}}</button>
          </div>
          <usage-panel :key="user.role+tab" :api="api" :tab="tab" :admin="user.role==='admin'"/>
        </template>
        <p v-else-if="needsStaff && !staff" role="status">
          <el-button v-if="error" @click="show(tab)">重新加载</el-button>
          <template v-else>正在读取用户与角色…</template>
        </p>
        <template v-else-if="tab==='permissions'">
          <p>测试成员默认不能下载原件或导出用例。请按工作需要单独授权。移除测试角色将撤销这两项权限。</p>
          <p>「下载原件」允许查看用例附件和归档原图、将归档复制为 PRD 及查看副本配图。「导出用例」包括标准 Excel、搜索结果及客户模板预览与导出。授权不会扩大资料的可见范围。</p>
          <div class="kw-staff" v-for="u in staff?.users" :key="u.id">
            <div><strong>{{u.name}}</strong><br><small>{{u.username}}</small></div>
            <span v-if="u.role==='admin'">管理员 · 已有两项权限</span>
            <span v-else-if="!u.jobs.includes('QA')">请先在「用户与角色」分配测试角色</span>
            <template v-else>
              <div>
                <el-checkbox v-model="u.transfer.download" :disabled="u.saving">下载原件</el-checkbox>
                <el-checkbox v-model="u.transfer.export" :disabled="u.saving">导出用例</el-checkbox>
              </div>
              <el-button @click="saveTransfer(u)" :loading="u.saving">保存权限</el-button>
            </template>
          </div>
        </template>
        <template v-else-if="tab==='staff'">
          <p>一个账号可以拥有多个角色。管理员可查看全部 Agent。未分配角色的成员没有测试权限。移除测试角色会撤销下载与导出授权。更改后，请成员刷新页面。</p>
          <div class="kw-staff" v-for="u in staff?.users" :key="u.id">
            <div><strong>{{u.name}}</strong><br><small>{{u.username}}</small></div>
            <span v-if="u.role==='admin'">管理员 · 全部 Agent</span>
            <template v-else>
              <el-select v-model="u.jobs" multiple placeholder="未分配角色" :aria-label="u.username+'的角色'">
                <el-option v-for="k in staff.options" :key="k" :value="k" :label="staff.labels[k]"/>
              </el-select>
              <el-button @click="save(u)" :disabled="!u.jobs.length">保存</el-button>
            </template>
          </div>
        </template>
        <template v-else-if="tab==='newUser'">
          <el-form label-position="top" class="kw-account" @submit.prevent="createUser">
            <el-form-item label="用户名"><el-input v-model="form.username" maxlength="64" placeholder="至少 2 个字符" autocomplete="off"/></el-form-item>
            <el-form-item label="显示名称"><el-input v-model="form.display_name" maxlength="128" placeholder="例如 王小明"/></el-form-item>
            <el-form-item label="初始密码"><el-input v-model="form.password" type="password" autocomplete="new-password" maxlength="256" show-password placeholder="至少 6 个字符"/></el-form-item>
            <el-form-item label="业务角色（可多选）">
              <el-checkbox-group v-model="form.jobs" class="kw-checks">
                <el-checkbox v-for="k in staff?.options" :key="k" :value="k" :label="k" border>{{staff.labels[k]}}</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <p>请至少选择一个业务角色。测试角色可维护共享用例，产品与需求分析角色可查询已授权的产品文档。研发团队岗位须单独分配。运营、客服暂无独立工作区。</p>
            <el-button type="primary" native-type="submit" :loading="saving" :disabled="form.username.trim().length<2 || form.password.length<6 || !form.jobs.length">创建账号</el-button>
          </el-form>
        </template>
        <p v-if="error" role="alert">{{error}}</p>
      </div>
      <p v-else>当前角色无权查看此页面，请从菜单选择其他功能。</p>
    </main></section>`
};
