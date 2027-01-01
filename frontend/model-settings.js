// The server returns only the active mode's routes and non-secret credential state.
window.ModelSettings = {
  props:['api'],
  components:{ModelEvaluation: {
    props:['api','settings','activeMode','locked'],
    emits:['busy'],
    setup(props,{emit}) {
      const {ref,computed,watch,onBeforeUnmount}=Vue;
      const samples=computed(()=>props.settings.eval_samples);
      const sampleId=ref(samples.value[0]?.id||'custom');
      const sample=computed(()=>samples.value.find(item=>item.id===sampleId.value));
      const custom=ref(''),running=ref(false),stop=ref(false),results=ref([]),note=ref('');
      const selected=ref([]),outdated=ref(false);
      const models=computed(()=>(props.settings.scenes.find(s=>s.key==='kasiqa.analyze')?.options||[])
        .filter(opt=>opt.provider==='openai'||opt.id==='deepseek:deepseek-flash'));
      const available=computed(()=>models.value.filter(m=>m.available));
      const defaults=['openai:gpt-6-luna','openai:gpt-6.1-terra','openai:gpt-6.2-sol'];
      const chosen=computed(()=>selected.value.map(id=>available.value.find(m=>m.id===id)).filter(Boolean));
      const warning=computed(()=>{
        if(props.activeMode==='local'||props.settings.mode==='local')return '当前使用本地模式，无法向云端发送评测样本。';
        if(props.settings.cloud_data_allowed===false)return '服务器已关闭云端数据传输。';
        if(outdated.value)return '配置已变更，请刷新配置后再试。';
        if(!available.value.length)return '请先在「云端密钥」中配置 OpenAI 或 DeepSeek。';
        return '';
      });
      const disabled=computed(()=>running.value||props.locked||!!warning.value);
      const ready=computed(()=>!disabled.value&&chosen.value.length&&(sample.value||custom.value.trim()));
      const done=computed(()=>results.value.filter(r=>r.answer!=null||r.error).length);
      const n=v=>v==null?'—':v.toLocaleString('zh-CN');
      const fee=v=>v==null?'未计价':v>0&&v<0.000001?'低于 ¥0.000001':'¥'+v.toLocaleString('zh-CN',{maximumFractionDigits:6});
      const misses=r=>r.checks.filter(c=>!c.hit).map(c=>c.label);
      let disposed=false;
      onBeforeUnmount(()=>{disposed=true;});
      function clearResults(){ results.value=[];note.value=''; }
      watch([sampleId,custom,selected],clearResults);
      watch(()=>props.settings,()=>{
        outdated.value=false;
        const ids=available.value.map(m=>m.id);
        selected.value=defaults.filter(id=>ids.includes(id));
        if(!selected.value.length&&ids.length)selected.value=[ids[0]];
      },{immediate:true});

      // Freeze the input before consent. Run one request at a time so stopping
      // prevents further charges without implying cancellation of in-flight work.
      async function start() {
        if(!ready.value)return;
        const payload={revision:props.settings.revision,confirmed:true,
          ...(sample.value?{sample_id:sample.value.id}:{text:custom.value.trim()})};
        const selection=chosen.value;
        const providers=[...new Set(selection.map(m=>m.provider==='openai'?'OpenAI':'DeepSeek'))];
        const name=sample.value?'「'+sample.value.title+'」':'自定义需求';
        running.value=true;stop.value=false;emit('busy',true);
        try{
          await ElementPlus.ElMessageBox.confirm(
            '将'+name+'发送到 '+providers.join(' 和 ')+'，共 '+selection.length+' 次云端调用，可能产生 API 费用。\n'
            +selection.map(m=>m.label).join('、')+'\n请确认已脱敏并有权外发。评测不会更改场景配置。',
            '确认模型对比评测',{confirmButtonText:'确认评测',cancelButtonText:'取消',closeOnClickModal:false,
              customClass:'models-confirm',autofocus:false});
          if(disposed||warning.value)return;
          clearResults();
          results.value=selection.map(model=>({model:model.id,label:model.label,state:'等待中'}));
          for(const row of results.value){
            if(disposed||stop.value||warning.value)break;
            row.state='评测中…';
            try{
              const result=await props.api('/api/platform/models/evaluate',{
                method:'POST',json:{...payload,model:row.model},quiet:true});
              Object.assign(row,result);
            }catch(e){
              row.error=e.message||'评测失败，请检查网络或模型配置。';
              if(e.status===409)outdated.value=true;
              if([401,403,409].includes(e.status))break;
            }
          }
          for(const row of results.value)if(row.state==='等待中')row.state='已停止';
          note.value='已完成 '+done.value+' / '+selection.length+' 次调用'+
            (done.value<selection.length?'，后续评测已停止。':'');
        }catch(e){
          if(e!=='cancel'&&e!=='close')note.value='无法开始评测，请刷新后重试。';
        }finally{
          running.value=false;emit('busy',false);
        }
      }
      return {sampleId,sample,samples,custom,selected,models,disabled,warning,ready,chosen,start,
        running,results,note,done,stop,clearResults,n,fee,misses};
    },
    template:`
    <details class="ms-card ms-eval">
      <summary>模型对比评测<span class="ms-caption">用同一条需求对比回答、耗时、Token 和费用</span></summary>
      <p v-if="warning" role="alert" class="ms-warning">{{warning}}</p>
      <div class="ms-eval-inputs">
        <section>
          <label for="ms-sample">评测样本</label>
          <select v-model="sampleId" id="ms-sample" :disabled="running">
            <option v-for="s in samples" :key="s.id" :value="s.id">#{{s.id}} · {{s.title}}</option>
            <option value="custom">自定义脱敏需求</option>
          </select>
          <template v-if="sample">
            <p>按历史场景改写的脱敏示例，不读取需求原文。</p>
            <div class="ms-sample-text">{{sample.text}}</div>
            <p v-if="sample.checks?.length">核对词　{{sample.checks.join('、')}}</p>
          </template>
          <template v-else>
            <textarea aria-label="脱敏需求" v-model="custom" maxlength="4000" rows="4" :disabled="running" spellcheck="false"
              placeholder="粘贴已获准外发的需求，移除客户信息、密钥和敏感内容。"></textarea>
            <p>{{custom.length}} / 4,000 字</p>
          </template>
        </section>
        <fieldset :disabled="disabled">
          <legend>对比模型 · 已选 {{chosen.length}} 款</legend>
          <div class="ms-checks">
            <label v-for="m in models" :key="m.id">
              <input type="checkbox" :value="m.id" v-model="selected" :disabled="!m.available">
              {{m.label}}<small v-if="!m.available">未配置密钥</small>
            </label>
          </div>
        </fieldset>
      </div>
      <div class="ms-actions">
        <el-button type="primary" v-if="!running" :disabled="!ready" @click="start">开始评测</el-button>
        <el-button v-else :disabled="stop" @click="stop=true">{{stop?'正在等待当前调用完成':'停止后续评测'}}</el-button>
        <button v-if="results.length&&!running" type="button" @click="clearResults">清空结果</button>
        <span class="ms-caption" role="status">{{running?'已完成 '+done+' / '+chosen.length+' 次调用':note}}</span>
      </div>
      <p>每款模型单独生成测试点和待澄清问题，输出上限 4,096 Token，含推理。回答仅在本页展示。关键词命中仅供参考，请人工核对业务规则和遗漏项。</p>
      <div v-if="results.length" class="ms-results">
        <article v-for="r in results" :key="r.model">
          <strong>{{r.label}}</strong>
          <p v-if="r.error" class="ms-error">{{r.error}}</p>
          <template v-else-if="r.answer!=null">
            <p>{{n(r.elapsed_ms)}} ms · 估算 {{fee(r.cost)}} <span v-if="r.truncated" class="ms-problem">已截断</span></p>
            <p>Token　输入 {{n(r.input_tokens)}} · 缓存 {{n(r.cached_tokens)}} · 输出 {{n(r.output_tokens)}}</p>
            <p v-if="r.checks?.length">命中 {{r.checks.length-misses(r).length}} / {{r.checks.length}}
              <span class="ms-problem" v-if="misses(r).length">未命中　{{misses(r).join('、')}}</span>
            </p>
            <div class="ms-answer">{{r.answer}}</div>
          </template>
          <p v-else>{{r.state}}</p>
        </article>
      </div>
    </details>`
  }},
  setup(props) {
    const {ref,computed,onMounted,onBeforeUnmount,nextTick}=Vue;
    const url='/api/platform/models';
    const modelRevision=Vue.inject('modelRevision',ref(0));
    const followDefault=Vue.inject('followNewModelDefault',null);
    const activeMode=Vue.inject('modelMode',ref(null));
    const settings=ref(null), loading=ref(false), pending=ref(false), stale=ref(false), error=ref('');
    const editing=ref(''), secret=ref(''), password=ref(null);
    const keyHelp=ref(false);
    const evaluating=ref(false);
    const busy=computed(()=>loading.value||pending.value||evaluating.value);
    const locked=computed(()=>busy.value||stale.value);
    const allowKeys=ref(window.isSecureContext===true);
    const transportNotice='仅允许在本机或通过 HTTPS 修改密钥';
    const modes={
      local:{name:'本地模式',hint:'只在本机推理，不会自动转到云端。',path:'M4 3h16a1 1 0 0 1 1 1v12H3V4a1 1 0 0 1 1-1ZM8 21h8m-4-5v5'},
      hybrid:{name:'混合模式',hint:'默认在本机提取测试点，用云端生成用例。',path:'M3 6h18l-4-4m4 4-4 4M21 18H3l4-4m-4 4 4 4'},
      cloud:{name:'云端模式',hint:'生成任务使用云端模型，按服务商计费。',path:'M6 19a5 5 0 0 1-.9-9.9 7 7 0 0 1 13.5 1.5A4.2 4.2 0 0 1 18 19H6Z'},
      chatgpt:{name:'ChatGPT 模式',hint:'默认全部场景使用 OpenAI，可单独切换到 DeepSeek 等模型。',path:'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 3v-3a2 2 0 0 1-1-2V6a2 2 0 0 1 2-2Zm7 3 1.2 2.8L16 11l-2.8 1.2L12 15l-1.2-2.8L8 11l2.8-1.2L12 7Z'}
    };
    const embeddingNames={off:'未开启',local:'本地',openai:'云端'};
    const current=scene=>scene.options.find(opt=>opt.id===scene.model);
    function source(option){
      if(!option)return '未配置';
      if(option.id==='auto')return '自动';
      if(option.provider==='off')return '关闭';
      return option.provider==='local'?'本地':'云端';
    }
    const missing=computed(()=>settings.value.scenes.filter(s=>!current(s)?.available).length);
    const openai=computed(()=>settings.value?.credentials.find(c=>c.id==='openai'));
    const visionNotice=computed(()=>settings.value?.credentials.some(c=>c.id==='vision'&&c.configured)
      ? '「云端视觉」的密钥不会自动用于 ChatGPT 模式。' : '');
    // Check only unambiguous prefixes on the official host. Compatible gateways may use them too.
    const wrongProvider=computed(()=>editing.value==='chat'&&settings.value?.credentials.some(
      c=>c.id==='chat'&&c.host==='api.deepseek.com')&&/^sk-(?:proj|svcacct)-/.test(secret.value.trim()));
    // A previous server may still return one default for all scenes.
    const defaultFor=scene=>settings.value.chatgpt_defaults?.[scene.key]??settings.value.chatgpt_default;
    // Local mode omits the cloud model options, including their display labels.
    const fallbackLabel=id=>id?.startsWith('openai:gpt-')
      ? id.replace('openai:gpt-','GPT-').replace(/-([a-z])/,(_,letter)=>' '+letter.toUpperCase())
      : id||'OpenAI 默认模型';
    function groupChoices(modelFor) {
      const groups=new Map();
      for(const scene of settings.value.scenes) {
        const id=modelFor(scene);
        if(!groups.has(id)) {
          const label=scene.options.find(m=>m.id===id)?.label||fallbackLabel(id);
          groups.set(id,{id,label,names:[]});
        }
        groups.get(id).names.push(scene.label);
      }
      return Array.from(groups.values());
    }
    const groupLines=groups=>groups.map(g=>g.label+' · '+g.names.join('、'));
    const defaultGroups=computed(()=>groupChoices(defaultFor));
    const gptSummary=computed(()=>settings.value.chatgpt_defaults
      ? '默认按场景使用 '+defaultGroups.value.map(g=>g.label+'（'+g.names.length+' 个场景）').join('、')+'。'
      : '默认使用 '+(defaultGroups.value[0]?.label||fallbackLabel(settings.value.chatgpt_default))+'。');
    const overrideCount=computed(()=>settings.value.mode==='chatgpt'
      ? settings.value.scenes.filter(s=>s.model!==defaultFor(s)).length : 0);
    const recommendedActive=computed(()=>settings.value.scenes.every(s=>s.model===settings.value.recommended[s.key]));
    function applyRecommended() {
      const {scenes,recommended,recommendation_error}=settings.value;
      if(recommendation_error||!openai.value?.configured||recommendedActive.value)return;
      const groups=groupChoices(scene=>recommended[scene.key]);
      const deepseek=groups.filter(g=>g.id.startsWith('deepseek:')).flatMap(g=>g.names);
      const notice=deepseek.length
        ? '「'+deepseek.join('、')+'」的内容将发送到 DeepSeek，其余 '+(scenes.length-deepseek.length)+' 个场景发送到 OpenAI。仅发送获准外发的内容，两家服务均可能收取 API 费用。'
        : '允许传输的文字和图片将发送到 OpenAI，可能产生 API 费用。';
      // Bind confirmation to the displayed routes. Older servers only accept the preset flag.
      const patch={apply_recommended:true};
      if(typeof recommendation_error==='string')patch.recommended={...recommended};
      change('应用推荐搭配',['将覆盖 ChatGPT 模式下的场景选择，仍可逐项调整。其他模式和向量检索保持不变。',
        ...groupLines(groups),notice,policyNote.value].join('\n'),patch,'应用');
    }
    function cloudNotice(mode,scene) {
      if(mode==='local')return '';
      if(settings.value.cloud_data_allowed===false)
        return '服务器已关闭云端数据传输，保存模型配置不会解除限制。';
      let notice='';
      if((!scene||scene==='kasiqa.vision')&&settings.value.cloud_images_allowed===false)
        notice='服务器已关闭附件图片云端传输，切换模型不会解除限制。';
      if(mode!=='hybrid'&&(!scene||scene==='guide.image'))
        notice+='操作指引截图需逐次授权。';
      return notice;
    }
    const policyNote=computed(()=>cloudNotice(settings.value.mode));
    let disposed=false;
    function closeKey() {
      if(password.value)password.value.value='';
      password.value=null; editing.value=''; secret.value=''; keyHelp.value=false;
    }
    async function editKey(id) {
      if(!allowKeys.value||locked.value)return;
      closeKey();
      editing.value=id;
      await nextTick();
      password.value?.focus();
    }
    function fail(e,saving,applyingPreset=false) {
      if(e.status===403 && e.message===transportNotice) {
        allowKeys.value=false; closeKey();
      } else if(e.status===403||e.status===401) {
        settings.value=null; closeKey();
        error.value='当前账号没有管理模型配置的权限。';
      } else if(e.status===409) {
        stale.value=true; closeKey();
        error.value=applyingPreset?'模型配置或推荐搭配已更新，请刷新页面后重新核对模型和服务商。':
          '配置已被其他管理员更新，请刷新配置后重试。';
      } else if(e.status===422||e.status===400) {
        // Request validation errors may echo credential input. Never render them.
        error.value='配置未生效。请检查模型可用性或密钥格式。';
      } else {
        stale.value=true; closeKey();
        error.value=saving?'未能确认配置是否生效，请刷新配置后核对。':'无法获取最新配置，请重新刷新。';
      }
    }
    async function refresh() {
      if(busy.value)return;
      loading.value=true; error.value=''; closeKey();
      try {
        settings.value=await props.api(url,{quiet:true});
        stale.value=false;
      } catch(e) { fail(e,false); }
      finally { loading.value=false; }
    }
    onMounted(refresh);
    onBeforeUnmount(()=>{disposed=true;closeKey();});

    // Never update a selection optimistically. A cancel or rejected PUT leaves
    // the previously active route in place, even if the dialog was slow.
    async function change(title,detail,patch,action='切换') {
      if(locked.value)return;
      pending.value=true;
      const revision=settings.value.revision;
      try {
        const note=patch.mode ? (patch.mode==='local'?'确认后所有用户只能使用本地模式。':'所有普通账号和跟随平台的管理员立即切换，其他管理员保留个人选择。')
          +'\n当前账号将恢复跟随平台。已发出的请求不受影响。' : '确认后对所有用户的新请求立即生效。\n已发出的请求按原配置完成。';
        await ElementPlus.ElMessageBox.confirm(
          detail+'\n'+note,
          title,{confirmButtonText:'确认'+action,cancelButtonText:'取消',closeOnClickModal:false,
            customClass:'models-confirm',autofocus:false}
        );
      } catch {
        if(patch.credential)closeKey();
        pending.value=false;
        return;
      }
      if(disposed)return;
      const returnToMode=keyHelp.value&&patch.credential==='openai';
      error.value=''; closeKey();
      try {
        settings.value=await props.api(url,{method:'PUT',quiet:true,json:{revision,confirmed:true,...patch}});
        if(!disposed && patch.mode)followDefault?.(settings.value.mode);
        if(!disposed) {
          modelRevision.value++;
          ElementPlus.ElMessage.success(returnToMode?'密钥已保存，请确认是否切换到 ChatGPT 模式。':'模型配置已生效');
          if(returnToMode)nextTick(()=>document.getElementById('ms-chatgpt')?.focus());
        }
      } catch(e) { fail(e,true,patch.apply_recommended); }
      finally { pending.value=false; }
    }
    function switchMode(id) {
      const cur=settings.value;
      if(id==='chatgpt'&&!openai.value?.configured){
        // Updated static files can be served before the backend has restarted.
        // A missing OpenAI slot needs an upgrade, not a key in another slot.
        const target=openai.value?'ms-openai-key':'ms-upgrade';
        if(allowKeys.value&&openai.value)editKey('openai');
        keyHelp.value=true;
        nextTick(()=>document.getElementById(target)?.scrollIntoView({block:'nearest'}));
        return;
      }
      if(cur.mode===id)return;
      const details=[modes[cur.mode].name+' → '+modes[id].name,
        id==='local'?'只在本机推理。模型不可用时不会转到云端。':
          id==='chatgpt'?gptSummary.value+'\n默认场景的获准外发内容将发送到 OpenAI，可能产生 API 费用。单独设置的场景仍使用原模型及其服务商。向量检索保持不变。':
          id==='cloud'?'生成任务的内容可能发送到云端并产生费用。':
            '将启用混合模式的场景配置。云端场景可能发送相关内容并产生费用。'];
      if(cloudNotice(id))details.push(cloudNotice(id));
      if((id==='hybrid'||id==='cloud')&&!cur.credentials.find(c=>c.id==='chat')?.configured)
        details.push('尚未配置对话密钥，相关云端模型将不可用。');
      if((id==='local'||id==='hybrid')&&!cur.ollama.online)details.push('Ollama 未连接，本地模型暂不可用。');
      change('切换运行模式',details.join('\n'),{mode:id});
    }
    function resetChatGPT() {
      if(!overrideCount.value||!openai.value?.configured)return;
      change('全部切回 ChatGPT',['将把 ChatGPT 模式下 '+overrideCount.value+' 个场景恢复为默认模型。重置后的配置如下。',
        ...groupLines(defaultGroups.value),
        '允许传输的文字和图片将发送到 OpenAI，可能产生 API 费用。其他模式和向量检索不变。',
        policyNote.value].join('\n'),{reset_chatgpt:true},'重置');
    }
    function switchScene(scene,select) {
      const next=scene.options.find(opt=>opt.id===select.value);
      select.value=scene.model;
      if(!next?.available||next.id===scene.model)return;
      const impact=next.id==='auto'?'将恢复自动选择，本机不可用时可能转到云端并产生费用。':
        next.provider==='off'?'将停用此场景的模型调用。':
        next.provider==='local'?'此场景将在本机推理。':'此场景的内容可能发送到云端并产生费用。';
      const notice=next.id==='auto'||!['off','local'].includes(next.provider)?cloudNotice(settings.value.mode,scene.key):'';
      const detail=(current(scene)?.label||scene.model)+' → '+next.label+'\n'+impact+(notice?'\n'+notice:'');
      change('切换模型 · '+scene.label,detail,{scene:scene.key,model:next.id});
    }
    function updateKey(credential,remove=false) {
      if(!allowKeys.value)return;
      const key=remove?null:secret.value.trim();
      if(!remove&&(!key||wrongProvider.value))return;
      const verb=remove?'清除':'保存';
      const impact=remove?'依赖此密钥的调用将停止使用它，环境变量中的密钥也不会自动启用。':
        '仅向 '+credential.host+' 发起相应请求时使用此密钥。';
      change(verb+' '+credential.label+' 密钥',impact,{credential:credential.id,key},verb);
    }
    return {settings,loading,locked,busy,error,allowKeys,transportNotice,refresh,modes,current,source,missing,embeddingNames,
      switchMode,switchScene,activeMode,editing,secret,password,editKey,closeKey,updateKey,
      openai,keyHelp,visionNotice,wrongProvider,gptSummary,overrideCount,resetChatGPT,policyNote,evaluating,applyRecommended,recommendedActive};
  },
  template:`
  <section class="model-settings" :aria-busy="busy">
    <header class="ms-header">
      <h1>模型配置</h1>
      <el-button :loading="loading" :disabled="busy||!!editing" @click="refresh">刷新配置</el-button>
    </header>
    <p v-if="error" class="ms-error" role="alert">{{error}}</p>
    <p v-if="!settings && loading" role="status">正在读取模型配置…</p>
    <template v-if="settings">
      <p class="ms-scope">普通账号跟随平台默认模式。平台设为本地时，所有账号都只用本地模型。管理员可在页末单独选择个人模式。
        <span v-if="activeMode && activeMode!==settings.mode">此浏览器已指定{{modes[activeMode].name}}。</span>
      </p>
      <div class="ms-modes" role="group" aria-label="平台默认模式">
        <button v-for="(mode,id) in modes" :key="id" :id="'ms-'+id" type="button" :disabled="locked||!!editing"
          :aria-label="mode.name" :aria-pressed="settings.mode===id" @click="switchMode(id)">
          <span><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor"
            stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path :d="mode.path"/></svg>
            <strong>{{mode.name}}</strong><small v-if="settings.mode===id">平台默认</small></span>
          <span class="ms-caption">{{id==='chatgpt'&&!openai?'当前服务需更新，点击查看处理方法。':mode.hint}}</span>
        </button>
      </div>
      <p v-if="keyHelp&&!openai" id="ms-upgrade" class="ms-warning" role="alert">当前服务版本不支持 ChatGPT 模式。请联系管理员更新并重启后端服务，再点「刷新配置」。{{visionNotice}}</p>
      <model-evaluation v-if="settings.eval_samples?.length" :settings="settings" :api="api"
        :active-mode="activeMode" :locked="locked||!!editing" @busy="evaluating=$event"></model-evaluation>
      <div class="ms-content">
        <section class="ms-card ms-routes">
          <h2>场景模型
            <span v-if="settings.mode==='chatgpt'" class="ms-preset">
              <el-button v-if="settings.recommended" size="small" type="primary"
                :disabled="locked||!!editing||!openai?.configured||!!settings.recommendation_error||recommendedActive"
                @click="applyRecommended">{{recommendedActive?'已应用推荐搭配':'应用推荐搭配'}}</el-button>
              <el-button v-if="overrideCount" size="small" type="primary" plain :disabled="locked||!!editing||!openai?.configured"
                @click="resetChatGPT">全部切回 ChatGPT</el-button>
            </span>
          </h2>
          <p>各模式独立保存。确认切换后，新请求立即生效。</p>
          <p v-if="settings.mode==='hybrid'">未单独配置时，首页意图识别、工作方法和产品问答优先使用已配置的 DeepSeek Flash。仅限本地的资料不会外发。选「自动」时本地优先，固定本地后不转云端。</p>
          <p v-if="settings.mode==='chatgpt'">{{gptSummary}}{{overrideCount?'当前有 '+overrideCount+' 个场景与默认设置不同，切换模式后仍会保留。':'可通过下拉框为单个场景选择其他模型。'}}</p>
          <p v-if="settings.mode==='chatgpt'&&settings.recommendation_error" class="ms-warning" role="alert">推荐搭配暂不可用。{{settings.recommendation_error}}</p>
          <p v-if="policyNote" :class="{'ms-warning':settings.cloud_data_allowed===false||settings.cloud_images_allowed===false}">{{policyNote}}</p>
          <p v-if="missing" class="ms-warning">{{missing}} 个场景暂不可用，请检查模型或密钥。</p>
          <div class="ms-route" v-for="scene in settings.scenes" :key="scene.key">
            <div class="ms-title"><strong>{{scene.label}}</strong>
              <span class="ms-chip" :class="{local:current(scene)?.provider==='local' && scene.model!=='auto'}">{{source(current(scene))}}</span>
            </div>
            <div>
              <select :aria-label="scene.label+'模型'" :value="scene.model" :disabled="locked||!!editing||scene.options.length<2"
                :title="scene.resolved?'首选模型 · '+scene.resolved:''"
                @change="switchScene(scene,$event.target)">
                <option v-for="opt in scene.options" :value="opt.id" :key="opt.id" :disabled="!opt.available">
                  {{opt.label}}{{opt.available||scene.model===opt.id?'':' · '+opt.reason}}
                </option>
              </select>
              <span class="ms-problem" v-if="!current(scene)?.available">{{current(scene)?.reason||'模型暂不可用'}}</span>
              <span class="ms-problem" v-else-if="scene.model==='auto' && !settings.ollama.models.includes(scene.resolved)">
                首选本地模型不可用，请求可能转到云端。
              </span>
            </div>
          </div>
          <div class="ms-index">
            <strong>向量检索</strong><span>{{embeddingNames[settings.embedding.provider]}} {{settings.embedding.model}}</span>
            <span class="ms-caption">沿用现有索引配置。本地模式禁用远端向量服务。</span>
          </div>
        </section>
        <aside class="ms-services">
          <section class="ms-card">
            <h2>本机模型<span class="ms-status" :class="{online:settings.ollama.online}">Ollama {{settings.ollama.online?'已连接':'未连接'}}</span></h2>
            <div v-if="settings.ollama.models.length" class="ms-ollama">
              <code v-for="model in settings.ollama.models" :key="model">{{model}}</code>
            </div>
            <p v-else>{{settings.ollama.online?'没有检测到已安装的模型。':'请启动本机 Ollama，再刷新配置。'}}</p>
            <p v-if="settings.ollama.online">本地推理不产生 API 费用。</p>
          </section>
          <section class="ms-card">
            <h2>云端密钥</h2>
            <p v-if="allowKeys">密钥仅可替换或清除，保存后不显示原文。</p>
            <p v-else class="ms-warning" role="alert">{{transportNotice}}。</p>
            <section class="ms-provider" v-for="cred in settings.credentials" :key="cred.id">
              <div class="ms-title"><strong>{{cred.label}}</strong>
                <span class="ms-status" :class="{online:cred.configured && cred.readable!==false}">{{!cred.configured?'未配置':cred.readable===false?'已配置 · 解密失败':cred.source==='env'?'环境变量 · 本机可用':'已配置 · 本机可用'}}</span>
              </div>
              <p v-if="cred.configured && cred.readable===false" class="ms-warning" role="alert">请核对服务的 DATA_DIR、原 model-secrets.key 文件及权限，勿清除密钥。修复后刷新配置。</p>
              <span class="ms-caption">{{cred.host}}</span>
              <div v-if="cred.id==='openai'" id="ms-openai-key">
                <p v-if="keyHelp" role="alert" class="ms-warning">请先添加 OpenAI 密钥，再选择 ChatGPT 模式。{{visionNotice}}{{allowKeys?'':transportNotice+'。'}}</p>
                <p><a href="https://platform.openai.com/api-keys" target="_blank" rel="noopener noreferrer">获取 OpenAI API Key ↗</a><br>API 单独计费。符合条件的 Pro 或 Business 用户可在
                  <a href="https://platform.openai.com/settings/organization/billing/overview" target="_blank" rel="noopener noreferrer">Billing ↗</a> 领取 API 额度。</p>
              </div>
              <span class="ms-caption" v-if="cred.id==='embed' && settings.embedding.provider!=='openai'">添加密钥不会切换当前向量索引。</span>
              <form v-if="editing===cred.id" @submit.prevent="updateKey(cred)">
                <input type="password" :aria-label="cred.label+' API Key'" autocomplete="new-password" spellcheck="false"
                  :aria-invalid="wrongProvider" :aria-describedby="wrongProvider?'ms-wrong-provider':null"
                  :ref="el=>{if(el)password=el}" v-model="secret" :disabled="locked" placeholder="输入新的 API Key">
                <p v-if="wrongProvider" id="ms-wrong-provider" class="ms-warning" role="alert">这是 OpenAI 格式的密钥，请在「云端密钥 → OpenAI」中添加。此处仅填写 DeepSeek 密钥。</p>
                <div class="ms-actions">
                  <el-button size="small" type="primary" native-type="submit" :disabled="locked||!secret.trim()||wrongProvider">保存密钥</el-button>
                  <el-button size="small" :disabled="busy" @click="closeKey">取消</el-button>
                </div>
              </form>
              <div v-else class="ms-actions">
                <button type="button" :aria-label="(cred.configured?'修改 ':'添加 ')+cred.label+' 密钥'"
                  :disabled="!allowKeys||locked||!!editing" @click="editKey(cred.id)">{{cred.configured?'修改密钥':'添加密钥'}}</button>
                <button v-if="cred.configured" type="button" :aria-label="'清除 '+cred.label+' 密钥'"
                  :disabled="!allowKeys||locked||!!editing" @click="updateKey(cred,true)">清除</button>
              </div>
            </section>
          </section>
        </aside>
      </div>
      <details v-if="settings.openai_rates?.length" class="ms-card ms-rates">
        <summary>OpenAI 计价说明<span class="ms-caption">美元 / 百万 Token · 估算汇率 1 美元 ≈ {{settings.usd_cny_rate}} 元</span></summary>
        <p>总输入包含缓存，超过阈值时整次调用使用长上下文价格。已配置人民币单价的模型优先按配置计价。估算未扣除赠送额度，以服务商账单为准。</p>
        <div class="ms-rate-table">
          <table>
            <thead><tr><th>模型</th><th>输入范围</th><th>输入</th><th>缓存命中</th><th>缓存写入</th><th>输出</th></tr></thead>
            <tbody v-for="r in settings.openai_rates" :key="r.model">
              <tr><th :rowspan="r.long_after?2:1">{{r.model}}<span v-if="r.configured" class="ms-chip">配置价</span></th>
                <td>{{r.long_after?'≤ '+r.long_after.toLocaleString('zh-CN'):'不限档位'}}</td>
                <td>{{r.input}}</td><td>{{r.cached_input}}</td><td>{{r.cache_write_input??'—'}}</td><td>{{r.output}}</td></tr>
              <tr v-if="r.long_after"><td>&gt; {{r.long_after.toLocaleString('zh-CN')}}</td>
                <td>{{r.long_input}}</td><td>{{r.long_cached_input}}</td><td>{{r.long_cache_write_input??'—'}}</td><td>{{r.long_output}}</td></tr>
            </tbody>
          </table>
        </div>
      </details>
    </template>
  </section>`
};
