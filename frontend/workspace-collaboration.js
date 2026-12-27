// Keep business authority, step eligibility and reminder policy on the server.
window.WorkspaceCollaboration = (() => {
  const {reactive,computed,watch,onBeforeUnmount,nextTick} = Vue;
  const base='/api/home/collaboration';
  const statuses={preview:'待确认', active:'协作中', completed:'已完成', stopped:'已停止'};
  const ops={task_log:'确认登记',task_finish:'确认提交',stop:'确认停止',remind:'确认催办'};
  const tabs={mine:'我的待办',owned:'我发起的',all:'全部协作',notices:'消息'};
  const subject=f=>({stories:'研发需求',versions:'版本',bugs:'线上 Bug',iterations:'迭代'}[f.kind])+' #'+f.target_id;
  const target=f=>({project_id:f.project_id,kind:f.kind,target_id:f.target_id??f.id});
  const fresh=()=>({visible:false,tab:'mine',flow:null,flows:[],notices:[],unread:0,loading:false,
    writing:false,error:'',message:'',pending:null});

  function useCollaboration({user,api,openItem}){
    const s=reactive(fresh());
    const enabled=computed(()=>!!user.value?.workspace_actions?.some(a=>a.intent==='collaboration'));
    const busy=computed(()=>s.writing || s.loading);
    const owned=computed(()=>s.flows.filter(f=>f.owner_id===user.value?.id));
    const mine=computed(()=>s.flows.filter(f=>f.status==='active' && f.mine));
    const rows=computed(()=>({mine:mine.value,owned:owned.value,all:s.flows,notices:s.notices}[s.tab]));
    let seq=0, timer, readRequest;
    function interrupt(){
      seq++;
      readRequest?.abort();
      clearInterval(timer);
    }
    function reset(){
      interrupt();
      Object.assign(s,fresh());
      if(!enabled.value)return;
      refresh(null,true);
      timer=setInterval(()=>{
        if(!s.flow && !s.pending && !busy.value && !document.hidden)refresh(null,true);
      },60000);
    }
    watch([user,enabled],reset,{immediate:true,flush:'sync'});
    onBeforeUnmount(interrupt);
    function close(){
      if(s.writing)return;
      seq++;readRequest?.abort();
      Object.assign(s,{visible:false,loading:false,flow:null,pending:null,error:'',message:''});
    }
    // No automatic refresh over a pending edit. Explicit actions include the exact revisions seen.
    async function refresh(selection=s.flow,quiet=false){
      if(!enabled.value || s.writing)return;
      const request=++seq;
      readRequest?.abort();
      readRequest=new AbortController();
      s.loading=!quiet;
      const options={quiet:true,cache:'no-store',signal:readRequest.signal};
      try{
        const data=await api(quiet?base+'?brief=true':base,options);
        if(seq!==request)return;
        s.flows=data.flows;s.notices=data.notices;s.unread=data.unread;
        if(!selection)return;
        if(selection.target_id && selection.id){
          s.flow=data.flows.find(f=>f.id===selection.id);
          if(!s.flow)s.error='此协作已不可见，请核对项目权限。';
        }else{
          const flow=await api(base+'/preview?'+new URLSearchParams(target(selection)),options);
          if(seq===request)s.flow=flow;
        }
      }catch(e){
        if(seq!==request)return;
        if(!quiet)s.error=e.message||'协作数据读取失败，请重试。';
        if(e.status===403 || e.status===404){
          s.flow=null;s.flows=[];s.notices=[];s.unread=0;
        }
      }finally{if(seq===request)s.loading=false;}
    }
    function show(item=null){
      if(!enabled.value || s.writing)return;
      Object.assign(s,{visible:true,tab:'mine',flow:null,pending:null,error:'',message:''});
      return refresh(item);
    }
    function active(item){
      return s.flows.some(f=>f.status==='active' && f.project_id===item.project_id && f.kind===item.kind && f.target_id===item.id);
    }
    function detail(flow){
      Object.assign(s,{flow:flow||null,pending:null,error:'',message:''});
      nextTick(()=>document.querySelector('.wc-body')?.scrollTo(0,0));
    }
    function prepare(op,step){
      if(busy.value || s.pending)return;
      s.error=s.message='';
      s.pending={op,step,note:'',result:'',hours:'',remaining:''};
      nextTick(()=>document.querySelector('.wc-confirm input, .wc-confirm textarea, .wc-confirm button')?.focus());
    }
    async function write(path,json,done){
      if(!enabled.value || busy.value)return;
      const request=++seq;
      s.writing=true;s.error=s.message='';
      const selected=s.flow;
      try{
        const response=await api(base+path,{method:'POST',quiet:true,json});
        if(seq!==request)return;
        s.pending=null;
        if(path!=='/read')s.flow=response;
        s.message=done;
      }catch(e){
        if(seq!==request)return;
        s.error=e.message||'提交未确认，请刷新核对后再试。';
        s.pending=null;
      }finally{
        if(seq===request){
          s.writing=false;
          // A stale step may now belong to another user. Never silently retry a write.
          if(s.error && selected)s.flow=null;
          await refresh(s.flow||selected);
          if(seq===request+1 && path!=='/read')document.querySelector('.wc-body')?.scrollTo(0,0);
        }
      }
    }
    function start(){
      const f=s.flow;
      if(f?.status==='preview' && f.can_start)
        return write('/start',{...target(f),revision:f.revision},'协作已启动，后续交接和提醒将在站内进行。');
    }
    function confirm(){
      const f=s.flow,p=s.pending;
      if(f?.status!=='active' || !p || !Object.hasOwn(ops,p.op))return;
      const payload={op:p.op,revision:f.revision,version:f.version};
      if(p.step){
        if(!p.step.ops.includes(p.op))return;
        payload.key=p.step.key;
        if(p.op==='task_log'){
          if(!p.note.trim() || !(p.hours>0) || p.remaining==='' || p.remaining<0)return;
          Object.assign(payload,{hours:p.hours,remaining:p.remaining,note:p.note.trim()});
        }else{
          if(!p.result.trim())return;
          payload.result=p.result.trim();
        }
      }else if(!f.can_manage)return;
      const success={task_log:'工时和进展已登记。',task_finish:'结果已提交，请核对最新交接情况。',stop:'协作已停止。',remind:'已向符合条件的负责人发送站内催办。'};
      return write('/'+f.id+'/act',payload,success[p.op]);
    }
    function jump(step){
      const item={kind:step.kind,id:step.id,title:step.title,project_id:s.flow.project_id};
      close();
      return openItem(item);
    }
    return reactive({s,enabled,busy,rows,owned,mine,show,active,detail,prepare,confirm,close,start,jump,
      refresh(){s.error=s.message='';return refresh();},
      read(id){return write('/read',{ids:[id]},'消息已标为已读。');}});
  }

  const Center={
    props:['ctrl'],
    setup({ctrl}){
      const s=ctrl.s;
      return {s,subject,tabs,statuses,ops,
        f:computed(()=>s.flow),p:computed(()=>s.pending),
        stamp:date=>String(date||'').replace('T',' ').slice(0,16),
        labels:computed(()=>({mine:ctrl.mine.length,owned:ctrl.owned.length,all:s.flows.length,notices:s.unread}))};
    },
    template:`
    <el-dialog :model-value="s.visible" title="任务协作" width="min(94vw, 740px)" top="6vh" class="wc-dialog"
       :show-close="false" :close-on-click-modal="false" :close-on-press-escape="!s.writing && !p"
       append-to-body destroy-on-close @update:model-value="!$event && ctrl.close()">
      <template #header>
        <div class="wc-bar">
          <b>任务协作</b>
          <button v-if="f" :disabled="ctrl.busy||!!p" @click="ctrl.detail(null)">返回列表</button>
          <button :disabled="ctrl.busy||!!p" @click="ctrl.refresh()">刷新</button>
          <button aria-label="关闭任务协作" :disabled="s.writing" @click="ctrl.close()">×</button>
        </div>
      </template>
      <div class="wc-body" :aria-busy="ctrl.busy">
        <p v-if="s.error" role="alert" class="wc-error">{{s.error}}</p>
        <p v-if="s.message" role="status" class="wc-ok">{{s.message}}</p>
        <p v-if="s.loading && !f" class="wc-muted" role="status">正在核对协作状态…</p>
        <template v-else-if="!f">
          <nav class="wc-tabs" aria-label="协作范围">
            <button v-for="(label,key) in tabs" :key="key" :data-tab="key" :disabled="ctrl.busy"
              :aria-pressed="s.tab===key" @click="s.tab=key;s.error=s.message=''">
              {{label}} <small>{{labels[key]}}</small>
            </button>
          </nav>
          <div v-if="!ctrl.rows.length" class="wc-empty">
            <b>{{s.tab==='mine'?'暂无待你处理的协作任务':s.tab==='notices'?'暂无站内消息':'暂无协作记录'}}</b>
            <p>在首页查询研发需求或版本，在对应结果旁点「启动协作」，核对负责人和截止日期。</p>
          </div>
          <template v-else-if="s.tab==='notices'">
            <div class="wc-notice" v-for="n in s.notices" :key="n.id" :class="{unread:!n.read}">
              <div><span>{{n.text}}</span><small>{{stamp(n.created_at)}}</small></div>
              <button v-if="s.flows.some(x=>x.id===n.flow_id)" @click="ctrl.detail(s.flows.find(x=>x.id===n.flow_id))" :disabled="ctrl.busy">查看协作</button>
              <button v-if="!n.read" class="wc-read" @click="ctrl.read(n.id)" :disabled="ctrl.busy">标为已读</button>
            </div>
          </template>
          <template v-else>
            <button type="button" class="wc-flow" v-for="row in ctrl.rows" :key="row.id" :data-id="row.id"
              :disabled="ctrl.busy" @click="ctrl.detail(row)">
              <span><small>{{row.project}} · {{subject(row)}}</small><b>{{row.title}}</b>
                <small>发起人 {{row.owner}}<template v-if="row.status==='active'"> · 当前 {{row.steps.length}} 项待办</template></small>
              </span>
              <span class="wc-status" :data-status="row.status">{{statuses[row.status]}}</span>
              <span aria-hidden="true">→</span>
            </button>
          </template>
        </template>
        <template v-else>
          <div class="wc-title">
            <small>{{f.project}} · {{subject(f)}}</small>
            <span class="wc-status" :data-status="f.status">{{statuses[f.status]}}</span>
            <h3>{{f.title}}</h3>
            <small v-if="f.id">发起人 {{f.owner}} · 协作 #{{f.id}}</small>
          </div>
          <div v-if="f.status==='preview'||f.status==='active'" class="wc-policy">
            按原业务分工自动交接。北京时间每天 09:00 起，系统对当天到期和已逾期的待办发站内提醒。
            同一事项对同一人每天最多催办一次，含手动催办和版本、需求的重复跟踪。完成或停止后不再催办。
          </div>
          <p v-for="issue in f.issues" :key="issue" class="wc-issue">{{issue}}</p>
          <template v-if="f.steps.length">
            <h4>当前待办 · {{f.steps.length}}</h4>
            <div class="wc-step" v-for="step in f.steps" :key="step.key" :data-key="step.key">
              <div><b>{{step.title}}</b><small>{{step.role}} · {{step.owner||'待分配'}} · {{step.due?'截止 '+step.due:'未设截止日期'}}</small></div>
              <div class="wc-actions">
                <button class="wc-open" :disabled="ctrl.busy||!!p" @click="ctrl.jump(step)">进入业务页</button>
                <template v-if="f.status==='active'">
                  <button v-if="step.ops.includes('task_log')" :disabled="ctrl.busy||!!p" @click="ctrl.prepare('task_log',step)">登记工时</button>
                  <button v-if="step.ops.includes('task_finish')" :disabled="ctrl.busy||!!p" @click="ctrl.prepare('task_finish',step)">提交结果</button>
                </template>
              </div>
            </div>
          </template>
          <div v-if="!p && f.status==='preview'" class="wc-actions wc-manage">
            <small>{{f.can_start?'确认后将向当前负责人发送站内待办。':'当前无法启动，请核对权限和业务状态。'}}</small>
            <button v-if="f.can_start" class="wc-primary" :disabled="ctrl.busy" @click="ctrl.start()">确认启动</button>
          </div>
          <div v-if="!p && f.status==='active' && f.can_manage" class="wc-actions wc-manage">
            <button class="wc-danger" :disabled="ctrl.busy" @click="ctrl.prepare('stop')">停止协作</button>
            <button class="wc-primary" :disabled="ctrl.busy||!f.steps.length" @click="ctrl.prepare('remind')">催办</button>
          </div>
          <form v-if="p" class="wc-confirm" @submit.prevent="ctrl.confirm()">
            <b v-if="p.step">{{p.step.role}} · {{p.step.title}}</b>
            <template v-if="p.op==='task_log'">
              <div class="wc-hours">
                <label>工时（小时）<input required type="number" min="0.01" step="0.01" max="100000" v-model.number="p.hours" :disabled="ctrl.busy"></label>
                <label>剩余工时（小时）<input required type="number" min="0" step="0.01" max="100000" v-model.number="p.remaining" :disabled="ctrl.busy"></label>
              </div>
              <label>进展说明<textarea rows="2" maxlength="4000" v-model="p.note" required :disabled="ctrl.busy"></textarea></label>
              <small>确认后会将工时和说明写入研发任务。</small>
            </template>
            <template v-else-if="p.op==='task_finish'">
              <label>任务结果<textarea rows="3" maxlength="4000" v-model="p.result" required :disabled="ctrl.busy"></textarea></label>
              <p v-if="p.step.task_type==='产品验收' || p.step.role==='产品验收'" class="wc-issue">确认提交即代表产品验收通过。请先核对验收标准与结果。</p>
              <p v-else-if="p.step.role==='UI'">确认后将提交设计，等待产品确认。</p>
              <p v-else>确认后将写入研发任务并按业务规则推进下一步。</p>
            </template>
            <p v-else-if="p.op==='stop'">停止后将结束本站协作和催办，原业务记录及已登记工时保留。</p>
            <p v-else>确认向当前符合条件的负责人发送站内催办？今天已催办的事项将跳过。</p>
            <div class="wc-actions">
              <button type="button" :disabled="ctrl.busy" @click="s.pending=null">取消</button>
              <button type="submit" :class="p.op==='stop'?'wc-danger':'wc-primary'" :disabled="ctrl.busy||
                p.op==='task_log'&&!p.note.trim()||p.op==='task_finish'&&!p.result.trim()">{{ops[p.op]}}</button>
            </div>
          </form>
          <details v-if="f.history.length" open class="wc-history">
            <summary>协作动态 · {{f.history.length}}</summary>
            <div v-for="(event,i) in f.history" :key="i"><small>{{stamp(event.created_at)}}</small><span>{{event.text}}</span></div>
          </details>
        </template>
      </div>
    </el-dialog>`
  };
  return {useCollaboration,Center};
})();
