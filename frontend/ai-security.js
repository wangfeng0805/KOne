// The server returns aggregate counts and event codes, never the request body.
window.AiSecurity = {
  props:['api'], emits:['open-permissions','open-knowledge'],
  setup(props) {
    const {ref,reactive,onMounted}=Vue;
    const channels={home:'工作台',qa:'小卡助手',product:'产品问答',guide:'操作指引',prd:'PRD',archive:'历史归档',
      document:'文档提问',delegate:'任务委派',knowledge:'知识访问',tool:'工具调用',context:'引用资料',
      roles:'岗位变更',transfer:'文件授权',download:'下载原件',export:'导出用例',gateway:'模型调用'};
    const outcomes={blocked:'已拦截',denied:'权限不足',isolated:'已隔离',redirected:'范围外',redacted:'已脱敏',updated:'已更新'};
    const reasons={injection:'疑似指令干扰',bulk_read:'批量提取数据',secret:'索取敏感信息',off_topic:'超出业务范围',
      permission:'访问权限',input_redacted:'输入含敏感信息',output_redacted:'输出含敏感信息',cloud_denied:'资料禁止上云',
      cloud_fallback_denied:'禁止回退到云端',image_consent:'缺少图片授权',payload_format:'不支持的内容格式',unfiltered_stream:'未检查的流式传输'};
    const filter=reactive({days:7,actor:'',channel:'',outcome:''});
    const data=ref(null), busy=ref(false), error=ref('');
    let query='';
    async function refresh(more=false) {
      if(busy.value)return;
      busy.value=true;
      error.value='';
      const page=more?query+'&before='+data.value.items.at(-1).id:new URLSearchParams(filter).toString();
      if(!more)data.value=null;
      try {
        const result=await props.api('/api/platform/security?'+page);
        if(more)result.items=data.value.items.concat(result.items);
        else query=page;
        data.value=result;
      } catch(e) {error.value=e.message}
      finally {busy.value=false}
    }
    onMounted(()=>refresh());
    return {channels,outcomes,reasons,filter,data,busy,error,refresh};
  },
  template:`
    <section class="kas-events">
      <div class="kas-heading">
        <h1>AI 安全事件</h1>
        <el-button plain @click="$emit('open-permissions')">文件与导出授权</el-button>
        <el-button plain @click="$emit('open-knowledge')">知识访问策略</el-button>
      </div>
      <p>按账号和入口排查访问限制。这里仅记录处理结果和原因，不展示对话、密钥或文档正文。</p>
      <div v-if="data" class="kas-policy">
        <b>云端传输</b><span>数据总开关 {{data.cloud?'已开启':'已关闭'}}</span>
        <span>自动识图 {{data.cloud && data.images?'已开启':'已关闭'}}</span>
        <small>各资料仍受独立授权限制</small>
      </div>
      <form class="kas-filters" @submit.prevent="refresh()">
        <label>时间<select v-model="filter.days"><option v-for="n in [1,7,30,90]" :value="n">近 {{n}} 天</option></select></label>
        <label>账号<input v-model.trim="filter.actor" placeholder="完整登录名" maxlength="64" type="search"></label>
        <label>入口<select v-model="filter.channel"><option value="">全部入口</option><option v-for="(label,id) in channels" :value="id">{{label}}</option></select></label>
        <label>处理结果<select v-model="filter.outcome"><option value="">全部结果</option><option v-for="(label,id) in outcomes" :value="id">{{label}}</option></select></label>
        <el-button native-type="submit" type="primary" :loading="busy">查询</el-button>
      </form>
      <p v-if="error" role="alert">{{error}}</p>
      <article v-if="data">
        <div class="kas-counts" aria-live="polite">
          <b>共 {{data.total}} 条</b>
          <span v-for="(n,k) in data.counts">{{outcomes[k]||k}} {{n}}</span>
        </div>
        <div v-if="data.items.length" class="kas-table">
          <table><thead><tr><th>时间</th><th>账号</th><th>入口</th><th>处理结果</th><th>原因</th></tr></thead>
            <tbody><tr v-for="row in data.items" :key="row.id">
              <td>{{new Date(row.time).toLocaleString('zh-CN',{hour12:false})}}</td><td>{{row.actor}}</td>
              <td>{{channels[row.channel]||row.channel}}</td>
              <td><span :class="['kas-tag',row.outcome]">{{outcomes[row.outcome]||row.outcome}}</span></td>
              <td>{{reasons[row.reason]||row.reason}}</td>
            </tr></tbody>
          </table>
        </div>
        <p v-else>没有匹配的安全事件。</p>
        <el-button v-if="data.more" text type="primary" :loading="busy" @click="refresh(true)">加载更多</el-button>
      </article>
    </section>`,
};
