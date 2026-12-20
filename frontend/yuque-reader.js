// Relay only requests from this authenticated local workbench. The extension gets no token.
function useYuqueReader(user, token) {
  const reader = Vue.reactive({id:'', active:0, available:false, outdated:false, version:""});
  let socket, timer;
  const pending = new Set();
  function disconnect() {
    clearTimeout(timer);
    const old = socket;
    socket = null;
    reader.id = '';
    document.documentElement.dataset.kasiqaConnection = 'disconnected';
    for (const finish of pending) finish({error:'工作台连接已断开'});
    old?.close();
  }
  function connect() {
    const data = document.documentElement.dataset;
    reader.version = data.kasiqaVersion || '';
    reader.outdated = ['1','2'].includes(document.documentElement.dataset.kasiqaAuto);
    reader.available = ['1','2','3'].includes(document.documentElement.dataset.kasiqaAuto);
    if (!reader.available) { disconnect(); return; }
    if (!user.value || !token.value) { data.kasiqaConnection='login'; return; }
    if (socket) return;
    clearTimeout(timer);
    data.kasiqaConnection='connecting';
    const ws = socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/api/integrations/yuque/reader');
    ws.onopen = () => { if (socket === ws) ws.send(JSON.stringify({token:token.value})); };
    ws.onclose = event => {
      if (socket !== ws) return;
      disconnect();
      if (event.code !== 1008) timer = setTimeout(connect, 2500);
    };
    ws.onmessage = async event => {
      if (socket !== ws) return;
      const msg = JSON.parse(event.data);
      if (msg.reader) { reader.id = msg.reader; data.kasiqaConnection='connected'; return; }
      if (!reader.id || !msg.id || !msg.url) return;
      reader.active++;
      try {
        // An older server must not activate attachment downloads on a 1.5.0 browser.
        if (msg.file) throw new Error('请在语雀自行下载附件，再上传到当前任务');
        const result = await requestText(msg.url);
        if (ws === socket && ws.readyState === WebSocket.OPEN)
          ws.send(JSON.stringify({...result, id:msg.id}));
      } catch(e) {
        if(ws.readyState===WebSocket.OPEN) ws.send(JSON.stringify({id:msg.id,error:e.message || '语雀读取失败'}));
      } finally { reader.active--; }
    };
  }
  function requestText(url) {
    return new Promise(resolve => {
      const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), x => x.toString(16).padStart(2,'0')).join('');
      const finish = result => {
        pending.delete(finish);
        clearTimeout(deadline);
        window.removeEventListener('message', receive);
        resolve(result || {error:'语雀助手无响应'});
      };
      function receive(e) {
        if (e.origin === location.origin && e.source === window &&
            e.data?.type === 'kasiqa-yuque-preview' && e.data.id === id) finish(e.data.result);
      }
      const deadline = setTimeout(()=>finish({error:'语雀读取超时，未保存本次结果'}),98000);
      pending.add(finish);
      window.addEventListener('message',receive);
      window.postMessage({type:'kasiqa-read-yuque',id,url},location.origin);
    });
  }
  Vue.watch([user,token],()=>{ disconnect(); connect(); });
  window.addEventListener('kasiqa-reader-ready',connect);
  window.addEventListener('kasiqa-reader-disconnected',connect);
  window.addEventListener('pagehide',disconnect);
  window.addEventListener('pageshow',connect);
  window.addEventListener('storage',e=>{
    if (e.key==='tc_token' && e.newValue!==token.value) disconnect();
  });
  async function header() {
    connect();
    for(let i=0; i<35 && socket && !reader.id; i++) await new Promise(r=>setTimeout(r,60));
    return {'X-KasiQA-Reader':reader.id || 'offline'};
  }
  return {reader,header};
}
