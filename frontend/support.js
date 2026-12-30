// Only the selected analysis ID is sent. The server verifies ownership and derives the Story.
window.SupportCenter = {
  props: {api:Function, admin:Boolean, initial:String, ticketId:Number, jobs:{type:Array,default:()=>[]}, currentJobId:String},
  emits: ['close'],
  setup(props) {
    const {ref, computed, onMounted, onUnmounted, watch} = Vue;
    const visible=ref(true), tab=ref(props.initial), busy=ref(false), error=ref('');
    const tabs={new:'提意见', mine:'我的意见'};
    if (props.admin) tabs.all='意见管理';
    const states={processing:'处理中', resolved:'已处理', rejected:'驳回'};
    const text=ref(''), picker=ref(null), attachments=ref([]);
    const linkedId=ref(props.jobs.some(j=>j.id===props.currentJobId) ? props.currentJobId : '');
    const rows=ref([]), filter=ref(''), page=ref(1), total=ref(0), pageSize=10;
    const focused=ref(props.ticketId);
    const selected=ref(null), status=ref(''), reply=ref(''), pictures=ref([]), imageError=ref(false);
    const managing=computed(()=>tab.value==='all');
    const stamp=value=>new Date(value).toLocaleString('zh-CN',{
      year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false
    });
    function remove(index) {
      const [img]=attachments.value.splice(index,1);
      URL.revokeObjectURL(img.url);
    }
    function add(files) {
      if (busy.value || !files.length) return;
      error.value='';
      if (attachments.value.length+files.length>5) { error.value='每条意见最多上传 5 张图片。'; return; }
      for (const file of files) {
        if (!['image/png','image/jpeg','image/webp'].includes(file.type)) {
          error.value='请选择 PNG、JPG 或 WebP 图片。'; return;
        }
        if (!file.size || file.size>5*1024*1024) {error.value='请选择非空且不超过 5 MB 的图片。'; return;}
      }
      for (const file of files) attachments.value.push({file,url:URL.createObjectURL(file)});
    }
    function pick(event) {
      add(event.target.files);
      event.target.value='';
    }
    function paste(event) {
      if (event.clipboardData?.files.length) {
        event.preventDefault();
        add(event.clipboardData.files);
      }
    }
    onUnmounted(()=>attachments.value.forEach(img=>URL.revokeObjectURL(img.url)));

    // Fetch only the open ticket's images, using the normal authorization header.
    const drafts=new Map();
    watch(selected,(ticket, previous, onCleanup)=>{
      if (previous && (reply.value!==previous.reply || status.value!==previous.status)) {
        drafts.set(previous.id,{status:status.value,reply:reply.value});
      }
      const source=managing.value && ticket ? drafts.get(ticket.id) || ticket : ticket;
      status.value=source?.status || '';
      reply.value=source?.reply || '';
      pictures.value=[];
      imageError.value=false;
      if (!ticket?.images.length) return;
      const controller=new AbortController();
      const urls=[];
      onCleanup(()=>{
        controller.abort();
        urls.forEach(url=>URL.revokeObjectURL(url));
      });
      ticket.images.forEach(async (image,index)=>{
        try {
          const response=await props.api('/api/support/images/'+image.id,{quiet:true,signal:controller.signal});
          const blob=await response.blob();
          if (controller.signal.aborted) return;
          urls[index]=URL.createObjectURL(blob);
          pictures.value=urls.filter(Boolean);
        } catch {
          if (!controller.signal.aborted) imageError.value=true;
        }
      });
    });
    async function load(target=1, id=null) {
      if (busy.value) return;
      busy.value=true;
      error.value='';
      page.value=target;
      selected.value=null;
      rows.value=[];
      total.value=0;
      try {
        const query=new URLSearchParams({scope:tab.value,page:target,page_size:pageSize});
        if (focused.value) query.set('ticket_id',focused.value);
        if (filter.value) query.set('status',filter.value);
        const data=await props.api('/api/support?'+query,{quiet:true});
        rows.value=data.items;
        total.value=data.total;
        selected.value=focused.value ? data.items.find(item=>item.id===focused.value) :
          data.items.find(item=>item.id===id) || data.items[0] || null;
        if (focused.value && !selected.value) error.value='该意见已变更或不可见，请刷新待办。';
      } catch(e) {error.value=e.message;}
      finally {busy.value=false;}
    }
    function change(next) {
      if (busy.value || next===tab.value) return;
      tab.value=next;
      focused.value=null;
      error.value='';
      filter.value='';
      selected.value=null;
      if (next!=='new') load();
    }
    onMounted(()=>{ if (tab.value!=='new') load(); });
    async function submit() {
      if (busy.value || !text.value.trim()) return;
      busy.value=true;
      error.value='';
      const body=new FormData();
      body.append('content',text.value.trim());
      if (linkedId.value) body.append('job_id',linkedId.value);
      attachments.value.forEach(({file})=>body.append('images',file));
      try {
        await props.api('/api/support',{method:'POST',body,quiet:true});
        text.value='';
        linkedId.value='';
        while (attachments.value.length) remove(0);
        ElementPlus.ElMessage.success('意见已提交，可在「我的意见」查看进度。');
      } catch(e) { error.value=e.message; return; }
      finally {busy.value=false;}
      change('mine');
    }
    async function save() {
      if (busy.value || !selected.value || !managing.value) return;
      if (status.value!=='processing' && !reply.value.trim()) {
        error.value='请填写回复内容或驳回原因。'; return;
      }
      busy.value=true;
      error.value='';
      const id=selected.value.id;
      const json={status:status.value,reply:reply.value.trim()};
      try {
        const updated=await props.api('/api/support/'+id,{method:'PATCH',json,quiet:true});
        drafts.delete(id);
        Object.assign(selected.value,updated);
        status.value=updated.status;
        reply.value=updated.reply;
        ElementPlus.ElMessage.success('处理结果已保存');
        if (!filter.value || filter.value===updated.status) {
          rows.value=rows.value.map(item=>item.id===id ? updated : item);
          selected.value=updated;
          return;
        }
      } catch(e) { error.value=e.message; return; }
      finally {busy.value=false;}
      await load(rows.value.length===1 ? Math.max(page.value-1,1) : page.value);
    }
    return {visible,tabs,tab,change,managing,busy,error,states,text,attachments,picker,add,pick,paste,remove,submit,
      rows,filter,focused,page,total,pageSize,selected,status,reply,pictures,imageError,load,save,stamp,linkedId};
  },
  template:`
  <el-dialog v-model="visible" title="意见反馈" class="support-center" width="min(94vw,720px)" align-center
      append-to-body :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @closed="$emit('close')">
    <div class="support-tabs" role="group" aria-label="意见反馈">
      <button v-for="(label,key) in tabs" :key="key" :aria-pressed="tab===key" :disabled="busy" @click="change(key)">{{label}}</button>
    </div>
    <form v-if="tab==='new'" class="support-compose" @submit.prevent="submit" @paste="paste"
          @dragover.prevent @drop.prevent="add($event.dataTransfer.files)">
      <template v-if="jobs.length">
        <label for="support-job">关联分析任务 <span>选填 · 仅本人对话</span></label>
        <select id="support-job" aria-label="关联分析任务" v-model="linkedId" :disabled="busy">
          <option value="">不关联任务</option>
          <option v-for="job in jobs" :key="job.id" :value="job.id">
            {{job.id===currentJobId?'当前 · ':''}}{{job.title}} · {{job.updated_at ? stamp(job.updated_at) : ''}} · {{job.id.slice(0,8)}}
          </option>
        </select>
        <p v-if="linkedId" class="support-job-id">任务编号 <code>{{linkedId}}</code></p>
      </template>
      <label for="support-content">意见内容 <span>{{text.length}} / 2000</span></label>
      <textarea id="support-content" aria-label="意见内容" v-model="text" maxlength="2000" rows="5" :disabled="busy"
          placeholder="遇到了什么问题，或者希望怎样改进？可以写下操作步骤和预期结果。"></textarea>
      <div class="support-label">补充图片 <span>选填 · {{attachments.length}} / 5</span></div>
      <div class="support-photos">
        <div v-for="(img,i) in attachments" :key="img.url">
          <el-image fit="cover" :src="img.url" :alt="img.file.name" :preview-src-list="attachments.map(a=>a.url)" :initial-index="i" preview-teleported/>
          <button type="button" class="support-remove" :aria-label="'移除图片 '+(i+1)" :disabled="busy" @click="remove(i)">×</button>
        </div>
        <input ref="picker" type="file" multiple hidden accept="image/png,image/jpeg,image/webp" @change="pick">
        <button v-if="attachments.length<5" type="button" class="support-add" :disabled="busy" @click="picker.click()"><b aria-hidden="true">＋</b>上传图片</button>
      </div>
      <p class="support-hint">可拖入或粘贴截图，支持 PNG、JPG、WebP，每张最多 5 MB。若系统限额更低，以系统设置为准。</p>
      <p v-if="error" class="support-error" role="alert">{{error}}</p>
      <div class="support-actions">
        <span>仅你和管理员可见</span>
        <el-button type="primary" native-type="submit" :loading="busy" :disabled="!text.trim()">提交意见</el-button>
      </div>
    </form>
    <template v-else>
      <div class="support-tools">
        <el-button v-if="focused" link type="primary" :disabled="busy" @click="focused=null;load()">查看全部意见</el-button>
        <span v-else>共 {{total}} 条意见</span>
        <select aria-label="筛选状态" v-model="filter" :disabled="busy" @change="focused=null;load()">
          <option value="">全部状态</option>
          <option v-for="(label,k) in states" :key="k" :value="k">{{label}}</option>
        </select>
        <el-button :loading="busy" @click="load(page,selected?.id)">刷新</el-button>
      </div>
      <div v-if="!rows.length" class="support-empty">
        <p v-if="error" class="support-error" role="alert">{{error}}</p>
        <span v-else>{{busy?'正在加载…':filter?'暂无符合条件的意见':managing?'暂未收到意见':'你还没有提交过意见'}}</span>
      </div>
      <article v-for="row in rows" :key="row.id" class="support-ticket" :class="{expanded:selected===row}">
        <button class="support-summary" :disabled="busy" :aria-expanded="selected===row"
                @click="error='';selected=selected===row?null:row">
          <span class="support-state" :class="row.status">{{states[row.status]}}</span>
          <strong v-if="managing">{{row.author}}</strong>
          <span>#{{row.id}}</span><time>{{stamp(row.created_at)}}</time>
          <strong v-if="row.story_id">需求 #{{row.story_id}}</strong>
          <span v-if="row.images.length">{{row.images.length}} 张图片</span>
          <i aria-hidden="true"></i>
          <span v-if="selected!==row" class="support-excerpt">{{row.content}}</span>
        </button>
        <div v-if="selected===row" class="support-detail">
          <p v-if="row.job_id" class="support-job-id">任务编号 <code>{{row.job_id}}</code></p>
          <p>{{row.content}}</p>
          <div v-if="pictures.length" class="support-photos">
            <el-image v-for="(url,i) in pictures" :key="url" fit="cover" :src="url" :alt="'反馈图片 '+(i+1)"
                :preview-src-list="pictures" :initial-index="i" preview-teleported/>
          </div>
          <p v-if="imageError" class="support-error" role="alert">部分图片未能加载，请刷新重试。</p>
          <div v-if="row.reply" class="support-reply">
            <strong>管理员回复</strong> <span>{{row.handler}} · {{stamp(row.updated_at)}}</span>
            <p>{{row.reply}}</p>
          </div>
          <form v-if="managing" class="support-edit" @submit.prevent="save">
            <label>处理状态
              <select v-model="status" aria-label="处理状态" :disabled="busy">
                <option v-for="(label,k) in states" :key="k" :value="k">{{label}}</option>
              </select>
            </label>
            <label for="support-reply">回复内容 <span>{{reply.length}} / 2000</span></label>
            <textarea id="support-reply" v-model="reply" aria-label="回复内容" maxlength="2000" rows="3" :disabled="busy"
                :placeholder="status==='rejected'?'请说明驳回原因':'向提交人说明处理进度或结果'"></textarea>
            <p v-if="error" class="support-error" role="alert">{{error}}</p>
            <div class="support-actions">
              <span>已处理或驳回时需填写回复</span>
              <el-button type="primary" native-type="submit" :loading="busy">保存处理结果</el-button>
            </div>
          </form>
        </div>
      </article>
      <el-pagination v-if="total>pageSize" small background layout="prev, pager, next" :pager-count="5" :disabled="busy"
          :total="total" :current-page="page" :page-size="pageSize" @current-change="load($event)"/>
    </template>
  </el-dialog>`
};
