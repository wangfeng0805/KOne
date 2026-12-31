// Neither session tokens nor cookies leave the application origin.
window.WorkspaceDevice = (() => {
  const bridge='http://127.0.0.1:17863';
  const localPost=async(path,body)=>{
    if(!window.isSecureContext)throw Object.assign(new Error('请通过 HTTPS 或 localhost 连接本地助手。'),{offline:true});
    let response;
    try {
      response=await fetch(bridge+'/'+path,{method:'POST',mode:'cors',cache:'no-store',
        redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(body),signal:AbortSignal.timeout(['choose','choose_files'].includes(body.action)?190000:60000)});
    } catch {
      throw Object.assign(new Error('未连接本地助手。请在本机启动助手，允许浏览器访问本机后检查连接。'),{offline:true});
    }
    const result=await response.json();
    if(!response.ok)throw Object.assign(new Error(result.detail||'本机授权失败'),{status:response.status});
    return result;
  };
  return async function request(api,scope,current,action,args={}){
    const check=()=>{if(!current())throw new Error('已切换工作空间')};
    check();
    const {nonce,capabilities}=await localPost('challenge',{});
    check();
    const personal=!!scope.folder_id;
    if(!/^[a-f0-9]{48}$/.test(nonce) || (personal &&
       !['choose_files','recall','clear'].every(k=>capabilities?.includes(k)))){
      throw new Error('请停止旧版本，重新下载并启动本地助手。');
    }
    const path=personal?'home-ticket':'ticket';
    const {ticket}=await api('/api/workspace-device/'+path,{method:'POST',quiet:true,
      json:{nonce,...scope}});
    check();
    const data=await localPost('execute',{action,...args,ticket,nonce});
    check();
    return data;
  };
})();
