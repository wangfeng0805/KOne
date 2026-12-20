// The server returns only the active mode's routes and non-secret credential state.
window.ModelSettings = {
  props:['api'],
  setup(props) {
    const {ref,computed,onMounted,onBeforeUnmount,nextTick}=Vue;
    const url='/api/platform/models';
    const modelRevision=Vue.inject('modelRevision',ref(0));
    const followDefault=Vue.inject('followNewModelDefault',null);
    const activeMode=Vue.inject('modelMode',ref(null));
    const settings=ref(null), loading=ref(false), pending=ref(false), stale=ref(false), error=ref('');
    const editing=ref(''), secret=ref(''), password=ref(null);
    const busy=computed(()=>loading.value||pending.value);
    const locked=computed(()=>busy.value||stale.value);
    const allowKeys=ref(window.isSecureContext===true);
    const transportNotice='仅允许在本机或通过 HTTPS 修改密钥';
    const modes={
      local:{name:'本地模式',hint:'只在本机推理，不会自动转到云端。',path:'M4 3h16a1 1 0 0 1 1 1v12H3V4a1 1 0 0 1 1-1ZM8 21h8m-4-5v5'},
      hybrid:{name:'混合模式',hint:'默认在本机提取测试点，用云端生成用例。',path:'M3 6h18l-4-4m4 4-4 4M21 18H3l4-4m-4 4 4 4'},
      cloud:{name:'云端模式',hint:'生成任务使用云端模型，按服务商计费。',path:'M6 19a5 5 0 0 1-.9-9.9 7 7 0 0 1 13.5 1.5A4.2 4.2 0 0 1 18 19H6Z'}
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
    let disposed=false;
    function closeKey() {
      if(password.value)password.value.value='';
      password.value=null; editing.value=''; secret.value='';
    }
    async function editKey(id) {
      if(!allowKeys.value||locked.value)return;
      closeKey();
      editing.value=id;
      await nextTick();
      password.value?.focus();
    }
    function fail(e,saving) {
      if(e.status===403 && e.message===transportNotice) {
        allowKeys.value=false; closeKey();
      } else if(e.status===403||e.status===401) {
        settings.value=null; closeKey();
        error.value='当前账号没有管理模型配置的权限。';
      } else if(e.status===409) {
        stale.value=true; closeKey();
        error.value='配置已被其他管理员更新，请刷新配置后重试。';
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
      error.value=''; closeKey();
      try {
        settings.value=await props.api(url,{method:'PUT',quiet:true,json:{revision,confirmed:true,...patch}});
        if(!disposed && patch.mode)followDefault?.(settings.value.mode);
        if(!disposed) { modelRevision.value++; ElementPlus.ElMessage.success('模型配置已生效'); }
      } catch(e) { fail(e,true); }
      finally { pending.value=false; }
    }
    function switchMode(id) {
      const cur=settings.value;
      if(cur.mode===id)return;
      const details=[modes[cur.mode].name+' → '+modes[id].name,
        id==='local'?'只在本机推理。模型不可用时不会转到云端。':
          id==='cloud'?'生成任务的内容将发送到云端，可能产生费用。':
            '将启用混合模式的场景配置。云端场景会发送相关内容并可能产生费用。'];
      if(id!=='local'&&!cur.credentials.find(c=>c.id==='chat')?.configured)
        details.push('尚未配置对话密钥，相关云端模型将不可用。');
      if(id!=='cloud'&&!cur.ollama.online)details.push('Ollama 未连接，本地模型暂不可用。');
      change('切换运行模式',details.join('\n'),{mode:id});
    }
    function switchScene(scene,select) {
      const next=scene.options.find(opt=>opt.id===select.value);
      select.value=scene.model;
      if(!next?.available||next.id===scene.model)return;
      const impact=next.id==='auto'?'将恢复自动选择，本机不可用时可能转到云端并产生费用。':
        next.provider==='off'?'将停用此场景的模型调用。':
        next.provider==='local'?'此场景将在本机推理。':'此场景的内容将发送到云端，可能产生费用。';
      const detail=(current(scene)?.label||scene.model)+' → '+next.label+'\n'+impact;
      change('切换模型 · '+scene.label,detail,{scene:scene.key,model:next.id});
    }
    function updateKey(credential,remove=false) {
      if(!allowKeys.value)return;
      const key=remove?null:secret.value.trim();
      if(!remove&&!key)return;
      const verb=remove?'清除':'保存';
      const impact=remove?'依赖此密钥的调用将停止使用它，环境变量中的密钥也不会自动启用。':
        '仅向 '+credential.host+' 发起相应请求时使用此密钥。';
      change(verb+' '+credential.label+' 密钥',impact,{credential:credential.id,key},verb);
    }
    return {settings,loading,locked,busy,error,allowKeys,transportNotice,refresh,modes,current,source,missing,embeddingNames,
      switchMode,switchScene,activeMode,editing,secret,password,editKey,closeKey,updateKey};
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
        <button v-for="(mode,id) in modes" :key="id" type="button" :disabled="locked||!!editing"
          :aria-label="mode.name" :aria-pressed="settings.mode===id" @click="switchMode(id)">
          <span><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor"
            stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path :d="mode.path"/></svg>
            <strong>{{mode.name}}</strong><small v-if="settings.mode===id">平台默认</small></span>
          <span class="ms-caption">{{mode.hint}}</span>
        </button>
      </div>
      <div class="ms-content">
        <section class="ms-card ms-routes">
          <h2>场景模型</h2>
          <p>各模式独立保存。确认切换后，新请求立即生效。</p>
          <p v-if="settings.mode==='hybrid'">自动选择时，本地任务失败可转云端。固定本地模型后不会转云端。</p>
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
                <span class="ms-status" :class="{online:cred.configured}">{{cred.source==='env'?'环境变量':cred.configured?'已配置':'未配置'}}</span>
              </div>
              <span class="ms-caption">{{cred.host}}</span>
              <span class="ms-caption" v-if="cred.id==='embed' && settings.embedding.provider!=='openai'">添加密钥不会切换当前向量索引。</span>
              <form v-if="editing===cred.id" @submit.prevent="updateKey(cred)">
                <input type="password" :aria-label="cred.label+' API Key'" autocomplete="new-password" spellcheck="false"
                  :ref="el=>{if(el)password=el}" v-model="secret" :disabled="locked" placeholder="输入新的 API Key">
                <div class="ms-actions">
                  <el-button size="small" type="primary" native-type="submit" :disabled="locked||!secret.trim()">保存密钥</el-button>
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
    </template>
  </section>`
};
