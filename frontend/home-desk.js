// Attachments stay in memory only. The browser preference store never receives their contents.
window.HomeDesk = (() => {
  const {ref, computed, reactive, nextTick, onBeforeUnmount} = Vue;
  const kinds = {auto:'自动识别',prd:'需求文档（PRD）',design:'设计文档',cases:'测试用例'};
  const panels = {prompt:'常用提问',skill:'技能',recent:'历史对话'};
  const labels = {chat:'首页对话',product:'产品问题',document:'文档分析',import:'导入记录',job:'测试对话'};
  const presets = [
    {title:'需求文档（PRD）',target:'prd',text:'梳理用户、业务规则与验收标准，检查遗漏的异常场景。'},
    {title:'设计文档',target:'design',text:'梳理流程、接口、字段与异常处理。'},
    {title:'测试用例',target:'cases',text:'提取用例、操作步骤和预期结果，检查遗漏。'},
  ];
  const importSkill={title:'导入离线用例',text:'自动识别 Excel、CSV 表格，预览后确认入库'};
  const modes={auto:'智能推荐',manual:'手动指定',direct:'直接处理'};
  const limit=3;
  // The catalogue is read once per desk. Matching never sends the draft anywhere.
  function useMethods(p,search,busy){
    const h=p.state, catalog=ref([]), loading=ref(false), error=ref(''), ignored=ref(false);
    const ids=computed(()=>h.skillIds||[]);
    const chosen=computed(()=>ids.value.map(id=>catalog.value.find(m=>m.id===id)||{id,title:id}));
    const matches=computed(()=>{
      const word=search.value.trim().toLowerCase();
      return catalog.value.filter(m=>[m.title,m.description,...m.keywords,...m.steps].join(' ').toLowerCase().includes(word));
    });
    const recommendation=computed(()=>{
      if(busy.value||ignored.value||h.skillMode!=='auto'||ids.value.length>=limit)return;
      // 和任务分流保持一致，只按本次目标推荐，避免旧参考中的关键词盖过用户意图。
      const text=h.input.split('\n\n【任务参考',1)[0].trim().toLowerCase();
      if(!text)return;
      let best, score=0;
      for(const m of catalog.value){
        if(ids.value.includes(m.id))continue;
        const weight=m.keywords.reduce((n,k)=>n+(text.includes(k.toLowerCase())?k.length:0),0);
        if(weight>score){score=weight;best=m}
      }
      return best;
    });
    async function load(){
      if(loading.value||catalog.value.length)return;
      loading.value=true; error.value='';
      try{
        const data=await p.api('/api/home/skills',{quiet:true});
        if(!data?.items?.length)throw new Error();
        catalog.value=data.items;
      }catch{error.value='工作方法暂时无法读取。'}
      finally{loading.value=false}
    }
    Vue.onMounted(load);
    Vue.watch(()=>h.input,value=>{if(!value.trim())ignored.value=false});
    function mode(key){
      if(busy.value)return;
      h.skillMode=key;
      if(key==='direct')h.skillIds=[];
      ignored.value=false;
    }
    function toggle(id){
      if(busy.value||h.skillMode==='direct')return;
      const list=ids.value;
      if(list.includes(id))h.skillIds=list.filter(k=>k!==id);
      else if(list.length<limit)h.skillIds=[...list,id];
      ignored.value=true;
    }
    return reactive({modes,limit,ids,chosen,matches,recommendation,ignored,loading,error,load,mode,toggle});
  }
  const prompts = ['需要核对哪些业务规则？','有哪些权限和边界条件？','这项需求如何验收？'];
  const toCSV = (name, rows) => {
    const quote = s => '"'+String(s??'').replaceAll('"','""')+'"';
    const data = rows.map(r=>[r.title,r.precondition,r.steps,r.expected,r.module,r.priority].map(quote).join(','));
    return new File(['\ufeff用例名称,前置条件,步骤,预期,模块,优先级\r\n'+data.join('\r\n')],
      name.replace(/\.[^.]+$/,'')+'.csv',{type:'text/csv'});
  };
  const title = text => Array.from(text.replace(/\s+/g,' ').trim()).slice(0,96).join('');
  const icons = {
    attach:'M21 10 11 20a6 6 0 0 1-8-8L13 2a4 4 0 0 1 6 6L9 18a2 2 0 0 1-3-3l9-9',
    skill:'m10 3 2 6 6 2-6 2-2 6-2-6-6-2 6-2z M19 2v5m-2.5-2.5h5M19 15v6m-3-3h6',
    prompt:'M6 21V4q0-1 1-1h10q1 0 1 1v17l-6-4z',
    collaboration:'M9 5H4a1 1 0 0 0-1 1v14h18V6a1 1 0 0 0-1-1h-5M9 3h6v4H9zM7 13l3 3 6-6',
    recent:'M3 4v6h6M3 10a9 9 0 1 1 2 8M12 7v5l3 2',
    add:'M12 5v14M5 12h14',send:'M5 19 19 5M7 5h12v12'
  };
  return {
    panels,
    components:{DeskResult:window.WorkspaceAssistant.DeskResult,LocalResults:window.HomeLocal?.Results},
    props:['desk','api','contextBinding','libraryId','state','canQa','capabilities','submitText','confirmWrite'],
    emits:['import','context','updated','removed','cases'],
    setup(p,{emit,expose}){
      const pw=Vue.inject('productWorkspace',null);
      const local=Vue.inject('homeLocal',null);
      const expanded=ref(false);
      const h=p.state, picker=ref(null), box=ref(null), dragging=ref(false), active=ref(null), doc=ref(null);
      const result=ref(null), sending=ref(false), selected=reactive({}), consent=ref(false);
      const panel=ref(''), search=ref(''), items=ref([]), loading=ref(false), problem=ref(''), editing=ref(null);
      const busy=computed(()=>p.desk.busy||sending.value||h.optionsOpen||h.reuseSaving);
      const localOnly=computed(()=>pw?.shouldSearchLocal?.(h.input.trim(),!!(h.task||h.folderId)));
      const methods=useMethods(p,search,busy);
      const tools=computed(()=>p.capabilities.length?panels:{skill:panels.skill});
      const documents=computed(()=>{
        const rows=p.canQa?[importSkill,...presets]:presets;
        return p.capabilities.length?rows.filter(r=>(r.title+' '+r.text).toLowerCase().includes(search.value.trim().toLowerCase())):[];
      });
      // 卡片仅在首页隐藏。保留原始顺序和结果，供追问、侧栏和「新对话」使用。
      const hasVisibleTurns=computed(()=>h.turns.some(turn=>!turn.dismissed));
      const enabled=computed(()=>p.capabilities.length>0||p.desk.actions.length>0);
      const hasChoices=computed(()=>Object.values(selected).some(v=>v.trim()));
      const accept=computed(()=>'.pdf,.docx,.md,.txt'+(p.canQa?',.xlsx,.csv':''));
      let alive=true, serial=0, request;
      onBeforeUnmount(()=>{alive=false; request?.abort(); serial++});
      const focus=()=>nextTick(()=>box.value?.focus());
      function dismiss(turn,event){
        turn.dismissed=true;
        if(event.detail===0)focus();
      }
      const showLatest=()=>nextTick(()=>document.querySelector('.ai-native-home .hc-result, .ai-native-home .hc-turn:last-child')?.scrollIntoView({block:'nearest'}));
      function detach(){
        request?.abort();
        doc.value=result.value=null;
        consent.value=false;
        Object.keys(selected).forEach(k=>delete selected[k]);
      }
      function clear(){
        detach(); active.value=null; p.desk.reset();
        Object.assign(h,{threadKey:'',threadRevision:0,task:null,folderId:0,skillIds:[],skillMode:'auto'});
        methods.ignored=false;
        h.turns=[]; h.input=''; h.error=''; h.conversation=''; focus();
      }
      function restart(){
        const id=h.folderId;
        clear();
        h.folderId=id;
      }
      const entry='/api/home/items', lib=()=>'?library_id='+(p.libraryId||1);
      async function remember(kind,name,text,target='auto'){
        if(!alive)return;
        try{
          const bind=p.contextBinding?.();
          const row=await p.api(entry,{method:'POST',quiet:true,json:{library_id:p.libraryId||1,kind,title:title(name),text:text.slice(0,11950),target}});
          if(bind && row?.id)await bind('item:'+row.id);
          else if(alive)h.contextVersion++;
        }catch(e){if(alive) ElementPlus.ElMessage.warning('本次结果未加入历史对话。'+e.message)}
      }
      function receipt(file,r){
        if(!alive)return;
        const summary='导入完成，新增 '+r.created+' 条，更新 '+r.updated+' 条，跳过 '+r.skipped+' 条，错误 '+r.errors.length+' 行。';
        h.turns.push({role:'user',text:file.name},{role:'assistant',text:summary,label:'智能导入',imported:true});
        remember('import',file.name,summary);
        showLatest();
      }
      function openTool(id){
        if(busy.value || (!p.capabilities.length&&id!=='skill'))return;
        if(id==='upload')return picker.value?.click();
        if(Object.hasOwn(panels,id))return open(id);
      }
      expose({receipt,remember,showLatest,openTool,clear,focus,locked:computed(()=>busy.value||!!doc.value)});
      function sheet(file){
        if(!p.canQa){ h.error='导入用例需要测试权限。'; return; }
        emit('import',file||null,true);
      }
      async function attach(files){
        dragging.value=false;
        if(!p.capabilities.length||busy.value||!files?.length)return;
        h.error='';
        if(files.length>1){h.error='请一次选择一份文件，以便逐份确认。';return;}
        const f=files[0];
        if(/\.(xlsx|csv)$/i.test(f.name))return sheet(f);
        if(!/\.(pdf|docx|md|txt)$/i.test(f.name)){h.error='请选择 '+accept.value+' 格式的文件。';return;}
        if(f.size>10485760){h.error='这份文档超过 10 MB，请拆分后上传。';return;}
        detach(); h.conversation='';p.desk.clearScope();
        doc.value={file:f,kind:active.value?.target||'auto',answers:{},intent:''};
        await analyze();
      }
      async function analyze(kind,confirm=false){
        const item=doc.value;
        if(!item||busy.value)return;
        const prompt=h.input.trim();
        const question=confirm ? item.intent : [active.value?.text,prompt].filter(Boolean).join('\n');
        if([...question].length>2000){h.error='技能指令和问题合计不能超过 2000 字。';return;}
        const answers=kind && kind!==item.kind?{}:{...item.answers};
        if(!kind || kind===item.kind)for(const [k,v] of Object.entries(selected)) if(v.trim())answers[k]=v.trim();
        const body=new FormData();
        body.append('file',item.file); body.append('kind',kind||item.kind);
        body.append('answers',JSON.stringify(answers));body.append('question',question);
        body.append('skill_ids',JSON.stringify(methods.ids));
        body.append('use_model',consent.value);
        sending.value=true; h.error=''; request=new AbortController();
        try{
          const r=await p.api('/api/home/documents/analyze',{method:'POST',body,signal:request.signal,quiet:true});
          if(!alive || doc.value!==item)return;
          if(!r?.sections)throw new Error('未能读取分析结果，请重试。');
          const userText=confirm?Object.values(selected).filter(Boolean).join('、') || kinds[kind] : prompt;
          if(result.value && userText){
            h.turns.push({role:'assistant',label:item.file.name,text:result.value.summary,receipt:window.AiActivity.receiptOf(result.value),sources:result.value.sources},{role:'user',text:userText});
          }
          Object.assign(item,{answers,kind:r.kind==='unknown'?'auto':r.kind,intent:question});
          if(r.mode==='model')r.sources=[{title:item.file.name,kind:r.kind==='prd'?'prd':'document',usage:'cite'}];
          result.value=r;
          Object.keys(selected).forEach(k=>delete selected[k]);
          if(!confirm)h.input='';
          showLatest();
          if(r.kind!=='unknown'){
            const summary=[question,r.summary,...r.sections.map(s=>s.title+'\n'+s.items.slice(0,3).join('\n')),
              ...r.warnings,...r.questions.map(q=>'待确认 · '+q.label)].filter(Boolean).join('\n\n');
            await remember('document',item.file.name+(userText?' · '+userText:''),summary,r.kind);
          }
        }catch(e){if(alive && e.name!=='AbortError')h.error=e.message}
        finally{sending.value=false}
      }
      function submit(){
        if(!enabled.value||busy.value)return;
        const text=h.input.trim();
        if(doc.value)return analyze();
        if(text&&h.folderId&&!active.value&&window.ProductLinks.localIntent(text,false,true))return p.submitText();
        if(text&&!h.folderId&&!active.value&&pw?.fromHome(text,!!(h.task||h.folderId),[...methods.ids])){h.input='';return;}
        if(/(?:导入|上传|导进|导到).*(?:用例|excel|csv)|(?:用例|excel|csv).*导入/i.test(text) && !/怎么|如何|为什么|教程|失败|报错/.test(text)){
          if(!p.canQa){h.error='导入用例需要测试权限。';return}
          h.input=''; return sheet();
        }
        if(!p.capabilities.length)return text && p.submitText();
        if(active.value && active.value.target!=='auto')return picker.value.click();
        if(/解析|上传|梳理|提取/.test(text) && !/如何|怎么|为什么|失败|报错|https?:|禅道|#\d/.test(text)){
          const target=/\bpro?d\b|产品需求文档/i.test(text)?'prd':/设计文档|技术设计/.test(text)?'design':/测试用例|用例文档/.test(text)?'cases':'';
          if(target){
            active.value=presets.find(item=>item.target===target);
            h.error='';
            return;
          }
        }
        if(text)return p.submitText();
      }
      const contextPath=r=>'/api/home/contexts/'+encodeURIComponent(r.key);
      const visible=computed(()=>{
        const ready=items.value.filter(r=>panel.value==='recent'?labels[r.kind]:r.kind===panel.value);
        const word=search.value.trim().toLowerCase();
        return ready.filter(r=>(r.title+' '+(r.text||'')).toLowerCase().includes(word));
      });
      async function open(key){
        const ticket=++serial;
        editing.value=null; panel.value=key; search.value=problem.value='';loading.value=true;
        if(key==='skill'&&!p.capabilities.length){loading.value=false;items.value=[];return}
        try{
          // Both history entry points use the same owner, library, project and expiry checks.
          const history=key==='recent';
          const url=history?'/api/home/contexts'+lib()+'&scope=recent&page_size=100':entry+lib();
          const data=await p.api(url,{quiet:true,cache:'no-store'});
          if(ticket===serial)items.value=history?data.items:data;
        }catch(e){if(ticket===serial)problem.value=e.message}
        finally{if(ticket===serial)loading.value=false}
      }
      function close(){serial++; panel.value=''; editing.value=null;problem.value=''}
      function edit(row){
        editing.value=row?{...row}:{kind:panel.value,title:'',target:'auto',text:''};
        problem.value='';
      }
      async function save(row){
        if(loading.value)return;
        loading.value=true; problem.value='';
        const {id,title,text,target,kind}=row;
        try{
          await p.api(entry+(id?'/'+id:''),{method:id?'PUT':'POST',json:{title,text,target,kind},quiet:true});
          if(alive && panel.value===kind)await open(kind);
        }catch(e){problem.value=e.message}
        finally{loading.value=false}
      }
      async function pin(r){
        loading.value=true;
        try{
          const updated=await p.api(contextPath(r)+lib(),{method:'PUT',quiet:true,json:{pinned:!r.pinned,revision:r.revision}});
          if(alive){h.contextVersion++;emit('updated',updated)}
          if(alive&&panel.value==='recent')await open('recent');
        }catch(e){problem.value=e.message}
        finally{loading.value=false}
      }
      async function remove(r){
        if(!await p.confirmWrite('移除「'+r.title+'」？此操作不会删除已导入的用例。','确认移除','移除'))return;
        try{
          const url=r.key?contextPath(r)+lib()+'&revision='+r.revision:entry+'/'+r.id+lib();
          await p.api(url,{method:'DELETE',quiet:true});
          if(alive && r.key){h.contextVersion++;emit('removed',r.key)}
          if(r.id && active.value?.id===r.id)active.value=null;
          items.value=items.value.filter(t=>r.key?t.key!==r.key:t.id!==r.id);
        }catch(e){problem.value=e.message}
      }
      async function pick(r){
        if(busy.value)return;
        if(r===importSkill){close();sheet();return}
        if(r.kind==='prompt'){h.input=r.text;close();focus();return}
        if(!r.kind||r.kind==='skill'){
          h.error='';
          close();
          if(r.target==='auto'){active.value=null;h.input=r.text;focus();return}
          active.value=r;
          if(doc.value)return analyze(r.target);
          focus();return;
        }
        try{
          const ticket=serial;
          if((doc.value||h.input.trim())&&!await p.confirmWrite('切换任务将清除未发送的输入和临时附件。','切换任务','清除并切换'))return;
          if(!alive||ticket!==serial)return;
          const data=await p.api(contextPath(r)+'/resume'+lib(),{method:'POST',quiet:true,json:{revision:r.revision}});
          if(!alive||ticket!==serial)return;
          close();h.contextVersion++;emit('context',data);
        }catch(e){problem.value=e.message}
      }
      return {pw,local,restart,expanded,icons,kinds,presets,labels,panels,tools,documents,methods,prompts,h,active,doc,result,picker,box,dragging,accept,selected,
        busy,localOnly,enabled,consent,hasChoices,attach,detach,submit,clear,analyze,open,close,panel,search,problem,visible,
        loading,editing,pick,pin,remove,save,edit,sheet,title,dismiss,focus,hasVisibleTurns,
        stamp:s=>s?new Date(s).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}):'',
        importDoc:()=>sheet(toCSV(doc.value.file.name,result.value.cases))};
    },
    template:`
      <div class="ai-native-conversation" aria-live="polite">
        <template v-for="(turn,i) in h.turns" :key="i">
          <article v-if="!turn.dismissed" :class="['hc-turn',turn.role]">
            <strong>{{turn.role==='user'?'你':turn.label||'产品数字员工'}}</strong>
            <button v-if="!turn.productAnswer?.pending" type="button" class="hc-dismiss" :aria-label="turn.role==='user'?'关闭提问卡片':'关闭回复卡片'"
              title="仅关闭这张卡片，保留对话记录" @click="dismiss(turn,$event)">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>
            </button>
            <product-answer v-if="turn.productAnswer" :turn="turn.productAnswer" :api="api"></product-answer>
            <p v-else>{{turn.text}}</p>
            <skill-receipt v-if="turn.methods" :methods="turn.methods"></skill-receipt>
            <ai-receipt :result="turn.receipt" :sources="turn.sources"></ai-receipt>
            <desk-result v-if="turn.result" :desk="desk" :result="turn.result"/>
            <local-results v-if="turn.localId&&turn.localId===local?.s.card?.id" :key="turn.localId" :card="local.s.card"/>
            <span v-if="turn.archived" class="muted">历史摘要 · 如需继续分析，请重新上传原文件。</span>
            <button v-if="turn.imported && canQa" class="hc-link" @click="$emit('cases')">查看用例库 →</button>
          </article>
        </template>
        <article v-if="desk.s.progress" class="hc-turn assistant hc-stream">
          <strong>小卡</strong>
          <product-answer :turn="desk.s.progress" :api="api"></product-answer>
        </article>
        <article v-if="doc && result" class="hc-result">
          <div class="hc-doc-head"><strong>{{doc.file.name}}</strong>
            <select v-if="doc.kind!=='auto'" aria-label="文档类型" :disabled="busy" :value="doc.kind" @change="analyze($event.target.value,true)">
              <option v-for="k in ['prd','design','cases']" :value="k">{{kinds[k]}}</option>
            </select><span class="hc-badge">{{result.mode==='model'?'模型分析':'本地解析'}}</span>
          </div>
          <p v-if="doc.intent" class="hc-intent">{{doc.intent}}</p>
          <p>{{result.summary}}</p>
          <skill-receipt :methods="result.methods"></skill-receipt>
          <ai-receipt :result="result" :sources="result.sources"></ai-receipt>
          <div v-for="s in result.sections" :key="s.title" class="hc-section">
            <b>{{s.title}}</b><ul><li v-for="(item,i) in s.items" :key="i">{{item}}</li></ul>
          </div>
          <div v-if="result.cases.length" class="hc-table">
            <table><thead><tr><th>用例名称</th><th>操作步骤</th><th>预期结果</th></tr></thead>
              <tbody><tr v-for="(row,i) in result.cases" :key="i"><td>{{row.title}}</td><td>{{row.steps||'待补充'}}</td><td>{{row.expected||'待补充'}}</td></tr></tbody>
            </table>
          </div>
          <p v-for="w in result.warnings" class="hc-warning">{{w}}</p>
          <div v-if="result.questions.length" class="hc-clarify">
            <strong>请确认</strong>
            <div v-for="q in result.questions" class="hc-question" :key="q.key">
              <p>{{q.label}}</p>
              <template v-if="q.key==='kind'">
                <button v-for="t in presets" :disabled="busy" @click="analyze(t.target,true)">{{t.title}}</button>
              </template>
              <template v-else>
                <button v-for="o in q.options" :disabled="busy" :aria-pressed="selected[q.key]===o"
                  @click="selected[q.key]=selected[q.key]===o?'':o">{{o}}</button>
                <input v-if="q.key!=='incomplete'" :aria-label="q.label" :disabled="busy" maxlength="160" v-model="selected[q.key]" placeholder="或自行补充">
              </template>
            </div>
            <el-button v-if="result.kind!=='unknown'" type="primary" :disabled="busy || !hasChoices" @click="analyze(null,true)">确认并继续</el-button>
          </div>
          <el-button v-if="result.can_import && canQa" type="primary" :disabled="busy || result.questions.length>0" @click="importDoc">预览并导入用例</el-button>
        </article>
      </div>
      <form @submit.prevent="submit" :class="['ai-native-composer','hc-composer',{dragging}]"
            @dragover.prevent="dragging=enabled" @dragleave.self="dragging=false" @drop.prevent="attach($event.dataTransfer.files)">
        <input ref="picker" type="file" hidden :accept="accept" aria-label="选择文件" @change="attach($event.target.files);$event.target.value=''">
        <small role="status" v-if="local?.s.searching">正在本机检索项目资料…</small>
        <div class="pw-home" v-if="pw?.s.product && !active && !doc && !h.task && !h.folderId">
          <button type="button" @click="pw.open(pw.s.product.id,h.input,false,[...methods.ids]);h.input=''" :disabled="busy">
            {{pw.s.product.name}} · {{pw.s.version||'全部版本'}} · {{pw.s.online?'本机资料 '+pw.s.status.roots.length:'检查连接'}}
          </button>
          <label v-if="pw.s.status?.roots.length"><input type="checkbox" v-model="pw.s.first" @change="pw.save()"> 优先查本机</label>
          <button type="button" v-if="pw.s.status?.change_count" @click="pw.open(pw.s.product.id)">查看变化 · {{pw.s.status.change_count}}</button>
        </div>
        <div class="hc-context" v-if="active || doc">
          <button v-if="active" type="button" :disabled="busy" @click="active=null" :title="active.text">{{active.title}} ×</button>
          <button v-if="doc" type="button" :disabled="busy" @click="detach" title="移除附件">{{doc.file.name}} ×</button>
          <span v-else>请上传文档，或直接拖入这里</span>
        </div>
        <div class="hc-context hc-method-tags" v-if="methods.chosen.length" aria-label="已选工作方法">
          <button v-for="m in methods.chosen" :key="m.id" type="button" :disabled="busy"
            :title="m.description" :aria-label="'移除'+m.title" @click="methods.toggle(m.id);focus()">{{m.title}} ×</button>
        </div>
        <el-input v-model="h.input" ref="box"
          v-ghost="{channel:'home',hint:desk.hint,context:desk.s.focus||h.turns.length||h.conversation,disabled:!!doc||!!active||busy||!!h.error}" @keydown.enter="$enter($event,submit)" enterkeyhint="send" @input="h.error=''"
           type="textarea" :autosize="{minRows:2,maxRows:8}" :disabled="busy"
           :placeholder="doc?'继续追问这份文档，或选择上面的选项…':active?'可补充分析要求，也可以直接上传文件':desk.placeholder"/>
        <div class="hc-recommend" v-if="methods.recommendation" role="status">
          <span :title="methods.recommendation.description">推荐 · <b>{{methods.recommendation.title}}</b></span>
          <button type="button" class="hc-link" @click="methods.toggle(methods.recommendation.id);focus()">采纳</button>
          <button type="button" class="hc-link" @click="methods.ignored=true;focus()">忽略</button>
          <small>采纳后沿用当前模型设置</small>
        </div>
        <div v-if="doc" class="hc-model"><label><input type="checkbox" v-model="consent" :disabled="busy">用模型深入分析</label>
          <span>{{consent?'本次追问会提交文档节选和确认项，按平台模式可能使用云端模型。':'默认在本机分析，历史只保留摘要。'}}</span>
        </div>
        <ai-receipt v-if="!busy && h.error && desk.s.retry?.text===h.input" :progress="desk.s.retry.progress"></ai-receipt>
        <div class="hc-live" v-if="!busy && h.error && desk.s.retry?.text===h.input">
          <span role="status">{{h.error}}</span>
          <button type="button" v-if="desk.s.retry.run" @click="desk.s.retry.run()">重新生成</button>
          <button type="button" v-else @click="h.error='';focus()">修改问题</button>
        </div>
        <div class="ai-start-row">
          <div class="hc-tools">
            <button v-if="capabilities.length" type="button" :disabled="busy" :title="'上传文件 · '+accept" @click="picker.click()">
              <svg viewBox="0 0 24 24"><path :d="icons.attach"/></svg>上传文件
            </button>
            <button v-for="(name,key) in tools" type="button" :disabled="busy" @click="open(key)">
              <svg viewBox="0 0 24 24"><path :d="icons[key]"/></svg>{{name}}
            </button>
            <button v-if="desk.story?.enabled" type="button" class="sp-entry" :disabled="busy" @click="desk.story.show()">需求全景</button>
            <button v-if="desk.collab.enabled" type="button" class="wc-entry" :disabled="busy" @click="desk.collab.show()">
              <svg viewBox="0 0 24 24"><path :d="icons.collaboration"/></svg>任务协作
              <strong v-if="desk.collab.s.unread" :aria-label="desk.collab.s.unread+' 条未读消息'">{{desk.collab.s.unread}}</strong>
            </button>
            <button v-if="h.turns.length||doc||active||methods.ids.length||h.skillMode!=='auto'" type="button" :disabled="busy" @click="restart">
              <svg viewBox="0 0 24 24"><path :d="icons.add"/></svg>新对话
            </button>
          </div>
          <el-button native-type="submit" type="primary" :aria-label="doc?'继续分析':active?'选择文件':'开始处理 ↗'" :loading="busy&&!h.optionsOpen&&!h.reuseSaving" :disabled="busy || !enabled || (!h.input.trim() && !doc && !active)">
            {{doc?'继续分析':active?'选择文件':'开始处理'}} <svg viewBox="0 0 24 24"><path :d="icons.send"/></svg>
          </el-button>
        </div>
      </form>
      <slot v-if="!doc && !active && !localOnly" name="suggestions"></slot>
      <slot></slot>
      <nav class="desk-start" v-if="desk.shortcuts.length && !doc && !active && !hasVisibleTurns" aria-label="常用工作">
        <button v-for="action in (expanded ? desk.shortcuts : desk.shortcuts.slice(0,2)).filter(a=>a.intent!=='prd')" type="button" :disabled="busy" :key="action.intent"
          @click="expanded=false;desk.ask(action.label,action.intent)">{{action.label}}</button>
        <button type="button" class="desk-more" v-if="desk.shortcuts.length>2" :aria-expanded="expanded" @click="expanded=!expanded">
          {{expanded?'收起提问':'更多提问'}}
        </button>
      </nav>
      <div class="desk-home-focus" v-if="desk.s.focus && !doc"><span>继续追问 · {{desk.s.focus}}</span>
        <button type="button" class="desk-link" @click="desk.clearScope()" :disabled="busy">清除范围</button></div>
      <el-dialog :model-value="!!panel" :title="panels[panel]" width="min(94vw, 570px)" top="11vh" append-to-body
          class="hc-panel" @close="close" destroy-on-close :show-close="false" :close-on-click-modal="!editing">
        <template #header>
          <div class="hc-panel-heading"><b>{{editing?(editing.id?'编辑': '新建')+(panel==='skill'?' Skill':'常用提问'):panels[panel]}}</b>
          <button class="hc-close" aria-label="关闭" @click="close">×</button></div>
        </template>
        <p v-if="problem" role="alert" class="hc-warning">{{problem}}</p>
        <form v-if="editing" class="hc-edit" @submit.prevent="save(editing)">
          <label>{{panel==='skill'?'技能名称':'提问名称'}}<input required maxlength="100" v-model="editing.title" placeholder="例如，退款规则审查"></label>
          <label v-if="panel==='skill'">处理方式<select v-model="editing.target" aria-label="处理方式">
            <option v-for="(name,key) in kinds" :value="key">{{key==='auto'?'对话提问':name}}</option>
          </select></label>
          <label>{{panel==='skill'?'技能指令':'提问内容'}}<textarea required maxlength="1600" v-model="editing.text" rows="5" placeholder="例如，检查异常处理，列出需要产品确认的事项。"></textarea></label>
          <small>仅当前账号可用。{{editing.target==='auto'?'使用时将填入对话框，可修改后再发送。':'选择后上传文档，按指令提取重点。'}} </small>
          <div><el-button @click="editing=null;problem=''">取消</el-button>
          <el-button type="primary" native-type="submit" :disabled="loading||!editing.title.trim()||!editing.text.trim()">{{panel==='skill'?'保存技能':'保存提问'}}</el-button></div>
        </form>
        <template v-else>
          <div class="hc-bar">
            <input v-model="search" type="search" :placeholder="'搜索'+panels[panel]" :aria-label="'搜索'+panels[panel]">
            <el-button v-if="panel==='skill' && capabilities.length" type="primary" @click="edit()">新建 Skill</el-button>
            <template v-if="panel==='prompt'">
              <el-button v-if="h.input.trim()" type="primary" :disabled="loading" @click="save({kind:'prompt',title:title(h.input),text:h.input.trim(),target:'auto'})">收藏当前提问</el-button>
              <el-button v-else type="primary" @click="edit()">新增提问</el-button>
            </template>
          </div>
          <template v-if="panel==='skill'">
            <div class="hc-modes" role="group" aria-label="工作方法模式">
              <button v-for="(name,key) in methods.modes" :key="key" type="button" :disabled="busy"
                :aria-pressed="h.skillMode===key" @click="methods.mode(key)">{{name}}</button>
            </div>
            <div class="hc-method-heading"><b>工作方法</b>
              <small>{{h.skillMode==='direct'?'本次任务不使用工作方法':h.skillMode==='manual'?'仅使用勾选的方法':'按输入推荐，采纳后生效'}}</small>
            </div>
            <p v-if="methods.loading" role="status">正在读取工作方法…</p>
            <p v-else-if="methods.error" class="hc-warning" role="alert">{{methods.error}}<button @click="methods.load">重试</button></p>
            <p v-else-if="!methods.matches.length && !documents.length && !visible.length && !loading">没有匹配的技能</p>
            <div class="hc-method" v-for="m in methods.matches" :key="m.id">
              <label>
                <input type="checkbox" :checked="methods.ids.includes(m.id)" :aria-label="m.title"
                  :disabled="busy || h.skillMode==='direct' || (methods.ids.length>=methods.limit&&!methods.ids.includes(m.id))"
                  @change="methods.toggle(m.id)">
                <div><b>{{m.title}}</b><p>{{m.description}}</p></div>
              </label>
              <details><summary :aria-label="m.title+'的步骤'">步骤</summary>
                <ol><li v-for="step in m.steps">{{step}}</li></ol>
              </details>
            </div>
            <div v-if="capabilities.length" class="hc-list">
              <small v-if="documents.length">文档技能</small>
              <button v-for="r in documents" :key="r.title" @click="pick(r)"><b>{{r.title}}</b><span>{{r.text}}</span></button>
              <small v-if="!search || visible.length">我的技能</small>
            </div>
          </template>
          <div class="hc-list" v-if="!search && panel==='prompt'">
            <small>常用场景</small>
            <button v-for="text in prompts" @click="pick({kind:'prompt',text})"><b>{{text}}</b></button>
            <small>我的提问</small>
          </div>
          <div class="hc-list">
            <template v-for="(r,i) in visible" :key="r.key||r.kind+r.id">
            <small v-if="panel==='recent' && r.pinned && i===0">常用对话</small>
            <small v-if="panel==='recent' && !r.pinned && visible[i-1]?.pinned">最近对话</small>
            <div class="hc-row">
              <button @click="pick(r)"><b>{{r.title}}</b>
                <span v-if="panel==='recent'">{{labels[r.kind]}} · {{stamp(r.updated)}}</span>
                <span v-else-if="r.text!==r.title">{{r.text}}</span></button>
              <button class="hc-link" v-if="panel!=='recent'" @click="edit(r)">编辑</button>
              <button v-else class="hc-link" :disabled="loading" @click="pin(r)">{{r.pinned?'取消置顶':'置顶'}}</button>
              <button class="hc-link" v-if="r.kind!=='job'" @click="remove(r)">移除</button>
            </div>
            </template>
            <p v-if="loading">正在读取…</p>
            <p v-else-if="!visible.length && (panel!=='skill'||(!search&&capabilities.length))">{{search?'没有匹配的记录':'暂无个人记录'}}</p>
            <small v-if="panel==='recent'">这里最多显示 100 条，最长支持一年。更多记录请在侧栏「最近」向下滚动。产品问题需重新提问以核对最新授权。</small>
          </div>
        </template>
        <template #footer v-if="panel==='skill'&&!editing">
          <div class="hc-method-footer">
            <small role="status">已选 {{methods.ids.length}} 项 · 最多 {{methods.limit}} 项</small>
            <el-button type="primary" @click="close">完成</el-button>
          </div>
        </template>
      </el-dialog>
    `
  }
})();
