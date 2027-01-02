// Only the device ID is remembered by the page. The desktop holds its private key.
window.WorkspaceLan=(()=>{
  const {reactive,ref,computed,watch,inject,onMounted,onBeforeUnmount}=Vue;
  const enabled=location.protocol==='http:'&&!window.isSecureContext;
  const base='/api/workspace-device/lan';
  function create({api,user,token}){
    const initial=()=>({rows:[],selected:'',open:false,all:false,previous:[],busy:false,error:'',link:'',copy:''});
    const s=reactive(initial());
    const admin=computed(()=>user.value?.role==='admin');
    const key=()=>'kasi:lan:'+user.value?.id;
    let epoch=0,sequence=0,expiry;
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
    async function refresh(){
      const n=++sequence,e=epoch;
      if(!user.value)return;
      try{
        const rows=await api(base+'/devices'+(s.all?'?all_devices=true':''),{quiet:true,cache:'no-store'});
        if(e!==epoch||n!==sequence)return;
        s.rows=rows;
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
        const result=await api(base+path,{method,json,quiet:true});
        if(e!==epoch)return;
        done(result);
        await refresh();
      }catch(err){
        if(e===epoch)s.error=err.message;
      }finally{if(e===epoch)s.busy=false}
    }
    function invite(){
      return update('POST','/invite',{},({link,ttl})=>{
        s.link=link;s.copy='';s.previous=s.rows.map(r=>r.id);
        clearTimeout(expiry);
        expiry=setTimeout(()=>{if(s.link){s.link='';s.error='绑定信息已过期，请重新生成。'}},ttl*1000);
      });
    }
    async function request(scope,current,action,args){
      const device=s.selected,e=epoch;
      if(!device)throw Object.assign(new Error('请先绑定或选择设备。'),{offline:true,beforeChoice:true});
      try{
        const result=await api(base+'/execute',{method:'POST',quiet:true,json:{device,...scope,action,args}});
        if(!current()||device!==s.selected||e!==epoch)throw new Error('设备或账号已切换，请重试。');
        return result;
      }catch(err){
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
    return {s,admin,enabled,here,active,refresh,choose,invite,update,request};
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
        clearInterval(timer);s.link='';s.error='';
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
      function rename(row){
        update('PATCH','/devices/'+row.id,{name:name.value.trim()},()=>{editing.value=''});
      }
      function revoke(row){
        update('DELETE','/devices/'+row.id,undefined,()=>{
          if(s.selected===row.id)choose('');
          removing.value='';
        });
      }
      return {s,admin,here,active,enabled,rows,invite,field,copy,editing,removing,name,approve,rename,revoke,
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
