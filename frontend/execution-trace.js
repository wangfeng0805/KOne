// Admin only. Keep one redacted event open at a time; never cache payloads in browser storage.
window.ExecutionTrace = {
  props:['api'],
  setup(props) {
    const {ref, shallowRef, computed, onMounted, onBeforeUnmount} = Vue;
    const base='/api/platform/traces';
    const ranges=[];
    for(let low=1;low<5;low++) {
      for(let high=low+1;high<=5;high++) ranges.push(low+'-'+high);
    }
    const filters=ref({rating:''}), result=shallowRef(null), loading=ref(false), error=ref('');
    const edit=ref(false), days=ref(0), saved=ref(0), saving=ref(false);
    const canSave=computed(()=>Number.isInteger(days.value) && days.value>=1 && days.value<=90 &&
      days.value!==saved.value && !saving.value && !loading.value);
    const opened=ref(false), timeline=shallowRef(null), selected=ref(null), payload=shallowRef(null);
    const drawerError=ref(''), detailError=ref(''), onlyIssues=ref(false);
    const issues=computed(()=>(timeline.value?.events||[]).filter(e=>['warning','error','failed','blocked'].includes(e.status)));
    const statuses={blocked:'超限未发送',queued:'排队中',reading:'读取中',tasks:'待确认资料',analysis:'分析中',decision:'待确认信息',
      coverage:'待确认测试点',generating:'生成中',reviewing:'自检中',drafts:'草稿待审核',partial:'部分完成',
      completed:'已完成',failed:'失败',interrupted:'已中断',error:'失败',warning:'注意',ok:'成功',running:'执行中',
      processing:'处理中',resolved:'已处理',rejected:'驳回'};
    const kinds={model:'模型调用',stage:'阶段',error:'异常',action:'操作'};
    const titles={budget:'请求容量',project_id:'团队编号',story_id:'内部研发需求编号',round_id:'评审轮次',auto_dispatch:'自动委派',
      resolved_count:'自主决策数',pending_count:'待确认数',draft_count:'草稿数',issue_count:'自检提示数',route:'模型来源',question:'用户追问',task_ids:'研发任务编号',include_tasks:'关联任务',priority:'优先级',request:'模型请求',response:'模型响应',error:'异常信息',citations:'引用依据',story:'禅道研发需求',
      tasks:'研发任务',sources:'来源资料',attachments:'附件',confirmed:'确认内容',design_sources:'辅助设计',
      decision_card:'确认问题与回答',coverage:'测试点覆盖矩阵',case_drafts:'用例草稿',reason:'决策依据',
      note:'说明',points:'测试点',refinement:'精简结果',scenarios:'业务场景',flows:'业务流程',risk:'风险评估',impact:'变更影响',result:'执行结果',
      attachment_ids:'附件编号',analysis:'分批分析',task:'执行任务',stage:'执行阶段',draft_id:'草稿编号',
      case_id:'用例编号',fields:'修改字段',_notice:'提示'};
    const format=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',
      day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
    function time(s) {
      const ms=Date.parse(s);
      return Number.isFinite(ms)?format.format(ms).replaceAll('/','-'):'—';
    }
    function title(job) {
      return (job.title||'').replace(/^#(?:SR-)?\d+\s+/,'') || '读取研发需求';
    }
    function number(job) {
      return job.story_id.startsWith('SR-')?job.story_id:'#'+job.story_id;
    }
    function mode(job) {
      return job.mode==='automatic'?'自动委派':job.mode==='delegated'?'委派小卡':'自己测试';
    }
    function text(value) {
      return typeof value==='string'?value:JSON.stringify(value,null,2);
    }
    let applied={}, pageRequest=0, jobRequest=0, detailRequest=0;
    function resetDetail() {
      detailRequest++; selected.value=null; payload.value=null; detailError.value='';
    }
    function close() {
      jobRequest++; resetDetail(); timeline.value=null; drawerError.value=''; onlyIssues.value=false;
    }
    onBeforeUnmount(()=>{ pageRequest++; close(); });
    function handle(e,target) {
      if(e.status===401 || e.status===403) {
        pageRequest++; loading.value=false; opened.value=false;close();result.value=null;edit.value=false;saved.value=0;
        error.value='无权查看执行追踪，请核对管理员权限。';
      } else target.value=e.message || '加载失败，请重试。';
    }
    async function load(n=1) {
      const id=++pageRequest;
      loading.value=true; error.value=''; result.value=null;
      try {
        const r=await props.api(base+'?'+new URLSearchParams({...applied,page:n}),{quiet:true,cache:'no-store'});
        if(id!==pageRequest)return;
        result.value=r; saved.value=r.retention_days;
      } catch(e) { if(id===pageRequest)handle(e,error); }
      finally { if(id===pageRequest)loading.value=false; }
    }
    function search(clear=false) {
      if(clear)filters.value={rating:''};
      const {story_id,actor,start,end,rating}=filters.value;
      if(story_id && !/^(?:#?\d{1,32}|SR-[1-9]\d{0,9})$/i.test(story_id)) {error.value='请输入禅道编号（如 #4482）或内部需求编号（如 SR-123）。';return;}
      if(start && end && start>end){error.value='结束日期不能早于开始日期。';return;}
      applied=Object.fromEntries(Object.entries({story_id:story_id?.replace(/^#/,'').toUpperCase(),actor,start,end,rating}).filter(([,v])=>v));
      return load();
    }
    async function save(){
      if(!canSave.value)return;
      const value=days.value;
      saving.value=true;error.value='';
      try {
        if(value<saved.value) {
          try{
            await ElementPlus.ElMessageBox.confirm('超过 '+value+' 天的追踪详情将被清理，清理后无法恢复。','缩短保留期限',
              {confirmButtonText:'确认缩短',cancelButtonText:'取消',type:'warning'});
          }catch{return;}
        }
        const r=await props.api(base+'/retention',{method:'PUT',json:{days:value},quiet:true});
        saved.value=r.days;edit.value=false;ElementPlus.ElMessage.success('保留设置已更新');
      } catch(e){handle(e,error);}
      finally{saving.value=false;}
    }
    async function inspect(id) {
      close(); opened.value=true;
      const current=jobRequest;
      try {
        const r=await props.api(base+'/'+encodeURIComponent(id),{quiet:true,cache:'no-store'});
        if(current===jobRequest)timeline.value=r;
      } catch(e){if(current===jobRequest)handle(e,drawerError);}
    }
    async function expand(event) {
      const same=selected.value===event.id;
      resetDetail();
      if(same)return;
      selected.value=event.id;
      const current=detailRequest;
      try{
        const path=base+'/'+encodeURIComponent(timeline.value.job.job_id)+'/events/'+encodeURIComponent(event.id);
        const r=await props.api(path,{quiet:true,cache:'no-store'});
        if(current===detailRequest){
          payload.value=Object.entries(r.detail||{}).filter(([,v])=>v!=null);
        }
      }catch(e){if(current===detailRequest)handle(e,detailError);}
    }
    onMounted(()=>load());
    return {ranges,filters,result,loading,error,edit,days,saved,saving,canSave,opened,timeline,selected,payload,drawerError,detailError,
      issues,onlyIssues,resetDetail,statuses,kinds,titles,time,title,number,mode,text,load,search,save,inspect,expand,close};
  },
  template:`
    <section class="kt-trace" aria-label="AI 执行追踪">
      <div class="kt-heading">
        <h1>AI 执行追踪</h1>
        <div v-if="saved" class="kt-inline">
          <small>脱敏详情保留 {{saved}} 天</small>
          <el-button link type="primary" :aria-expanded="edit" :disabled="saving" @click="days=saved;edit=!edit">保留设置</el-button>
        </div>
      </div>
      <form v-if="edit" class="kt-inline kt-settings" @submit.prevent="save">
        <label>保留天数 <input aria-label="保留天数" type="number" v-model.number="days" min="1" max="90" :disabled="saving"></label>
        <small>全团队生效，可设 1 至 90 天。过期详情会自动清理。</small>
        <el-button type="primary" native-type="submit" :disabled="!canSave">保存设置</el-button>
        <el-button :disabled="saving" @click="edit=false">取消</el-button>
      </form>
      <article class="kt-register">
        <form class="kt-filters" @submit.prevent="search()">
          <label>需求编号<input v-model.trim="filters.story_id" maxlength="33" placeholder="#4482 或 SR-123" aria-label="需求编号"></label>
          <label>测试账号<input v-model.trim="filters.actor" maxlength="64" placeholder="全部账号" aria-label="测试账号"></label>
          <label>开始日期<input type="date" v-model="filters.start" aria-label="开始日期"></label>
          <label>结束日期<input type="date" v-model="filters.end" aria-label="结束日期"></label>
          <label>结果评分
            <select v-model="filters.rating" aria-label="结果评分">
              <option value="">全部评分</option>
              <option value="0">未评分（0）</option>
              <optgroup label="指定分数"><option v-for="n in 5" :key="n" :value="String(n)">{{n}} 分</option></optgroup>
              <optgroup label="分数段（含两端）"><option v-for="r in ranges" :key="r" :value="r">{{r}} 分</option></optgroup>
            </select>
          </label>
          <div class="kt-inline">
            <el-button type="primary" native-type="submit" :disabled="loading||saving">查询</el-button>
            <el-button :disabled="loading||saving" @click="search(true)">重置</el-button>
          </div>
        </form>
        <div v-if="error" class="kt-notice" role="alert">{{error}}</div>
        <div v-if="loading" class="kt-empty" role="status">正在读取执行记录…</div>
        <template v-else-if="result">
          <div class="kt-heading kt-info">
            <strong>共 {{result.total}} 条任务</strong>
            <small>同一需求分次展示，按最后更新时间筛选 · 北京时间</small>
          </div>
          <div v-if="!result.items.length" class="kt-empty">未找到符合条件的任务</div>
          <template v-else>
            <div class="kt-grid kt-columns" aria-hidden="true">
              <span>研发需求 / 任务编号</span><span>账号 / 方式</span><span>任务状态</span><span>结果评分</span><span>调用与反馈</span><span>更新时间</span><span>操作</span>
            </div>
            <div class="kt-grid kt-entry" v-for="job in result.items" :key="job.job_id">
              <div class="kt-name"><b>{{number(job)}}</b> {{title(job)}}<small :title="job.job_id">任务 {{job.job_id.slice(0,10)}}</small></div>
              <div><span>{{job.actor}}</span><small>{{mode(job)}}</small></div>
              <div><span class="kt-state" :data-state="job.status">{{statuses[job.status]||job.status}}</span></div>
              <div class="kt-rating"><span v-if="job.rating">★ {{job.rating}} 分</span><small v-else>未评分</small></div>
              <div>{{job.calls}} 次调用 · {{job.tickets}} 条反馈<small v-if="job.errors" class="kt-err">{{job.errors}} 次异常</small></div>
              <div>{{time(job.updated_at).slice(0,10)}}<small>{{time(job.updated_at).slice(11)}}</small></div>
              <el-button link type="primary" :disabled="saving" @click="inspect(job.job_id)">查看追踪</el-button>
              <div v-if="job.rating_comment || job.rating_images?.length" class="kt-comment">
                评价 · <span v-if="job.rating_images?.length">{{job.rating_images.length}} 张图片 </span>{{job.rating_comment}}
              </div>
            </div>
            <div v-if="result.total>result.page_size" class="kt-inline kt-pager">
              <el-button size="small" :disabled="result.page<=1||saving" @click="load(result.page-1)">上一页</el-button>
              <span>{{result.page}} / {{Math.ceil(result.total/result.page_size)}}</span>
              <el-button size="small" :disabled="result.page*result.page_size>=result.total||saving" @click="load(result.page+1)">下一页</el-button>
            </div>
          </template>
        </template>
      </article>
      <el-drawer v-model="opened" class="kt-detail" title="执行详情" size="min(100%, 840px)" destroy-on-close append-to-body @close="close">
        <div v-if="drawerError" role="alert">{{drawerError}}</div>
        <div v-else-if="!timeline" role="status">正在读取执行详情…</div>
        <template v-else>
          <div class="kt-overview">
            <h2>{{number(timeline.job)}} {{title(timeline.job)}}</h2>
            <div>{{timeline.job.actor}} · {{mode(timeline.job)}} · {{statuses[timeline.job.status]||timeline.job.status}} · {{time(timeline.job.updated_at)}} 更新</div>
            <div>结果评分 · {{timeline.job.rating?timeline.job.rating+' 分':'未评分'}}</div>
            <div v-if="timeline.job.rating_comment" class="kt-comment"><strong>评价内容</strong>{{timeline.job.rating_comment}}</div>
            <rating-gallery v-if="timeline.job.rating_images?.length" :key="timeline.job.job_id" :api="api"
                            :job-id="timeline.job.job_id" :images="timeline.job.rating_images"></rating-gallery>
            <small v-if="timeline.job.story_id.startsWith('SR-')">内部评审仅展示执行信息，正文及模型输入输出不纳入追踪。</small>
            <small>任务编号 <code>{{timeline.job.job_id}}</code></small>
          </div>
          <template v-if="timeline.feedback.length">
            <h3>关联反馈 · {{timeline.feedback.length}}</h3>
            <div v-for="ticket in timeline.feedback" :key="ticket.id" class="kt-ticket">
              <small>#{{ticket.id}}　{{statuses[ticket.status]||ticket.status}} · {{time(ticket.created_at)}}</small>
              <div>{{ticket.content}}</div>
              <div v-if="ticket.reply">回复 · {{ticket.reply}}</div>
            </div>
          </template>
          <div class="kt-heading">
            <h3>执行时间线 · {{timeline.events.length}}</h3>
            <div class="kt-inline">
              <label v-if="issues.length"><input type="checkbox" v-model="onlyIssues" @change="resetDetail" aria-label="仅看异常和提醒">仅看异常和提醒（{{issues.length}}）</label>
              <small>北京时间 · 详情已脱敏</small>
            </div>
          </div>
          <div v-if="!timeline.events.length" class="kt-empty">暂无执行记录，早期任务可能未采集详情。</div>
          <ol v-else class="kt-events">
            <li v-for="event in onlyIssues ? issues : timeline.events" :key="event.id" :data-state="event.status">
              <div class="kt-heading">
                <div class="kt-inline">
                  <strong>{{event.label}}</strong>
                  <span class="kt-state" :data-state="event.status">{{statuses[event.status]||event.status}}</span>
                </div>
                <el-button v-if="event.has_detail" type="primary" link :aria-expanded="selected===event.id" @click="expand(event)">{{selected===event.id?'收起详情':'查看详情'}}</el-button>
              </div>
              <small>{{time(event.created_at)}} · {{kinds[event.kind]||event.kind}}<template v-if="event.elapsed_ms!=null"> · {{event.elapsed_ms}} ms</template></small>
              <div v-if="event.summary" class="kt-summary">{{text(event.summary)}}</div>
              <div v-if="event.model" class="kt-model">{{event.model}}<template v-if="event.input_tokens!=null||event.output_tokens!=null"> · Token 输入 {{event.input_tokens??'—'}} / 输出 {{event.output_tokens??'—'}}</template></div>
              <small v-if="event.prompt">提示词版本 {{event.prompt}}</small>
              <small v-if="event.code_version">代码版本 {{event.code_version}}</small>
              <small v-if="!event.has_detail && !event.summary">未采集详情或已过保留期</small>
              <section v-if="selected===event.id" class="kt-payload">
                <div v-if="detailError" role="alert">{{detailError}}</div>
                <div v-else-if="!payload" role="status">正在读取脱敏详情…</div>
                <div v-else-if="!payload.length">暂无可查看的详情。</div>
                <div v-for="[key,value] in payload" :key="key"><strong>{{titles[key]||key}}</strong><pre>{{text(value)}}</pre></div>
              </section>
            </li>
          </ol>
        </template>
      </el-drawer>
    </section>`
};
