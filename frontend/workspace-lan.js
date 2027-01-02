// The per-account browser credential is separate from both the login and desktop key.
window.WorkspaceLan=(()=>{
  const {reactive,ref,computed,watch,inject,onMounted,onBeforeUnmount}=Vue;
  const enabled=location.protocol==='http:'&&!window.isSecureContext;
  const base='/api/workspace-device/lan';
  function create({api,user,token}){
    const initial=()=>({rows:[],selected:'',open:false,mode:'ask',changing:'',revision:0,all:false,previous:[],busy:false,error:'',link:'',copy:''});
    const s=reactive(initial());
    const admin=computed(()=>user.value?.role==='admin');
    const key=()=>'kasi:lan:'+user.value?.id;
    let epoch=0,sequence=0,expiry;
    function browserHeaders(issue=false){
      if(!enabled||!user.value)return {};
      const store=key()+':browser';
      try{
        let id=localStorage.getItem(store);
        if(!/^[0-9a-f]{64}$/.test(id||'')&&issue){
          id=Array.from(crypto.getRandomValues(new Uint8Array(32)),n=>n.toString(16).padStart(2,'0')).join('');
          localStorage.setItem(store,id);
        }
        if(/^[0-9a-f]{64}$/.test(id||''))return {'X-Kasi-Browser':id};
      }catch{}
      return {};
    }
    function choose(id){
      s.selected=id;
      try{
        if(id)localStorage.setItem(key(),id);
        else localStorage.removeItem(key());
      }catch{}
    }
    watch([()=>user.value?.id,token],()=>{
      ++epoch;
      clearTimeout(expiry);
      Object.assign(s,initial());
      if(enabled&&user.value)try{s.selected=localStorage.getItem(key())||''}catch{}
    },{flush:'sync',immediate:true});
    // Notice a remote unbind even when only a result card is visible.
    let monitor;
    const check=()=>{if(s.selected&&!document.hidden&&!s.busy&&!s.open)refresh()};
    onMounted(()=>{
      check();
      monitor=setInterval(check,15000);
      document.addEventListener('visibilitychange',check);
    });
    onBeforeUnmount(()=>{
      ++epoch;clearTimeout(expiry);clearInterval(monitor);
      document.removeEventListener('visibilitychange',check);
    });
    const here=row=>row.mine&&row.origin===location.origin;
    const active=computed(()=>s.rows.find(r=>here(r)&&r.id===s.selected&&r.state==='active'));
    const readLabel=computed(()=>active.value?.trusted?'持续授权':'每次确认');
    async function refresh(){
      const n=++sequence,e=epoch;
      if(!user.value)return;
      try{
        const rows=await api(base+'/devices'+(s.all?'?all_devices=true':''),{quiet:true,cache:'no-store',headers:browserHeaders()});
        if(e!==epoch||n!==sequence)return;
        const last=active.value;
        s.rows=rows;
        if(last&&last.trusted!==active.value?.trusted)s.revision++;
        if(s.selected&&!active.value)choose('');
        if(rows.some(r=>here(r)&&r.code&&!s.previous?.includes(r.id)))s.link='';
        return true;
      }catch(err){
        if(e===epoch&&n===sequence)s.error=err.message;
      }
    }
    async function update(method,path,json,done){
      if(s.busy)return;
      const e=epoch;
      s.busy=true;s.error='';
      try{
        const result=await api(base+path,{method,json,quiet:true,headers:browserHeaders(json?.mode==='continuous')});
        if(e!==epoch)return;
        done(result);
        await refresh();
      }catch(err){
        if(e===epoch)s.error=err.message;
      }finally{if(e===epoch)s.busy=false}
    }
    function invite(){
      return update('POST','/invite',{mode:s.mode},({link,ttl})=>{
        s.link=link;s.copy='';s.previous=s.rows.map(r=>r.id);
        clearTimeout(expiry);
        expiry=setTimeout(()=>{if(s.link){s.link='';s.error='绑定信息已过期，请重新生成。'}},ttl*1000);
      });
    }
    async function request(scope,current,action,args){
      const device=s.selected,e=epoch,revision=s.revision;
      if(!device)throw Object.assign(new Error('请先绑定或选择设备。'),{offline:true,beforeChoice:true});
      try{
        const result=await api(base+'/execute',{method:'POST',quiet:true,headers:browserHeaders(),json:{device,...scope,action,args}});
        if(!current()||device!==s.selected||e!==epoch||revision!==s.revision)throw new Error('设备或账号已切换，请重试。');
        return result;
      }catch(err){
        if(action==='validate'&&err.status===400&&err.message.startsWith('电脑端未同意')){
          err.declined=true;
          err.message='电脑端未同意，本次未发送给 AI。可重新选择片段。';
        }
        if(err.status===409||err.status===404){
          err.offline=true;
          err.beforeChoice=err.status===409&&err.message.includes('离线');
          await refresh();
          // Device revocation should not be interpreted as a deleted product.
          if(device!==s.selected)err.status=409;
        }
        throw err;
      }
    }
    return {s,admin,enabled,here,active,readLabel,refresh,choose,invite,update,request};
  }

  const Devices={
    props:{manage:Boolean},
    setup(props){
      const lan=inject('workspaceLan');
      const {s,admin,here,active,invite,refresh,choose,update}=lan;
      const field=ref(null),editing=ref(''),removing=ref(''),name=ref('');
      let timer;
      onMounted(()=>{
        if(!props.manage)return;
        refresh();
        timer=setInterval(()=>{if(!document.hidden&&!s.busy)refresh()},2200);
      });
      onBeforeUnmount(()=>{
        clearInterval(timer);s.link='';s.error='';s.mode='ask';
        if(s.all){s.rows=s.rows.filter(r=>r.mine);s.all=false;refresh()}
      });
      function copy(){
        field.value.focus();
        field.value.select();
        let ok=false;
        try{ok=document.execCommand('copy')}catch{}
        s.copy=ok?'已复制，请切换到助手。':'已选中，请按 Ctrl+C 或 ⌘C 复制。';
      }
      const rows=computed(()=>s.rows.filter(row=>props.manage||here(row)));
      function approve(row){
        update('POST','/devices/'+row.id+'/approve',{code:row.code},()=>choose(row.id));
      }
      async function changeMode(row){
        if(s.busy)return;
        const mode=row.mode==='continuous'?'ask':'continuous';
        s.changing=row.id;
        try{
          await update('POST','/devices/'+row.id+'/mode',{mode},()=>{});
        }finally{s.changing=''}
      }
      function rename(row){
        update('PATCH','/devices/'+row.id,{name:name.value.trim()},()=>{editing.value=''});
      }
      function revoke(row){
        update('DELETE','/devices/'+row.id,undefined,()=>{
          if(s.selected===row.id)choose('');
          removing.value='';
        });
      }
      return {s,admin,here,active,enabled,rows,invite,changeMode,field,copy,editing,removing,name,approve,rename,revoke,
        choose,refresh,origin:location.origin,when:at=>new Date(at*1000).toLocaleString('zh-CN')};
    },
    template:`
      <div class="lan-list">
        <div class="lan-line" v-if="manage">
          <b>{{s.all?'全部设备':'我的设备'}}</b>
          <button type="button" v-if="admin" @click="s.all=!s.all;refresh()">{{s.all?'只看我的':'全部设备'}}</button>
          <button type="button" @click="refresh">刷新</button>
        </div>
        <p v-if="manage&&!rows.length">暂无绑定设备</p>
        <div v-for="r in rows" :key="r.id" class="lan-device" :class="{chosen:r.id===s.selected}">
          <div class="lan-line">
            <b>{{r.name}}</b>
            <strong v-if="r.state==='pending'">待确认</strong>
            <span v-else :class="r.online?'hl-on':'lan-off'">{{r.online?'在线':'离线'}}</span>
            <small v-if="r.id===s.selected">当前设备</small>
            <button type="button" v-else-if="here(r)&&!r.code" :disabled="s.busy" @click="choose(r.id)">使用此设备</button>
          </div>
          <small v-if="manage">{{r.username}} · {{r.system}} · {{r.origin}} {{r.seen?' · 最近连接 '+when(r.seen):''}}</small>
          <div v-if="here(r)" class="lan-policy">
            <div class="lan-line">
              <strong>{{r.mode==='continuous'?'持续授权':'每次确认'}}</strong>
              <span v-if="r.trusted" class="hl-on">此浏览器</span>
              <button type="button" v-if="manage&&!r.code" :disabled="s.busy||(!r.online&&r.mode!=='continuous')"
                @click="changeMode(r)">{{r.mode==='continuous'?'改为每次确认':'开启持续授权'}}</button>
            </div>
            <p v-if="s.changing===r.id" role="status">正在更新，请在电脑端核对授权请求。</p>
            <p v-else-if="r.mode==='continuous'&&!r.trusted">此浏览器或网络不匹配，读取仍需电脑确认。要更换浏览器，请先改为每次确认，再重新开启。</p>
            <p v-else-if="!r.code&&r.online&&!r.supports_modes">请退出旧助手，打开新版安装包并选择「更新并保留内网绑定」。</p>
            <p v-else-if="r.trusted">自动检索、读取已授权资料，发送给 AI 仍需确认。</p>
            <p v-else>展示匹配内容或原文前，会在电脑上询问。</p>
          </div>
          <div class="lan-line" v-if="here(r)&&r.code">
            请核对助手中的配对码 <strong class="lan-code">{{r.code}}</strong>
            <button type="button" class="lan-primary" :disabled="s.busy" @click="approve(r)">确认绑定</button>
          </div>
          <p v-if="r.id===s.selected&&!r.online">正在等待助手连接。请检查公司网络和系统登录项，或重新打开助手。</p>
          <div class="lan-line" v-if="editing===r.id">
            <input v-model="name" aria-label="设备名称" maxlength="60">
            <button type="button" :disabled="!name.trim()||s.busy" @click="rename(r)">保存名称</button>
            <button type="button" @click="editing=''">取消</button>
          </div>
          <div class="lan-line" v-else-if="removing===r.id">
            立即断开并取消授权，保留原文件和本地索引。
            <button type="button" class="lan-danger" :disabled="s.busy" @click="revoke(r)">确认解绑</button>
            <button type="button" @click="removing=''">取消</button>
          </div>
          <div class="lan-line" v-else-if="manage||r.code">
            <button type="button" v-if="r.mine&&!r.code" @click="editing=r.id;name=r.name">重命名</button>
            <button type="button" class="lan-danger" @click="removing=r.id">{{r.state==='pending'?'拒绝绑定':'解绑'}}</button>
          </div>
        </div>
        <template v-if="enabled">
          <details v-if="!rows.some(r=>here(r)&&r.code)" :open="!rows.length" class="lan-bind">
          <summary v-show="rows.length">绑定新设备</summary>
          <fieldset class="lan-modes" :disabled="s.busy">
            <legend>选择资料读取方式</legend>
            <label v-for="m in ['ask','continuous']" :key="m" :class="{picked:s.mode===m}">
              <input type="radio" v-model="s.mode" :value="m" @change="s.link='';s.copy=''"
                :aria-label="m==='ask'?'每次确认':'持续授权'">
              <span>{{m==='ask'?'每次确认':'持续授权'}}</span>
              <small>{{m==='ask'?'返回匹配内容或原文前在电脑上确认':'此浏览器自动检索、读取已授权资料'}}</small>
            </label>
          </fieldset>
          <p v-if="s.mode==='continuous'" class="lan-notice">仅限本人可信浏览器。当前及以后添加的来源均按项目隔离，匹配内容和原文经明文 HTTP 返回。发送给 AI 仍需确认。</p>
          <div class="lan-line">
            <button type="button" class="lan-primary" :disabled="s.busy" @click="invite">{{s.link?'重新生成':'生成绑定信息'}}</button>
            <small>仅限本人 · 5 分钟内有效</small>
          </div>
          <div v-if="s.link">
            <div class="lan-line">
              <input ref="field" aria-label="一次性绑定信息" readonly :value="s.link" @click="$event.target.select()">
              <button type="button" @click="copy">复制绑定信息</button>
            </div>
            <small role="status">{{s.copy||'请勿转发，复制后在助手中完成安装。'}}</small>
          </div>
          <p v-if="manage">在本地助手点「内网 HTTP · 从剪贴板绑定」，核对 {{origin}}、账号与配对码后回到这里确认。可在项目的「本地资料」下载安装包。</p>
          </details>
        </template>
        <p v-else>当前站点使用本机直连。请在公司内网 HTTP 站点绑定设备。</p>
        <p class="lan-danger" role="alert" v-if="s.error">{{s.error}}</p>
      </div>`
  };
  const Manager={
    components:{LanDevices:Devices},
    setup(){
      const dialog=ref(null);
      onMounted(()=>dialog.value.showModal());
      return {dialog,s:inject('workspaceLan').s};
    },
    template:`<dialog class="lan-modal" ref="dialog" aria-label="设备管理" @close="s.open=false">
      <div class="lan-line"><h3>设备管理</h3><button type="button" @click="dialog.close()">关闭</button></div>
      <lan-devices manage/>
    </dialog>`
  };
  return {create,Manager,Devices};
})();
