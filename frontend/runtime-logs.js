// Loaded before the other scripts. Report structured metadata only, never raw messages or URLs.
(() => {
  const base='/api/platform/runtime-logs';
  let start=Date.now(), sent=0;
  function report(data) {
    try {
      const token=localStorage.getItem('tc_token');
      if (!token) return;
      if (Date.now()-start>=60000) { sent=0; start=Date.now(); }
      if (sent++>=30) return;
      fetch(base+'/browser',{method:'POST',keepalive:true,headers:{
        Authorization:'Bearer '+token,'Content-Type':'application/json'
      },body:JSON.stringify(data)}).catch(()=>{});
    } catch { /* Monitoring must never interrupt the workspace. */ }
  }
  const type=e=>['TypeError','SyntaxError','ReferenceError','RangeError','NetworkError'].includes(e?.name)?e.name:'Error';
  function asset(value) {
    try {
      const url=new URL(value||'/',location.href);
      if(url.origin===location.origin && url.pathname.startsWith('/static/'))return url.pathname.split('/').pop().slice(0,100);
    } catch {}
    return '/';
  }
  addEventListener('error',event=>{
    if(event.target===window) report({kind:'script',source:asset(event.filename),line:event.lineno||0,error:type(event.error)});
    else if(['SCRIPT','LINK','IMG'].includes(event.target?.tagName))
      report({kind:'resource',source:asset(event.target.src||event.target.href)});
  },true);
  addEventListener('unhandledrejection',event=>report({kind:'promise',error:type(event.reason)}));
  window.reportVueError=error=>report({kind:'vue',error:type(error)});
  window.workspaceFetch=async (path,options)=>{
    if (path.startsWith(base)) return fetch(path,options);
    const url=path.split('?')[0];
    const source=['/api/guide','/api/guide/ask','/api/jobs','/api/chat'].includes(url)?url:
      /^\/api\/jobs\/[^/]+$/.test(url)?'/api/jobs/{id}':'/api/*';
    const t=performance.now();
    try {
      const response=await fetch(path,options);
      const ms=Math.floor(performance.now()-t);
      if(!response.ok || ms>3000)report({kind:response.ok?'slow':'http',source,ms,status:response.status,
        rid:response.headers.get('x-request-id')||''});
      return response;
    } catch(e) {
      if(e.name!=='AbortError')report({kind:'network',source,ms:Math.floor(performance.now()-t),error:type(e)});
      throw e;
    }
  };
})();

window.RuntimeLogs={
  props:['api'],
  setup(props){
    const {ref,onMounted}=Vue;
    const blank=()=>({actor:'',q:'',kind:'all',start:'',end:''});
    const filter=ref(blank()),busy=ref(false),error=ref(''),result=ref(null);
    const labels={script:'脚本异常',promise:'异步异常',vue:'界面异常',resource:'资源加载失败',network:'网络失败',http:'请求失败',slow:'等待响应慢'};
    let applied={};
    async function load(page=1){
      if(busy.value)return;
      busy.value=true;error.value='';
      try{
        const params=new URLSearchParams({...applied,page});
        result.value=await props.api('/api/platform/runtime-logs?'+params,{quiet:true,cache:'no-store'});
      }catch(e){error.value=e.message; result.value=null;}
      finally{busy.value=false;}
    }
    function search(reset=false){
      if(reset)filter.value=blank();
      applied=Object.fromEntries(Object.entries(filter.value).filter(([,v])=>v));
      load();
    }
    onMounted(()=>search());
    return {filter,busy,result,error,labels,load,search};
  },
  template:`
    <section class="runtime-log">
      <h1>系统运行日志</h1>
      <p>北京时间 · 保留 30 天 · 超过 3 秒标记为慢请求。浏览器记录等待响应头的时间，服务端记录完整请求耗时，含流式输出。</p>
      <article>
        <form @submit.prevent="search()">
          <label>账号<input v-model.trim="filter.actor" placeholder="全部账号"></label>
          <label>日志类型<select v-model="filter.kind">
            <option value="all">全部记录</option><option value="slow">慢请求</option><option value="error">全部异常</option><option value="business">业务执行失败</option>
            <option value="browser">浏览器事件</option><option value="http">服务端请求</option>
            <option value="resource">资源加载失败</option><option value="network">网络失败</option><option value="script">脚本异常</option>
          </select></label>
          <label>开始日期<input type="date" v-model="filter.start"></label>
          <label>结束日期<input type="date" v-model="filter.end"></label>
          <label class="rt-key">关键词<input v-model.trim="filter.q" placeholder="接口、IP、请求或任务编号"></label>
          <el-button type="primary" native-type="submit" :loading="busy">查询</el-button>
          <el-button :disabled="busy" @click="search(true)">重置</el-button>
        </form>
        <p v-if="error" role="alert">{{error}}</p>
        <template v-if="result">
          <p>共 {{result.total}} 条记录　<strong>慢请求 {{result.slow}}</strong>　<b>异常 {{result.errors}}</b></p>
          <p v-if="!result.total">暂无匹配记录</p>
          <div v-else class="rt-scroll"><table>
            <thead><tr><th>时间 / 来源</th><th>账号 / IP</th><th>接口或资源 / 请求或任务编号</th><th>状态 / 类型</th><th>耗时</th></tr></thead>
            <tbody><tr v-for="(row,i) in result.items" :key="i">
              <td>{{row.time.slice(5,19).replace('T',' ')}}<small>{{row.kind==='business'?'任务失败':row.kind==='http'?'服务端':'浏览器'}} · {{row.mode||'—'}}</small></td>
              <td>{{row.actor||'未识别'}}<small>{{row.ip}}</small></td>
              <td>{{row.method}} {{row.path}}{{row.line?' 第 '+row.line+' 行':''}}<small>{{row.rid}}</small></td>
              <td :class="{'rt-bad':row.status>=400||row.error||row.kind==='browser'&&!row.slow}">{{row.status||''}} {{labels[row.category]}} {{row.error}}<small v-if="row.location">{{row.location}}</small></td>
              <td :class="{'rt-slow':row.slow}">{{row.slow?'慢 · ':''}}{{row.ms}} ms</td>
            </tr></tbody>
          </table></div>
          <footer v-if="result.total>50"><el-button :disabled="busy||result.page===1" @click="load(result.page-1)">上一页</el-button>
            {{result.page}} / {{Math.ceil(result.total/50)}} <el-button :disabled="busy||result.page*50>=result.total" @click="load(result.page+1)">下一页</el-button></footer>
        </template>
      </article>
    </section>`
};
