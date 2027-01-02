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
  request.installerBase='/api/workspace-device/installers';
  request.installers=async()=>{
    const response=await fetch(request.installerBase,{cache:'no-store',credentials:'same-origin',
      signal:AbortSignal.timeout(8000)});
    const items=await response.json();
    if(!response.ok||!Array.isArray(items))throw new Error('安装包列表暂不可用');
    return items;
  };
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
    const base=window.WorkspaceDevice.installerBase;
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
        available.value=await window.WorkspaceDevice.installers();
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

// This entry only reads the public inventory. Opening it never contacts a desktop.
window.ToolDownloads={
  emits:['close','devices'],
  setup(){
    const dialog=Vue.ref(null),available=Vue.ref(null),failed=Vue.ref(false);
    const packages=[
      {id:'windows',name:'Windows x64',file:'KasiOne-Setup.exe'},
      {id:'mac-arm64',name:'Mac · Apple M 系列芯片',file:'KasiOne-AppleSilicon.dmg'}
    ];
    async function refresh(){
      available.value=null;
      failed.value=false;
      try{available.value=await window.WorkspaceDevice.installers()}
      catch{failed.value=true;available.value=[]}
    }
    Vue.onMounted(()=>{dialog.value.showModal();refresh()});
    return {dialog,packages,available,failed,refresh,base:window.WorkspaceDevice.installerBase,
      lan:Vue.inject('workspaceLan').enabled};
  },
  template:`
    <dialog ref="dialog" class="lan-modal tool-downloads" aria-label="工具下载" @close="$emit('close')">
      <header class="lan-line"><h3>工具下载</h3><button type="button" @click="dialog.close()">关闭</button></header>
      <section>
        <h4>本地助手</h4>
        <p>在个人项目和产品工作空间检索本机资料。按电脑系统选择一个版本。</p>
        <div class="tool-row" v-for="pkg in packages" :key="pkg.id">
          <div><strong>{{pkg.name}}</strong><small>{{pkg.file}}</small></div>
          <a v-if="available?.includes(pkg.id)" :href="base+'/'+pkg.id" download :aria-label="'下载本地助手 '+pkg.name">下载</a>
          <span v-else>{{!available?'检查中…':failed?'暂不可用':'暂未发布'}}</span>
        </div>
        <div class="lan-line" v-if="available&&packages.some(pkg=>!available.includes(pkg.id))">
          <span role="status">{{failed?'获取安装包列表失败':'缺少安装包时请联系管理员'}}</span>
          <button type="button" @click="refresh">重新检查</button>
        </div>
        <p class="lan-line" v-if="lan">首次安装请先生成绑定信息，已有设备可检查更新。
          <button type="button" @click="$emit('devices')">设备管理</button>
        </p>
        <p v-else>打开项目的「本地资料」或「工作空间」，运行安装包并确认本站地址。</p>
      </section>
      <section>
        <div class="tool-row">
          <div><h4>语雀助手</h4><small>Chrome 扩展 · ZIP</small></div>
          <a href="/static/kasiqa-yuque-extension.zip" download aria-label="下载语雀助手 Chrome 扩展">下载</a>
        </div>
        <p>解压后打开 Chrome 的扩展程序管理页，开启开发者模式，点「加载已解压的扩展程序」，选择 chrome-yuque 文件夹，核对工作台地址后授权。</p>
      </section>
      <small v-if="lan">内网 HTTP 下载未加密，请在安装前通过可信渠道核实来源。</small>
    </dialog>`
};
