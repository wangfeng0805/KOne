// Commands are local actions bound to the active account. Text from a guide, a URL
// or an assistant response is never interpreted as executable code.
window.SimpleWorkspace = (() => {
  const {ref, computed, reactive, nextTick, watch, onBeforeUnmount} = Vue;
  function create(p) {
    const memory = window.AssistMemory;
    const open=ref(false), settings=ref(false), query=ref(''), cursor=ref(0);
    const advanced=ref(false), savedCase=ref(null);
    const keyLabel = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K';
    const ai = computed(()=>p.uiStyle.value==='ai' && !!p.user.value?.agents);
    const queryText = computed(()=>query.value.trim());
    const input=()=>document.getElementById('sc-query');
    function focus(){ input()?.focus(); }
    function show() {
      if(!p.user.value || open.value) return;
      query.value=''; cursor.value=0; open.value=true;
      nextTick(focus);
    }
    function hotkey(e){
      if(e.defaultPrevented || e.repeat || e.isComposing || e.altKey || e.shiftKey ||
         !(e.metaKey || e.ctrlKey) || e.key.toLowerCase()!=='k' || !p.user.value) return;
      if(e.target?.isContentEditable || e.target?.closest?.('.ProseMirror,.pd-shell,[role="dialog"],.el-drawer,.el-popper,.el-select,.el-date-editor'))return;
      if([...document.querySelectorAll('[aria-modal="true"],.el-overlay,.rd-mask,.rdb-dialog')].some(el=>el.getClientRects().length))return;
      e.preventDefault(); show();
    }
    window.addEventListener('keydown',hotkey);
    onBeforeUnmount(()=>window.removeEventListener('keydown',hotkey));
    const options=computed(()=>{
      const list=[], user=p.user.value;
      if(!user)return list;
      const add=(name,tags,run,section='前往')=>list.push({name,tags,run,section});
      const input=queryText.value, qa=p.canQA.value;
      const aiReady=ai.value && !p.aiHome.busy && !p.aiHome.optionsOpen;
      const work=()=>p.navigate('work');
      if(qa){
        add('导入用例','离线 表格 Excel CSV 上传 测试用例',()=>p.openImport(),'创建');
        add('新建用例','手动创建 测试用例',()=>p.newCase(),'创建');
        add('用例库','全部用例 测试用例',()=>p.enterQA('cases'));
        add('继续对话','小卡助手 禅道 需求分析',()=>p.enterQA('analysis'));
        add('测试计划','统计 执行',()=>p.enterQA('plans'));
        add('用例评审','在线 复核',()=>p.enterQA('reviews'));
        add('测试点覆盖矩阵','测试设计 矩阵',()=>p.enterQA('matrix'));
      }
      if(qa || user.jobs?.includes('PM')) add('业务规则','企业知识中心 适用规则 设计 上线',()=>p.navigate('rules'));
      if(qa || user.jobs?.includes('PM')) add('新建 PRD','写需求 产品文档 创建',()=>p.openCreateFeature(),'创建');
      if(qa || user.jobs?.includes('PM') || user.agents?.product && !user.agents.product.planned)
        add('企业知识中心','知识库 搜索 历史文档 纯化',()=>p.navigate('knowledge'));
      if(user.agents){
        add('工作台','首页',work);
        add('需求中心','需求池',()=>p.navigate('links'));
        add('研发决策驾驶舱','需求中心 风险 决策',()=>p.navigate('cockpit'));
        add('AI 效能评估','需求中心 采纳率 矩阵样本评测',()=>p.navigate('efficiency'));
        add('研发管理','我的产品 版本 任务 项目交付',()=>p.navigate('delivery'));
        add('平台管理','AI 调用与反馈',()=>p.navigate('manage'));
      }
      add('系统操作指引','手册 使用说明 帮助',()=>p.guideOpen.value=true);
      add('本地记忆','关闭 清空 浏览器 提示 偏好 补全',()=>settings.value=true,'设置');
      if(aiReady) for(const act of p.desk.shortcuts){
        add(act.label, '', ()=>{work();p.desk.ask(act.label,act.intent)},'小卡');
      }
      if(!input)return list;
      const norm=s=>s.toLowerCase().replace(/\s+/g,'');
      const q=norm(input);
      const score=x=>norm(x.name)===q ? 0 : norm(x.name).includes(q) ? 1 : norm(x.tags).includes(q) ? 2 : 3;
      const matches=list.filter(x=>score(x)<3).sort((a,b)=>score(a)-score(b));
      if(matches.length && score(matches[0])===0)return matches;
      const result=[];
      const ask=()=>result.push({name:input,section:'问小卡',run:()=>{ work(); p.desk.ask(input); }});
      const preferQA=/禅道|待办|待我|我的|分析|风险|评审|进度|#\d|bug/i.test(input);
      if(aiReady && preferQA)ask();
      if(qa)result.push({name:input,section:'检索知识',run:()=>p.findKnowledge(input)});
      if(aiReady && !preferQA)ask();
      return [...matches,...result];
    });
    watch(query,()=>{cursor.value=0;nextTick(()=>document.getElementById('sc-list')?.scrollTo(0,0));});
    function move(delta){
      if(!options.value.length)return;
      cursor.value=(cursor.value+delta+options.value.length)%options.value.length;
      nextTick(()=>document.getElementById('sc-item-'+cursor.value)?.scrollIntoView({block:'nearest'}));
    }
    function run(index=cursor.value){
      const action=options.value[index];
      if(!open.value || !action)return;
      open.value=false;
      action.run();
    }
    const qaHint=computed(()=>{
      const c=p.activeJob.value;
      if(!c)return '';
      if(c.status==='completed')return '这条需求还需要回归哪些场景？';
      return '这条需求有哪些边界和异常场景？';
    });
    const knowledgeHint=computed(()=>{
      const term=p.knowledge.module || p.knowledge.product;
      if(!term)return '';
      if(/次卡|会员卡/.test(term))return term+' 核销 有效期';
      if(/退款/.test(term))return term+' 时限';
      if(/订单|退票/.test(term))return term+' 退款';
      if(/用户|账号/.test(term))return term+' 权限';
      return term+' 规则';
    });
    watch([p.user,p.libraryId],([user,id])=>{
      memory.scope(user,id);
      open.value=settings.value=advanced.value=false;
      query.value='';
      savedCase.value=null;
    },{immediate:true,flush:'sync'});
    watch([p.jobId,p.user,p.inHub,p.workspace,p.area],([id,user,hub,view,area])=>{
      if(user && id && !hub && view==='analysis' && area==='work')memory.set('lastWorkJob',id);
    });
    function clear(){
      memory.clear();
      ElementPlus.ElMessage.success('本账号在当前库的本地记忆已清空');
    }
    return reactive({open,settings,query,cursor,options,keyLabel,show,move,run,focus,advanced,savedCase,
      clear,enabled:memory.enabled,toggle:memory.toggle,qaHint,knowledgeHint});
  }
  return {create};
})();
