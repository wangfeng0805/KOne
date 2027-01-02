// Neither session tokens nor cookies leave the application origin.
window.WorkspaceDevice = (() => {
  const bridge='http://127.0.0.1:17863';
  const localPost=async(path,body)=>{
    if(!window.isSecureContext)throw Object.assign(new Error('请通过 HTTPS 或 localhost 连接本地助手。'),{offline:true});
    let response;
    try {
      response=await fetch(bridge+'/'+path,{method:'POST',mode:'cors',cache:'no-store',
        redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(body),signal:AbortSignal.timeout(path==='challenge'?4500:['choose','choose_files'].includes(body.action)?190000:60000)});
    } catch {
      throw Object.assign(new Error('暂未连接本地助手，请打开助手并允许浏览器访问本机。'),{offline:true});
    }
    const result=await response.json();
    if(!response.ok)throw Object.assign(new Error(result.detail||'本机授权失败'),{status:response.status});
    return result;
  };
  async function request(api,scope,current,action,args={}){
    const check=()=>{if(!current())throw new Error('已切换工作空间')};
    check();
    if(api.lan?.enabled)return api.lan.request(scope,current,action,args);
    let reply;
    try{reply=await localPost('challenge',{})}
    catch(e){if(e.offline)e.beforeChoice=true;throw e}
    if(reply.pairing)throw Object.assign(new Error('请在本地助手中确认本站地址。'),{offline:true,beforeChoice:true});
    const {nonce,capabilities}=reply;
    check();
    const personal=!!scope.folder_id;
    if(!/^[a-f0-9]{48}$/.test(nonce) || (personal &&
       !['choose_files','recall','clear'].every(k=>capabilities?.includes(k)))){
      throw Object.assign(new Error('请先退出旧版本，再下载安装新版助手。'),{outdated:true});
    }
    const path=personal?'home-ticket':'ticket';
    const {ticket}=await api('/api/workspace-device/'+path,{method:'POST',quiet:true,
      json:{nonce,...scope}});
    check();
    const data=await localPost('execute',{action,...args,ticket,nonce});
    check();
    return data;
  };

  // Probe only the loopback bridge. A successful probe is not a login or
  // permission grant. The owner must still scan with a fresh scoped ticket.
  request.update=version=>localPost('update',version==='check'?{check:true}:{version});
  request.probe=()=>localPost('challenge',{});
  return request;
})();

// Shared by the personal-project editor and product workspace.
window.WorkspaceInstaller={
  components:{LanDevices:window.WorkspaceLan?.Devices,DesktopUpdate:window.WorkspaceLan?.Update},
  props:['busy','retry','pending','message','connected'],
  emits:['ready','cancel'],
  setup(props,{emit}){
    const {ref,onMounted,onBeforeUnmount}=Vue;
    const lan=Vue.inject('workspaceLan',null);
    const choices={windows:'Windows · 64 位','mac-arm64':'Mac · Apple M 系列芯片'};
    const mac=/Mac/.test(navigator.platform);
    const platform=ref(mac?'mac-arm64':'windows');
    const supported=ref(/Win/.test(navigator.platform)||(mac&&navigator.maxTouchPoints<2));
    const available=ref(null), pairing=ref(false), downloading=ref(false), detected=ref(false);
    const base='/api/workspace-device/installers';
    const desktop=ref(),progress=ref(null),sending=ref(false),error=ref(''),online=ref(true);
    async function upgrade(version){
      if(sending.value)return;
      error.value='';sending.value=true;
      try{
        const before=desktop.value?.state;
        desktop.value=await window.WorkspaceDevice.update(version);
        progress.value={version,before,at:Date.now()};
      }catch(err){error.value=err.message}
      finally{sending.value=false}
    }
    let alive=true, probing=false, timer, manuallySelected=false;
    async function inventory(){
      try{
        const response=await fetch(base,{cache:'no-store',credentials:'same-origin'});
        const items=await response.json();
        available.value=Array.isArray(items)?items:[];
      }catch{available.value=[]}
    }
    async function check(){
      if(probing||!alive||(!lan?.enabled&&!props.retry&&!props.connected)||props.busy||document.hidden)return;
      probing=true;
      try{
        if(lan?.enabled){
          if(await lan.refresh()&&alive&&!props.busy&&
              (props.retry&&lan.active.value?.online||props.connected&&!lan.active.value?.online))emit('ready');
          return;
        }
        const reply=await window.WorkspaceDevice.probe();
        if(!alive||props.busy||document.hidden)return;
        desktop.value=reply.desktop||null;
        online.value=!!reply.nonce;
        if(props.connected){
          if(reply.pairing)emit('ready');
          return;
        }
        if(!props.retry)return;
        pairing.value=!!reply.pairing;
        if(reply.nonce)emit('ready');
      }catch{
        pairing.value=false;
        online.value=false;
        if(progress.value&&progress.value.version!=='check'&&Date.now()-progress.value.at<360000)return;
        if(alive&&props.connected&&!props.busy)emit('ready');
      }
      finally{probing=false}
    }
    onMounted(async()=>{
      inventory();
      timer=setInterval(check,2500);
      if(props.connected||props.retry||lan?.enabled)check();
      document.addEventListener('visibilitychange',check);
      window.addEventListener('focus',check);
      if(mac){
        try{
          const hints=await navigator.userAgentData?.getHighEntropyValues(['architecture']);
          if(!manuallySelected&&['arm','x86'].includes(hints?.architecture)){
            supported.value=hints.architecture==='arm';
            detected.value=true;
          }
        }catch{}
      }
    });
    onBeforeUnmount(()=>{
      alive=false;clearInterval(timer);
      document.removeEventListener('visibilitychange',check);
      window.removeEventListener('focus',check);
    });
    return {lan,desktop,upgrade,online,sending,progress,error,base,choices,platform,available,pairing,downloading,detected,inventory,supported,origin:location.origin,
      select(){manuallySelected=true;downloading.value=false}};
  },
  template:`
    <section class="wd-install" aria-label="如何连接本地助手？">
      <div v-if="lan?.enabled" class="wd-state"><b>公司内网 · HTTP</b><span>助手主动连接 · 登录自动启动</span></div>
      <template v-else-if="connected">
        <desktop-update :info="desktop" :busy="busy||sending" :pending="progress" :online="online" @request="upgrade"/>
        <p v-if="error" role="alert">{{error}}</p>
        <p v-if="desktop===null">旧版需手动更新一次。请先退出正在运行的旧助手，再打开新版安装包并确认本站。</p>
      </template>
      <div v-else class="wd-state" role="status">
        <span class="wd-dot"></span>
        <strong>{{pairing?'请在助手中确认站点':downloading?'等待安装完成':retry?'正在等待本地助手':'连接需要处理'}}</strong>
        <span v-if="retry">自动检查中</span>
      </div>
      <p v-if="pending" class="wd-resume">连接后将继续添加{{pending==='choose'?'文件夹':'文件'}}。<button type="button" @click="$emit('cancel')">取消继续</button></p>
      <p v-if="!retry&&message" role="alert">{{message}}</p>
      <p v-if="lan?.enabled" class="lan-notice">仅限可信内网。HTTP 网页和下载未加密，请核实安装包来源。检索词和获准展示的资料经服务器转发。</p>
      <div class="wd-download">
        <select aria-label="选择安装系统" v-model="platform" @change="select">
          <option v-for="(name,key) in choices" :key="key" :value="key">{{name}}</option>
        </select>
        <span v-if="!available">正在检查安装包…</span>
        <span v-else-if="platform==='mac-arm64'&&mac&&detected&&!supported">此 Mac 不支持 M 系列安装包。</span>
        <a v-else-if="available.includes(platform)" :href="base+'/'+platform" download @click="downloading=true">下载本地助手 ↓</a>
        <span v-else>该版本暂未发布，请联系管理员。<button type="button" @click="inventory">重新检查</button></span>
      </div>
      <p v-if="!supported">仅支持 Windows x64 和 Apple M 系列芯片 Mac。</p>
      <p v-if="platform!=='windows'&&!detected">请在苹果菜单的「关于本机」确认芯片为 Apple M 系列。</p>
      <template v-if="lan?.enabled">
        <ol>
          <li>{{platform==='windows'?'打开安装程序。':'打开磁盘镜像，双击 KasiOne。'}}已有绑定且没有「一键更新」时，请先退出旧助手，选择「更新并保留内网绑定」。</li>
          <li>首次使用选好读取方式，生成并复制绑定信息，在助手点「内网 HTTP · 从剪贴板绑定」。</li>
          <li>在电脑核对 <b>{{origin}}</b> 和账号，允许随登录启动，再回到这里核对配对码并确认。</li>
        </ol>
        <lan-devices/>
        <details><summary>连接遇到问题？</summary>
          <p>请使用公司内网地址，确认电脑已接入内网。新版在连接后自动检查更新。信息过期请重新生成，复制失败可选中后手动复制。</p>
          <p>在「个人设置 → 设备管理」可更改读取方式、重命名或解绑。解绑后如需再次使用，请重新打开助手绑定。</p>
        </details>
      </template>
      <template v-else>
      <ol>
        <li>{{platform==='windows'?'打开下载的 KasiOne-Setup.exe。':'打开下载的磁盘镜像，双击里面的 KasiOne 应用。'}}</li>
        <li>保持此页打开，在助手中核对 <b>{{origin}}</b>，确认安装并随登录启动。</li>
        <li>浏览器询问时允许访问本机。连接后即可选择资料，无需刷新。</li>
      </ol>
      <details><summary>已安装，仍未连接？</summary>
        <p>核对当前网址是否与安装时一致，检查浏览器的本地网络权限和系统登录项，随后点「检查连接」。切换站点或手动重装前，请先退出旧助手，再打开安装包。</p>
        <p>若系统拦截安装包，请联系管理员核实来源和签名。安装不会授权文件或将资料发给模型。</p>
      </details>
      </template>
    </section>`
};

window.WorkspaceInstallHelp={
  components:{WorkspaceInstaller:window.WorkspaceInstaller},
  props:['busy'],emits:['refresh'],
  setup(){return {open:Vue.ref(false),lan:Vue.inject("workspaceLan",null)}},
  template:`<details @toggle="open=$event.target.open">
    <summary>安装与连接帮助<span v-if="lan?.enabled"> · {{lan.active.value?.name||"内网设备"}} · 切换设备</span></summary>
    <workspace-installer v-if="open" :busy="busy" :connected="true" @ready="$emit('refresh')"/>
  </details>`
};
