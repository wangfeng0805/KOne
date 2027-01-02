// Conversation state is bound to one signed-in page. Never execute a route or HTML from a reply.
window.WorkspaceAssistant = (() => {
  const {reactive, watch, nextTick, computed} = Vue;
  const byKind = {bugs:'bugs', stories:'progress', requests:'progress', tasks:'today',
    tickets:'today', iterations:'today', versions:'readiness', prd:'prd', review:'review'};
  const names = {bugs:'缺陷', stories:'研发需求', requests:'用户需求', tasks:'任务',
    tickets:'工单', iterations:'迭代', versions:'版本', prd:'PRD', review:'评审单'};
  const examplesByJob = {
    QA:['test','review','bugs'], PM:['prd','product','progress'], DEV:['bugs','today','progress'],
    PROJECT_MANAGER:['progress','release','today'], DEVOPS:['release','readiness','bugs'],
    BA:['product','panorama','progress'], ARCHITECT:['readiness','progress','bugs'],
    OPERATOR:['today','release','progress'], SUPPORT:['bugs','progress','today']
  };
  function homePlaceholder(jobs, actions) {
    const labels = new Map(actions.map(a=>[a.intent,a.label]));
    const groups = (jobs || []).map(job=>examplesByJob[job]).filter(Array.isArray);
    // 先取各岗位首选，再补充其他示例。岗位只决定排序，可用操作以服务端为准。
    const examples = new Set();
    for (let i=0; i<3; i++) {
      for (const group of groups) {
        const intent = group[i];
        if (labels.get(intent)) examples.add(intent==='test'?'生成测试用例':labels.get(intent));
      }
    }
    const prefix = [...examples].slice(0,3).join('、');
    return (prefix ? prefix+'，或' : '')+'描述你想完成的工作…';
  }
  function scopeFor(item) {
    const {kind,id,project_id} = item || {};
    if (!id && (kind==='review' || kind==='prd')) return {intent:byKind[kind]};
    if (!Object.hasOwn(byKind,kind) || !id) return project_id ? {project_id} : {};
    return {intent:byKind[kind], kind, id, ...(project_id ? {project_id} : {})};
  }

  function useAssistant({user, page, home, personal, api, libraryId, parse, handoff, openView, goHome}) {
    let generation = 0;
    const s = reactive({visible:false, collapsed:false, input:'', context:{}, focus:'', navigating:false});
    const actions = computed(()=>user.value?.workspace_actions || []);
    const placeholder = computed(()=>homePlaceholder(user.value?.jobs, actions.value));
    const shortcuts = computed(()=>actions.value.filter(a=>!['product','test','collaboration','panorama'].includes(a.intent)));
    const hint = computed(()=>{
      const last = home.turns.at(-1)?.result;
      if (!last || last.library !== libraryId.value || last.mode !== 'data') return '';
      const intent=s.context.intent;
      if (!intent) return '';
      // A selected record can differ from the one in the last response.
      if (intent!==last.intent) {
        return ({readiness:'有哪些阻塞项？',progress:'哪些任务没完成？',bugs:'待我验证',review:'待我评审'})[intent] || '';
      }
      return last.hints?.find(text=>text!==last.question) || '';
    });
    const collab=window.WorkspaceCollaboration.useCollaboration({user,api,openItem:item=>open({},item)});
    const story=window.StoryDesk?.useStoryDesk({user,api,libraryId,collab,
      openItem:item=>open({},item),onFocus(item){
        s.context={...scopeFor(item),intent:'panorama'};
        s.focus='研发需求 #'+item.id+' · '+item.title;
      }});
    function reset(){
      generation++;
      s.progress?.stop?.();s.progress=null;s.retry=null;
      Object.assign(s,{visible:false,collapsed:false,context:{},input:'',focus:'',navigating:false});
      home.busy=false;
    }
    watch(user,reset,{flush:'sync'});
    watch(libraryId,()=>{s.progress?.stop?.();s.progress=null;s.retry=null;s.context={};s.focus='';s.visible=false;});
    watch(page,where=>{
      if (s.navigating || !s.visible) return;
      if (where==='home') s.visible=false;
      else reset();
    });
    function changeScope(item){
      if (!s.visible || s.navigating) return;
      s.context=scopeFor(item);
      s.focus=item.id ? names[item.kind]+' #'+item.id : item.project_id?'当前项目':'';
      if (!item.project_id && !item.id && page.value==='delivery') s.visible=false;
    }
    function showPanel() {
      s.collapsed=false;
      s.visible=true;
    }
    function scroll(){
      nextTick(()=>{
        const body=document.querySelector('.desk-scroll');
        if(body) body.scrollTop=body.scrollHeight;
        else document.querySelector('.ai-native-home .hc-turn:last-child')?.scrollIntoView({block:'nearest'});
      });
    }
    async function open(result,item=null,action=''){
      if (s.navigating || home.busy) return;
      if (result.library!==libraryId.value && (item?.kind==='prd'||item?.kind==='review'||action)) {
        home.error='资料库已切换，请在当前库重新提问。';return;
      }
      const version=generation;
      home.error='';s.navigating=true;
      try {
        const ok=await openView(item,action);
        if (version!==generation) return;
        if (!ok) {
          home.error='暂时无法定位该记录，请检查页面上未完成的操作、访问权限或重新查询。';
          if(page.value!=='home')showPanel();
          return;
        }
        s.context=action==='new_prd' ? {intent:'prd'} : item ? scopeFor(item) : {intent:result.intent};
        s.focus=item ? names[item.kind]+' #'+item.id+' · '+item.title : action==='new_prd'?'新建 PRD':'发起在线评审';
        showPanel();scroll();
      } catch(e) {
        if (version===generation) {
          home.error=e.message;
          if(page.value!=='home')showPanel();
        }
      } finally {if (version===generation) s.navigating=false;}
    }
    async function ask(text,choice='',model=false){
      text=text.trim();
      if (!text || home.busy || home.reuseSaving || s.navigating || home.optionsOpen) return;
      if (text.length>4000) { home.error='问题请控制在 4000 字以内。';return; }
      const seq=generation, origin=page.value, scope=s.context, library=libraryId.value;
      // 快捷提问发送的是按钮上的问题，保留输入框中尚未提交的其他内容。
      const keepDraft=origin==='home' && choice && home.input.trim() && home.input.trim()!==text;
      const source=parse(text);
      const field=document.activeElement;
      const remember=()=>window.AssistMemory?.remember('home',text);
      home.busy=true;home.error='';s.retry=null;
      let progress;
      try {
        const folder=home.folderId;
        const local=origin==='home'&&folder&&!choice&&!model&&personal;
        const explicit=local&&window.ProductLinks.localIntent(text,false,true);
        const card=local?await local.lookup(text,explicit):null;
        const current=()=>generation===seq&&page.value===origin&&library===libraryId.value&&scope===s.context&&folder===home.folderId;
        if(!current())return;
        if(explicit){
          // Explicit device queries, including misses, never reach the application or its chat history.
          s.context={};s.focus='';home.conversation='';home.input='';
          home.turns.push({role:'user',text},{role:'assistant',label:'本机查询',text:api.lan?.enabled?'检索经内网工作台转发，本轮不存入历史。':'仅本机查看，本轮不存入历史。',localId:local.show(card)});
          scroll();return;
        }
        const payload={
          ...(card?.rows.length?{local_match:true}:{}),
          question:text, library_id:library, choice, context:choice?{}:scope,
          ...(origin==='home'?{skill_ids:home.skillIds||[],skill_mode:home.skillMode||'auto'}:{}),
          ...(origin==='home'?{history:{key:home.threadKey?.startsWith('task:')?home.threadKey:'',
            revision:home.threadRevision||0,folder_id:home.folderId||0}}:{}),
          source_kind:source?.kind||'', use_model:model
        };
        const streaming=origin==='home'&&(payload.skill_ids.length||model);
        if(streaming)progress=s.progress=window.ProductAnswer.start(text);
        const data=streaming
          ?await window.ProductAnswer.ask(api,progress,payload,new AbortController(),false,true)
          :await api('/api/home/assistant',{method:'POST',quiet:true,json:payload});
        if(progress && s.progress===progress)s.progress=null;
        if(!current())return;
        const localId=card&&local.show(card);
        if (data.mode==='handoff') {
          if (s.visible) goHome();
          s.context={};s.focus='';s.input='';s.visible=false;
          home.busy=false;
          if(choice==='product' && /^#?\s*\d+$/.test(text)) {
            text='查询与需求 '+text+' 相关的产品规则，并列出文档依据。';
          }
          home.input=text;
          if(data.intent==='test' || choice) home.conversation='';
          // Track the short user query only, never an attachment, reply or expanded handoff.
          if (generation===seq && library===libraryId.value && !choice) remember();
          if(localId&&card.rows.length)home.turns.push({role:'assistant',label:'项目资料',localId});
          await handoff(text,data.intent==='test'?'kasiqa':'product',source);
          scroll();return;
        }
        if (data.mode==='data') remember();
        if(data.thread){
          home.threadKey=data.thread.key;
          home.threadRevision=data.thread.revision;
          home.task={...data.thread,restored:home.task?.restored};
          home.contextVersion++;
        }
        home.conversation='';
        if (s.visible) s.input=''; else if(!keepDraft) home.input='';
        const result=data.mode==='local'?null:{...data,question:text,library};
        if(result && progress?.steps.length)result.progress={steps:progress.steps,elapsed:progress.elapsed};
        home.turns.push({role:'user',text},{role:'assistant',label:data.label,text:data.answer,result,localId});
        if (data.context) {
          s.context=data.context;
          const selected=data.items?.find(i=>i.id===data.context.id && i.kind===data.context.kind);
          s.focus=selected ? names[selected.kind]+' #'+selected.id+' · '+selected.title : '';
        }
        home.busy=false;
        scroll();
        if (data.action==='panorama') await story.show(data.items[0],data.section,'',data.context.project_id,data.panorama_query);
        else if (data.action==='collaboration') await collab.show();
        else if (data.action) await open(result,null,data.action);
        else if (field?.matches('.desk-panel footer textarea,.hc-composer textarea')) nextTick(()=>{
          if (document.activeElement===document.body && field.isConnected && hint.value) field.focus({preventScroll:true});
        });
      } catch(e) {
        if(generation===seq && library===libraryId.value && page.value===origin){
          if(!keepDraft && progress?.retryable){
            home.input=text;
            s.retry={text,run:()=>ask(text,choice,model)};
          }
          if(!keepDraft && progress && e.status===429){
            home.input=text;
            s.retry={text};
          }
          if(s.retry && progress?.steps.length)s.retry.progress={steps:progress.steps,elapsed:progress.elapsed};
          home.error=e.message || '未能读取工作数据，请重试。';
        }
      } finally {
        if(s.progress===progress)s.progress=null;
        if(generation===seq) home.busy=false;
      }
    }
    return reactive({s,home,actions,shortcuts,placeholder,hint,collab,story,ask,open,reset,changeScope,goHome,
      clearScope(){s.context={};s.focus='';home.error='';},
      clear(){reset();Object.assign(home,{threadKey:'',threadRevision:0,task:null,folderId:0,skillIds:[],skillMode:'auto'});home.turns=[];home.conversation='';home.input='';home.error='';goHome();},
      get busy(){return home.busy || s.navigating;}});
  }

  const SkillReceipt = {
    props:['methods'],
    template:`
      <details class="skill-receipt" v-if="methods?.items?.length" :open="methods.mode==='local'">
        <summary>{{methods.mode==='model'?'模型已采用':'工作清单'}} · {{methods.items.map(m=>m.title).join('、')}}</summary>
        <small v-if="methods.mode!=='model'">供你逐项核对，未由模型执行这些步骤。</small>
        <section v-for="m in methods.items" :key="m.id">
          <b>{{m.title}} · v{{m.version}}</b>
          <ol><li v-for="step in m.steps" :key="step">{{step}}</li></ol>
        </section>
      </details>`
  };
  const DeskResult = {
    props:['result','desk'],
    setup(props){
      const limit=Vue.ref(4);
      const canPreview=item=>props.desk.collab.enabled && item.project_id && ['stories','versions'].includes(item.kind);
      return {names,limit,canPreview};
    },
    template:`
      <div class="desk-result" :data-intent="result.intent">
        <small v-if="result.mode!=='outline'" class="desk-badge">{{result.mode==='model'?'模型建议 · 请确认':result.mode==='rule'?'请选择用途':result.mode==='analysis'?'方法分析 · 仅供参考':'业务数据直答 · 未调用模型'}}</small>
        <ai-receipt :result="result" :progress="result.progress"></ai-receipt>
        <skill-receipt :methods="result.methods"></skill-receipt>
        <div v-if="result.action==='collaboration' && desk.collab.enabled" class="desk-links">
          <button type="button" :disabled="desk.busy" @click="desk.collab.show()">打开任务协作</button>
        </div>
        <div v-if="result.action==='panorama'" class="desk-links">
          <button type="button" :disabled="desk.busy" @click="desk.story.show(result.items[0],result.section,'',result.context.project_id,result.panorama_query)">{{result.section==='inbox'?'我的复核待办':'打开需求全景'}}</button>
        </div>
        <div v-if="result.choices" class="desk-links">
          <button type="button" class="desk-choice" v-for="c in result.choices" :key="c.intent" :disabled="desk.busy"
            @click="desk.ask(result.question,c.intent)">{{c.label}}</button>
        </div>
        <div v-if="result.can_classify" class="desk-suggest">
          <button type="button" class="desk-link" :disabled="desk.busy" @click="desk.ask(result.question,'',true)">用模型识别</button>
          仅提交本条问题，按当前模式可能发送到云端。
        </div>
        <div v-if="result.items?.length" class="desk-rows">
          <div v-for="item in result.items.slice(0,limit)" :key="item.kind+':'+item.id"
            :class="canPreview(item)?'wc-target':'desk-row'">
            <button type="button" class="desk-item" :disabled="desk.busy" @click="desk.open(result,item)">
              <span><small>{{item.project ? item.project+' · ' : ''}}{{names[item.kind]}} #{{item.id}}</small>
                <b>{{item.title}}</b><span>{{item.detail}}</span></span><i aria-hidden="true">→</i>
            </button>
            <button v-if="item.kind==='stories' && desk.story?.enabled && result.action!=='panorama'" type="button" class="wc-trigger" :disabled="desk.busy" @click="desk.story.show(item)">需求全景</button>
            <button v-if="canPreview(item)" type="button" class="wc-trigger" :disabled="desk.busy"
              @click="desk.collab.show(item)">{{desk.collab.active(item)?'查看协作':'启动协作'}}</button>
          </div>
          <button type="button" class="desk-link" v-if="result.items.length>limit" @click="limit=result.items.length">展开其余 {{result.items.length-limit}} 项</button>
          <small v-if="result.total>result.items.length">显示前 {{result.items.length}} 项，可补充名称或编号缩小范围。</small>
        </div>
        <div class="desk-links" v-if="result.hints?.length">
          <button v-if="result.intent==='prd'||result.intent==='review'" type="button" class="desk-primary" :disabled="desk.busy"
            @click="desk.open(result,null,result.intent==='prd'?'new_prd':'new_review')">{{result.intent==='prd'?'新建 PRD':'发起在线评审'}}</button>
          <template v-if="result===desk.home.turns.at(-1)?.result">
            <button type="button" v-for="hint in result.hints" :key="hint" :disabled="desk.busy" @click="desk.ask(hint)">{{hint}}</button>
          </template>
        </div>
      </div>`
  };
  const DeskPanel = {
    props:['desk'], components:{DeskResult},
    setup(props) {
      const s=props.desk.s;
      const turns=computed(()=>props.desk.home.turns.filter(t=>t.result));
      return {s,turns,send:()=>props.desk.ask(s.input)};
    },
    template:`
      <button type="button" v-if="s.collapsed" class="desk-reopen" @click="s.collapsed=false">继续追问</button>
      <aside v-else class="desk-panel" aria-label="小卡角色助手">
        <header><b>✦ 小卡</b><button class="desk-link" @click="desk.goHome()">回到首页</button>
          <button class="desk-link" @click="s.collapsed=true">收起助手</button></header>
        <div class="desk-scroll" aria-live="polite">
          <section v-for="(turn,i) in turns" :key="i">
            <div class="desk-question">{{turn.result.question}}</div>
            <strong>{{turn.label}}</strong>
            <p>{{turn.text}}</p>
            <desk-result :result="turn.result" :desk="desk"/>
          </section>
        </div>
        <footer>
          <p v-if="desk.home.error" role="alert">{{desk.home.error}}</p>
          <div v-if="s.focus" class="desk-focus"><span :title="s.focus">{{s.focus}}</span><button class="desk-link" @click="desk.clearScope()" :disabled="desk.busy">清除范围</button></div>
          <textarea v-model="s.input" v-ghost="{channel:'home',hint:desk.hint,context:'followup',disabled:desk.busy}" aria-label="继续追问" placeholder="继续追问，Shift + Enter 换行" rows="2" maxlength="4000"
            :disabled="desk.busy" @keydown.enter="$enter($event,send)"></textarea>
          <div><button class="desk-link" @click="desk.clear()" :disabled="desk.busy">新对话</button>
            <button class="desk-primary" :disabled="desk.busy||!s.input.trim()" @click="send">{{desk.busy?'处理中…':'发送'}}</button></div>
        </footer>
      </aside>`
  };
  return {scopeFor,DeskPanel,DeskResult,useAssistant,SkillReceipt};
})();
