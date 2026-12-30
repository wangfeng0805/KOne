// Role desks read authorized delivery records. Demo drafts stay in the browser.
const agentViews={
  project:{color:'#3364ca',icon:'M3 4h18v13H9l-6 4z M7 9h10M7 13h6',desc:'整理用户需求，记录客户沟通与待澄清事项',
    menus:['用户需求','客户沟通']},
  product:{color:'#2060d7',icon:'M12 5C9 3 5 3 2 4v15c3-1 7-1 10 1 3-2 7-2 10-1V4c-3-1-7-1-10 1v15',desc:'查询业务规则，追问并核对文档原文'},
  development:{color:'#7455c5',icon:'m7 6-6 6 6 6m10-12 6 6-6 6M14 3l-4 18',desc:'接收产品团队的研发需求，依据 PRD 编写技术设计文档',steps:[
    ['影响分析','定位受影响的服务','沿着订单申请、费用试算和结算流程，检查各服务读取的规则版本。','关联模块','订单、票务、退款','待确认','渠道是否单独覆盖规则'],
    ['技术方案','统一计算时间基准','服务端以受理时间计算距开演时长，明确时区和等号归属，保留订单绑定的规则版本。','接口设计','试算与执行共用计费口径','交付物','技术方案与变更清单'],
    ['开发自测','提交可复验的构建','用固定时钟验证边界前后一秒，补充重复提交和部分退款的幂等测试。','检查项','边界、旧单、并发','交付物','构建编号与自测记录']]},
  kasiqa:{color:'#087f71',icon:'M12 2 3 6v6c0 5 5 8 9 10 4-2 9-5 9-10V6z M8 12l3 3 5-6',desc:'小卡 · 需求分析、覆盖矩阵与用例管理'},
  devops:{color:'#226c9e',icon:'M3 4h18v6H3zM3 14h18v6H3zM7 7h1M7 17h1',desc:'质量准出、发布检查与回退预案',steps:[
    ['准出检查','比对构建与测试证据','检查提测版本、回归报告和目标发布包的一致性，列出尚未解决的阻断缺陷。','必过场景','费率边界与已售订单','审批状态','待测试负责人确认'],
    ['发布计划','核对变更顺序','先验证兼容方式，再更新计算服务、后台配置和消费者展示。','变更对象','规则配置、退款服务','执行方式','人工审批后使用 CI/CD'],
    ['回退预案','控制异常影响','发生手续费偏差时暂停新规则生效，保留订单记录并交业务团队核对。','监测信号','试算与实际扣费差异','交付物','回退清单与验证步骤']]},
};
window.TestRail={
  props:['page','native'],emits:['go'],
  template:`<nav class="ks-menu ks-qa" aria-label="测试工作区">
    <button aria-label="返回首页" class="ks-back" @click="$emit('go','home')">返回首页</button>
    <strong>{{native?'AI 工作空间':'测试 Agent · 小卡'}}</strong>
    <template v-if="native"><button :class="{current:page==='analysis'}" @click="$emit('go','analysis')">AI 对话</button><p style="padding:0 16px;color:#71829a;font-size:12px">需求、用例与覆盖矩阵可从助手快捷入口打开</p></template>
    <template v-else>
    <button v-for="(label,key) in {overview:'测试工作台',cases:'用例管理',plans:'测试计划与执行',execution:'测试执行中心',reviews:'用例评审与复核',analysis:'AI对话',matrix:'测试点覆盖矩阵'}" :key="key"
      :class="{current:page===key}" @click="$emit('go',key)">{{label}}</button>
    </template>
  </nav>`
};
// Local preview records. Source links open only when clicked. No automatic ZenTao requests.
const projectExamples=[{
    id:'UR-001',title:'同一订单支持按票退款',product:'票务小程序',module:'订单售后',
    requester:'票务服务组',source:'客户访谈',priority:'高',team:'产品团队',status:'测试中',
    quote:'一家人买了三张票，其中一人临时不能来。能不能只退一张，让另外两人照常入场？',
    goal:'顾客可自选未核销的票申请退款，其余票保持有效，售票处无需整单退订后再出票。',
    checks:['只退所选票，按该票实付金额计算退款','已退票失效，其他两张票仍可入场'],
    confirmed:'客户确认首期覆盖小程序原价票，已核销的票不可退。',
    question:'下一期是否需要支持优惠套票拆分退款？',next:'向客户确认套票场景，并同步本次可退票范围。',
    wanted:'12 月 24 日',expected:'12 月 23 日',actual:null,
  },{
    id:'UR-002',title:'会员积分到期前提醒',product:'会员中心',module:'积分管理',
    requester:'会员运营组',source:'运营例会',priority:'中',team:'产品团队',status:'研发中',
    quote:'能在积分到期前提醒会员一次吗？最好点进去就知道这次会过期多少分。',
    goal:'在积分到期前七天，向已订阅的会员发送一次提醒，列出到期日和即将失效的积分。',
    checks:['同一会员同一到期日只收到一次提醒','积分已用完或会员取消订阅后不再提醒'],
    confirmed:'仅通知已订阅积分提醒的会员，发送前重新核对可用积分。',
    question:'不同批次的积分在同一天失效时，是否需要在详情页分别列出？',
    next:'与会员运营组确认提醒文案和积分明细的展示方式。',
    wanted:'12 月 30 日',expected:'12 月 28 日',actual:null,
  },{
    id:'UR-003',title:'按场次导出入场明细',product:'票务后台',module:'入场报表',
    requester:'场馆运营组',source:'现场反馈',priority:'高',team:'产品团队',status:'待验收',
    quote:'一天有好几场演出，对账时能不能只下载其中一场的入场记录？',
    goal:'运营人员选择场次后，可导出该场次的票号、验票时间和入场闸机，用于核对入场人数。',
    checks:['只导出所选场次的入场记录','导出行数与该场次报表中的入场记录数一致'],
    confirmed:'导出沿用场馆查看权限，文件中不包含联系方式。',
    question:'验收后是否还需要增加按闸机汇总的报表？',
    next:'请场馆运营组抽查一场演出的导出记录并确认结果。',
    wanted:'12 月 18 日',expected:'12 月 17 日',actual:'12 月 17 日',
  },{
    id:'UR-5971',title:'未激活的会员卡调整会员卡有效期',product:'定制项目（已脱敏）',module:'未指定模块',
    requester:'项目客户',source:'禅道用户需求 #5971',priority:'P3',team:'产品团队',status:'评审中',
    url:'https://lengliwh.chandao.net/requirement-view-5971.html',
    quote:'针对已经发出的卡，如果还未激活我们需要把这张卡的有效期变更，譬如说延长13个月。',
    goal:'后台用户可延长或缩短某一张已发出、未激活会员卡的有效期，不改变整个卡种。原需求举例：2026-12-23 激活，有效期至 2028-01-23。',
    checks:[],confirmed:'已发卡、未激活、后台操作、仅针对单卡，支持延长和缩短。',
    question:'13 个月指调整后的总期限，还是在原期限上增加的时长？月末激活如何计算？',
    next:'确认有效期的计算方式并补充验收标准。',wanted:'2026-12-23',expected:'未排期',actual:null,
  }];

const ProjectPreview={
  props:['stage','item'], emits:['select','choose'],
  setup(props){
    const open=Vue.ref(false), preview=Vue.ref(false), form=Vue.ref({});
    const query=Vue.ref(''), status=Vue.ref('');
    const statuses=[...new Set(projectExamples.map(x=>x.status))];
    const results=Vue.computed(()=>{
      const term=query.value.trim().toLowerCase();
      return projectExamples.filter(x=>(!status.value || x.status===status.value) &&
        [x.id,x.title,x.product,x.module,x.requester].some(v=>v.toLowerCase().includes(term)));
    });
    function resetFilters(){
      query.value=''; status.value='';
    }
    const heading=Vue.ref(null), rows=Vue.ref([]);
    Vue.watch(()=>props.item,(item,previous)=>{
      if(item) heading.value?.focus({preventScroll:true});
      else rows.value.find(row=>row.dataset.id===previous?.id)?.focus();
    },{flush:'post'});
    function start(){
      const x=props.item || results.value[0] || projectExamples[0];
      form.value={product:x.product,module:x.module,requester:x.requester,
        title:x.title,description:x.goal,checks:x.checks.join('；'),priority:x.priority,team:x.team,wanted:x.wanted,reviewer:"项目团队代表"};
      preview.value=false;
      open.value=true;
    }
    return {query,status,statuses,results,resetFilters,heading,rows,open,preview,form,start,menus:agentViews.project.menus};
  },
  template:`
  <section class="kw-project">
    <section v-if="!item" class="ur-list" aria-label="用户需求列表">
      <header class="kw-row">
        <h2>用户需求列表</h2><small>{{results.length}} 条</small>
        <i class="spacer"></i>
        <el-button type="primary" @click="start">提用户需求</el-button>
      </header>
      <div class="ur-search">
        <el-input v-model="query" aria-label="搜索用户需求" placeholder="搜索编号、需求名称、产品、模块或需求人" clearable/>
        <select v-model="status" aria-label="需求状态">
          <option value="">全部状态</option>
          <option v-for="s in statuses" :key="s">{{s}}</option>
        </select>
        <el-button v-if="query || status" @click="resetFilters">清空筛选</el-button>
      </div>
      <p v-if="stage" class="ur-context">选择一条需求，查看「{{menus[stage]}}」。</p>
      <div class="ur-columns ur-labels" aria-hidden="true">
        <span>编号</span><span>用户需求 / 产品模块</span><span>需求人</span><span>优先级</span>
        <span>状态</span><span>预计上线</span><span></span>
      </div>
      <button class="ur-columns ur-list-row" type="button" v-for="r in results" :key="r.id"
        ref="rows" :data-id="r.id" @click="$emit('choose',r)">
        <b class="ur-id">{{r.id}}</b>
        <span class="ur-name"><b>{{r.title}}</b><small>{{r.product}} / {{r.module}}</small></span>
        <span class="ur-requester">{{r.requester}}</span>
        <span class="ur-priority" :class="{high:r.priority==='高'}">{{r.priority}}<span>优先级</span></span>
        <span class="kw-tag" :data-status="r.status">{{r.status}}</span>
        <span class="ur-expected"><span>预计上线 </span>{{r.expected}}</span>
        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m9 5 7 7-7 7"/></svg>
      </button>
      <p v-if="!results.length" role="status" class="ur-empty">未找到符合条件的需求</p>
    </section>
    <template v-else>
    <el-button link type="primary" class="ur-back" aria-label="返回需求列表" @click="$emit('select',0)">← 返回需求列表</el-button>
    <div class="ur-sheet">
      <header>
        <div class="kw-row"><b class="ur-id">{{item.id}}</b><span>{{item.product}}　/　{{item.module}}</span>
          <span class="kw-tag" :data-status="item.status">{{item.status}}</span>
        </div>
        <div class="kw-row ur-heading">
          <h2 tabindex="-1" ref="heading">{{item.title}}</h2>
          <el-button type="primary" @click="start">提用户需求</el-button>
        </div>
        <div class="ur-facts">
          <div><small>需求人</small><b>{{item.requester}}</b></div>
          <div><small>接收团队</small><b>{{item.team}}</b></div>
          <div><small>客户期望上线</small><b>{{item.wanted}}</b></div>
          <div><small>{{item.actual?'实际上线':'预计上线'}}</small><b class="ur-id">{{item.actual || item.expected}}</b></div>
        </div>
      </header>
      <article>
        <h3>{{menus[stage]}}</h3>
        <template v-if="stage===0">
          <p>来源 · {{item.source}}　　优先级 · {{item.priority}}　　类别 · 定制功能</p>
          <a v-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer">查看禅道原文 ↗</a>
          <blockquote><b>{{item.url?'需求摘录':'客户原话'}}</b>　“{{item.quote}}”</blockquote>
          <b>业务需求</b><p>{{item.goal}}</p>
          <b>验收标准</b><p v-if="!item.checks.length">禅道暂无描述</p><ol v-else><li v-for="check in item.checks" :key="check">{{check}}</li></ol>
        </template>
        <template v-else>
          <blockquote>“{{item.quote}}”</blockquote>
          <b>{{item.url?'需求要点':'已确认'}}</b><p>{{item.confirmed}}</p>
          <b>待澄清</b><p>{{item.question}}</p>
          <b>交接记录</b><p v-if="item.url">禅道已提交评审，阶段为未开始。关联研发需求仅作本地演示。</p><p v-else>项目团队将 {{item.id}} 交给{{item.team}}评审。产品团队根据确认范围拆分研发需求并编写 PRD。</p>
        </template>
      </article>
      <footer class="kw-row"><span><b>下一步</b>　{{item.next}}</span><i class="spacer"></i>
        <el-button v-if="stage+1<menus.length" @click="$emit('select',stage+1)">{{menus[stage+1]}} →</el-button>
      </footer>
    </div>
    </template>
    <small>仅供演示。UR-5971 为禅道脱敏快照，不会同步变更、提交需求或发送消息。</small>
    <el-dialog v-model="open" :title="preview?'用户需求交接单 · 预览':'提用户需求 · 演示'" width="min(680px,94vw)" top="6vh" append-to-body destroy-on-close @closed="!open && (form={})">
      <p class="ur-hint">用户需求（UR）　·　示例内容仅供演示，关闭后清空</p>
      <form v-if="!preview" class="ur-form" @submit.prevent="preview=true">
        <label class="wide">用户需求名称<input v-model.trim="form.title" required maxlength="120"></label>
        <label>所属产品<input v-model.trim="form.product" required></label><label>所属模块<input v-model.trim="form.module"></label>
        <label>需求人<input v-model.trim="form.requester"></label><label>客户期望上线<input v-model.trim="form.wanted"></label>
        <label>优先级<select v-model="form.priority"><option v-if="form.priority==='P3'">P3</option><option>高</option><option>中</option><option>低</option></select></label>
        <label>指派给<select aria-label="指派给" v-model="form.team"><option>产品团队</option><option>技术团队</option></select></label>
        <label class="wide">评审人<input v-model.trim="form.reviewer" required></label>
        <label class="wide">业务需求描述<textarea v-model.trim="form.description" required rows="2"></textarea></label>
        <label class="wide">验收标准<textarea v-model.trim="form.checks" rows="2"></textarea></label>
        <div class="wide"><el-button type="primary" native-type="submit" :disabled="!form.title || !form.product || !form.reviewer || !form.description">预览交接单</el-button></div>
      </form>
      <div v-else class="ur-preview">
        <h3>{{form.title}}</h3><p>{{form.product}} / {{form.module || '未指定模块'}}　·　{{form.priority}}优先级</p>
        <p>需求人 · {{form.requester || '待确认'}}　　客户期望上线 · {{form.wanted || '待确认'}}</p>
        <b>业务需求</b><p>{{form.description}}</p><b>验收标准</b><p>{{form.checks || '待确认'}}</p>
        <p>评审人 · {{form.reviewer}}</p>
        <p>项目团队 → {{form.team}}评审 → 产品团队拆分研发需求、编写 PRD</p>
        <el-button @click="preview=false">继续编辑</el-button><el-button type="primary" @click="open=false">关闭预览</el-button>
      </div>
    </el-dialog>
  </section>`
};

// Keep examples scoped to the current login and separate from the live requirement register.
const demoByAccount=new WeakMap();
const storyDefaults={category:'功能',reviewer:'产品负责人',owner:'开发团队',priority:'P2',plan:'',title:'',prd:'',checks:''};
function requirementDemoFor(user){
  if(!demoByAccount.has(user)){
    const rows=Vue.ref([
      {id:'SR-005',ur:'UR-5971',sample:true,title:'后台调整单张未激活会员卡的有效期',priority:'P3',status:'待评审',
       prd:'后台用户选择一张已发出且未激活的会员卡，查看当前有效期并设置新的期限，允许延长或缩短。仅此卡生效，同卡种的其他卡保持不变。保存时需重新校验激活状态。',
       checks:'调整一张未激活卡后，卡种配置和其他卡不变。已激活卡不能修改。\n按调整后总期限为 13 个月的示例，2026-12-23 激活，到期日为 2028-01-23。期限口径和月末规则待确认。'},
      {id:'SR-001',ur:'UR-001',title:'选择可退票并预览退款金额',priority:'P1',plan:'V3.2',status:'测试中',owner:'交易开发组',
       prd:'订单详情增加「按票退款」。仅允许选择未核销、未退款的原价票。选择后按各票实付金额合计并展示退款明细。提交前再次检查票状态。',
       checks:'三张原价票中选一张时，仅显示该票的实付金额。\n选中的票已核销时，阻止提交并提示重新选择。'},
      {id:'SR-002',ur:'UR-001',title:'部分退票后保留其余票的入场资格',priority:'P1',plan:'V3.2',status:'研发中',owner:'核验开发组',
       prd:'接到退款成功通知后，只注销本次退款对应的票码。订单保留未退票的入场凭证，重复通知不得影响其他票码。',
       checks:'已退票扫码时提示票已失效。\n其余两张票仍可正常核验。'},
      {id:'SR-003',ur:'UR-002',title:'积分到期前七天向已订阅会员发送提醒',plan:'V2.6',status:'研发中',owner:'会员开发组',
       prd:'按会员和到期日汇总即将失效的积分。发送前核对订阅状态和可用积分，消息中展示到期日期及积分数量。',
       checks:'同一会员同一到期日只收到一次提醒。\n积分已用完或已退订时不发送。'},
      {id:'SR-004',ur:'UR-003',title:'按场次筛选并导出入场记录',plan:'V3.1',status:'已上线',owner:'报表开发组',
       prd:'在入场报表中选择单个授权场次，导出该场次的票号、验票时间和闸机。导出文件不包含联系方式。',
       checks:'导出结果不含其他场次记录。\n文件行数与页面显示的入场记录数一致。'}
    ].map(row=>({...storyDefaults,...row})));
    demoByAccount.set(user,{stories:rows,users:projectExamples});
  }
  return demoByAccount.get(user);
}

// Product and development use one story collection. Designs belong to individual stories.
const StoryPreview={
  props:{user:Object,development:Boolean,documents:Boolean}, emits:['resetScroll','list'],
  setup(props, {emit}){
    const {ref,computed}=Vue;
    const sources=new Map(projectExamples.map(ur=>[ur.id,ur]));
    const products=[...new Set(projectExamples.map(ur=>ur.product))];
    const rows=requirementDemoFor(props.user).stories;
    const design=ref(null);
    const fields=[
      {key:'solution',label:'技术方案',hint:'说明实现流程、影响范围和关键业务规则'},
      {key:'data',label:'接口与数据设计',hint:'记录接口变更、字段、数据约束及兼容方式'},
      {key:'risks',label:'异常处理与自测',hint:'列出边界条件、失败处理和验收验证步骤'}
    ];
    function editDesign(){
      const row=current.value;
      if(!props.development || !row.prd || row.status==='草稿')return;
      design.value={solution:'',data:'',risks:'',...row.design};
      emit('resetScroll');
    }
    function saveDesign(){
      if(!props.development || !design.value?.solution.trim())return;
      current.value.design={...design.value};
      show(current.value);
    }
    const product=ref(''), status=ref(''), query=ref(''), current=ref(null), form=ref(null);
    const source=computed(()=>sources.get((form.value || current.value)?.ur));
    const filtered=computed(()=>{
      const q=query.value.trim().toLowerCase();
      return rows.value.filter(r=>{
        const ur=sources.get(r.ur);
        return (!props.documents || r.design) && (!product.value || product.value===ur.product) && (!status.value || r.status===status.value)
          && [r.id,r.title,r.ur,ur.title,ur.product,ur.module,r.prd,r.owner].some(v=>v.toLowerCase().includes(q));
      });
    });
    const related=computed(()=>rows.value.filter(r=>r.ur===current.value?.ur && r.id!==current.value?.id));
    function clear(){product.value=''; status.value=''; query.value='';}
    function show(row=null){design.value=null;current.value=row;form.value=null;emit('resetScroll');}
    function start(ur){
      form.value={...storyDefaults,ur:ur || projectExamples.find(x=>x.product===product.value)?.id || ''};
      emit('resetScroll');
    }
    const validTitle=computed(()=>!!(source.value && form.value?.title.trim()));
    const ready=computed(()=>validTitle.value && ['reviewer','owner','prd','checks'].every(k=>form.value[k].trim()));
    function save(draft){
      if(!(draft ? validTitle.value : ready.value))return;
      const row={...form.value,status:draft?'草稿':'待评审'};
      if(row.id)rows.value.splice(rows.value.findIndex(r=>r.id===row.id),1,row);
      else{
        row.id='SR-'+String(rows.value.length+1).padStart(3,'0');
        rows.value.unshift(row);
      }
      if(!filtered.value.some(r=>r.id===row.id))clear();
      show(draft?null:row);
    }
    return {design,fields,editDesign,saveDesign,products,sources,product,status,query,filtered,current,form,source,related,clear,show,start,validTitle,ready,save};
  },
  template:`
  <section class="sr-panel" aria-label="研发需求">
    <section class="ur-list" v-if="!current && !form">
      <header class="kw-row">
        <h2>{{documents?'技术设计文档':'研发需求列表'}}</h2><small>{{filtered.length}} 条</small><i class="spacer"></i>
        <el-button v-if="documents" @click="$emit('list')">选择研发需求</el-button>
        <el-button v-else-if="!development" type="primary" @click="start()">提研发需求</el-button>
      </header>
      <div class="sr-filters">
        <el-select v-model="product" clearable filterable placeholder="全部产品" aria-label="筛选所属产品">
          <el-option v-for="name in products" :key="name" :value="name" :label="name"/>
        </el-select>
        <select v-model="status" aria-label="研发需求状态"><option value="">全部状态</option>
          <option v-for="name in ['草稿','待评审','研发中','测试中','已上线']" :key="name">{{name}}</option>
        </select>
        <el-input v-model="query" clearable placeholder="搜索需求编号、名称、用户需求或 PRD" aria-label="搜索研发需求"/>
        <el-button v-if="product || status || query" @click="clear">清空筛选</el-button>
      </div>
      <div class="sr-grid sr-labels" aria-hidden="true"><span>编号</span><span>研发需求名称 / 产品模块</span><span>来源需求</span><span>优先级</span><span>计划</span><span>状态</span><span>指派给</span><span>{{development?'技术设计':'文档'}}</span></div>
      <button v-for="r in filtered" :key="r.id" class="sr-grid sr-row" @click="show(r)">
        <b class="sr-id">{{r.id}}</b>
        <span class="sr-name"><b>{{r.title}}</b><small><strong v-if="r.sample" class="sr-sample">演示拆分 · </strong>{{sources.get(r.ur).product}} / {{sources.get(r.ur).module}}</small></span>
        <span class="sr-origin" :title="sources.get(r.ur).title">{{r.ur}}</span>
        <span class="sr-priority" :data-level="r.priority">{{r.priority}}</span>
        <span class="sr-plan">{{r.plan || '未排期'}}</span>
        <span class="kw-tag" :data-status="r.status">{{r.status}}</span>
        <span class="sr-owner">{{r.owner || '待指派'}}</span>
        <span class="sr-doc">{{development?(r.design?'草稿':r.status==='草稿'?'待提交':'待编写'):r.prd?'PRD':'待补充'}} ›</span>
      </button>
      <p class="sr-empty" v-if="!filtered.length">{{documents && !query && !product && !status?'暂无技术设计文档。请先选择研发需求，阅读 PRD 后编写技术设计。':'暂无匹配的研发需求'}}</p>
    </section>
    <section v-else-if="design" class="ur-sheet sr-design">
      <header>
        <div class="kw-row"><b class="ur-id">{{current.id}}</b><span>{{current.title}}</span><span class="kw-tag">草稿</span></div>
        <h2>技术设计文档</h2>
      </header>
      <div class="sr-design-body">
        <aside>
          <b>PRD 正文 · 只读</b>
          <p class="sr-text">{{current.prd}}</p>
          <b>验收标准</b><p class="sr-text">{{current.checks || '待补充'}}</p>
          <small>来源　{{source.id}} · {{source.title}}</small>
          <p v-if="current.sample">此 PRD 与验收标准为演示拆分，尚未确认。</p>
        </aside>
        <form class="ur-form" @submit.prevent="saveDesign">
          <label class="wide" v-for="field in fields" :key="field.key">{{field.label}}
            <textarea v-model="design[field.key]" :rows="field.key==='solution'?5:3" :placeholder="field.hint" maxlength="8000"></textarea>
          </label>
          <div class="wide kw-row">
            <el-button type="primary" native-type="submit" :disabled="!design.solution.trim()">保存设计草稿</el-button>
            <el-button @click="show(current)">取消</el-button>
          </div>
        </form>
      </div>
    </section>
    <form v-else-if="form" class="ur-sheet sr-editor" @submit.prevent="save(false)">
      <h2>{{form.id?'编辑草稿':'提研发需求'}}</h2>
      <p>选择用户需求后自动带入所属产品与模块。需求层级为 SR。</p>
      <div class="ur-form">
        <label class="wide">来源用户需求<select v-model="form.ur" required>
          <option value="" disabled>选择来源用户需求（UR）</option>
          <option v-for="ur in Array.from(sources.values())" :key="ur.id" :value="ur.id">{{ur.id}} · {{ur.title}}（{{ur.product}}）</option>
        </select></label>
        <div v-if="source" class="wide sr-source"><b>{{source.product}} / {{source.module}}</b>　{{source.goal}}</div>
        <label class="wide">研发需求名称<input v-model.trim="form.title" maxlength="120" required placeholder="描述本次交给开发团队的功能"></label>
        <label>评审人<input v-model.trim="form.reviewer" maxlength="40"></label>
        <label>指派给<input v-model.trim="form.owner" maxlength="40"></label>
        <label>类别<select v-model="form.category"><option>功能</option><option>优化</option><option>性能</option></select></label>
        <label>优先级<select v-model="form.priority"><option>P1</option><option>P2</option><option>P3</option><option>P4</option></select></label>
        <label class="wide">所属计划<input v-model.trim="form.plan" maxlength="40" placeholder="可选，填写版本或迭代计划"></label>
        <label class="wide">PRD 正文<textarea v-model.trim="form.prd" rows="5" placeholder="描述业务场景、功能范围、处理规则和异常情况"></textarea></label>
        <label class="wide">验收标准<textarea v-model.trim="form.checks" rows="3" placeholder="列出可以验证的预期结果"></textarea></label>
      </div>
      <p>填写来源和名称即可存草稿。提交评审还需填写评审人、指派给、PRD 正文和验收标准。</p>
      <div class="kw-row"><el-button type="primary" native-type="submit" :disabled="!ready">模拟提交评审</el-button>
        <el-button :disabled="!validTitle" @click="save(true)">存为草稿</el-button>
        <el-button @click="show(current)">取消</el-button></div>
    </form>
    <template v-else>
      <el-button class="ur-back" @click="show()">{{documents?'返回文档列表':'返回研发需求列表'}}</el-button>
      <div class="ur-sheet">
        <header>
          <div class="kw-row"><b class="ur-id">{{current.id}}</b>{{source.product}} / {{source.module}}
            <span class="kw-tag" :data-status="current.status">{{current.status}}</span></div>
          <div class="kw-row ur-heading"><h2>{{current.title}}</h2>
            <template v-if="development">
              <span v-if="current.status==='草稿' || !current.prd">等待产品团队提交 PRD</span>
              <el-button v-else type="primary" @click="editDesign">{{current.design?'编辑技术设计':'编写技术设计'}}</el-button>
            </template>
            <el-button v-else-if="current.status==='草稿'" type="primary" @click="form={...current}">编辑草稿</el-button>
            <el-button v-else @click="start(current.ur)">从同一用户需求再拆一条</el-button>
          </div>
          <div class="ur-facts">
            <div><small>指派给</small><b>{{current.owner || '待指派'}}</b></div>
            <div><small>评审人</small><b>{{current.reviewer || '待指定'}}</b></div>
            <div><small>优先级 / 类别</small><b>{{current.priority}} / {{current.category}}</b></div>
            <div><small>所属计划</small><b>{{current.plan || '未排期'}}</b></div>
          </div>
        </header>
        <article>
          <div class="sr-source"><b>来源用户需求　{{source.id}} · {{source.title}}</b><p>{{source.quote}}</p>
            <a v-if="source.url" :href="source.url" target="_blank" rel="noopener noreferrer">查看禅道用户需求 ↗</a>
            <p v-if="current.sample" class="sr-sample">演示拆分 · PRD 和验收标准为示例，禅道原需求仍在评审中。</p>
            <div class="kw-row" v-if="related.length">同一来源
              <el-button link type="primary" v-for="r in related" :key="r.id" @click="show(r)">{{r.id}} · {{r.title}}</el-button>
            </div>
          </div>
          <section v-if="current.design" class="sr-saved">
            <h3>技术设计文档 <span class="kw-tag">草稿</span></h3>
            <template v-for="field in fields" :key="field.key">
              <b>{{field.label}}</b><p class="sr-text">{{current.design[field.key] || '待补充'}}</p>
            </template>
          </section>
          <h3>PRD 正文</h3><p class="sr-text">{{current.prd || '待补充'}}</p>
          <h3>验收标准</h3><p class="sr-text">{{current.checks || '待补充'}}</p>
        </article>
      </div>
    </template>
    <small>产品与研发共用本页的演示需求。新增需求和设计草稿在刷新页面或退出登录后清空，不写入禅道。</small>
  </section>`
};

// Both entry points open the same decision. Never pass a patrol key to the QA job API.
window.PatrolInbox = {
  props:['items','busy'],
  emits:['patrol'],
  template:`
    <section v-if="items?.length" class="wr-patrol" aria-label="巡检待办">
      <details open>
        <summary>巡检待办（{{items.length}}）<small>数字员工发现以下事项需要你决策</small></summary>
        <div class="wr-patrol-list">
          <button type="button" v-for="item in items" :key="item.key" :disabled="busy" @click="$emit('patrol',item)">
            <span><b>{{item.project_name}}</b><strong>{{item.title}}</strong><small>{{item.reason}}</small></span>
            <span>去决策　→</span>
          </button>
        </div>
      </details>
    </section>`
};

window.AgentHub={
  components:{StoryPreview,ProjectPreview,TestRail:window.TestRail,PlatformPanel:window.PlatformPanel,PatrolInbox:window.PatrolInbox},
  props:['activePage','user','api','jobs','labels','busy','patrol'], emits:['workspace','navigate','refresh','resume','patrol','home'],
  setup(props,{emit}){
    const {computed,ref}=Vue;

    const list=Object.entries(props.user.agents).filter(([id])=>agentViews[id])
      .map(([id,item])=>({id,...item,...agentViews[id]}));
    const selected=ref(list.length===1?list[0].id:'home');
    const storyDesk=Vue.inject('storyDesk',null)
    const live=computed(()=>!!storyDesk?.enabled)
    const demo=ref(false), latest=ref([]), loadError=ref(''), fetching=ref(false)
    const previewRole=computed(()=>['project','development','devops'].includes(selected.value))
    const realPage=computed(()=>live.value && !demo.value && previewRole.value)
    const showStories=computed(()=>realPage.value || (live.value && selected.value==='product' && productTab.value==='delivery'))
    let serial=0
    async function recentStories(){
      const request=++serial
      latest.value=[];loadError.value=''
      if(!props.activePage || !showStories.value)return
      fetching.value=true
      try{
        const rows=await props.api('/api/home/stories',{quiet:true,cache:'no-store'})
        if(request===serial)latest.value=rows.items.slice(0,6)
      }catch(e){if(request===serial)loadError.value=e.message}
      finally{if(request===serial)fetching.value=false}
    }
    const productVisited=ref(selected.value==='product');
    const stage=ref(0), root=ref(null), lens=ref(0), productTab=ref('qa'), notes=ref([]);
    Vue.watch([selected,showStories,()=>props.activePage],recentStories,{immediate:true})
    Vue.onBeforeUnmount(()=>{serial++})
    const projectItem=Vue.shallowRef(null);
    function projectSection(n,item=n===0 ? null : projectItem.value){
      stage.value=n;
      projectItem.value=item;
      if(root.value)root.value.scrollTop=0;
    }
    const active=computed(()=>list.find(x=>x.id===selected.value));
    const questions=[
      ['模拟运营人员','修改门槛后，已售订单也会跟着变吗？','建议保留购票时的规则版本。批量应用前，列出受影响的场次、票种和已售订单。','产品确认历史订单适用版本，运营核对场次范围。'],
      ['模拟消费者','两张票只退一张，手续费怎么算？','当前示例仅覆盖整单退票。还要明确单张实付金额、优惠分摊和剩余票的状态。','产品补充分摊规则，测试增加部分退票场景。']
    ];
    const devTab=ref('stories'), devPanel=ref(null);
    function selectDev(tab){
      devTab.value=tab;
      devPanel.value?.show();
      if(root.value)root.value.scrollTop=0;
    }
    const detail=computed(()=>selected.value==='development' && devTab.value ? null : active.value?.steps?.[stage.value]);
    const personal=ref('home'), recent=ref([]);
    const panels={todo:'我的待办',recent:'最近使用'};
    if(props.user.agents.kasiqa && !props.user.agents.kasiqa.planned)panels.needs='最近参与的需求';
    const pending=computed(()=>props.jobs.filter(j=>!['completed','queued','reading','analysis','generating','reviewing'].includes(j.status)));
    function mine(id){
      pick('home'); personal.value=id;
      if(props.user.agents.kasiqa && id!=='recent') emit('refresh');
    }
    function pick(id){
      demo.value=false;personal.value='home';
      projectItem.value=null;
      if(id!=='home')recent.value=[id,...recent.value.filter(k=>k!==id)];
      if(id==='product')productVisited.value=true;productTab.value='qa';devTab.value='stories';selected.value=id; stage.value=0; if(root.value)root.value.scrollTop=0;}
    return {storyDesk,live,previewRole,demo,realPage,showStories,latest,loadError,fetching,recentStories,devTab,devPanel,selectDev,personal,panels,recent,pending,mine,productVisited,projectItem,projectSection,list,selected,active,stage,detail,pick,root,lens,productTab,notes,questions};
  },
  template:`
  <section class="kw">
    <split-pane :name="selected">
      <test-rail v-if="selected==='kasiqa'" page="overview" @go="id=>id==='home'?$emit('home'):id==='overview'?pick('kasiqa'):$emit('workspace',id)"/>
      <nav v-else-if="active" class="ks-menu" aria-label="岗位工作区">
        <button aria-label="返回首页" class="ks-back" @click="$emit('home')">返回首页</button>
        <strong>{{active.name}}</strong>
        <template v-if="selected==='product'">
          <button :class="{current:productTab==='qa'}" @click="productTab='qa'">产品知识问答</button>
          <button v-if="live" :class="{current:productTab==='delivery'}" @click="productTab='delivery'">需求全景</button>
          <button v-if="live" @click="storyDesk.show(null,'changes','product')">变更与评审</button>
          <small v-if="live">流程演示</small>
          <button aria-label="研发需求列表" :class="{current:productTab==='stories'}" @click="productTab='stories'">研发需求列表 <em>演示</em></button>
          <button aria-label="AI 需求评审" :class="{current:productTab==='review'}" @click="productTab='review'">AI 需求评审 <em>演示</em></button>
          <small>规划中</small>
          <button v-for="name in ['需求分析','业务规则提取']" disabled>{{name}}</button>
        </template>
        <template v-else-if="realPage">
          <button class="current" @click="recentStories">关联研发需求</button>
          <button @click="storyDesk.show(null,'changes',selected)">变更与评审</button>
          <button @click="storyDesk.show(null,'criteria',selected)">验收依据</button>
          <button @click="storyDesk.show(null,'inbox')">我的复核待办</button>
        </template>
        <template v-else-if="selected==='project'">
          <small>客户需求</small>
          <button v-for="(name,n) in active.menus" :key="name" :class="{current:stage===n}" @click="projectSection(n)">{{name}}</button>
        </template>
        <template v-else>
          <template v-if="selected==='development'">
            <button :class="{current:devTab==='stories'}" @click="selectDev('stories')">研发需求列表</button>
            <button :class="{current:devTab==='documents'}" @click="selectDev('documents')">技术设计文档</button>
          </template>
          <small>流程预览</small>
          <button v-for="(item,n) in active.steps" :key="n" :class="{current:stage===n && (selected!=='development' || !devTab)}" @click="devTab='';stage=n">{{item[0]}}</button>
          <small>规划中</small>
          <button v-for="name in ({development:['技术知识问答','API 接口设计','数据库设计','代码辅助','Code Review'],devops:['CI/CD','发布执行','运行监控']})[selected]" disabled>{{name}}</button>
        </template>
      </nav>
      <nav v-else class="ks-menu" aria-label="首页菜单">
        <button class="ks-root" :class="{current:personal==='home'}" @click="pick('home')">首页概览</button>
        <button class="ks-child" v-for="(title,id) in panels" :key="id" :class="{current:personal===id}" @click="mine(id)">{{title}}</button>
        <small v-if="list.length">研发协作</small>
        <button v-for="a in list" :key="a.id" @click="pick(a.id)">
          <svg :style="{color:a.color}" viewBox="0 0 24 24"><path :d="a.icon"/></svg>{{a.name}}
        </button>
      </nav>
    </split-pane>
    <main class="kw-body" ref="root">
      <div class="kw-content">
        <div v-if="personal!=='home'">
          <h1>{{panels[personal]}}</h1>
          <button v-if="personal==='todo' && live" class="ks-task" @click="storyDesk.show(null,'inbox')">我的复核待办 →</button>
          <patrol-inbox v-if="personal==='todo'" :items="patrol" :busy="busy" @patrol="$emit('patrol',$event)"/>
          <template v-if="personal==='recent'">
            <p>本次登录打开过的 Agent，按最近使用顺序排列。</p>
            <button class="ks-task" v-for="id in recent" @click="pick(id)">{{user.agents[id].name}}　→</button>
            <p v-if="!recent.length">暂无使用记录</p>
          </template>
          <template v-else-if="user.agents.kasiqa">
            <p>{{personal==='todo'?'小卡等待你决策、审核或重试的任务，以及你自己待处理的测试任务。':'按更新时间显示本人最近的需求分析任务，暂未接入项目成员记录。'}}</p>
            <button class="ks-task" v-for="j in (personal==='todo'?pending:jobs.slice(0,12))" :key="j.id" :disabled="busy" @click="$emit('resume',j.id)">
              <b>{{j.title}}</b><span>{{j.delegated?(j.worker_name || '小卡'):'自己测试'}} · {{labels[j.status]||j.status}}</span>
            </button>
            <p v-if="!(personal==='todo'?pending:jobs).length">暂无符合条件的分析任务</p>
          </template>
          <p v-else-if="personal==='todo' && !patrol?.length">暂无需要你处理的巡检待办</p>
          <p v-else-if="personal!=='todo'">当前仅接入本人测试分析任务，其他岗位待接入。</p>
        </div>
        <!-- Keep the report slot alive when switching to the personal inbox during a refresh. -->
        <div v-if="!active" v-show="personal==='home'">
          <div class="kw-hero">
            <div class="kw-kicker">KASI ONE · AI NATIVE WORKSPACE</div>
            <h1>你好，{{user.display_name || user.username}}</h1>
            <p>你的工作台有 {{list.length}} 个研发协作 Agent，{{live?list.length:list.filter(a=>!a.planned).length}} 个已启用。</p>
            <div class="kw-stack" aria-hidden="true"><i></i><i></i><i></i><b>K</b></div>
          </div>
        </div>
        <div v-show="personal==='home' || personal==='todo'"><slot :inRole="!!active" :todoOnly="personal==='todo'"></slot></div>
        <div v-if="!active" v-show="personal==='home'">
          <div v-if="list.length" class="kw-heading"><h2>研发协作</h2><span>按当前账号的业务角色展示</span></div>
          <div class="kw-grid">
            <button class="kw-card" v-for="a in list" :key="a.id" :style="{'--tone':a.color}" @click="pick(a.id)">
              <div class="kw-row"><i class="kw-icon"><svg viewBox="0 0 24 24"><path :d="a.icon"/></svg></i><b>{{a.name}}</b>
              <span :class="['kw-tag',{ready:live||!a.planned}]">{{live&&a.id!=='kasiqa'?'已接入研发管理':a.planned?'规划中':a.id==='product'?'只读':'已启用'}}</span></div>
              <p>{{a.desc}}</p><strong>{{live&&a.planned?'查看交付进度':a.id==='project'?'查看用户需求':a.id==='development'?'查看研发需求':a.planned?'查看预览':a.id==='product'?'查询产品知识':'进入测试工作台'}}　→</strong>
            </button>
          </div>
          <p v-if="!list.length">当前账号暂无研发协作角色，请联系管理员分配。</p>
          <div class="kw-heading"><h2>协作入口</h2></div>
          <div class="kw-grid">
            <button v-if="user.agents.kasiqa" class="kw-jump" @click="$emit('navigate','links')"><b>追溯需求　→</b><span>按需求编号查找用例及历史修订</span></button>
            <button v-if="user.agents.kasiqa || user.agents.product" class="kw-jump" @click="$emit('navigate','knowledge')"><b>查找知识　→</b><span>{{user.agents.kasiqa?'检索产品文档、测试用例和附件':'查询授权产品资料'}}</span></button>
            <button class="kw-jump" @click="$emit('navigate','manage')"><b>查看 AI 使用情况　→</b><span>{{user.role==='admin'?'团队调用、反馈及成员角色':'我的模型调用与反馈'}}</span></button>
          </div>
        </div>
        <div v-if="active" :style="{'--tone':active.color}">
          <div class="kw-crumb"><button @click="$emit('home')">首页概览</button>　/　{{active.name}}</div>
          <div class="kw-row kw-title"><i class="kw-icon"><svg viewBox="0 0 24 24"><path :d="active.icon"/></svg></i>
            <h1>{{active.name}}</h1><span v-if="showStories" class="kw-tag ready">已接入研发管理</span><span v-else-if="demo || (selected==='product' && productTab!=='qa')" class="kw-tag">演示 · 示例数据</span><span v-else :class="['kw-tag',{ready:!active.planned}]">{{active.planned?'规划中 · 示例数据':active.id==='product'?'已启用 · 只读':'已启用'}}</span>
          </div>
          <p v-if="selected==='product' && productTab==='stories'">从用户需求拆分研发需求，编写 PRD 和验收标准，交给开发团队评审。</p>
          <p v-else-if="selected==='development' && !devTab">售后政策调整 · 开发流程示例</p>
          <p v-else>{{active.desc}}</p>
          <section class="sp-live" v-if="live && (showStories||selected==='kasiqa')">
            <div class="sp-flex"><b>{{showStories?'近期研发需求':'研发需求与验收'}}</b><i></i>
              <button class="sp-primary" @click="storyDesk.show(null,'overview',selected)">需求全景</button>
              <button v-if="selected==='kasiqa'" @click="storyDesk.show(null,'criteria',selected)">验收依据</button>
              <button v-if="selected==='product'||selected==='kasiqa'" @click="storyDesk.show(null,'inbox')">我的复核待办</button>
              <button v-if="showStories" @click="recentStories" :disabled="fetching">刷新需求</button>
            </div>
            <template v-if="showStories">
              <p v-if="loadError" role="alert">{{loadError}}</p>
              <p v-else-if="!latest.length">{{fetching?'正在读取…':'暂无可见研发需求，请核对团队权限或到研发管理创建。'}}</p>
              <button class="sp-row" v-for="item in latest" :key="item.id" @click="storyDesk.show(item,'overview',selected)">
                <span><small>{{item.project}} · #{{item.id}}</small><b>{{item.title}}</b></span><span>{{item.detail}}　→</span>
              </button>
            </template>
          </section>
          <el-button v-if="previewRole && live" link @click="demo=!demo">{{demo?'返回真实需求':'查看流程演示'}}</el-button>
          <div v-if="active.id==='kasiqa'" class="kw-grid kw-qa">
            <button class="kw-card" v-for="(label,id) in {cases:'用例管理',plans:'测试计划与执行',execution:'测试执行中心',reviews:'用例评审与复核',analysis:'AI对话',matrix:'测试点覆盖矩阵'}" :key="id" @click="$emit('workspace',id)"><b>{{label}}</b><p>{{({cases:'查找、维护和导出团队测试用例',plans:'管理多测试计划独立执行结果，查看版本/模块/执行人统计',execution:'按风险分批核验用例，查看证据和复测记录',reviews:'在线评审用例并跟踪修改闭环，自动提醒复核长期未执行用例',analysis:'提问、分析需求，从文档或 Bug 生成测试用例',matrix:'查看生成前的范围审核及用例承接记录'})[id]}}</p><strong>进入 →</strong></button>
          </div>
          <project-preview v-if="selected==='project' && !realPage" :stage="stage" :item="projectItem"
            @choose="projectSection(stage,$event)" @select="projectSection"/>
          <section class="kw-plan" v-if="detail && !realPage">
            <div class="kw-stages">
              <button v-for="(s,n) in active.steps" :key="n" :class="{chosen:stage===n}" @click="stage=n">0{{n+1}}　{{s[0]}}</button>
            </div>
            <article><small>示例需求　/　售后政策调整</small>
              <h2>{{detail[1]}}</h2><p>{{detail[2]}}</p>
              <div class="kw-pair"><div v-for="k in [3,5]" :key="k"><small>{{detail[k]}}</small><b>{{detail[k+1]}}</b></div></div>
              <div class="kw-row"><span>仅展示流程，不会执行操作</span><i class="spacer"></i>
                <el-button @click="stage=(stage+1)%3">{{stage===2?'返回第一步':'下一步 →'}}</el-button></div>
            </article>
          </section>
        </div>
        <story-preview v-if="selected==='development' && devTab && !realPage" ref="devPanel" :key="devTab" development :documents="devTab==='documents'"
          :user="user" @list="selectDev('stories')" @reset-scroll="root.scrollTop=0"/>
        <story-preview :user="user" v-if="selected==='product'" v-show="productTab==='stories'" @reset-scroll="root.scrollTop=0"/>
        <platform-panel v-if="productVisited" v-show="selected==='product' && productTab==='qa'"  :user="user" :api="api" :embedded="true"/>
        <section class="kw-plan" v-if="selected==='product' && productTab==='review'" style="--tone:#205ad4">
            <h2>业务模拟与评审</h2>
            <p>规划预览 · 以下问题为预设示例，未读取实际需求或调用模型。</p>
            <div class="kw-stages"><button v-for="(q,n) in questions" :key="n" :class="{chosen:lens===n}" @click="lens=n">{{q[0]}}</button></div>
            <article><small>需求评审 · 待澄清</small><h2>{{questions[lens][1]}}</h2><p>{{questions[lens][2]}}</p>
              <el-button type="primary" :disabled="notes.includes(lens)" @click="notes.push(lens)">{{notes.includes(lens)?'已加入清单':'加入评审清单'}}</el-button>
            </article>
            <div class="kw-notes"><b>评审清单 · {{notes.length}} 项</b>　<small>刷新页面后清空</small>
              <ol><li v-for="n in notes" :key="n">{{questions[n][3]}} <el-button link @click="notes=notes.filter(i=>i!==n)">移除</el-button></li></ol>
            </div>
        </section>
      </div>
    </main>
  </section>`
};

// Store fractions of the available travel, so a smaller window cannot strand the button off screen.
window.XiaokaLauncher = {
  props: ['account'],
  emits: ['open'],
  setup(props, {emit}) {
    const storageKey = 'kasiqa.xiaoka.position.' + props.account;
    const position = Vue.ref(null);
    const dragging = Vue.ref(false);
    let press = null, moved = false;
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey));
      if (saved && [saved.x,saved.y].every(n=>Number.isFinite(n) && n>=0 && n<=1)) position.value = saved;
    } catch { /* Storage may be unavailable in private browsing. */ }

    function save() {
      try {
        if (position.value) localStorage.setItem(storageKey, JSON.stringify(position.value));
        else localStorage.removeItem(storageKey);
      } catch { /* Keep the current position for this session. */ }
    }
    function place(el, x, y) {
      const ratio = (v,max)=>Math.min(1, Math.max(0, v/Math.max(1,max)));
      position.value = {
        x:ratio(x,document.documentElement.clientWidth-el.offsetWidth),
        y:ratio(y,document.documentElement.clientHeight-el.offsetHeight)
      };
    }
    function start(e) {
      if (!e.isPrimary || e.button!==0 || press) return;
      const el = e.currentTarget;
      const rect = el.getBoundingClientRect();
      moved = false;
      press = {id:e.pointerId, x:e.clientX, y:e.clientY, left:rect.left, top:rect.top, origin:position.value};
      el.setPointerCapture(e.pointerId);
    }
    function move(e) {
      if (e.pointerId!==press?.id) return;
      const dx=e.clientX-press.x, dy=e.clientY-press.y;
      if (!moved && Math.hypot(dx,dy)<5) return;
      moved = dragging.value = true;
      place(e.currentTarget, press.left+dx, press.top+dy);
    }
    function finish(e) {
      if (e.pointerId!==press?.id) return;
      if (e.type!=='pointerup') position.value=press.origin;
      else if (moved) save();
      press = null;
      dragging.value = false;
    }
    function activate(e) {
      // Browsers also dispatch click after a captured drag. Keyboard clicks have detail 0.
      if (!moved || e.detail===0) emit('open');
    }
    function reposition(e) {
      const steps = {ArrowUp:[0,-16],ArrowDown:[0,16],ArrowLeft:[-16,0],ArrowRight:[16,0]};
      if (press || (!steps[e.key] && e.key!=='Home')) return;
      e.preventDefault();
      if (e.key==='Home') position.value=null;
      else {
        const rect=e.currentTarget.getBoundingClientRect();
        const [dx,dy]=steps[e.key];
        place(e.currentTarget, rect.left+dx, rect.top+dy);
      }
      save();
    }
    return {position,dragging,start,move,finish,activate,reposition};
  },
  template:`
    <button type="button" class="xiaoka-launcher" aria-label="打开小卡助手"
        aria-description="拖动或用方向键移动，按 Home 恢复默认位置"
        :class="{dragging, placed:position, 'hint-right':position && position.x<0.5}"
        :style="position && {'--x':position.x,'--y':position.y}"
        @pointerdown="start" @pointermove="move" @pointerup="finish"
        @pointercancel="finish" @lostpointercapture="finish" @keydown="reposition" @click="activate">
      <img draggable="false" alt="" src="/static/xiaoka-ai.svg">
      <span aria-hidden="true">小卡助手 · 可拖动</span>
    </button>`
};

// Keep the slotted navigation or task panel mounted while it is folded.
window.SplitPane = {
  props: {
    name: {type:String, required:true},
    label: {type:String, default:'菜单'},
    right: Boolean
  },
  setup(props) {
    const {ref,computed,inject,watch,onMounted,onBeforeUnmount}=Vue;
    const account=inject('paneAccount');
    const key=computed(()=>'kasi.pane.v1.'+account.value+'.'+props.name);
    const panel=ref(null), width=ref(null), folded=ref(false), dragging=ref(false);
    const current=ref(0), minimum=ref(0), maximum=ref(0);
    const sign=computed(()=>props.right?-1:1);
    const toggleLabel=computed(()=>(folded.value?'展开':'收起')+props.label);
    let observer, drag;
    watch(key,id=>{
      drag=null;
      dragging.value=false;
      let pref;
      try { pref=JSON.parse(localStorage.getItem(id)); } catch {}
      width.value=Number.isInteger(pref?.width) && pref.width>0 ? pref.width : null;
      folded.value=pref?.folded===true;
    },{immediate:true});
    function save() {
      try {
        if (!folded.value && width.value===null) localStorage.removeItem(key.value);
        else localStorage.setItem(key.value,JSON.stringify({width:width.value,folded:folded.value}));
      } catch { /* The panel still works when browser storage is unavailable. */ }
    }
    function toggle() {
      folded.value=!folded.value;
      save();
    }
    function reset() {
      folded.value=false;
      width.value=null;
      save();
    }
    function measure() {
      const el=panel.value;
      if (!el?.offsetWidth || folded.value) return;
      const style=getComputedStyle(el);
      current.value=el.offsetWidth;
      minimum.value=parseInt(style.minWidth);
      // Reserve the middle workspace and account for the opposite pane in a three-way split.
      let available=el.parentElement.clientWidth-parseInt(style.getPropertyValue('--split-reserve'));
      for(const peer of el.parentElement.children) {
        if (peer!==el && peer.classList.contains('split-pane')) available-=peer.offsetWidth;
      }
      maximum.value=Math.max(minimum.value,Math.min(parseInt(style.maxWidth),available));
    }
    onMounted(()=>{
      observer=new ResizeObserver(measure);
      observer.observe(panel.value);
      observer.observe(panel.value.parentElement);
    });
    onBeforeUnmount(()=>observer?.disconnect());
    function resize(value) {
      width.value=Math.min(maximum.value,Math.max(minimum.value,Math.round(value)));
    }
    function start(e) {
      if (!e.isPrimary || e.button!==0 || drag) return;
      measure();
      e.currentTarget.setPointerCapture(e.pointerId);
      drag={id:e.pointerId,x:e.clientX,start:current.value,previous:width.value};
      dragging.value=true;
    }
    function move(e) {
      if (drag?.id!==e.pointerId) return;
      resize(drag.start+sign.value*(e.clientX-drag.x));
    }
    function finish(e) {
      if (drag?.id!==e.pointerId) return;
      if (e.type==='pointercancel') width.value=drag.previous;
      drag=null;
      dragging.value=false;
      save();
    }
    function onKey(e) {
      if (e.key==='Home') reset();
      else if (e.key==='ArrowRight'||e.key==='ArrowLeft') {
        measure();
        resize(current.value+sign.value*(e.key==='ArrowRight'?1:-1)*(e.shiftKey?40:10));
        save();
      } else return;
      e.preventDefault();
    }
    return {panel,folded,width,dragging,current,minimum,maximum,toggleLabel,toggle,reset,start,move,finish,onKey};
  },
  template:`
    <div ref="panel" class="split-pane" :data-pane="name"
         :class="{'is-right':right,'is-folded':folded,'is-resizing':dragging}"
         :style="{'--split-width':width===null?null:width+'px'}">
      <slot></slot>
      <div v-if="!folded" class="split-handle" role="separator" tabindex="0" aria-orientation="vertical"
           :aria-label="'调整'+label+'宽度'" :aria-valuenow="current" :aria-valuemin="minimum" :aria-valuemax="maximum"
           title="左右拖动调整宽度，双击恢复默认宽度" @dblclick="reset" @keydown="onKey"
           @pointerdown="start" @pointermove="move" @pointerup="finish"
           @pointercancel="finish" @lostpointercapture="finish"></div>
      <div class="split-actions">
        <button type="button" :title="toggleLabel" :aria-label="toggleLabel" :aria-expanded="!folded" @click="toggle">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path :d="right!==folded?'M6 4l4 4-4 4':'M10 4L6 8l4 4'"/></svg>
          <span v-if="folded">{{label}}</span>
        </button>
        <button v-if="width!==null" type="button" :title="label+'恢复默认宽度'" :aria-label="label+'恢复默认宽度'" @click="reset">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 3v4h4M3 7a5.2 5.2 0 1 1 .8 4"/></svg>
        </button>
      </div>
    </div>`
};
