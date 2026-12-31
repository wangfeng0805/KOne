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
      category.value='全部'; query.value=''; cursor.value=0; open.value=true;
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
    const category=ref('全部');
    const work=()=>p.navigate('work');
    const aiReady=computed(()=>ai.value && !p.desk.busy && !p.aiHome.busy && !p.aiHome.optionsOpen);
    async function openKnowledge(kind,target,action){
      p.navigate('knowledge');
      p.clearFeatureSelection();
      if(p.canQA.value)p.chooseKind(kind);
      await nextTick();
      if(action)return action(target.value);
      target?.value?.$el?.scrollIntoView?.({block:'start'});
    }
    async function openPlans(action){
      p.enterQA('plans');
      await nextTick();
      const plans=p.plansViewRef.value;
      if(action==='stats')return plans?.jumpToPlanStats(null);
      plans?.showPlans();
      if(action==='new')return plans?.openCreatePlan();
    }
    async function openHomeTool(id){
      work();
      await nextTick();
      return p.homeDesk.value?.openTool(id);
    }
    const catalog=computed(()=>{
      const list=[], user=p.user.value;
      if(!user)return list;
      const add=(section,name,run,tags=[])=>{
        if(name && !list.some(x=>x.name===name))list.push({name,section,run,tags});
      };
      const qa=p.canQA.value, pm=user.jobs?.includes('PM');
      for(const item of p.mainNav.value)
        add('导航',item.label,()=>p.navigate(item.id),item.tags);
      if(user.agents){
        // Use the same permissions as the actual home cards, including employee learning.
        for(const [key,label,description] of window.homeEntries(p.desk.actions,qa)){
          if(key==='knowledge'){
            add('知识',label,()=>p.knowledge.productOpen=true,['查规则','标准产品学习','产品问答']);
          }else if(!p.desk.busy && !p.aiHome.optionsOpen){
            add('首页',label,async()=>{
              if(ai.value)work();
              await nextTick();
              p.homeActionsRef.value?.open(key);
            },[description]);
          }
        }
        add('需求','研发决策驾驶舱',()=>p.navigate('cockpit'),['需求中心','风险','决策']);
        if(p.desk.collab.enabled)add('首页','任务协作',()=>p.desk.collab.show(),['协作任务','催办']);
        if(p.desk.story.enabled){
          const views={overview:'需求全景',changes:'变更与评审',criteria:'验收依据',checks:'协同复核',inbox:'我的复核待办'};
          for(const [id,label] of Object.entries(views))add('需求',label,()=>p.desk.story.show(null,id));
        }
        const hub=p.hub.value;
        for(const [id,label] of Object.entries(hub?.panels || {}))add('首页',label,()=>p.showHub(id));
        for(const agent of hub?.list || []){
          const live=p.desk.story.enabled && ['project','development','devops'].includes(agent.id);
          if(agent.planned && !live)continue;
          const tags=live?['关联研发需求']:agent.id==='kasiqa'?['测试工作台']:[];
          add('首页',agent.name,()=>p.showHub(agent.id),tags);
        }
        if(aiReady.value){
          if(p.aiCapabilities.value.some(id=>['product','kasiqa'].includes(id))){
            add('首页','上传文件',()=>openHomeTool('upload'),['文档分析']);
            for(const [id,label] of Object.entries(window.HomeDesk.panels))
              add('首页',label,()=>openHomeTool(id),id==='skill'?['Skill']:[]);
          } else {
            add('首页','技能',()=>openHomeTool('skill'),['Skill','工作方法']);
          }
          for(const act of p.desk.shortcuts){
            if(act.intent!=='prd')add('首页',act.label,()=>{work();p.desk.ask(act.label,act.intent)},['小卡']);
          }
        }
        for(const item of window.deliveryEntries(user))
          add('研发管理',item.label,()=>p.openDeliveryEntry(item.label),[item.group,...(item.tags || [])]);
      }
      if(qa){
        const pages={analysis:'继续对话',cases:'用例库',matrix:'测试点覆盖矩阵'};
        const tags={analysis:['小卡助手','AI 对话','禅道','需求分析','返回 AI 对话'],cases:['用例管理','全部用例','测试用例'],
          matrix:['测试设计','覆盖矩阵']};
        for(const [id,label] of Object.entries(pages))add('测试',label,()=>p.enterQA(id),tags[id]);
        add('测试','测试计划',()=>openPlans(),['测试计划与执行']);
        add('测试','测试执行中心',()=>p.enterQA('execution'),['执行批次','证据中心','次卡转赠演练','测试看板','测试报告','测试资产']);
        add('测试','新建测试计划',()=>openPlans('new'));
        add('测试','多维统计报告',()=>openPlans('stats'),['版本 / 模块 / 执行人','测试统计']);
        add('测试','用例评审',()=>p.openReviewsCenter(),['用例评审与复核','在线评审与复核','在线评审单']);
        add('测试','长期未使用自动复核',()=>p.openReviewsCenter('stale'),['过期用例','闲置用例']);
        add('测试','导入用例',()=>p.openImport(),['智能导入','导入离线用例','从表格导入','Excel','CSV','上传']);
        if(user.role==='admin'||user.transfer?.export)
          add('测试','客户模板',async()=>{p.enterQA('cases');await nextTick();p.clientExcel.value?.open()},['客户模板导出']);
        add('测试','新建产品/模块',()=>{p.enterQA('cases');return p.addModule(null)},['产品目录','新建节点']);
        add('测试','新建用例',()=>p.newCase(),['手动创建','测试用例']);
        add('测试','发起在线评审',()=>p.openAssistantView(null,'new_review'),['新建评审']);
        for(const [kind,label] of Object.entries({all:'全部知识',case:'测试用例',document:'文档资料',image:'图片附件'}))
          add('知识',label,()=>openKnowledge(kind),['知识分类']);
        add('知识','AI 知识库',()=>openKnowledge('all',p.enterpriseRef),['企业知识服务']);
        if(user.role==='admin'){
          add('知识','管理语雀与飞书文档',()=>openKnowledge('all',p.enterpriseRef,view=>view?.manage()),['同步文档','授权','文档目录']);
          add('知识','导入链接',()=>openKnowledge('all',p.enterpriseRef,view=>view?.manage('add')),['语雀','飞书']);
          add('知识','知识访问策略',()=>p.navigate('knowledgeAccess'),['知识授权','原文权限']);
        }
        add('知识','上传文档（含 Figma）',()=>openKnowledge('document',p.archiveRef,view=>view?.openCreate('link')),['上传文档至知识库','录入文档']);
        add('知识','历史文档搜索与纯化中心',()=>openKnowledge('document',p.archiveRef),['归档','历史资料']);
      }
      if(qa || pm){
        add('知识','业务规则',()=>p.navigate('rules'),['企业知识中心','适用规则','设计','上线']);
        add('知识','新建 PRD',()=>p.openCreateFeature(),['写需求','产品文档','创建']);
        add('知识',qa?'PRD 文档':'我的 PRD',()=>openKnowledge('document',p.prdListRef),['PRD 列表','PRD 文档','现行 PRD']);
      }
      if(user.agents)for(const item of window.platformEntries(user))
        add('平台管理',item.label,()=>p.onUserCmd(item.id),[item.group,...(item.tags || [])]);
      add('帮助','AI 处理过程',()=>p.activityRef.value?.show(),['AI 活动','进度']);
      add('帮助','系统操作指引',()=>p.guideOpen.value=true,['手册','使用说明','帮助']);
      add('帮助','提意见',()=>p.supportSection.value='new',['意见反馈']);
      for(const item of p.personalItems)add('个人设置',item.label,()=>p.onUserCmd(item.id),item.tags);
      return list;
    });
    const categories=computed(()=>{
      const used=new Set(catalog.value.map(x=>x.section));
      return ['全部',...['导航','首页','需求','研发管理','测试','知识','平台管理','个人设置','帮助'].filter(s=>used.has(s))];
    });
    function selectCategory(name){
      category.value=name;
      focus();
    }
    const options=computed(()=>{
      const input=queryText.value, all=category.value==='全部';
      const list=all?catalog.value:catalog.value.filter(item=>item.section===category.value);
      if(!input)return list;
      const norm=s=>s.toLowerCase().replace(/\s+/g,'');
      const q=norm(input);
      const score=x=>norm(x.name)===q ? 0 : x.tags.some(t=>norm(t)===q) ? 1 :
        norm(x.name).includes(q) ? 2 : [x.section,...x.tags].some(t=>norm(t).includes(q)) ? 3 : 4;
      const matches=list.filter(x=>score(x)<4).sort((a,b)=>score(a)-score(b));
      if(!all || (matches.length && score(matches[0])<=1))return matches;
      const result=[];
      const ask=()=>result.push({name:'提问「'+input+'」',section:'问小卡',run:()=>{work();p.desk.ask(input)}});
      const preferQA=/禅道|待办|待我|我的|分析|风险|评审|进度|#\d|bug/i.test(input);
      if(aiReady.value && preferQA)ask();
      if(p.canQA.value)result.push({name:'搜索「'+input+'」',section:'检索知识',run:()=>p.findKnowledge(input)});
      if(aiReady.value && !preferQA)ask();
      return [...matches,...result];
    });
    watch([query,category],()=>{cursor.value=0;nextTick(()=>document.getElementById('sc-list')?.scrollTo(0,0));});
    watch(options,items=>{if(cursor.value>=items.length)cursor.value=0;});
    function move(delta){
      if(!options.value.length)return;
      cursor.value=(cursor.value+delta+options.value.length)%options.value.length;
      nextTick(()=>document.getElementById('sc-item-'+cursor.value)?.scrollIntoView({block:'nearest'}));
    }
    function run(index=cursor.value){
      const action=options.value[index];
      if(!open.value || !action)return;
      open.value=false;
      return action.run();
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
    return reactive({open,settings,query,cursor,options,category,categories,selectCategory,keyLabel,show,move,run,focus,advanced,savedCase,
      clear,enabled:memory.enabled,toggle:memory.toggle,qaHint,knowledgeHint});
  }
  return {create};
})();
