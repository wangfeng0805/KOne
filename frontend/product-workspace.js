;(() => {
  const {reactive,computed,watch,onBeforeUnmount,onMounted,ref} = Vue;
  const {citation,related,proposals,followup,localIntent}=window.ProductLinks;
  const kinds={requests:'用户需求',stories:'研发需求',tasks:'任务',bugs:'Bug',knowledge:'企业知识',cases:'测试用例'};
  const changeNames={added:'新增',modified:'修改',deleted:'已移除'};
  const blank=()=>({retry:false,skillIds:[],open:false,choices:null,pending:false,product:null,status:null,online:false,busy:false,error:'',version:'',
    query:'',hits:null,reading:null,selected:[],preview:null,answer:null,removing:'',first:false,more:false});
  function create({user,libraryId,api,token,openAsset}){
    const s=reactive(blank());
    let serial=0,timer;
    const key=()=>user.value?.id?'kasi:workspace:'+user.value.id+':'+libraryId.value:'';
    function pref(){
      try{return JSON.parse(localStorage.getItem(key())||'{}')||{}}catch{return {}}
    }
    function save(){
      if(!s.product || !key())return;
      try {localStorage.setItem(key(),JSON.stringify({id:s.product.id,version:s.version,first:s.first}))}catch{}
    }
    function reset(){
      serial++;
      Object.assign(s,blank());
    }
    function close(){
      serial++;
      Object.assign(s,{skillIds:[],open:false,busy:false,query:'',hits:null,reading:null,selected:[],
        preview:null,answer:null,error:'',removing:'',more:false});
    }
    function clearResults(){
      Object.assign(s,{hits:null,selected:[],reading:null,preview:null,answer:null,removing:'',more:false});
    }
    function drop(){
      clearResults();
      s.status=null;s.online=false;
    }
    function session(){
      if(!user.value)return false;
      if(localStorage.getItem('tc_token')===token.value)return true;
      reset();
      window.location.reload();
      return false;
    }
    const current=n=>n===serial && session();
    async function run(fn,background=false){
      if(s.busy||!session())return;
      const n=++serial;
      s.busy=true;
      if(!background)s.error='';
      try {
        await fn(n);
      } catch(e) {
        if(!current(n))return;
        if(e.status===401||e.status===403||e.status===404){
          if(!s.product)try{localStorage.removeItem(key())}catch{}
          drop();s.product=null;s.query='';s.choices=null;
        } else if(e.declined){
          s.preview=null;s.selected=[];
        } else if(e.offline||background)drop();
        else clearResults();
        s.retry=!!e.offline;
        s.error=e.message||'读取失败，请刷新后重试。';
      } finally {
        if(current(n))s.busy=false;
      }
    }
    function request(n,action,args={}){
      return window.WorkspaceDevice(api,{project_id:s.product.id,library_id:s.product.library_id},
        ()=>current(n),action,args);
    }
    async function context(n,id){
      const product=await api('/api/product-workspace/'+id+'?library_id=0',{quiet:true,cache:'no-store'});
      if(!current(n)||product.user_id!==user.value.id)throw new Error('账号已切换');
      if(s.product && product.library_id!==s.product.library_id)drop();
      s.product=product;
      if(!product.versions.some(x=>x.title===s.version))s.version='';
    }
    function accept(status){
      if(s.status && (s.status.changes_key!==status.changes_key ||
         JSON.stringify(s.status.roots)!==JSON.stringify(status.roots)))clearResults();
      s.status=status;s.online=true;s.retry=false;s.error='';
    }
    async function lookup(n,text){
      const result=await request(n,'search',{query:text});
      clearResults();
      accept(result.status);
      s.hits=result.results;
    }
    function open(id,text='',hidden=false,skillIds=[]){
      const saved=pref();
      reset();s.open=!hidden;s.skillIds=skillIds;
      s.query=text.slice(0,500);
      const pid=Number(id??saved.id);
      s.pending=!!text;
      if(!Number.isSafeInteger(pid)||pid<=0){
        return run(async n=>{
          const d=await api('/api/delivery?overview=true',{quiet:true,cache:'no-store'});
          if(current(n))s.choices=d.projects.filter(p=>p.kind==='product');
        });
      }
      if(saved.id===pid){
        s.first=saved.first===true;s.version=saved.version||'';
      }
      return run(async n=>{
        await context(n,pid);
        save();
        accept(await request(n,'scan'));
        await resume(n);
      },hidden);
    }
    async function resume(n){
      if(s.pending && s.status?.roots.length){
        s.pending=false;
        await lookup(n,followup(s.query,s.status.last_query));
      }
    }
    function search(q=s.query){
      s.query=q.slice(0,500);
      return run(n=>lookup(n,followup(s.query.trim(),s.status?.last_query)));
    }
    function refresh(background=false){
      if(!s.product)return;
      return run(async n=>{
        await context(n,s.product.id);
        accept(await request(n,'scan'));
        await resume(n);
      },background);
    }
    function mutate(action,args={}){
      return run(async n=>{
        if(action==='add'){
          const {choice}=await request(n,'choose');
          if(!choice)return;
          args={choice};
        }
        const snapshot=await request(n,action,args);
        if(!['pin','unpin'].includes(action))clearResults();
        accept(snapshot);
        if(action==='add'&&snapshot.roots.length===1)s.first=true;
        if(action==='remove'||action==='forget')s.query='';
        if(!snapshot.roots.length)s.first=false;
        save();
        if(action==='add')await resume(n);
      });
    }
    const locate=row=>({root_id:row.root_id,path:row.path,version:row.version});
    const pinned=row=>s.status?.pins?.some(p=>p.root_id===row.root_id&&p.path===row.path);
    function togglePin(row){
      return pinned(row)?mutate('unpin',{root_id:row.root_id,path:row.path}):mutate('pin',locate(row));
    }
    async function jump(row){
      const id=s.product.id;
      const n=serial;
      try {
        const ok=await openAsset({...row,project_id:id},s.product.library_id);
        if(!current(n))return;
        if(ok)close();
        else s.error='暂时无法打开这条记录，请刷新工作空间后重试。';
      } catch(e) {
        if(current(n))s.error=e.message;
      }
    }
    function read(row){
      return run(async n=>{s.reading=await request(n,'read',locate(row))});
    }
    function prepare(){
      if(!s.selected.length)return;
      s.preview={question:s.query.trim()||'分析相关资料，列出影响和待核对事项',cloud:false,
        items:s.selected.map(row=>({...row,source:citation(row)}))};
    }
    function send(){
      const preview=s.preview;
      if(!preview?.question.trim())return;
      return run(async n=>{
        // A displayed snippet is never a durable grant. Check every version again
        // just before submitting this one approved selection.
        const checked=await request(n,'validate',{items:preview.items.map(locate)});
        if(!checked.valid)throw new Error('来源已变化，请重新检索');
        if(!current(n)||s.preview!==preview)return;
        let result;
        try{
          result=await api('/api/product-workspace/'+s.product.id+'/ask',{method:'POST',quiet:true,
            json:{library_id:s.product.library_id,confirmed:true,allow_cloud:preview.cloud,
              ...(s.skillIds.length?{skill_ids:s.skillIds}:{}),
              question:preview.question,excerpts:preview.items.map(({text},i)=>({source:'片段 '+(i+1),text}))}});
        }catch(e){
          if(e.status===401||e.status===403)throw e;
          if(current(n)){s.error=e.message;preview.cloud=false}
          return;
        }
        if(!current(n))return;
        s.answer={...result,sources:preview.items.map(x=>x.source),question:preview.question};
        s.preview=null;s.selected=[];
      });
    }
    // Use the saved preference even while restoring the product on page load.
    function shouldSearchLocal(text,inTask=false,saved=pref()){
      return localIntent(text,s.first||saved.first===true,inTask);
    }
    function fromHome(text,inTask=false,skillIds=[]){
      const saved=pref();
      if(!shouldSearchLocal(text,inTask,saved))return false;
      // A restored task may belong to a different product. Never silently
      // combine task text with a previous product's personal evidence.
      if(inTask){open(0,text,false,skillIds);return true}
      if(!s.product||s.busy||!s.online)open(s.product?.id||saved.id,text,false,skillIds);
      else {
        s.open=true;s.skillIds=skillIds;s.query=text.slice(0,500);
        if(s.status?.roots.length)search();
        else s.pending=true;
      }
      return true;
    }
    function restore(){
      reset();
      if(key()&&pref().id)open(null,'',true);
    }
    function switched(e){
      if(e.key==='tc_token'||e.key===null)session();
    }
    function tick(){
      if(!document.hidden&&s.product&&!s.busy)refresh(true);
    }
    if(api.lan?.enabled)watch(()=>api.lan.s.revision,()=>{
      serial++;clearResults();s.busy=false;s.pending=false;
    },{flush:'sync'});
    if(api.lan?.enabled)watch(()=>api.lan.s.selected,(_,old)=>{
      serial++;drop();s.busy=false;s.retry=true;
      if(old){s.pending=false;s.query='';s.first=false}
    },{flush:'sync'});
    watch([()=>user.value?.id,libraryId],restore,{immediate:true,flush:'sync'});
    onMounted(()=>{
      timer=setInterval(tick,60000);
      document.addEventListener('visibilitychange',tick);
      window.addEventListener('storage',switched);
    });
    onBeforeUnmount(()=>{
      reset();clearInterval(timer);
      document.removeEventListener('visibilitychange',tick);
      window.removeEventListener('storage',switched);
    });
    return {s,open,close,search,refresh,mutate,read,prepare,send,save,shouldSearchLocal,fromHome,pinned,togglePin,jump};
  }

  const Panel={
    components:{WorkspaceInstaller:window.WorkspaceInstaller,WorkspaceInstallHelp:window.WorkspaceInstallHelp},
    props:['ctrl'],
    setup(props){
      const {s}=props.ctrl;
      const evidence=computed(()=>s.hits===null?s.status?.changes||[]:s.hits);
      const links=computed(()=>related(evidence.value,s.product?.assets||[],s.version));
      const checks=computed(()=>proposals(s.product?.roles||[],evidence.value));
      const dialog=ref(null);
      onMounted(()=>dialog.value.showModal());
      const when=date=>date?new Date(date).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'';
      const lan=Vue.inject("workspaceLan",null);
      return {s,dialog,when,kinds,changeNames,links,checks,citation,origin:location.origin,
        secure:window.isSecureContext||lan?.enabled,lan};
    },
    template:`
      <dialog class="pw-dialog" ref="dialog" aria-labelledby="pw-title" @cancel.prevent="ctrl.close()">
        <header class="pw-top">
          <div><small>我的产品 · 个人资料仅本人可见</small><h2 id="pw-title">{{s.product?.name||'产品'}} · 工作空间</h2></div>
          <select v-if="s.product?.versions.length" v-model="s.version" aria-label="关联版本" @change="ctrl.save()">
            <option value="">全部版本</option><option v-for="v in s.product.versions" :key="v.id" :value="v.title">{{v.title}}</option>
          </select>
          <button v-if="s.product" :disabled="s.busy" @click="ctrl.refresh()">{{s.online?'刷新':'检查连接'}}</button>
          <button class="pw-x" aria-label="关闭工作空间" @click="ctrl.close()">×</button>
        </header>
        <div class="pw-body">
          <div class="pw-alert" role="alert" v-if="s.error&&(!s.product||s.online)">{{s.error}}</div>
          <p v-if="s.busy" role="status">正在处理，请留意本机的目录选择窗口…</p>
          <section v-if="s.choices" class="pw-setup">
            <h3>选择产品</h3>
            <p v-if="!s.choices.length">暂无可用的产品，请管理员核对你所在的产品团队及岗位。</p>
            <p v-else>本次问题只在所选产品的个人目录中检索。</p>
            <div class="pw-line"><button v-for="p in s.choices" :key="p.id" @click="ctrl.open(p.id,s.query,false,s.skillIds)">{{p.product}}</button></div>
          </section>
          <template v-if="s.product">
            <section v-if="!s.online&&(!s.busy||s.retry)" class="pw-setup">
              <h3>连接这台电脑</h3>
              <p v-if="!lan?.enabled">目录和正文留在本机，仅你确认的片段会发给 AI。</p>
              <p v-if="!secure" class="pw-alert">请向管理员获取工作台的 HTTPS 地址。仅本机调试可用 localhost。</p>
              <workspace-installer v-else :key="s.product.id" :busy="s.busy" :retry="s.retry"
                :message="s.error" @ready="ctrl.refresh()"/>
            </section>
            <template v-if="s.online && s.status">
              <section class="pw-roots">
                <div class="pw-line"><h3>本机资料 · {{s.status.count}} 份</h3><span class="hl-on">已连接</span>
                  <small>{{when(s.status.updated_at)}} 已检查 · 本次解析 {{s.status.parsed}} 份</small>
                  <button class="pw-primary" :disabled="s.busy" @click="ctrl.mutate('add')">添加文件夹</button>
                </div>
                <p v-if="!s.status.roots.length">选择本机的 PRD、代码或测试资料目录。只读检索，不会自动上传或共享给团队。</p>
                <div class="pw-root" v-for="root in s.status.roots" :key="root.id">
                  <b>{{root.name}}</b><small>{{root.offline?'目录不可用，请检查授权':root.count+' 份 · 只读'}}</small>
                  <template v-if="s.removing===root.id">
                    <span>清除此目录的索引、变更和查询记录，保留原文件。</span>
                    <button @click="s.removing=''" :disabled="s.busy">取消</button>
                    <button class="pw-warn" :disabled="s.busy" @click="ctrl.mutate('remove',{root_id:root.id})">确认解除</button>
                  </template>
                  <button v-else class="pw-link" :disabled="s.busy" @click="s.removing=root.id">解除授权</button>
                </div>
                <small v-if="s.status.skipped">有 {{s.status.skipped}} 项未解析，请检查大小、权限和格式。</small>
                <p v-if="lan?.enabled">{{lan.readLabel.value}} · 查询和获准展示的资料经 HTTP 工作台转发。发送给 AI 需另行确认。</p>
                <workspace-install-help :busy="s.busy" @refresh="ctrl.refresh()"/>
                <details><summary>索引范围与隐私</summary>
                  <p>每个产品最多 8 个目录。每个目录最多 2,000 个文件，单文件不超过 8 MiB，索引前 12 万字符。支持文本、常用源码、DOCX、XLSX、文字 PDF。跳过隐藏项、链接和部分敏感文件。请只选择有权处理的资料。</p>
                  <p>索引在本机用户目录 .kasi-workspace 中，按站点、账号、资料库和产品区分。共用电脑请使用独立系统账号。页面打开时每分钟检查一次。</p>
                </details>
              </section>
              <template v-if="s.status.roots.length">
                <div class="pw-line pw-pins" v-if="s.status.pins?.length">
                  <small>常用资料</small>
                  <span v-for="row in s.status.pins" :key="row.root_id+row.path" class="pw-pin">
                    <button class="pw-link" :disabled="s.busy" @click="ctrl.read(row)">{{row.root}} / {{row.path}}</button>
                    <button class="pw-link" :disabled="s.busy" @click="ctrl.togglePin(row)" :aria-label="'取消记忆 '+row.path" title="取消记忆">×</button>
                  </span>
                </div>
                <form class="pw-search" @submit.prevent="ctrl.search()">
                  <input v-model="s.query" maxlength="500" type="search" aria-label="搜索本地资料" :disabled="s.busy"
                    placeholder="按文件名或内容搜索，例如 部分退款有什么限制？">
                  <button :disabled="s.busy" class="pw-primary">搜索</button>
                </form>
                <div class="pw-line pw-options">
                  <label><input type="checkbox" v-model="s.first" @change="ctrl.save()"> 首页优先查本机</label>
                  <button v-if="s.status.last_query" class="pw-history pw-link" @click="ctrl.search(s.status.last_query)" :disabled="s.busy">上次查询 · {{s.status.last_query}}</button>
                  <details v-if="s.status.history.length">
                    <summary>最近查询</summary>
                    <button class="pw-link" v-for="q in s.status.history" :key="q" :disabled="s.busy" @click="ctrl.search(q)">{{q}}</button>
                    <button :disabled="s.busy" @click="ctrl.mutate('forget')">清空记录</button>
                  </details>
                </div>
                <div v-if="s.reading" class="pw-read">
                  <div class="pw-line"><h3>{{s.reading.root}} / {{s.reading.path}}</h3><button @click="s.reading=null">收起原文</button></div>
                  <small>本机只读 · {{s.reading.version.slice(0,10)}} {{s.reading.truncated?'· 仅显示已索引部分':''}}</small>
                  <pre>{{s.reading.text}}</pre>
                </div>
                <div class="pw-layout">
                  <section>
                    <template v-if="s.hits!==null">
                      <div class="pw-line"><h3>本机匹配 · {{s.hits.length}}</h3>
                        <button class="pw-link" :disabled="s.busy" @click="s.hits=null;s.selected=[];s.preview=null;s.reading=null;s.answer=null">{{lan?.enabled?'收起结果':'查看变化'}}</button>
                      </div>
                      <p v-if="!s.hits.length">没有匹配的本机文件。换个关键词或检查目录，问题未发送给模型。</p>
                      <template v-else>
                        <div class="pw-line"><small>按相关性显示前 20 条 · 选取最多 5 条</small>
                          <button :disabled="s.busy||!s.selected.length" @click="ctrl.prepare()">请 AI 分析</button></div>
                        <section class="pw-confirm" v-if="s.preview">
                          <h3>核对本次发送内容</h3>
                          <textarea aria-label="分析问题" :disabled="s.busy" v-model="s.preview.question" maxlength="1000"></textarea>
                          <p v-for="row in s.preview.items"><b>{{row.source}}</b><br>{{row.text}}</p>
                          <p>问题、产品、岗位与以上片段将发送到工作台服务器。默认只用服务器本地模型。</p>
                          <label><input type="checkbox" v-model="s.preview.cloud" :disabled="s.busy"> 允许本次发送到云端模型</label>
                          <div class="pw-line"><button :disabled="s.busy" @click="s.preview=null">取消</button>
                            <button class="pw-primary" :disabled="s.busy||!s.preview.question.trim()" @click="ctrl.send()">确认发送</button></div>
                        </section>
                        <div class="pw-answer" v-if="s.answer">
                          <h3>AI 分析 · 请核对</h3>
                          <ai-receipt :result="s.answer" :excerpts="s.answer.sources"></ai-receipt>
                          <p>{{s.answer.answer}}</p>
                          <skill-receipt :methods="s.answer.methods"></skill-receipt>
                          <small v-for="(source,i) in s.answer.sources">[{{i+1}}] {{source}}</small>
                        </div>
                        <article class="pw-hit" v-for="row in s.hits" :key="row.root_id+row.path">
                          <label><input type="checkbox" :value="row" v-model="s.selected" @change="s.preview=null"
                              :disabled="s.busy||s.selected.length>=5&&!s.selected.includes(row)">
                            <b>{{citation(row)}}</b></label>
                          <p>{{row.text}}</p>
                          <button v-if="!lan?.enabled" class="pw-link" :disabled="s.busy" @click="ctrl.togglePin(row)">{{ctrl.pinned(row)?'取消记忆':'记住来源'}}</button>
                          <button class="pw-link" :disabled="s.busy" @click="ctrl.read(row)">查看原文</button>
                        </article>
                      </template>
                    </template>
                    <p v-else-if="lan?.enabled">输入关键词开始搜索。内网模式不自动展示文件变化、常用资料或最近查询。</p>
                    <template v-else>
                      <div class="pw-line"><h3>待核对变化 · {{s.status.change_count}}</h3>
                        <button v-if="s.status.changes.length" :disabled="s.busy" @click="ctrl.mutate('ack',{fingerprint:s.status.changes_key})">已查阅</button>
                      </div>
                      <p v-if="!s.status.changes.length">没有待核对的变化。首次添加目录会建立索引，之后仅解析新增或变化的文件。</p>
                      <small v-if="s.status.change_count>100">仅展示并确认最近 100 条，查阅后可继续查看。</small>
                      <article class="pw-change" v-for="row in s.status.changes" :key="row.root_id+row.path">
                        <b>{{changeNames[row.kind]}} · {{row.root}} / {{row.path}}</b>
                        <small>{{[row.previous_version,row.version].filter(Boolean).map(x=>x.slice(0,10)).join(' → ')}}</small>
                        <del v-if="row.before">{{row.before}}</del><ins v-if="row.after">{{row.after}}</ins>
                        <button v-if="row.version" class="pw-link" :disabled="s.busy" @click="ctrl.read(row)">查看原文</button>
                        <button v-if="row.terms.length" class="pw-link" :disabled="s.busy" @click="ctrl.search(row.terms.slice(0,6).join(' '))">查找关联资料</button>
                      </article>
                    </template>
                  </section>
                  <aside v-if="!lan?.enabled||s.hits!==null">
                    <h3>{{s.hits===null?'可能受影响的内容':'相关产品资料'}}</h3>
                    <small>按标题、模块与本机关键词匹配，待人工核对。{{s.product.truncated?'每类最多取最近 500 条。':''}}</small>
                    <p v-for="check in checks">{{check}}</p>
                    <div v-if="s.hits===null && s.status.related?.length">
                      <b>关联本机资料</b>
                      <button v-for="item in s.status.related" :key="item.root_id+item.path" class="pw-link pw-neighbor"
                        :disabled="s.busy" @click="ctrl.read(item)">{{item.root}} / {{item.path}}<small>匹配 · {{item.reason}}</small></button>
                    </div>
                    <p v-if="!links.length">暂未匹配到有权查看的记录。</p>
                    <article v-for="asset in links.slice(0,s.more?50:8)" :key="asset.kind+asset.id" class="pw-asset">
                      <small>{{kinds[asset.kind]}} #{{asset.id}} · {{asset.version||asset.module||'未指定版本'}}</small>
                      <button v-if="asset.kind!=='knowledge'" class="pw-link pw-jump" :disabled="s.busy" @click="ctrl.jump(asset)">{{asset.title}} ↗</button>
                      <b v-else>{{asset.title}}</b><small>匹配 · {{asset.reason}}</small>
                    </article>
                    <button v-if="links.length>8" class="pw-link" @click="s.more=!s.more">{{s.more?'收起':'更多关联（共 '+links.length+' 条，最多显示 50 条）'}}</button>
                  </aside>
                </div>
              </template>
            </template>
          </template>
        </div>
      </dialog>`
  };
  window.ProductWorkspace={Panel,create};
})();
