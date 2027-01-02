// File names, paths and contents belong to the local helper. Keep only a scoped
// on/off preference in the browser and render live evidence outside saved history.
window.HomeLocal = (() => {
  const {reactive,ref,computed,watch,inject,onBeforeUnmount}=Vue;
  const locate=({root_id,path,version})=>({root_id,path,version});
  const cite=row=>[row.root===row.path?row.path:row.root+'/'+row.path,row.locator].join(' · ');

  function create({api,user,token,libraryId,home,page}){
    const version=ref(0), s=reactive({card:null,searching:false});
    const lan=api.lan;
    const key=id=>'kasi:home-local:'+user.value?.id+':'+libraryId.value+':'+id+(lan?.enabled?':'+lan.s.selected:'');
    const preference=id=>{
      version.value;
      try{return localStorage.getItem(key(id))}catch{return null}
    };
    let generation=0;
    function reset(){
      generation++;s.card=null;s.searching=false;
    }
    function changed(id,enabled){
      if(id===home.folderId)reset();
      // Also invalidate an open evidence preview in other tabs on removal/addition.
      try{
        if(enabled===null)localStorage.removeItem(key(id));
        else localStorage.setItem(key(id),(enabled?'on':'off')+':'+Date.now());
      }catch{}
      version.value++;
    }
    const enabled=id=>preference(id)?.startsWith('on:')===true;
    function switched(e){
      if(!e.key || e.key==='tc_token'||e.key===key(home.folderId))reset();
      if(!e.key || e.key.startsWith('kasi:home-local:'))version.value++;
    }
    window.addEventListener('storage',switched);
    onBeforeUnmount(()=>{reset();window.removeEventListener('storage',switched)});
    if(lan?.enabled)watch([()=>lan.s.selected,()=>lan.s.revision],reset,{flush:'sync'});
    watch([user,token,libraryId,page,()=>home.folderId,()=>home.turns],reset,{flush:'sync'});

    function session(id,valid){
      const owner=user.value, auth=token.value, library=libraryId.value;
      const current=()=>valid() && !!owner && !!auth && owner===user.value && library===libraryId.value
        && auth===token.value && auth===localStorage.getItem('tc_token');
      const request=(action,args)=>window.WorkspaceDevice(api,{folder_id:id,library_id:library},current,action,args);
      return {current,request,library};
    }
    async function lookup(question,explicit){
      reset();
      const id=home.folderId, n=generation;
      if(!id||(!explicit&&!enabled(id)))return null;
      const {request,current}=session(id,()=>generation===n);
      s.searching=true;
      const card={id:n,question,rows:[],note:'',folder:id};
      try{
        const last=home.turns.findLast(t=>t.role==='user')?.text;
        const query=window.ProductLinks.followup(question,last);
        const {results,status}=await request('recall',{query});
        card.rows=results;
        if(!status.roots.length)card.note='此项目在这台电脑上未添加本地资料。请点「本地资料」选择文件或文件夹。';
        else if(!results.length)card.note='未找到匹配的本地资料。';
        if(status.skipped||status.roots.some(r=>r.offline))card.note+=' 部分来源不可用，请检查本地资料。';
      }catch(e){
        if(!current())throw e;
        card.note='本地资料未参与本轮检索。'+e.message;
      }finally{if(n===generation)s.searching=false}
      if(!current())throw new Error('项目或授权已切换，请重新提问。');
      return card;
    }
    function show(card){
      if(!card||card.id!==generation||home.folderId!==card.folder)return;
      s.card=card;
      return card.id;
    }
    async function analyze(card,rows,cloud){
      const {request,current,library}=session(card.folder,()=>s.card===card);
      const checked=await request('validate',{items:rows.map(locate)});
      if(!current()||!checked.valid)throw new Error('请重新检索');
      const data=await api('/api/workspace-device/home/'+card.folder+'/ask',{method:'POST',quiet:true,
        json:{library_id:library,confirmed:true,allow_cloud:cloud,question:card.question,
          ...(home.skillIds?.length?{skill_ids:[...home.skillIds]}:{}),
          excerpts:rows.map((r,i)=>({source:'片段 '+(i+1),text:r.text}))}});
      if(current())return data;
    }
    return {s,key,enabled,preference,changed,session,reset,lookup,show,analyze};
  }

  const Editor={
    components:{WorkspaceInstaller:window.WorkspaceInstaller,WorkspaceInstallHelp:window.WorkspaceInstallHelp},
    props:['id'],
    setup(p,{expose}){
      const local=inject('homeLocal');
      const granting=ref(false),retry=ref(false),pending=ref('');
      expose({granting});
      const status=ref(null),busy=ref(false),error=ref(''),removing=ref('');
      let alive=true;
      const id=p.id;
      const {request,current}=local.session(id,()=>alive&&id===p.id);
      const auto=computed(()=>local.enabled(id));
      async function run(action,root_id){
        if(busy.value||!current())return;
        busy.value=true;error.value='';removing.value='';
        granting.value=action!=='scan';
        const choosing=action==='choose'||action==='choose_files';
        if(choosing)pending.value='';
        try{
          let data;
          if(choosing){
            const {choice}=await request(action);
            if(!choice){if(!status.value)status.value=await request('scan');return;}
            data=await request('add',{choice});
          }else data=await request(action,root_id?{root_id}:{});
          if(!current())return;
          const previous=local.preference(id);
          if(!data.roots.length)local.changed(id,null);
          else if(previous===null||action!=='scan')local.changed(id,previous===null||auto.value);
          status.value=data;
          retry.value=false;
          if(action==='scan'&&pending.value){
            const next=pending.value;
            pending.value='';
            queueMicrotask(()=>run(next));
          }
        }catch(e){
          if(!current())return;
          retry.value=!!e.offline;
          if(choosing&&e.beforeChoice)pending.value=action;
          if(!retry.value)pending.value='';
          if(e.offline||e.outdated||[401,403,404].includes(e.status))status.value=null;
          error.value=e.message;
        }finally{granting.value=false;busy.value=false}
      }
      function storage(e){
        if(!current()){alive=false;status.value=null}
        else if(e.key===local.key(id))run('scan');
      }
      window.addEventListener('storage',storage);
      onBeforeUnmount(()=>{alive=false;window.removeEventListener('storage',storage)});
      const lan=inject('workspaceLan',null);
      const secure=window.isSecureContext||lan?.enabled;
      if(lan?.enabled)watch(()=>lan.s.selected,(_,old)=>{
        status.value=null;removing.value='';retry.value=true;
        if(old)pending.value='';
      },{flush:'sync'});
      if(secure)run('scan');
      return {status,busy,error,removing,run,auto,retry,pending,toggle:value=>local.changed(id,value),
        secure,lan};
    },
    template:`
      <section class="hl-editor" aria-label="本地资料" :aria-busy="busy">
        <div class="hl-bar">
          <strong>本地资料</strong>
          <span v-if="status" class="hl-count">{{status.count}} 份可检索</span>
          <span class="spacer"></span>
          <button type="button" class="hl-add" :disabled="busy||!secure" @click="run('choose_files')">添加文件</button>
          <button type="button" class="hl-add" :disabled="busy||!secure" @click="run('choose')">添加文件夹</button>
        </div>
        <p>{{lan?.enabled?"仅本人在所选电脑上只读使用。":"仅本人在这台电脑上只读使用。"}}可多选文件、逐个添加文件夹。授权和移除即时生效，原文件不会被修改。</p>
        <div class="hl-bar">
          <label v-if="status?.roots.length"><input type="checkbox" :checked="auto" :disabled="busy" @change="toggle($event.target.checked)">自动检索</label>
          <button type="button" :disabled="busy||!secure" @click="run('scan')">检查连接</button>
          <span v-if="busy" role="status">正在等待本地助手…</span>
          <span v-else-if="status" class="hl-on">已连接</span>
          <span class="spacer"></span>
          <button type="button" v-if="status?.roots.length>1" :disabled="busy" @click="removing='all'">全部移除</button>
        </div>
        <p role="alert" class="hl-error" v-if="error&&status">{{error}}</p>
        <p v-if="!secure" class="hl-error">请向管理员获取工作台的 HTTPS 地址。仅本机调试可用 localhost。</p>
        <workspace-installer v-else-if="!status&&(!busy||retry)" :busy="busy" :message="error"
          :pending="pending" :retry="retry" @cancel="pending=''" @ready="run('scan')"/>
        <p v-if="status?.skipped" class="hl-error">{{status.skipped}} 项未解析，请检查文件大小、权限和格式。</p>
        <div v-if="removing" class="hl-bar hl-confirm">
          <span>移除{{removing==='all'?'本项目全部来源':'「'+status.roots.find(r=>r.id===removing)?.name+'」'}}及本机索引？</span>
          <button type="button" @click="removing=''">返回</button>
          <button type="button" @click="removing==='all'?run('clear'):run('remove',removing)">确认移除</button>
        </div>
        <div class="hl-list" v-if="status?.roots.length">
          <div class="hl-root" v-for="root in status.roots" :key="root.id">
            <small>{{root.kind==='file'?'文件':'文件夹'}}</small>
            <b>{{root.name}}</b>
            <small>{{root.offline?'不可用，请重新授权':root.count+' 份'}}</small>
            <button type="button" :disabled="busy" @click="removing=root.id">移除</button>
          </div>
        </div>
        <workspace-install-help v-if="status" :busy="busy" @refresh="run('scan')"/>
        <details v-if="status">
          <summary>检索范围与隐私</summary>
          <p>每个项目可添加 32 个单独文件和 8 个文件夹，单个文件最多 8 MiB，索引前 12 万字符。支持文本、常见源码、DOCX、XLSX 和文字 PDF。跳过隐藏项、链接和部分敏感文件。</p>
          <p v-if="lan?.enabled">{{lan.readLabel.value}} · 索引留在电脑。查询和获准展示的资料经 HTTP 工作台转发。发送给 AI 需另行确认。</p>
          <p v-else>自动检索仅在当前项目生效。普通问题会提交工作台，明确说「在本机查」可仅在本机查询。文件名和原文不会自动上传。共用电脑请使用独立的系统账号。</p>
        </details>
      </section>
    `
  };

  const Results={
    props:['card'],
    setup(p){
      const local=inject('homeLocal');
      const selected=ref([]),cloud=ref(false),busy=ref(false),error=ref(''),reading=ref(null),answer=ref(null);
      const card=p.card;
      let alive=true;
      onBeforeUnmount(()=>{alive=false});
      const {request,current}=local.session(card.folder,()=>alive&&local.s.card===card);
      async function run(row){
        if(!current()||busy.value)return;
        busy.value=true;error.value='';reading.value=null;
        try{
          if(row){
            const data=await request('read',locate(row));
            if(current())reading.value={row,...data};
          }else{
            const rows=card.rows.filter((_,i)=>selected.value.includes(i));
            if(!rows.length)return;
            const result=await local.analyze(card,rows,cloud.value);
            if(current()&&result)answer.value={...result,sources:rows.map(cite)};
          }
        }catch(e){
          if(current()){
            error.value=e.message;
            if(e.declined)selected.value=[];
            else if(e.status!==503){
              card.rows=[];selected.value=[];answer.value=null;
              card.note='授权或文件可能已变化，请重新检索。';
            }
          }
        }finally{busy.value=false;cloud.value=false}
      }
      return {lan:inject('workspaceLan',null),cite,selected,cloud,busy,error,reading,answer,run};
    },
    template:`
      <section class="hl-results" aria-label="本地检索结果">
        <div class="hl-bar"><strong>相关本地资料 · {{card.rows.length}}</strong><small>{{lan?.enabled?"经内网工作台转发":"仅本机展示"}}</small></div>
        <p v-if="card.note">{{card.note}}</p>
        <div v-for="(row,i) in card.rows" class="hl-source" :key="i">
          <div class="hl-bar">
            <label><input type="checkbox" :value="i" v-model="selected" :disabled="busy||!!answer">{{cite(row)}}</label>
            <button type="button" :disabled="busy" @click="reading?.row===row?reading=null:run(row)">{{reading?.row===row?'收起原文':'查看原文'}}</button>
          </div>
          <p>{{row.text}}</p>
          <template v-if="reading?.row===row">
            <small v-if="reading.truncated">仅显示已索引的部分内容</small>
            <pre tabindex="0">{{reading.text}}</pre>
          </template>
        </div>
        <p v-if="error" class="hl-error" role="alert">{{error}}</p>
        <template v-if="answer">
          <strong>AI 分析 · 本轮</strong>
          <ai-receipt :result="answer" :excerpts="answer.sources"></ai-receipt>
          <p>{{answer.answer}}</p>
          <skill-receipt :methods="answer.methods"></skill-receipt>
          <div v-for="(source,i) in answer.sources">[{{i+1}}] {{source}}</div>
        </template>
        <template v-else-if="card.rows.length">
          <small v-if="!selected.length">需要进一步分析时，勾选要发送给 AI 的片段。默认不发给模型。</small>
          <template v-else>
            <p>仅向工作台发送所选 {{selected.length}} 段和问题「{{card.question}}」。</p>
            <div class="hl-bar">
              <label><input type="checkbox" v-model="cloud" :disabled="busy">本次允许云端模型</label>
              <button type="button" class="hl-add" :disabled="busy||card.question.length>1000" @click="run()">确认发送给 AI</button>
            </div>
            <small v-if="card.question.length>1000">如需发送给 AI，请将问题精简到 1000 字以内重新提问。</small>
          </template>
        </template>
      </section>
    `
  };
  return {create,Editor,Results};
})();
