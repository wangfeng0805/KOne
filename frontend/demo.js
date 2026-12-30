// Only the disposable server includes this script, on an independent origin.
(()=>{
  const instance=document.currentScript.dataset.instance;
  if(!instance)return;
  const key='kone.demo.instance';
  function forget() {
    for(const name of Object.keys(localStorage)) {
      if(name==='tc_token'||/^(kasi|kone|kasiqa)[.:_-]/i.test(name))localStorage.removeItem(name);
    }
  }
  if(localStorage.getItem(key)!==instance) {
    forget();
    localStorage.setItem(key,instance);
    localStorage.setItem('kasi.uiStyle','ai');
  }
  const paths={
    pm:'在企业知识中心查看锁座与退券规则，打开现行 PRD，再从需求全景核对研发进度。',
    qa:'在用例库查看锁座边界，核对评审意见、执行结果和测试点覆盖矩阵。试着处理一条待验证的 Bug。',
    pmo:'点击「近一周发版风险」，从研发决策驾驶舱筛选受阻版本，再追查谁在处理阻塞项。',
    dev:'在任务协作中查看待办，进入研发管理核对缺陷与任务，看看还有哪些任务没完成。',
    admin:'在平台管理核对岗位、AI 调用统计和用户反馈。在系统运行日志按请求号 DEMO-SEAT 查看前后端的慢请求记录。'
  };
  window.KOneDemo={
    props:['user','api'],
    setup(props){
      const visible=Vue.ref(false),busy=Vue.ref(false);
      async function remove(){
        if(busy.value)return;
        try {
          await ElementPlus.ElMessageBox.confirm(
            '将关闭当前演示站，清除所有演示账号、资料和本场新增内容。其他演示人员也会断开，正式站不受影响。此操作无法撤销。',
            '结束演示并删除全部演示数据？',
            {type:'warning',confirmButtonText:'确认删除',cancelButtonText:'取消',closeOnClickModal:false});
        } catch {return;}
        busy.value=true;
        try {
          await props.api('/api/demo/cleanup',{method:'POST',json:{instance,confirmed:true}});
          forget();
          document.title='KASI ONE · 演示结束';
          const done=document.createElement('h2');
          done.textContent='本场演示已结束。服务正在关闭并清理数据，重新运行启动程序即可生成新的一套。';
          done.style.cssText='margin:15vh auto;max-width:580px;padding:28px;line-height:1.7;color:#163866';
          document.body.replaceChildren(done);
        } catch {busy.value=false;} // The API client displays the failure.
      }
      return {visible,busy,remove,paths};
    },
    template:`
      <button type="button" aria-label="演示" title="演示导览与数据管理" @click="visible=true"
        style="flex:none;background:#fff4da;border:1px solid #edcf8b;color:#814603;border-radius:6px;padding:4px 8px;font-weight:600;cursor:pointer">演示</button>
      <el-dialog v-model="visible" title="独立演示站" width="min(500px, 94vw)" append-to-body>
        <div style="line-height:1.7">
          <strong>{{ user.display_name }} · {{user.username}}</strong>
          <p>{{ paths[user.username] || '在首页点击「查研发进度」，查看自己参与的需求。' }}</p>
          <p>先看星港票务的锁座超时，再看青禾会员的消费券退款。首页可直接问「查研发进度」「近一周发版风险」「我的 Bug」。</p>
          <p>业务记录、模型调用及费用均为模拟。演示站不连接真实模型和外部系统。请勿上传真实资料。关闭演示服务会清除本场数据。</p>
          <p>切换角色时请退出登录，使用主持人提供的演示账号。</p>
        </div>
        <template #footer>
          <el-button v-if="user.role==='admin'" type="danger" plain :loading="busy" @click="remove">一键删除演示数据</el-button>
          <el-button type="primary" @click="visible=false">继续演示</el-button>
        </template>
      </el-dialog>`
  };
})();
