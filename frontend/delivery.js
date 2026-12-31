// A single snapshot feeds the project controls, actions, reporting and record drawer.
;(() => {
  const groups=[
    ['总览',['研发健康度','执行总览','发布风险评估','数字员工巡检','每日进度','协同看板','成员负载','报表']],
    ['产品与计划',['分流总览','待指派','需求与工单','研发需求','需求跟踪矩阵','产品计划总览','迭代与版本']],
    ['研发交付',['任务与测试','测试总览','Bug 管理','待发版']],
    ['管理',['项目设置','维护人员','流程与规范']]
  ]
  const productMenu=(qa,prdAuthor)=>[
    ['总览',['产品概览',...groups[0][1].slice(1)]],
    ['产品与计划',['产品路线图',...groups[1][1]]],
    groups[2],
    ['产品资产',[...(qa?['产品知识库','测试用例库']:prdAuthor?['产品知识库']:[]),'关联交付项目']],
    ['管理',['产品团队','维护人员','流程与规范']]
  ]
  const tabs=Object.keys(window.DeliveryPortfolio?.tabs||{})
  const createTabs=new Map([['新建产品','我的产品'],['新建交付项目','项目交付']])
  const isAsset=label=>label==='产品知识库'||label==='测试用例库'
  const hasMenu=(menu,label)=>menu.some(([,items])=>items.includes(label))
  // Keep the directory independent of any particular team's records.
  window.deliveryEntries=user=>{
    if(!user)return []
    const qa=user.agents?.kasiqa
    const product=productMenu(qa&&!qa.planned,user.jobs?.includes('PM'))
    const entries=new Map(tabs.map(label=>[label,'研发管理']))
    if(user.role==='admin')for(const [label,group] of createTabs)entries.set(label,group)
    for(const [group,items] of [...groups,...product])for(const label of items)entries.set(label,group)
    return Array.from(entries,([label,group])=>({label,group}))
  }
  const routes={requests:'需求与工单',tickets:'需求与工单',stories:'研发需求',tasks:'任务与测试',bugs:'Bug 管理',iterations:'迭代与版本',versions:'迭代与版本'}
  const labels={patrol:'小卡巡检',requests:'用户需求',tickets:'工单',stories:'研发需求',tasks:'任务',bugs:'Bug',iterations:'迭代',versions:'版本'}
  const names={title:'名称',status:'状态',module:'模块',customer:'客户',category:'类别',priority:'优先级',type:'类型',severity:'严重程度',description:'描述',criteria:'验收标准',prd:'PRD',prototype:'原型链接',design:'技术设计',ui:'需要设计',goal:'目标',start:'开始日期',end:'截止日期',date:'目标发布',promised:'承诺交付',size:'规模',estimate:'预计工时',spent:'已用工时',remaining:'剩余工时',result:'交付结果',review_due:'评审期限',review_decision:'评审结论',review_note:'评审意见',expected_date:'期望上线',source:'来源',company:'企业',impact:'影响范围',terminal:'终端',environment:'环境',version:'影响版本',probability:'复现概率',occurred_at:'发生时间',steps:'复现步骤',actual:'实际结果',expected:'期望结果',screenshot:'脱敏截图',fix_note:'修复说明',failure_note:'退回原因',failure_evidence:'退回证据',resolution:'处理结果',reopens:'重新激活',release_version:'发布版本',release_note:'发版记录',released_at:'上线时间',branch:'分支',retrospective:'复盘',created:'创建时间',updated:'最近更新',done_at:'完成时间'}
  const actors={assignee:'当前指派',reporter:'实际提出人',creator:'创建人',assigned_by:'指派人',done_by:'完成者',reviewer:'评审人',fixer:'修复人',qa:'验证人',released_by:'发布人'}
  const related=['request_id','story_id','task_id','version_id','iteration_id','bug_id','ticket_id']
  const stamp=x=>(x||'').replace('T',' ').slice(0,16)
  const ended=x=>['已完成','已发布','已关闭','已拒绝','已解决','已拆分','已验收'].includes(x.status)
  const stateOf=x=>x.kind==='bugs'&&x.status==='待分流'&&x.fixer?'待指派测试':x.status
  const ProductPicker={
    props:['modelValue','groups'],emits:['update:modelValue'],
    template:`
      <select aria-label="所属产品" required :value="modelValue" @change="$emit('update:modelValue',$event.target.value)">
        <option disabled value="">请选择现有产品</option>
        <optgroup v-for="(items,group) in groups" :key="group" :label="group">
          <option v-for="item in items" :key="item" :value="item">{{item}}</option>
        </optgroup>
      </select>`
  }
  window.DeliveryHub={
    props:['api','libraryId','prdAuthor','statusLabels'],emits:['plan','asset','open-job','assistant-scope'],components:{
      DeliveryReviewMaterials:window.DeliveryReviewMaterials,DeliveryDelegate:window.DeliveryDelegate,
      DeliveryPatrol:window.DeliveryPatrol,DeliveryExecution:window.DeliveryExecution,DeliveryTrace:window.DeliveryTrace,
      DeliveryProjectFields:window.DeliveryProjectFields,DeliveryLinkedProjects:window.DeliveryLinkedProjects,
      DeliveryPortfolio:window.DeliveryPortfolio,ProductPicker,DeliveryGuide:window.DeliveryGuide,DeliveryMembers:window.DeliveryMembers,DeliveryDispatch:window.DeliveryDispatch,DeliveryRelease:window.DeliveryRelease,DeliveryWork:window.DeliveryWork,DeliveryReports:window.DeliveryReports,DeliveryBugs:window.DeliveryBugs},
    setup(props,{emit}){
      const {ref,computed,onMounted,onBeforeUnmount,nextTick}=Vue
      const d=ref(null),error=ref(''),busy=ref(false),updated=ref(''),page=ref('研发健康度'),focusId=ref(0),pane=ref(null)
      const draft=ref(null),person=ref(0),editing=ref(false),comment=ref(''),detail=ref(0),todo=ref(false)
      const atHome=ref(true),tab=ref('我的产品'),work=ref(null),productForm=ref(null),switching=ref(false)
      const project=computed(()=>d.value?.project)
      const isProduct=computed(()=>project.value?.kind==='product')
      const summary=computed(()=>d.value?.projects.find(p=>p.id===project.value?.id))
      const linked=computed(()=>d.value.projects.filter(p=>p.kind!=='product'&&(p.products||[p.product]).includes(project.value.product)))
      const productId=name=>d.value.projects.find(p=>p.kind==='product'&&p.product===name)?.id
      const productMenus=computed(()=>productMenu(d.value?.can_qa,props.prdAuthor))
      const menus=computed(()=>isProduct.value?productMenus.value:groups)
      const manager=computed(()=>d.value?.admin||project.value?.roles[d.value.me]?.includes('项目管理员'))
      const config=computed(()=>draft.value||project.value)
      const all=computed(()=>Object.keys(routes).flatMap(k=>d.value[k].map(row=>({...row,kind:k}))))
      const byId=computed(()=>new Map(all.value.map(x=>[x.id,x])))
      const personName=id=>d.value.users.find(u=>u.id===id)?.name||(id?'成员 #'+id:'未指派')
      const reviewed=story=>d.value.can_qa && story.review_round_id && ['待拆分','开发中','测试可启动','测试中','测试完毕','已验收','已发布'].includes(story.status)
      Vue.provide('deliveryReview',{
        canPrecheck:computed(()=>d.value?.admin || d.value?.can_qa || props.prdAuthor),
        api:props.api,projectId:computed(()=>project.value?.id),libraryId:computed(()=>props.libraryId),
        statusLabels:computed(()=>props.statusLabels),personName,reviewed,jobs:Vue.reactive(new Map()),
        openJob:({job_id,worker_id})=>{detail.value=0;emit('open-job',{job_id,worker_id})}
      })
      const chosen=computed(()=>byId.value.get(detail.value))
      const history=computed(()=>d.value.events.filter(e=>e.target_id===detail.value).reverse())
      const links=computed(()=>chosen.value?all.value.filter(x=>chosen.value.linked_request_ids?.includes(x.id)||x.linked_request_ids?.includes(chosen.value.id)||related.some(k=>chosen.value[k]===x.id||x[k]===chosen.value.id)):[])
      const fields=computed(()=>{
        let item=chosen.value||{}
        return [...Object.entries(actors).filter(([k])=>item[k]).map(([k,label])=>[label,personName(item[k])]),
          ...Object.entries(names).filter(([k])=>item[k]!==''&&item[k]!=null&&k!=='title'&&!(item.review_round_id&&['prd','prototype','design'].includes(k)))
          .map(([k,label])=>{const v=k==='status'?stateOf(item):item[k];return [isProduct.value&&k==='customer'&&['requests','tickets'].includes(item.kind)?'需求来源':label,typeof v==='boolean'?(v?'是':'否'):k==='priority'?'P'+v:/^\d{4}-\d\d-\d\dT/.test(v)?stamp(v):String(v)]})]
      })
      // The dashboard and drawer share one actionable queue. Keep the stored assignee
      // and workflow state unchanged when presenting a hand-off to another role.
      const todos=computed(()=>{
        const p=project.value
        if(!p)return []
        const {me,tasks,bugs,iterations,stories,can_qa,plans}=d.value
        const blocked=new Set(bugs.filter(b=>b.category==='迭代'&&b.status!=='已关闭').map(b=>b.story_id))
        const dev=new Set(),test=new Set(),unfinished=new Set()
        for(const t of tasks){
          if(['后端','前端B','前端C'].includes(t.type))dev.add(t.story_id)
          if(t.type==='测试')test.add(t.story_id)
          if(t.status!=='已完成')unfinished.add(t.story_id)
        }
        const passed=new Set((plans||[]).filter(t=>t.total&&t.passed===t.total).map(t=>t.id))
        const hasStories=new Set(),pending=new Set()
        for(const s of stories){
          hasStories.add(s.iteration_id)
          if(s.status!=='已验收'||blocked.has(s.id)||unfinished.has(s.id)||
            (can_qa&&s.plan_id&&!passed.has(s.plan_id)))pending.add(s.iteration_id)
        }
        const hasIterations=new Set(),waiting=new Set()
        for(const it of iterations){
          hasIterations.add(it.version_id)
          if(it.status!=='已完成'||!hasStories.has(it.id)||pending.has(it.id))waiting.add(it.version_id)
        }
        const patrol=d.value.patrol?.projects.find(x=>x.id===p.id)
        const queue=(patrol?.decisions||[]).map(item=>({...item,id:item.key,kind:'patrol',page:'数字员工巡检',assignee:item.owner}))
        const blockedVersions=new Set(patrol?.versions.filter(v=>v.level==='受阻').map(v=>v.id))
        const add=(r,status=stateOf(r),assignee=r.assignee)=>queue.push({...r,page:routes[r.kind],status,assignee})
        for(const r of all.value){
          if(ended(r))continue
          if(r.kind==='tasks'){
            const story=byId.value.get(r.story_id)
            if(byId.value.get(story?.iteration_id)?.status!=='进行中')continue
            if(r.status==='待设计确认'){
              if(me===p.pm)add(r,r.status,p.pm)
              continue
            }
            if(r.assignee!==me)continue
            if(r.type==='测试'&&!['测试可启动','测试中'].includes(story.status))continue
            if(r.type==='产品验收'&&(story.status!=='测试完毕'||blocked.has(story.id)))continue
            add(r)
          }else if(r.kind==='iterations'){
            if(me!==p.lead||!hasStories.has(r.id))continue
            if(r.status==='未开始')add(r,'待启动迭代',p.lead)
            if(r.status==='进行中'&&!pending.has(r.id))add(r,'待完成迭代',p.lead)
          }else if(r.kind==='versions'){
            if(me===p.release&&p.roles[me]?.includes('发版')&&r.status==='计划中'&&
              hasIterations.has(r.id)&&!waiting.has(r.id)&&!blockedVersions.has(r.id))add(r,'待发版',p.release)
          }else if(r.kind==='stories'&&r.status==='待拆分'&&!r.iteration_id){
            if(me===p.pm)add(r,'待安排迭代',p.pm)
          }else if(r.kind==='stories'&&r.status==='开发中'){
            if(me===p.lead&&(!dev.has(r.id)||!test.has(r.id)))add(r,'待补充任务',p.lead)
          }else if(r.kind==='stories'&&['测试可启动','测试中','测试完毕'].includes(r.status)){
            // Only the actionable task belongs here, not a second entry for the story.
            continue
          }else if(r.kind==='requests'&&r.status==='待认领'){
            if(p.roles[me]?.includes('产品'))add(r)
          }else if(r.assignee===me||(r.kind==='bugs'&&r.reporter===me&&['待项目验证','待线上验证'].includes(r.status))){
            add(r)
          }
        }
        return queue
      })
      Vue.provide('deliveryTodos',todos)
      const screen=computed(()=>['发布风险评估','数字员工巡检'].includes(page.value)?'DeliveryPatrol':
        page.value==='执行总览'?'DeliveryExecution':
        ['需求跟踪矩阵','测试总览'].includes(page.value)?'DeliveryTrace':
        ['产品路线图','产品计划总览','待发版'].includes(page.value)?'DeliveryRelease':['待指派','分流总览'].includes(page.value)?'DeliveryDispatch':(page.value==='产品概览'||groups[0][1].includes(page.value))?'DeliveryReports':page.value==='Bug 管理'?'DeliveryBugs':Object.values(routes).includes(page.value)?'DeliveryWork':'')
      const reset=ref(0)
      let serial=0,timer,firstLoad,entryRequest=0
      const paused=()=>busy.value||switching.value||draft.value||productForm.value||
        Array.from(document.querySelectorAll('.rd-dialog')).some(el=>el.getClientRects().length)
      // Recheck authorization and identity on a fresh workspace snapshot. A card
      // from an earlier answer cannot direct us to an arbitrary page or action.
      function notifyScope(id=0){
        const project_id=atHome.value?0:project.value?.id||0
        const item=project_id && id && byId.value.get(id)
        emit('assistant-scope',{project_id,kind:item?.kind||'',id:item?.id||0})
      }
      const assistantRecord=ref(0)
      Vue.provide('deliveryScope',notifyScope)
      Vue.provide('deliveryAssistantRecord',assistantRecord)
      async function openAssistantItem(item){
        const {project_id,id,kind}=item||{}
        if(typeof kind!=='string'||!Object.hasOwn(routes,kind)||![project_id,id].every(n=>Number.isSafeInteger(n)&&n>0))return false
        if(paused()||detail.value||todo.value)return false
        return selectProject(project_id,routes[kind],id,'',kind)
      }
      async function load(id=atHome.value?0:project.value?.id||0,auto=false,expected=null){
        if(auto&&(document.hidden||paused()))return false
        const n=++serial
        try {
          const query=new URLSearchParams({project_id:Number(id),library_id:props.libraryId||0,overview:!Number(id)})
          const data=await props.api('/api/delivery?'+query,{quiet:true})
          if(n!==serial||(auto&&paused()))return false
          if(id&&Number(id)!==data.project?.id)throw Error('该工作区暂不可用，请刷新后重试')
          if(expected && !data[expected.kind]?.some(r=>r.id===expected.id)){
            throw Error('这条记录已变更或不在当前工作区，请重新查询')
          }
          if(data.project?.id!==project.value?.id){detail.value=0;todo.value=false}
          d.value=data;error.value='';updated.value=new Date().toLocaleTimeString('zh-CN',{hour12:false})
          return true
        } catch(e){
          if(n!==serial)return false
          if(e.status===403){d.value=null;draft.value=null;productForm.value=null;detail.value=0;todo.value=false;atHome.value=true;notifyScope()}
          error.value=e.message
          return false
        }
      }
      async function reportPublication(project_id,record){
        const query=new URLSearchParams({project_id,story_id:record.id})
        const history=await props.api('/api/delivery/reviews?'+query,{quiet:true}).catch(()=>null)
        const documents=history?.items?.find(item=>item.round_id===record.review_round_id)?.documents
        if(documents?.length && documents.every(doc=>doc.publication_status)){
          ElementPlus.ElMessage.success('产品评审已通过，PRD 已同步到 AI 知识库')
        }else{
          ElementPlus.ElMessage.warning('产品评审已通过，未能确认同步结果。请在需求详情中核对评审资料。')
        }
      }
      async function act(data,scope=project.value,onConflict){
        if(busy.value)return null
        busy.value=true;serial++
        const pid=project.value?.id||0
        try{
          const {record,project_id}=await props.api('/api/delivery',{method:'POST',json:{...data,project_id:scope?.id||0,revision:scope?.revision||0}})
          const saved=await load(project_id||(['project_create','product_create'].includes(data.op)?record.id:pid))
          if(!saved){
            draft.value=null;productForm.value=null
            error.value='更改已保存，暂时无法载入最新数据。请重新加载。'
            return null
          }
          if(data.op==='story_review' && data.passed && record.review_round_id)await reportPublication(pid,record)
          else ElementPlus.ElMessage.success({message:'已保存',duration:1600,grouping:true})
          return record
        }catch(e){
          if(e.status===409&&onConflict){
            await load(pid)
            if(project.value?.id===pid)onConflict(!error.value,e.message)
          }else if(e.status===409||e.status===403){
            draft.value=null;productForm.value=null;detail.value=0;reset.value++
            await load(atHome.value?0:pid)
          }
          return null
        }finally{busy.value=false}
      }
      async function patrolAction(decision,path=decision?'decision':'run'){
        if(busy.value||switching.value)return false
        busy.value=true;serial++
        const pid=atHome.value?0:project.value.id
        try{
          const result=await props.api('/api/delivery/patrol/'+path,{
            method:'POST',json:{project_id:pid,...decision}})
          if(path==='preview')return result
          const refreshed=await load(pid)
          if(!refreshed)error.value='操作已完成，请重新加载最新巡检结果。'
          else if(path==='link')ElementPlus.ElMessage.success('已关联任务协作，处理结果将在巡检中复核')
          else ElementPlus.ElMessage.success(decision?(decision.choice==='明天提醒'?'明天再提醒':'决策已记录'):'巡检完成，共 '+result.teams+' 个工作区')
          return true
        }catch(e){
          if([403,409].includes(e.status)){
            await load(pid)
            reset.value++
          }
          return false
        }finally{busy.value=false}
      }
      const inspect=()=>patrolAction()
      Vue.provide('deliveryPatrol',{inspect,decide:patrolAction,preview:id=>patrolAction({decision_id:id},'preview'),
        link:(id,token)=>patrolAction({decision_id:id,token},'link')})
      function go(target,id=0,fromAssistant=false){
        if(target==='测试计划'){emit('plan',id,d.value.plans.find(x=>x.id===id)?.library_id);return}
        if(isAsset(target)){emit('asset',target,project.value);return}
        if(isProduct.value&&target==='项目设置')target='产品团队'
        if(isProduct.value&&target==='研发健康度')target='产品概览'
        page.value=target;focusId.value=target==='产品路线图'?-1:id
        detail.value=0;todo.value=false;draft.value=null;productForm.value=null
        assistantRecord.value=fromAssistant?id:0
        if(!fromAssistant)notifyScope(id)
        nextTick(()=>pane.value?.scrollTo(0,0))
      }
      function open(id){
        if(typeof id==='string'&&id.includes(':'))return go('数字员工巡检',id)
        comment.value='';todo.value=false;detail.value=id;notifyScope(id)}
      async function reply(){
        if(comment.value.trim()&&await act({op:'comment',id:detail.value,note:comment.value.trim()}))comment.value=''
      }
      function configure(create,preset=''){
        const id=d.value.me
        editing.value=!create
        person.value=0
        draft.value=create?{kind:'delivery',title:'',product:preset,project_status:'未开始',plan_start:'',plan_end:'',customer:'',scope:'',milestones:'',uat:'',roles:{[id]:['产品','研发负责人','发版','项目管理员']},pm:id,lead:id,release:id,shared:0,modules:['通用'],qa_map:{}}:JSON.parse(JSON.stringify(project.value))
        delete draft.value.member_info
        delete draft.value.case_module_id
        draft.value.products=(draft.value.products||[]).filter(p=>p!==draft.value.product)
        draft.value.moduleText=draft.value.modules.join('、')
      }
      function productGroups(groups,extra,label){
        const menu=Object.fromEntries(Object.entries(groups||{}).filter(([,items])=>items.length))
        const known=new Set(Object.values(menu).flat())
        const more=[...new Set(extra.filter(name=>name&&!known.has(name)))]
        if(more.length)menu[label]=more
        return menu
      }
      const options=computed(()=>productGroups(d.value.product_groups,editing.value?project.value?.products||[project.value?.product]:[],'原产品'))
      const others=computed(()=>Object.values(options.value).flat().filter(name=>name!==draft.value?.product))
      const catalog=computed(()=>{
        const active=new Set(d.value.projects.filter(p=>p.kind==='product').map(p=>p.product))
        return Object.fromEntries(Object.entries(d.value.product_groups||{}).map(([k,v])=>[k,v.filter(name=>!active.has(name))]).filter(([,v])=>v.length))
      })
      function newProduct(name=''){
        productForm.value={product:name,pm:d.value.me,lead:d.value.me,pair:false,lane:'后端',from_catalog:!!Object.keys(catalog.value).length}
      }
      async function saveProduct(){
        const {pair,lane,...fields}=productForm.value
        if(pair&&fields.pm===fields.lead)return
        const row=await act({op:'product_create',...fields,pair_lane:pair?lane:'',...(props.libraryId?{library_id:props.libraryId}:{})},null)
        if(row){atHome.value=false;go('产品概览')}
      }
      const mods=computed(()=>Array.from(new Set((draft.value?.moduleText||'').split(/[,，、\n]/).map(x=>x.trim()).filter(Boolean))))
      const directory=computed(()=>d.value.users.filter(u=>config.value?.roles[u.id]))
      const candidates=role=>directory.value.filter(u=>config.value.roles[u.id].includes(role))
      async function saveProject(){
        const x=draft.value
        const qa_map=Object.fromEntries(mods.value.filter(k=>x.qa_map[k]).map(k=>[k,x.qa_map[k]]))
        const products=x.kind==='product'?[x.product]:x.products
        const row=await act({...x,op:editing.value?'project_update':'project_create',qa_map,products,modules:mods.value},editing.value?project.value:null)
        if(row){atHome.value=false;go(editing.value?(isProduct.value?'产品团队':'项目设置'):'研发健康度')}
      }
      function home(name=tab.value){
        if(busy.value||switching.value)return
        tab.value=name;atHome.value=true;go('研发健康度');load(0)
      }
      async function shortcut(action){
        go('迭代与版本')
        await nextTick()
        work.value?.begin(action)
      }
      async function selectProject(id,target='',focus=0,action='',kind=''){
        if(busy.value||switching.value)return false
        switching.value=true
        try{
          if(!await load(id,false,kind?{kind,id:focus}:null))return false
          // Follow the selected workspace when switching between the two card lists.
          // Preserve the source tab when returning to a board, release or team list.
          if (tab.value==='我的产品'||tab.value==='项目交付') {
            tab.value=isProduct.value?'我的产品':'项目交付'
          }
          atHome.value=false
          if(kind){
            // Only planned versions have a risk view. Released versions stay
            // addressable in the version list, never default to another release.
            if(kind==='versions'&&d.value.patrol?.projects.find(p=>p.id===id)?.versions.some(v=>v.id===focus)){
              target='发布风险评估'
            }
            reset.value++
            go(target,focus,true)
            await nextTick()
            if(target==='迭代与版本')pane.value?.querySelector('.rdw-target')?.scrollIntoView({block:'nearest'})
          }else if(action)await shortcut(action)
          else go(target||(isProduct.value?'产品概览':'研发健康度'),focus)
          return true
        }finally{switching.value=false}
      }
      const picker=ref(null)
      async function openEntry(label){
        const request=++entryRequest
        if(!d.value)await firstLoad
        if(request!==entryRequest||!d.value||paused()||detail.value||todo.value||picker.value)return false
        const create=d.value.admin&&createTabs.has(label)
        if(tabs.includes(label)||create){
          const next=create?createTabs.get(label):label
          if(!atHome.value||page.value==='流程与规范')home(next)
          else tab.value=next
          if(create)label==='新建产品'?newProduct():configure(true)
          return true
        }
        if(label==='流程与规范'||(!atHome.value&&project.value&&hasMenu(menus.value,label))){
          go(label)
          return true
        }
        const product=hasMenu(productMenus.value,label),delivery=hasMenu(groups,label)
        if(!product&&!delivery)return false
        // Only the authenticated overview identifies workspaces available to the user.
        // Never infer the target from the first row or a previously visited team.
        picker.value={label,kind:product&&delivery?'产品或项目':product?'产品':'交付项目',
          choices:d.value.projects.filter(p=>p.kind==='product'?product:delivery)}
        return true
      }
      async function chooseEntry(id){
        if(!picker.value?.choices.some(p=>p.id===id))return
        const {label}=picker.value
        picker.value=null
        if(!isAsset(label))return selectProject(id,label)
        // Product assets open outside the hub. Recheck access after fetching the product.
        if(!await selectProject(id))return
        if(hasMenu(menus.value,label))go(label)
        else error.value='此功能已不可用，请核对当前账号和权限。'
      }
      function refreshVisible(){if(!document.hidden)load(undefined,true)}
      onMounted(()=>{
        firstLoad=load(0);timer=setInterval(refreshVisible,15000)
        document.addEventListener('visibilitychange',refreshVisible)
      })
      onBeforeUnmount(()=>{
        document.removeEventListener('visibilitychange',refreshVisible)
        clearInterval(timer);serial++;entryRequest++
      })
      const storyDesk=Vue.inject('storyDesk',null)
      function panorama(){
        const item={project_id:project.value.id,kind:'stories',id:chosen.value.id}
        detail.value=0
        storyDesk.show(item)
      }
      return {pw:Vue.inject('productWorkspace',null),storyDesk,panorama,reset,inspect,d,error,busy,updated,page,focusId,pane,groups,project,manager,screen,go,open,act,load,
        configure,selectProject,openAssistantItem,openEntry,picker,chooseEntry,draft,editing,person,config,directory,candidates,mods,saveProject,
        routes,labels,personName,stamp,detail,chosen,reviewed,links,fields,history,todos,todo,comment,reply,
        stateOf,options,others,atHome,tab,work,home,switching,productForm,catalog,newProduct,saveProduct,shortcut,
        isProduct,summary,linked,productId,menus,
        ownerKeys:[['pm','产品'],['lead','研发负责人'],['release','发版'],['shared','公共账号']]}
    },
    template:`
    <section class="rd-hub">
      <aside v-if="!atHome&&project" class="rd-side">
        <div class="rd-brand"><span>研</span> 研发管理</div>
        <nav class="rd-nav" aria-label="研发管理菜单">
          <template v-for="[group,items] in menus" :key="group">
            <small>{{group}}</small>
            <button v-for="item in items" :key="item" :class="{active:item===page}" :aria-current="item===page?'page':null" @click="go(item)">{{item}}</button>
          </template>
        </nav>
      </aside>
      <div class="rd-main" ref="pane">
        <div v-if="error" role="alert" class="rd-panel rd-bar">{{error}}<button class="rd-btn" @click="load()">重新加载</button></div>
        <div v-if="!d&&!error" class="rd-empty">正在加载研发管理…</div>
        <template v-if="d">
          <template v-if="atHome && page==='流程与规范'">
            <header class="rd-head rd-bar"><h2>流程与规范</h2><button class="rd-btn" @click="home()">返回研发管理</button></header>
            <delivery-guide :d="{...d,project:null}" :go="go"/>
          </template>
          <delivery-portfolio v-else-if="atHome" :d="d" :tab="tab" :busy="busy||switching" :catalog="catalog"
            @inspect="inspect" @tab="tab=$event" @refresh="load(0)" @guide="go('流程与规范')" @enter="selectProject"
            @product="newProduct" @delivery="configure(true)"/>
          <template v-else-if="project">
            <header class="rd-head rd-bar">
              <button class="rd-btn small" @click="home()">返回研发管理</button>
              <h2>{{page}}</h2>
              <select aria-label="选择产品和项目" :value="project.id" :disabled="busy||switching" @change="selectProject($event.target.value)">
                <option v-for="p in d.projects" :key="p.id" :value="p.id">{{p.kind==='product'?p.product:p.product+' / '+p.title}}</option>
              </select>
              <button v-if="pw && isProduct" class="rd-link" type="button" @click="pw.open(project.id)">工作空间</button>
              <template v-if="page!=='迭代与版本'">
                <button class="rd-link" v-if="summary?.can_iteration" :disabled="busy" @click="shortcut('iteration_create')">新建迭代</button>
                <button class="rd-link" v-if="summary?.can_version" :disabled="busy" @click="shortcut('version_create')">规划版本</button>
              </template>
              <span class="rd-spacer"></span>
              <span class="rd-muted" title="当前页面每 15 秒刷新一次，编辑时暂停">{{updated}}</span>
              <button class="rd-btn" :disabled="busy||switching" @click="load()">刷新</button>
              <button class="rd-btn primary" @click="todo=true">我的待办 · {{todos.length}}</button>
            </header>
            <section v-if="isProduct && ['产品概览','关联交付项目'].includes(page)" class="rd-panel rdp-context">
              <div class="rd-bar">
                <strong class="rdp-name">{{project.product}}</strong>
                <span class="rd-tag">团队 {{summary?.stats?.members}} 人</span>
                <span class="rd-muted">产品负责人 {{personName(project.pm)}} · 研发负责人 {{personName(project.lead)}}</span>
                <span class="rd-spacer"></span>
                <button v-if="page==='产品概览'" class="rd-btn small" @click="go('需求与工单')">进入需求池</button>
                <button v-else-if="d.admin" class="rd-btn small" @click="configure(true,project.product)">新建交付项目</button>
              </div>
              <div class="rd-bar" v-if="page==='产品概览'">
                <span class="rd-muted">关联交付项目</span>
                <span v-if="!linked.length">暂无可见项目</span>
                <button v-for="p in linked" :key="p.id" class="rd-link" @click="selectProject(p.id)">{{p.title}}</button>
              </div>
              <delivery-linked-projects v-else :projects="linked" :busy="busy||switching" @enter="selectProject"/>
            </section>
            <section v-if="!isProduct&&page==='研发健康度'" class="rd-panel rdp-context">
              <div class="rd-bar">
                <strong class="rdp-name">{{project.title}}</strong>
                <span class="rd-tag">{{summary?.project_status||'状态未设置'}}</span>
                <span v-if="summary?.plan_start||summary?.plan_end" class="rd-muted">{{summary.plan_start||'待定'}} 至 {{summary.plan_end||'待定'}}</span>
                <span v-if="summary?.overdue_days" class="rd-tag bad">逾期 {{summary.overdue_days}} 天</span>
                <span class="rd-tag" v-if="project.customer">{{project.customer}}</span>
                <span class="rd-muted">关联产品</span>
                <template v-for="name in project.products||[project.product]" :key="name">
                  <button v-if="productId(name)" class="rd-link" @click="selectProject(productId(name))">{{name}}</button>
                  <span v-else>{{name}}</span>
                </template>
              </div>
              <template v-for="[key,label] in [['scope','合同与定制范围'],['milestones','里程碑'],['uat','UAT 验收约定与记录']]" :key="key">
                <p v-if="project[key]"><b>{{label}}　</b><span>{{project[key]}}</span></p>
              </template>
            </section>
            <component v-if="screen" ref="work" :is="screen" :key="project.id+':'+page+':'+reset" :page="page==='产品概览'?'研发健康度':page==='产品路线图'?'产品计划总览':page" :focus-id="focusId" :d="d" :open="open" :go="go" :act="act" :busy="busy"/>
            <delivery-members v-else-if="page==='维护人员'" :key="project.id+':'+reset" :d="d" :manager="manager" :act="act" :busy="busy" :configure="configure"/>
            <delivery-guide v-else-if="page==='流程与规范'" :d="d" :go="go"/>
            <div class="rd-panel" v-else-if="page==='项目设置'||page==='产品团队'">
              <div class="rd-bar"><h3>{{isProduct?'产品成员与岗位':'项目成员与岗位'}}</h3><span class="rd-spacer"></span><button v-if="manager" class="rd-btn primary" @click="configure(false)">{{isProduct?'编辑团队':'编辑项目'}}</button></div>
              <p class="rd-muted">团队岗位用于分派和审批。用例库与测试计划权限由平台角色管理。</p>
              <div class="rd-scroll"><table class="rd-table"><thead><tr><th>成员</th><th>团队角色</th><th>默认负责人</th><th>负责测试的模块</th></tr></thead>
                <tbody><tr v-for="u in d.users.filter(u=>project.roles[u.id])" :key="u.id"><td>{{u.name}} · {{u.username}}</td><td>{{project.roles[u.id].map(role=>isProduct&&role==='项目管理员'?'团队管理员':role).join('、')}}</td>
                  <td>{{ownerKeys.filter(k=>project[k[0]]===u.id).map(k=>k[1]).join('、')||'—'}}</td><td>{{project.modules.filter(m=>project.qa_map[m]===u.id).join('、')||'—'}}</td></tr></tbody>
              </table></div>
              <p>未分配测试的模块会交给研发负责人转派。{{project.modules.filter(m=>!project.qa_map[m]).join('、')||'所有模块均已分配测试。'}}</p>
            </div>
          </template>
          <el-dialog v-if="picker" :model-value="true" @close="picker=null" width="min(92vw,460px)"
            class="rd-dialog rd-entry" append-to-body :title="'选择'+picker.kind">
            <p class="rd-muted">打开「{{picker.label}}」</p>
            <div class="rd-entry-list" v-if="picker.choices.length">
              <button v-for="p in picker.choices" :key="p.id" type="button" class="rd-btn" @click="chooseEntry(p.id)">
                <span class="rd-tag" :class="{ok:p.kind==='product'}">{{p.kind==='product'?'产品':'项目'}}</span>
                <span>{{p.kind==='product'?p.product:p.product+' / '+p.title}}</span>
              </button>
            </div>
            <p v-else role="status" class="rd-context">暂无可访问的{{picker.kind}}，请联系管理员核对团队分工。</p>
            <template #footer><button type="button" class="rd-btn" @click="picker=null">取消</button></template>
          </el-dialog>
          <el-dialog :model-value="!!productForm" @close="productForm=null" width="min(94vw,560px)" class="rd-dialog rdp-create" append-to-body title="新建产品" :close-on-click-modal="false">
            <form v-if="productForm" @submit.prevent="saveProduct" class="rd-fields">
              <div class="rd-wide rd-bar">
                <button type="button" class="rd-btn" :class="{primary:productForm.from_catalog}" :disabled="!Object.keys(catalog).length" @click="productForm.from_catalog=true;productForm.product=''">从目录选择</button>
                <button type="button" class="rd-btn" :class="{primary:!productForm.from_catalog}" @click="productForm.from_catalog=false;productForm.product=''">新增产品名称</button>
              </div>
              <label v-if="productForm.from_catalog" class="rd-wide">所属产品<product-picker v-model="productForm.product" :groups="catalog"/></label>
              <label v-else class="rd-wide">产品名称<input v-model.trim="productForm.product" required maxlength="100" placeholder="输入新产品名称"></label>
              <label v-for="[key,label] in [['pm','产品负责人'],['lead','研发负责人']]" :key="key">{{label}}
                <select v-model="productForm[key]" :aria-label="label" required>
                  <option v-for="u in d.users" :key="u.id" :value="u.id">{{u.name}} · {{u.username}}</option>
                </select>
              </label>
              <div class="rd-wide rd-choices">
                <label><input type="checkbox" v-model="productForm.pair">两人协作</label>
                <label v-if="productForm.pair">开发岗位
                  <select aria-label="开发岗位" v-model="productForm.lane">
                    <option>后端</option><option>前端B</option><option>前端C</option>
                  </select>
                </label>
                <span v-if="productForm.pair && productForm.pm===productForm.lead" role="alert">请选择两位不同的负责人</span>
              </div>
              <p class="rd-wide rd-context">{{productForm.pair?'产品负责人兼各模块测试和发版，研发负责人兼开发。你可在「产品团队」调整分工。':'创建后，你将负责团队管理和发版，可在「产品团队」调整分工。'}}系统会在当前用例库补齐缺少的产品目录，不会创建用例。</p>
              <div class="rd-wide rd-bar"><span class="rd-spacer"></span>
                <button class="rd-btn" type="button" @click="productForm=null">取消</button>
                <button class="rd-btn primary" type="submit" :disabled="busy||!productForm.product||(productForm.pair&&productForm.pm===productForm.lead)">创建产品</button>
              </div>
            </form>
          </el-dialog>
          <el-dialog :model-value="!!draft" @close="draft=null" width="min(94vw,800px)" class="rd-dialog" append-to-body :title="editing?(isProduct?'编辑团队':'编辑项目'):'新建交付项目'" :close-on-click-modal="false">
            <form v-if="draft" @submit.prevent="saveProject" class="rd-fields rdp-fields">
              <template v-if="draft.kind!=='product'">
                <label>所属产品<product-picker v-model="draft.product" :groups="options" @update:model-value="draft.products=draft.products.filter(name=>name!==$event)"/></label>
                <label>项目名称<input v-model.trim="draft.title" required maxlength="100" placeholder="例如，检票体验升级"></label>
                <label>客户名称<input v-model.trim="draft.customer" maxlength="120" placeholder="选填"></label>
                <delivery-project-fields :draft="draft"/>
                <div class="rdp-multi rd-wide">其他关联产品
                  <el-select v-model="draft.products" multiple filterable aria-label="其他关联产品" placeholder="可选多个产品">
                    <el-option v-for="name in others" :key="name" :value="name" :label="name"/>
                  </el-select>
                </div>
                <label class="rd-wide">合同与定制范围<textarea v-model.trim="draft.scope" maxlength="4000" rows="2" placeholder="选填"></textarea></label>
                <label>里程碑<textarea v-model.trim="draft.milestones" maxlength="2000" rows="2"></textarea></label>
                <label>UAT 验收约定与记录<textarea v-model.trim="draft.uat" maxlength="2000" rows="2"></textarea></label>
              </template>
              <p v-else class="rd-wide rd-context">{{draft.product}} · 团队分工沿用于此产品的迭代和版本。交付项目另行管理。</p>
              <div class="rd-wide rd-bar"><strong>成员与岗位</strong><span class="rd-spacer"></span>
                <select v-model="person" aria-label="选择成员"><option :value="0">选择账号</option><option v-for="u in d.users.filter(u=>!draft.roles[u.id])" :key="u.id" :value="u.id">{{u.name}} · {{u.username}}</option></select>
                <button class="rd-btn" type="button" :disabled="!person" @click="draft.roles[person]=['项目组'];person=0">添加成员</button>
              </div>
              <div class="rd-wide rd-members">
                <section v-for="u in directory" :key="u.id">
                  <div class="rd-bar"><strong>{{u.name}} · {{u.username}}</strong><button type="button" class="rd-link" @click="delete draft.roles[u.id]">移除</button></div>
                  <div class="rd-choices"><label v-for="role in d.role_options" :key="role"><input type="checkbox" :value="role" v-model="draft.roles[u.id]">{{draft.kind==='product'&&role==='项目管理员'?'团队管理员':role}}</label></div>
                </section>
              </div>
              <label v-for="[field,role] in ownerKeys" :key="field">{{role}}{{field==='shared'?'（项目组提生产 Bug 时必填）':''}}
                <select v-model="draft[field]" :required="field!=='shared'"><option :value="0">{{field==='shared'?'不设置':'选择负责人'}}</option><option v-for="u in candidates(role)" :key="u.id" :value="u.id">{{u.name}}</option></select>
              </label>
              <label class="rd-wide">模块名称（用顿号或逗号分隔）<input v-model="draft.moduleText" required></label>
              <label v-for="m in mods" :key="m">{{m}} · 测试
                <select v-model="draft.qa_map[m]"><option :value="undefined">研发负责人转派</option><option v-for="u in candidates('测试')" :key="u.id" :value="u.id">{{u.name}}</option></select>
              </label>
              <div class="rd-wide rd-bar"><span class="rd-muted">可兼任多个岗位。生产 Bug 的修复人不能验证自己的修复。</span><span class="rd-spacer"></span><button type="button" class="rd-btn" @click="draft=null">取消</button><button type="submit" class="rd-btn primary" :disabled="busy">{{editing?(isProduct?'保存团队':'保存项目'):'创建交付项目'}}</button></div>
            </form>
          </el-dialog>
          <el-drawer v-model="todo" title="我的待办" append-to-body size="min(92vw,480px)" class="rd-drawer">
            <p v-if="!todos.length" class="rd-empty">当前团队暂无待办</p>
            <div class="rd-item" v-for="r in todos" :key="r.id"><button class="rd-link" @click="open(r.id)">{{r.kind==='patrol'?'小卡 · ':'#'+r.id+' '}}{{r.title}}</button>
              <p v-if="r.kind==='patrol'" class="rd-muted">{{r.reason}}</p>
              <p>{{labels[r.kind]}} · {{stateOf(r)}} · {{personName(r.assignee)}}</p>
              <small v-if="r.kind==='bugs'&&r.reporter===d.me&&r.status==='待项目验证'">你是实际提出人，请与项目组公共账号核对验证结果。</small>
            </div>
          </el-drawer>
          <el-drawer :model-value="!!detail" @close="detail=0" title="事项详情" size="min(94vw,610px)" append-to-body class="rd-drawer">
            <article v-if="chosen" :key="chosen.id">
              <div class="rd-bar"><span class="rd-tag">{{labels[chosen.kind]}} #{{chosen.id}}</span><span class="rd-spacer"></span><button class="rd-link" @click="go(routes[chosen.kind],chosen.id)">前往{{routes[chosen.kind]}} →</button></div>
              <h2>{{chosen.title}}</h2>
              <template v-if="chosen.kind==='stories'">
                <button v-if="storyDesk?.enabled" type="button" class="rd-btn" @click="panorama">需求全景</button>
                <delivery-delegate v-if="reviewed(chosen)" :story="chosen" :key="chosen.review_round_id"/>
                <delivery-review-materials v-if="chosen.review_round_id || chosen.has_review_history" :key="chosen.review_round_id+':'+chosen.status+':'+d.can_qa" :story="chosen" :history="true"/>
              </template>
              <dl><template v-for="[label,value] in fields" :key="label"><dt>{{label}}</dt><dd><a v-if="/^https?:[/][/][^ ]+$/i.test(value)" :href="value" rel="noopener noreferrer" target="_blank">{{value}} ↗</a><template v-else>{{value}}</template></dd></template></dl>
              <button v-if="chosen.plan_id&&d.can_qa" class="rd-link" @click="go('测试计划',chosen.plan_id)">查看测试计划 #{{chosen.plan_id}}</button>
              <h3 v-if="links.length">关联记录</h3>
              <div v-for="x in links" :key="x.id" class="rd-item"><button class="rd-link" @click="open(x.id)">{{labels[x.kind]}} #{{x.id}} {{x.title}}</button> · {{stateOf(x)}}</div>
              <h3>流转与评论</h3>
              <form class="rd-bar" @submit.prevent="reply"><textarea rows="2" class="rd-spacer" maxlength="4000" v-model="comment" placeholder="在原单补充进展或意见"></textarea><button class="rd-btn primary" :disabled="busy||!comment.trim()">发表评论</button></form>
              <div v-for="e in history" :key="e.id" class="rd-item"><strong>{{e.title}}</strong><div class="rd-muted">{{personName(e.creator)}} · {{stamp(e.created)}} <span v-if="e.assignee"> → {{personName(e.assignee)}}</span></div><p v-if="e.note">{{e.note}}</p></div>
            </article>
          </el-drawer>
        </template>
      </div>
    </section>`
  }
})()
