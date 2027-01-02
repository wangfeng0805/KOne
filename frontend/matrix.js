// This view only reads the saved grouping. Edits and submission stay in the point review.
const ScenarioReview = {
  props:['groups','flows','rows','editable','busy','openDeferred'],
  emits:['locate','narrow'],
  setup(props) {
    const {ref,computed,watch,nextTick}=Vue;
    const system=ref(''), priority=ref(''), decision=ref(''), page=ref(1), top=ref(null);
    const query=ref(''), kind=ref('');
    const points=computed(()=>new Map(props.rows.map(r=>[r.id,r])));
    const entries=computed(()=>{
      if (!props.flows) return props.groups.map(g=>({...g,steps:[g]}));
      const scenes=new Map(props.groups.map(s=>[s.id,s]));
      return props.flows.groups.map(g=>{
        const steps=g.scene_ids.map(id=>scenes.get(id));
        return {...g,steps,point_ids:steps.flatMap(s=>s.point_ids)};
      });
    });
    const risk=computed(()=>props.flows?.risk);
    const levels=['smoke','standard','full'];
    const impact=computed(()=>risk.value?.impact);
    const strategy=ref('full'), scope=ref('in'), useImpact=ref(true);
    watch(risk,()=>choose(impact.value?'standard':'full'),{immediate:true});
    if (props.openDeferred && impact.value?.deferred) {
      scope.value='deferred';
      Vue.onMounted(()=>requestAnimationFrame(()=>top.value?.scrollIntoView({block:'start'})));
    }
    const adjusted=computed(()=>strategy.value==='standard' && impact.value && useImpact.value);
    const plans=computed(()=>{
      const saved=risk.value?.strategies;
      if (!impact.value || !useImpact.value) return saved;
      return {...saved,standard:{...saved.standard,...impact.value}};
    });
    const currentPlan=computed(()=>plans.value?.[strategy.value]);
    // A deferred flow was in the original standard scope. Keep full-only flows separate.
    function scopeOf(g) {
      const minimum=risk.value.ratings[g.id].minimum;
      if (adjusted.value && minimum!=='full') return impact.value.ratings[g.id].included?'in':'deferred';
      return levels.indexOf(minimum)<=levels.indexOf(strategy.value)?'in':'outside';
    }
    const scoped=computed(()=>risk.value ? entries.value.filter(g=>scopeOf(g)===scope.value) : entries.value);
    // Preselection only narrows current checks. Search and display filters never change its scope.
    const reduction=computed(()=>{
      if (!risk.value) return null;
      const keep=new Set(entries.value.filter(g=>g.decision==='保留' && scopeOf(g)==='in').flatMap(g=>g.point_ids));
      const selected=props.rows.filter(p=>p.selected && !p.exclusion);
      const drop=selected.filter(p=>!keep.has(p.id) || p.action==='待确认').map(p=>p.id);
      const title=adjusted.value?'标准测试（按变更影响裁剪）':currentPlan.value.title;
      return {title, drop, before:selected.length, after:selected.length-drop.length};
    });
    function choose(level,applyImpact=true) {
      strategy.value=level;
      useImpact.value=applyImpact;
      scope.value='in';
    }
    const priorities=computed(()=>[...new Set(entries.value.map(g=>g.priority))].sort());
    const filtered=computed(()=>{
      const text=query.value.trim().toUpperCase();
      const byId=/^[FST]\d+$/.test(text);
      return scoped.value.filter(g=>{
        if (kind.value && kind.value!==g.kind) return false;
        if (priority.value && g.priority!==priority.value || decision.value && g.decision!==decision.value) return false;
        if (!text) return true;
        if (byId) return g.id===text || g.scene_ids?.includes(text) || g.point_ids.includes(text);
        return g.title.toUpperCase().includes(text) || g.system.toUpperCase().includes(text) ||
          g.steps.some(s=>s.title.toUpperCase().includes(text)) ||
          g.point_ids.some(id=>points.value.get(id)?.point.toUpperCase().includes(text));
      });
    });
    const systems=computed(()=>{
      const counts=new Map(entries.value.map(g=>[g.system,0]));
      for(const g of filtered.value) counts.set(g.system,counts.get(g.system)+1);
      return [['',filtered.value.length],...counts];
    });
    const visible=computed(()=>filtered.value.filter(g=>!system.value || g.system===system.value));
    const pageSize=40;
    const current=computed(()=>visible.value.slice((page.value-1)*pageSize,page.value*pageSize));
    watch([system,priority,decision,kind,query,scoped],()=>{page.value=1;});
    function reset() {system.value='';priority.value='';decision.value='';kind.value='';query.value='';page.value=1;}
    async function turnPage(n) {
      page.value=n;
      await nextTick();
      top.value?.scrollIntoView({block:'start'});
    }
    return {top,risk,levels,strategy,scope,impact,adjusted,useImpact,plans,currentPlan,choose,reduction,system,priority,decision,kind,query,priorities,points,systems,current,visible,page,pageSize,reset,turnPage};
  },
  template:`
    <section ref="top" :aria-label="flows?'业务流程列表':'业务场景列表'">
      <section v-if="risk" class="cr-risk" aria-label="测试策略预览">
        <div class="cr-plans" role="group" aria-label="测试策略">
          <button v-for="level in levels" :key="level" type="button" :aria-label="plans[level].title"
            :aria-pressed="strategy===level" @click="choose(level,useImpact)">
            <span><strong>{{plans[level].title}}</strong> <b>{{plans[level].total}} 项</b></span>
            <small>保留 {{plans[level].ready}} · 待确认 {{plans[level].pending}}</small>
          </button>
        </div>
        <div v-if="impact && strategy==='standard'" class="cr-impact cr-bar">
          <strong>变更影响 · 标准测试 {{impact.baseline}} → {{impact.total}} 项</strong>
          <div class="cr-tabs" role="group" aria-label="标准测试范围">
            <button type="button" :aria-pressed="adjusted" @click="choose('standard')">按变更影响裁剪</button>
            <button type="button" :aria-pressed="!adjusted" @click="choose('standard',false)">原标准范围</button>
          </div>
        </div>
        <p class="cr-meta">{{currentPlan.summary}} 共 {{currentPlan.point_count}} 个检查项，其中保留 {{currentPlan.ready_points}} 个</p>
        <div v-if="editable" class="cr-bar">
          <span class="cr-meta" role="status">切换策略仅预览。
            <template v-if="!reduction.after">当前勾选中没有符合策略的已保留项。</template>
            <template v-else-if="!reduction.drop.length">当前勾选的 {{reduction.before}} 个检查项均符合策略，无需调整。</template>
            <template v-else>预选会将已勾选的检查项从 {{reduction.before}} 个减至 {{reduction.after}} 个，包括列表筛选外的项目，跳过待确认项。</template>
          </span>
          <el-button type="primary" plain size="small" :disabled="busy || !reduction.drop.length || !reduction.after"
            @click="$emit('narrow',reduction)">按策略预选</el-button>
        </div>
        <div class="cr-tabs" role="group" aria-label="审核项范围">
          <button type="button" aria-label="本次纳入" :aria-pressed="scope==='in'" @click="scope='in'">本次纳入 {{currentPlan.total}}</button>
          <template v-if="adjusted">
            <button type="button" aria-label="本次暂缓" :aria-pressed="scope==='deferred'" @click="scope='deferred'"
              :disabled="!impact.deferred">本次暂缓 {{impact.deferred}}</button>
            <button type="button" aria-label="仅完整测试" :aria-pressed="scope==='outside'" @click="scope='outside'"
              :disabled="risk.original===impact.baseline">仅完整测试 {{risk.original-impact.baseline}}</button>
          </template>
          <button v-else type="button" aria-label="暂不纳入" :aria-pressed="scope==='outside'" @click="scope='outside'"
            :disabled="risk.original===currentPlan.total">暂不纳入 {{risk.original-currentPlan.total}}</button>
        </div>
      </section>
      <div class="cr-systems" role="group" aria-label="场景系统">
        <button v-for="[name,count] in systems" :key="name" type="button" @click="system=name" :aria-pressed="name===system">
          {{name || '全部系统'}} <b>{{count}}</b>
        </button>
      </div>
      <div class="cr-filters">
        <el-input v-model="query" size="small" clearable :aria-label="flows?'搜索业务流程':'搜索业务场景'"
          :placeholder="flows?'搜索流程、场景、测试点编号或关键词':'搜索场景编号、测试点编号或关键词'" style="flex:2 1 230px;min-width:0" />
        <select v-if="flows" v-model="kind" aria-label="流程类型">
          <option value="">全部类型</option><option>业务流程</option><option>异常</option><option>边界</option><option>独立场景</option>
        </select>
        <select v-model="priority" aria-label="场景优先级">
          <option value="">全部优先级</option>
          <option v-for="p in priorities" :key="p" :value="p">{{p}}</option>
        </select>
        <select v-model="decision" aria-label="场景结论">
          <option value="">全部结论</option><option>保留</option><option>待确认</option>
        </select>
        <el-button size="small" type="primary" link @click="reset">重置筛选</el-button>
        <span role="status">{{visible.length}} 个{{flows?'审核项':'场景'}}</span>
      </div>
      <p v-if="!visible.length" class="cr-meta">暂无符合条件的结果，请调整筛选。</p>
      <el-pagination v-if="visible.length>pageSize" class="cr-pages" small layout="prev, pager, next" :pager-count="5"
        :page-size="pageSize" :current-page="page" :total="visible.length" @update:current-page="turnPage"/>
      <details v-for="g in current" :key="g.id" class="cr-scenario">
        <summary>
          <b>{{g.id}}</b> · <span v-if="flows" class="cr-kind" :data-kind="g.kind">{{g.kind}}</span> {{g.title}}
          <span class="cr-meta"><template v-if="adjusted"><b :class="{'cr-check':scope==='deferred'}">{{impact.ratings[g.id].category}}</b> · </template>{{g.system}} · {{g.priority}} · <b :class="{'cr-check':g.decision==='待确认'}">{{g.decision}}</b> ·
            <template v-if="flows">{{g.steps.length}} 个场景 · </template>{{g.point_ids.length}} 个检查项</span>
        </summary>
        <p v-if="risk" class="cr-option">
          <template v-if="adjusted">{{impact.ratings[g.id].reason}}<br></template>
          原风险评估 · 从「{{risk.strategies[risk.ratings[g.id].minimum].title}}」开始纳入 · {{risk.ratings[g.id].reason}}
        </p>
        <template v-for="(s,i) in g.steps" :key="s.id">
          <header v-if="flows" class="cr-step">
            <b v-if="g.steps.length>1">第 {{i+1}} 步 · </b>{{s.id}} · {{s.title}} · {{s.priority}}
          </header>
          <div v-for="id in s.point_ids" :key="id">
            <button type="button" :aria-label="'定位 '+id" @click="$emit('locate',{row:{id}})">{{id}} ↗</button>
            <span>{{points.get(id)?.point}}</span>
            <small>{{points.get(id)?.refinement?.priority}} · {{points.get(id)?.selected?'已勾选':'未勾选'}}</small>
          </div>
        </template>
      </details>
      <el-pagination v-if="visible.length>pageSize" class="cr-pages" small layout="prev, pager, next" :pager-count="5"
        :page-size="pageSize" :current-page="page" :total="visible.length" @update:current-page="turnPage"/>
    </section>`
};

// Preview the saved version. Only user-selected opaque IDs return in the usual matrix save.
const RegressionSuggestions = {
  props:['api','card','busy'],
  emits:['pick'],
  setup(props,{emit}) {
    const {ref,onMounted}=Vue;
    const loading=ref(false), result=ref(null), query=ref(''), source=ref(null), selected=ref([]), error=ref('');
    async function load(search=false) {
      if (loading.value) return;
      if (search) source.value=null;
      loading.value=true;
      error.value='';
      selected.value=[];
      try {
        result.value=await props.api('/api/jobs/'+encodeURIComponent(props.card.job_id)+'/matrix/regression',{
          method:'POST',json:{revision:props.card.revision||1,query:query.value.trim(),source_id:source.value}
        });
      } catch(e) {
        error.value=e.message || '查询失败，请稍后再试';
      } finally { loading.value=false; }
    }
    function pick() {
      const choices=result.value.suggestions.filter(r=>selected.value.includes(r.id));
      if (choices.length && choices.length<=40 && !props.busy && !loading.value && !error.value)
        emit('pick',choices,source.value);
    }
    onMounted(()=>load());
    return {result,loading,error,query,source,selected,load,pick};
  },
  template:`
    <section class="cr-regression" aria-label="流程覆盖与回归建议">
      <div v-if="result?.can_search" class="cr-reg-search">
        <input v-model="query" aria-label="查找已发布资料" placeholder="搜索 PRD 或归档标题、模块" maxlength="128"
          :disabled="loading" @keydown.enter.prevent="load(true)">
        <el-button size="small" :disabled="loading" @click="load(true)">查找资料</el-button>
        <select aria-label="补充已发布资料" v-model="source" :disabled="loading" @change="load()">
          <option :value="null">仅分析当前任务资料</option>
          <option v-for="doc in result.documents" :value="doc.id" :key="doc.id">{{doc.module ? doc.module+' · ':''}}{{doc.title}}（修订 {{doc.revision}}）</option>
        </select>
        <small v-if="query && !result.documents.length" class="cr-meta">没有匹配的已授权资料</small>
      </div>
      <div v-if="loading" role="status">正在核对流程与关联资料…</div>
      <div v-else-if="error" role="alert">{{error}} <el-button size="small" @click="load()">重试</el-button></div>
      <template v-else-if="result">
        <div class="cr-bar">
          <strong v-if="result.total">已匹配 {{result.covered}} / {{result.total}} 条流程连线 · {{result.rate}}%</strong>
          <strong v-else>暂无可核对的流程连线</strong>
          <span>{{result.suggestions.length}} 项建议</span>
        </div>
        <p class="cr-meta">按上次保存时已勾选的测试点核对设计覆盖，未统计执行结果。关联建议需要人工核实。</p>
        <details v-if="result.warnings.length" class="cr-meta"><summary>需核实的资料（{{result.warnings.length}}）</summary>
          <div v-for="w in result.warnings" :key="w">{{w}}</div>
        </details>
        <div class="cr-reg-list" v-if="result.suggestions.length">
          <label v-for="r in result.suggestions" :key="r.id">
            <input type="checkbox" v-model="selected" :value="r.id" :aria-label="r.point"
              :disabled="busy || (selected.length>=40 && !selected.includes(r.id))">
            <span><b>{{r.kind}}</b> {{r.module}} {{r.point}}
              <small>{{r.reason}}</small><small>出处 · {{r.source}}
                <a v-if="r.url" :href="r.url" target="_blank" rel="noopener noreferrer" @click.stop>查看画框 ↗</a>
              </small>
            </span>
          </label>
        </div>
        <div v-if="result.suggestions.length" class="cr-bar">
          <small class="cr-meta">每次最多 40 项，加入后请保存并重新匹配。</small>
          <el-button size="small" type="primary" :disabled="busy || !selected.length" @click="pick">加入待确认（{{selected.length}}）</el-button>
        </div>
      </template>
    </section>`
};

const RuleExcerpt = {
  components: { ProductDocument: window.ProductDocument || { props: ['text'], template: '<div style="white-space:pre-wrap">{{text}}</div>' } },
  props: ['source', 'api'],
  setup(props) {
    const { ref, watch, onBeforeUnmount } = Vue;
    const media = ref(null);
    function rebuild() {
      media.value?.dispose?.();
      media.value = null;
      if (props.api && window.ProductMedia && props.source?.local_url && props.source?.images?.length) {
        media.value = window.ProductMedia.open(props.api, props.source.local_url, props.source.images);
      }
    }
    watch(() => [props.source?.local_url, props.source?.images], rebuild, { immediate: true });
    onBeforeUnmount(() => media.value?.dispose?.());
    return { media };
  },
  template: `<div class="cr-excerpt cr-rich"><product-document :text="source?.text || ''" :media="media" /></div>`
};

// A row stays local until its server-owned sources and candidates have been rechecked.
window.CoverageReview = {
  components:{ScenarioReview,RegressionSuggestions,RuleExcerpt,CaseFileImage:window.CaseFileImage||{template:'<span></span>'},CaseStep:window.JobProcess?.Step||{template:'<slot/>'},JobProcess:window.JobProcess?.Timeline,SharedDecisions:window.SharedDecisions},
  props: ['card', 'busy', 'label', 'historical', 'delegated', 'openDeferred', 'reviewMatrix','api','flow','token'],
  inject: { viewAttachment: { default: () => () => {} } },
  emits: ['decide', 'refresh', 'recover', 'refine', 'scenarios', 'flows', 'risk', 'impact', 'pause', 'submit', 'open'],
  setup(props, {emit}) {
    const {computed, ref, watch, nextTick} = Vue;
    const assessment = computed(()=>props.card.refinement);
    const defaultTab = ()=>assessment.value ? '范围内' : '全部';
    const active = ref(defaultTab());
    const helpOpen = ref(false);
    let closeTimer;
    function showHelp() {
      clearTimeout(closeTimer);
      helpOpen.value=!!review.value.blockers.length;
    }
    function closeHelp() {
      clearTimeout(closeTimer);
      helpOpen.value=false;
    }
    function leaveHelp() {
      clearTimeout(closeTimer);
      closeTimer=setTimeout(closeHelp,500);
    }
    Vue.onBeforeUnmount(closeHelp);
    const actions = ['复用','补充','新增','待确认'];
    const root = ref(null);
    const batching = ref(false), marked = ref([]);
    const beforeIgnore = new WeakMap();
    const fields = { business_object:'业务对象', precondition:'前置条件', operation:'操作步骤', expected:'可观察预期', clarification:'澄清结果及依据' };
    const rows = computed(() => props.card.items);
    const matrixPage = ref(1);
    const matrixPageRows = computed(() => props.reviewMatrix?.slice((matrixPage.value-1)*20,matrixPage.value*20));
    watch(()=>props.card.job_id,()=>{matrixPage.value=1});
    const rules = computed(()=>{
      const groups=new Map();
      for(const r of rows.value){
        if(r.exclusion || !r.rule_id) continue;
        if(!groups.has(r.rule_id)) groups.set(r.rule_id,{id:r.rule_id,source:r.source,points:[]});
        groups.get(r.rule_id).points.push(r.id);
      }
      return [...groups.values()];
    });
    const excerpt = ref(null);
    const canPreview = part=>part?.range && part.range!=='无正文' && props.card.job_id && props.api &&
      !props.card.recovery?.stale && !props.card.required_coverage?.stale;
    async function preview(part,area) {
      if(excerpt.value?.part===part && excerpt.value.area===area){excerpt.value=null;return}
      const card=props.card;
      const index=card.parts.indexOf(part);
      const request={part,area,text:'正在读取…'};
      excerpt.value=request;
      try {
        const result=await props.api('/api/jobs/'+encodeURIComponent(card.job_id)+'/matrix/parts/'+index+'?revision='+(card.revision||1));
        if(Vue.toRaw(excerpt.value)===request) {
          const context=result.context||{};
          excerpt.value.text=[result.location,context.header && '表头 · '+context.header,
            context.before && '上文 · '+context.before,result.text||'本段没有正文',
            context.after && '下文 · '+context.after].filter(Boolean).join('\n');
        }
      } catch {
        if(Vue.toRaw(excerpt.value)===request) excerpt.value.text='无法读取本段，请重新打开任务并核对资料权限。';
      }
    }
    const recovery = computed(()=>props.card.recovery);
    const attention = computed(()=>{
      const state=recovery.value;
      if (!state?.reason) return [];
      const retry=new Set(state.retryable);
      const indices=new Set([...state.pending,...retry]);
      return (props.card.parts||[]).flatMap((part,index)=>indices.has(index) ||
        ['failed','missing'].includes(part.outcome) || (state.scope_pending && part.outcome==='model_verified')
        ? [{part,index,retry:retry.has(index)}] : []);
    });
    const outcomeLabel = part=>({
      rule_fallback:'规则回退',model_verified:'模型完成',human_verified:'人工核对',
      missing:'资料缺失',failed:'分析失败',partial:'部分提取',pending:'未处理',unknown:'尚未核实'
    })[part.outcome] || part.status;
    const gaps = computed(()=>recovery.value ? [] :
      (props.card.parts||[]).filter(p=>['未提取测试点','资料缺失'].includes(p.status)));
    // The server checks the saved selection against the original clauses. A local
    // addition can be located immediately but must not improve the saved count.
    const required = computed(()=>props.card.required_coverage);
    const missing = computed(()=>{
      if (!required.value?.missing?.length || required.value.stale) return [];
      const points=new Map(rows.value.map(row=>[row._requiredId || row.id,row]));
      return required.value.missing.map(rule=>({
        rule,part:props.card.parts?.[rule.part_index],row:points.get(rule.point_id || rule.id)
      }));
    });
    const selection = computed(() => rows.value.filter(r=>r.selected && !r.exclusion));
    const retained = computed(()=>rows.value.filter(r=>!r.exclusion).length);
    const unsaved = computed(()=>rows.value.some(r=>r._dirty || r.id.startsWith('new-')));
    const stale = computed(()=>assessment.value?.stale || rows.value.some(r=>r._reviewChanged || !r.refinement || r.refinement.stale));
    const scenes = computed(()=>assessment.value && !unsaved.value && !stale.value ? props.card.scenarios : null);
    const flows = computed(()=>scenes.value?.flows);
    const defaultView = ()=>flows.value?'flows':'scenes';
    const view = ref(defaultView());
    const showingScenes = computed(()=>!!scenes.value && view.value!=='points' && !batching.value);
    // Keep the local undo together with the affected rows if the review is remounted.
    const preselection=computed(()=>props.card._preselection);
    const localChanges=ref(false);
    watch(()=>props.card.items,()=>{localChanges.value=false});
    function markChanged(r) {
      localChanges.value=true;
      // Later manual changes take precedence over reverting a local preselection.
      if (preselection.value) {
        preselection.value.removed.delete(r.id);
        if (!preselection.value.removed.size) delete props.card._preselection;
      }
      if (assessment.value) r._reviewChanged=true;
    }
    function narrow({title,drop,after}) {
      if (!canRefine.value || readonly.value || !flows.value?.risk || !drop.length || !after) return;
      const removed=new Set(drop);
      for (const r of rows.value) {
        if (removed.has(r.id)) {
          r.selected=false;
          r._reviewChanged=true;
        }
      }
      props.card._preselection={title,removed,rows:rows.value};
      view.value='points';
      resetFilters();
    }
    function undoNarrow() {
      if (readonly.value || !preselection.value) return;
      for (const r of rows.value) {
        if (preselection.value.removed.has(r.id)) {
          r.selected=true;
          delete r._reviewChanged;
        }
      }
      delete props.card._preselection;
      view.value=defaultView();
      resetFilters();
    }
    const filters = ref({}), system = ref('');
    const filterLabels = {priority:'优先级',necessity:'必要性',kind:'类型',decision:'评估结论'};
    const options = computed(()=>Object.keys(filterLabels).map(key=>{
      const choices = [...new Set(rows.value.map(r=>r.refinement?.[key]).filter(Boolean))];
      if(key==='priority') choices.sort();
      return {key,label:filterLabels[key],choices};
    }));
    const filtered = computed(()=>{
      const entries = Object.entries(filters.value).filter(([,value])=>value);
      return entries.length ? rows.value.filter(r=>entries.every(([key,value])=>r.refinement?.[key]===value)) : rows.value;
    });
    const editingExclusion = ref(null);
    function inTab(r,name) {
      // Finish entering an exclusion reason before hiding the row from this tab.
      const excluded = editingExclusion.value?.row===r ? editingExclusion.value.excluded : !!r.exclusion;
      return name==='全部' || (name==='已排除' ? excluded : !excluded && (name==='范围内' || r.action===name));
    }
    const systemOf = r=>r.refinement?.system || '未分类';
    const systems = computed(()=>{
      const counts=new Map(rows.value.map(r=>[systemOf(r),0]));
      let total=0;
      for(const r of filtered.value) {
        if (!inTab(r,active.value)) continue;
        const key=systemOf(r);
        counts.set(key,counts.get(key)+1);
        total++;
      }
      return [['',total],...counts];
    });
    const tabs = computed(()=>{
      const names=assessment.value ? ['范围内',...actions,'已排除','全部'] : ['全部',...actions,'已排除'];
      const list=system.value ? filtered.value.filter(r=>systemOf(r)===system.value) : filtered.value;
      return names.map(name=>({name,items:list.filter(r=>inTab(r,name))}));
    });
    const visible = computed(()=>tabs.value.find(t=>t.name===active.value)?.items || []);
    // Only rendering is paged. Review, submission and batch actions use the full group.
    const pageSize = 40, page = ref(1);
    const pageCount = computed(()=>Math.max(1,Math.ceil(visible.value.length/pageSize)));
    const pageRows = computed(()=>visible.value.slice((page.value-1)*pageSize,page.value*pageSize));
    function resetFilters(tab=defaultTab()) {
      filters.value={}; system.value=''; active.value=tab;
      page.value=1; marked.value=[];
    }
    function filterBy(key,value) {
      if (key==='system') system.value=value;
      else {
        filters.value[key]=value;
        // A decision such as “合并” must be findable from the default scope.
        if (key!=='system') active.value=Object.values(filters.value).some(Boolean) ? '全部' : defaultTab();
      }
      page.value=1; marked.value=[];
    }
    const expanded = ref(new Set());
    function toggleDetail(id,open) {
      if (open) expanded.value.add(id);
      else expanded.value.delete(id);
    }
    const mergeOptions = computed(()=>rows.value
      .filter(t=>!t.exclusion && !t.id.startsWith('new-'))
      .map(t=>({value:t.id,label:t.id+' '+t.point.slice(0,35)})));
    async function turnPage(n) {
      page.value=n;
      await nextTick();
      root.value?.querySelector('.cr-tabs')?.scrollIntoView({block:'start'});
    }
    const locked = computed(() => props.card._submitted || props.card.example || required.value?.stale || recovery.value?.stale);
    const analysis = computed(() => props.card.analysis);
    const status = computed(() => analysis.value?.status || 'idle');
    const running = computed(() => !locked.value && ['running','pausing'].includes(status.value));
    // A stable object keeps the user's expand/collapse choice across progress polls.
    const batchProcess = {
      get loading(){return running.value},
      get process(){return this.loading ? props.card.batch_current : props.card.batch_process},
    };
    const readonly = computed(() => props.busy || locked.value || running.value);
    const dirty = computed(()=>unsaved.value || localChanges.value || rows.value.some(r=>r._reviewChanged));
    const checked = computed(()=>!!(recovery.value?.verified || recovery.value?.scope_verified));
    const ackOpen=ref(false), basis=ref('');
    function cancelAck() {
      ackOpen.value=false;
      basis.value='';
    }
    watch(()=>[props.card,props.card.revision,props.card.job_id],()=>{
      excerpt.value=null;
      cancelAck();
    });
    function recover(index) {
      const state=recovery.value;
      if (!state?.reason || props.historical || readonly.value || dirty.value) return;
      if (index!=null) {
        if (state.retryable.includes(index)) emit('recover',props.card,{action:'retry',part_index:index});
      } else if (ackOpen.value && state.can_ack && basis.value.trim() && basis.value.trim().length<=500) {
        emit('recover',props.card,{action:'ack',basis:basis.value.trim()});
      }
    }
    const pending = computed(() => Math.max(0, (props.card.total_parts||0) - (props.card.cursor||0)));
    const canRefine = computed(()=>!props.historical && !locked.value && rows.value.length && props.card.total_parts>0 &&
      props.card.cursor===props.card.total_parts && (!analysis.value || status.value==='completed'));
    const percent = computed(() => props.card.total_parts
      ? Math.min(100, Math.floor((props.card.cursor||0)*100/props.card.total_parts)) : 0);
    const progressLabel = computed(() => {
      if (required.value?.stale || recovery.value?.stale) return '资料已变化';
      if (running.value && status.value==='running' && analysis.value.retry_index!=null)
        return (props.card.queued?'排队重试第 ':'正在重试第 ')+(analysis.value.retry_index+1)+' 段';
      if (!locked.value && status.value==='failed') return '分析中断';
      if (!running.value && recovery.value?.reason) return '资料待核对';
      if (!running.value && missing.value.length && !pending.value) return '资料已处理，必测要求待核对';
      if (!pending.value && !running.value && checked.value) return '资料已人工核对';
      if (locked.value) return pending.value ? '已跳过剩余资料' : '分析完成';
      if (props.card.queued && status.value==='running') return '分批分析排队中';
      return ({running:'正在分批分析',pausing:'本批完成后暂停',paused:'已暂停'})[status.value]
        || (pending.value ? (props.card.cursor ? '待继续分析' : '待分析') : '分析完成');
    });
    const startLabel = computed(() => ({paused:'继续分析',failed:'重试分析'})[status.value] || '自动分批分析');
    const number = n => Number.isFinite(n) ? n.toLocaleString('zh-CN') : '—';
    const markedIds = computed(()=>new Set(marked.value));
    const targets = computed(()=>visible.value.filter(r=>markedIds.value.has(r.id)));
    const allMarked = computed(()=>visible.value.length>0 && targets.value.length===visible.value.length);
    const rowName = r=>r.id.startsWith('new-') ? '补录项 '+(rows.value.indexOf(r)+1) : r.id;
    // Match the server's distinction between a mandatory recheck and a point left out of this run.
    function needsWork(r, action=r.action) {
      if (!r.point?.trim()) return r.id.startsWith('new-') ? '填写测试点，或取消空白补录' : '测试点不能为空，请填写并重新匹配';
      if (r._dirty) return '内容有修改，请保存并重新匹配';
      if (r.exclusion) return '';
      if (r.stale_evidence || (r.stale_case && ['复用','补充'].includes(action)))
        return '引用已变化，请重新匹配并核对';
      if (action!=='新增' && r.unclear && !r.clarification?.trim()) return '待确认，请补充依据后重新匹配或忽略';
      if (action==='待确认') return '请确定处理方式，或选择忽略';
      if (action==='复用' && !r.case_ids?.length) return '请先关联历史用例';
      if (['复用','补充'].includes(action) && r.candidates?.some(c=>c.action==='新增' && r.case_ids?.includes(c.id)))
        return '所选历史用例仅供参考，请重新匹配';
      return '';
    }
    const canSelect = r => !readonly.value && !r.exclusion && !needsWork(r);
    const review = computed(()=>{
      const blockers=[], skipped=[];
      if (props.busy) blockers.push({text:'任务处理中，请稍候'});
      if (recovery.value?.reason) blockers.push({text:recovery.value.reason,recovery:true});
      else if (checked.value && dirty.value)
        blockers.push({text:'核对后测试点或勾选有改动，请保存并重新匹配，再核对范围'});
      if (pending.value>0 && (props.delegated || !props.card.skipped_reason?.trim()))
        blockers.push({text:pending.value+' 段资料未分析，请继续分析'+(props.delegated?'':'或填跳过理由'),pending:true});
      if (missing.value.length)
        blockers.push({text:missing.value[0].rule.blocked || '还有 '+missing.value.length+' 条必测要求未覆盖，请核对后保存并重新匹配',required:true});
      for (const row of rows.value) {
        const text=needsWork(row);
        if (text && (row.selected || row._dirty || !row.point?.trim())) blockers.push({row,text});
        else if (!row.exclusion && !row.selected) skipped.push({row,text:text||row.action+' · 未勾选'});
      }
      if (!selection.value.length) blockers.push({text:'请至少勾选一个可生成或复用的测试点'});
      return {blockers,skipped};
    });
    async function locate(issue) {
      closeHelp();
      view.value='points';
      resetFilters('全部');
      const index=issue.row ? rows.value.findIndex(r=>r.id===issue.row.id) : 0;
      page.value=1+Math.floor(Math.max(0,index)/pageSize);
      await nextTick();
      const el=issue.recovery ? root.value?.querySelector('.cr-recovery')
        : issue.required ? root.value?.querySelector('.cr-required')
        : issue.pending ? root.value?.querySelector(props.delegated ? '.cr-analysis-head button' : '.cr-pending input')
        : Array.from(root.value?.querySelectorAll('.cr-row')||[]).find(el=>el.dataset.point===issue.row.id);
      const stage=el?.closest('details.case-step');
      if(stage)stage.open=true;
      el?.focus({preventScroll:true});
      el?.scrollIntoView({block:'center'});
    }
    // Use the existing exclusion field so old tasks retain reasons, including merge targets.
    function changeAction(r,action) {
      markChanged(r);
      if (action==='忽略') {
        if (!r.exclusion) beforeIgnore.set(r,!!r.selected);
        r.exclusion ||= '本轮忽略';
        r.selected=false;
      } else {
        beforeIgnore.delete(r);
        r.exclusion='';
        r.action=action;
        r.selected=canSelect(r);
      }
    }
    function restore(r) {
      markChanged(r);
      r.exclusion='';
      r.selected=(beforeIgnore.get(r) ?? ['补充','新增'].includes(r.action)) && canSelect(r);
      beforeIgnore.delete(r);
    }
    function toggleBatch(on) {
      marked.value=[];
      batching.value=on;
    }
    watch(active,()=>{page.value=1;marked.value=[];},{flush:'sync'});
    watch(pageCount,n=>{if(page.value>n) page.value=n;});
    watch([()=>props.card,()=>props.card.cursor,()=>props.card.items],()=>{
      if (preselection.value?.rows!==rows.value) delete props.card._preselection;
      view.value=defaultView();
      resetFilters();toggleBatch(false);expanded.value.clear();
    });
    function applyBatch(op) {
      if (readonly.value || !targets.value.length) return;
      const picked=targets.value, skipped=[];
      for (const r of picked) {
        let reason='';
        if (op==='恢复') reason=r.exclusion?'':'未排除';
        else if (r.exclusion) reason='已排除';
        else if (!['忽略','取消勾选','待确认'].includes(op)) reason=needsWork(r,op==='勾选'?r.action:op);
        if (reason) skipped.push(rowName(r)+' '+reason);
        else if (op==='恢复') restore(r);
        else if (op==='取消勾选' || op==='勾选') {
          if(r.selected!==(op==='勾选')) markChanged(r);
          r.selected=op==='勾选';
        }
        else changeAction(r,op);
      }
      toggleBatch(false);
      const count='已'+(['忽略','恢复','勾选','取消勾选'].includes(op)?op:'设为「'+op+'」')+' '+(picked.length-skipped.length)+' 项';
      if (skipped.length) {
        ElementPlus.ElMessage.warning(count+'，跳过 '+skipped.length+' 项。'+skipped[0]);
      } else ElementPlus.ElMessage.success(count);
    }
    function edit(r) {
      markChanged(r);
      r._dirty = true;
      r.selected = false;
    }
    const regressionOpen=ref(false);
    const regressionAvailable=computed(()=>props.api && props.card.job_id && !props.historical &&
      !locked.value && !pending.value && !batching.value && !running.value && !showingScenes.value);
    watch([()=>props.card.job_id,()=>props.card.revision,regressionAvailable],()=>{regressionOpen.value=false});
    function addRegression(items,source_id) {
      if (readonly.value || unsaved.value) return;
      const added=items.map(item=>({id:'new-'+item.id,point:item.point,source:item.source,dimension:item.kind,
        _regressionPick:{id:item.id,source_id},_dirty:true,selected:false,unclear:true,action:'待确认',
        candidates:[],case_ids:[],evidence_ids:[]}));
      regressionOpen.value=false;
      rows.value.unshift(...added);
      locate({row:added[0]});
    }
    const isManual = r => Boolean(r && (r.id.startsWith('new-') || r.manual ||
      (r.source === '人工补录' && r.dimension === '人工补录' && !r._requiredId && !r.required_id)));
    function removeManual(r) {
      if (readonly.value || !isManual(r)) return;
      const idx = rows.value.indexOf(r);
      if (idx < 0) return;
      if (!r.id.startsWith('new-') && rows.value.length <= 1) {
        return ElementPlus.ElMessage.warning('至少保留一个测试点');
      }
      rows.value.splice(idx, 1);
      if (editorRow.value === r) editorRow.value = null;
      if (!r.id.startsWith('new-')) localChanges.value = true;
    }
    const editorRow = ref(null);
    function openEditor(r) {
      if (!r) return;
      editorRow.value = r;
    }
    function closeEditor() {
      editorRow.value = null;
    }
    const uploadingStepFile = ref(false);
    const stepFileInput = ref(null);
    let stepUploadRow = null;
    const isImageFile = f => Boolean(f && ((f.mime || f.mime_type || '').startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp)$/i.test(f.filename || '')));
    function triggerStepUpload(r) {
      if (readonly.value || uploadingStepFile.value || !props.api) return;
      stepUploadRow = r;
      if (stepFileInput.value) { stepFileInput.value.value = ''; stepFileInput.value.click(); }
    }
    async function uploadStepFiles(r, fileList) {
      const files = Array.from(fileList || []);
      if (!r || !files.length || readonly.value || uploadingStepFile.value || !props.api) return;
      if ((r.attachment_ids?.length || 0) + files.length > 20) {
        return ElementPlus.ElMessage.warning('单个测试点最多关联 20 个步骤附件');
      }
      uploadingStepFile.value = true;
      try {
        for (const f of files) {
          const isImg = (f.type || '').startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp)$/i.test(f.name || '');
          const fd = new FormData();
          fd.append('file', f);
          fd.append('kind', isImg ? 'image' : 'other');
          const att = await props.api('/api/attachments', { method: 'POST', body: fd });
          if (!r.attachment_ids) r.attachment_ids = [];
          if (!r.attachments) r.attachments = [];
          if (!r.attachment_ids.includes(att.id)) {
            r.attachment_ids.push(att.id);
            r.attachments.push({ id: att.id, filename: att.filename, mime: att.mime || att.mime_type || f.type || '', size: att.size || att.size_bytes || f.size || 0 });
          }
        }
        edit(r);
        ElementPlus.ElMessage.success(`已添加 ${files.length} 个步骤附件`);
      } finally {
        uploadingStepFile.value = false;
      }
    }
    function onStepFilePicked(e) {
      const target = stepUploadRow;
      stepUploadRow = null;
      if (target) uploadStepFiles(target, e.target.files);
    }
    function onStepPaste(r, e) {
      if (readonly.value || !props.api) return;
      const items = Array.from(e.clipboardData?.items || []);
      const files = items.filter(it => it.kind === 'file').map(it => it.getAsFile()).filter(Boolean);
      if (!files.length) return;
      e.preventDefault();
      const normalized = files.map(f => f.name ? f : new File([f], `步骤截图_${Date.now()}.png`, { type: f.type || 'image/png' }));
      uploadStepFiles(r, normalized);
    }
    function removeStepAttachment(r, aid) {
      if (readonly.value || !r) return;
      r.attachment_ids = (r.attachment_ids || []).filter(id => id !== aid);
      r.attachments = (r.attachments || []).filter(a => a.id !== aid);
      edit(r);
    }
    const stepTableMap = new WeakMap();
    function parseStepLines(text) {
      const raw = String(text || '').trim();
      if (!raw) return [];
      return raw.split('\n').map(l => l.replace(/^\s*\d+[.、)\s]+/, '').trim()).filter(Boolean);
    }
    function stepRowsOf(r) {
      let list = stepTableMap.get(r);
      if (!list) {
        const ops = parseStepLines(r.operation);
        const exps = parseStepLines(r.expected);
        const count = Math.max(ops.length, exps.length, 1);
        list = Vue.reactive(Array.from({ length: count }, (_, i) => ({
          step: ops[i] || '',
          expected: exps[i] || '',
        })));
        stepTableMap.set(r, list);
      }
      return list;
    }
    function syncStepRows(r) {
      const list = stepRowsOf(r);
      const multi = list.length > 1;
      const ops = list.map((s, i) => s.step.trim() ? (multi ? `${i + 1}. ${s.step.trim()}` : s.step.trim()) : '').filter(Boolean);
      const exps = list.map((s, i) => s.expected.trim() ? (multi ? `${i + 1}. ${s.expected.trim()}` : s.expected.trim()) : '').filter(Boolean);
      r.operation = ops.join('\n');
      r.expected = exps.join('\n');
      edit(r);
    }
    function addStepRow(r, idx) {
      if (readonly.value) return;
      const list = stepRowsOf(r);
      list.splice(idx + 1, 0, { step: '', expected: '' });
      syncStepRows(r);
    }
    function removeStepRow(r, idx) {
      if (readonly.value) return;
      const list = stepRowsOf(r);
      if (list.length <= 1) {
        list[0].step = '';
        list[0].expected = '';
      } else {
        list.splice(idx, 1);
      }
      syncStepRows(r);
    }
    function onStepDrop(r, e) {
      const files = e.dataTransfer?.files;
      if (files?.length) uploadStepFiles(r, files);
    }
    const elaboratingId = ref('');
    async function elaboratePoint(r) {
      if (readonly.value || elaboratingId.value || !props.api || !props.card?.job_id) return;
      if (!r?.point?.trim()) {
        return ElementPlus.ElMessage.warning('请先填写测试点描述，再使用 AI 自动细化');
      }
      elaboratingId.value = r.id;
      try {
        const res = await props.api('/api/jobs/' + encodeURIComponent(props.card.job_id) + '/matrix/elaborate', {
          method: 'POST',
          json: {
            revision: props.card.revision || 1,
            point_id: r.id,
            point: r.point || '',
            business_object: r.business_object || '',
            precondition: r.precondition || '',
            operation: r.operation || '',
            expected: r.expected || '',
            clarification: r.clarification || '',
          },
        });
        if (res.business_object) r.business_object = res.business_object;
        if (res.precondition) r.precondition = res.precondition;
        if (res.operation) r.operation = res.operation;
        if (res.expected) r.expected = res.expected;
        if (res.clarification && !r.clarification?.trim()) r.clarification = res.clarification;
        const list = stepRowsOf(r);
        const generated = Array.isArray(res.steps) && res.steps.length
          ? res.steps.map(s => ({ step: s.step || '', expected: s.expected || '' }))
          : (() => {
              const ops = parseStepLines(r.operation), exps = parseStepLines(r.expected);
              const n = Math.max(ops.length, exps.length, 1);
              return Array.from({ length: n }, (_, i) => ({ step: ops[i] || '', expected: exps[i] || '' }));
            })();
        list.splice(0, list.length, ...generated);
        expanded.value.add(r.id);
        edit(r);
        ElementPlus.ElMessage.success('已自动生成细化内容，请核对后保存并重新匹配');
      } finally {
        elaboratingId.value = '';
      }
    }
    function add(base,rule) {
      if (readonly.value) return;
      const row = {id:'new-'+Date.now()+'-'+rows.value.length,point:base?.point||'',dimension:'人工补录',
        source:base?.source || '人工补录',split_from:base?.id,rule_id:base?.rule_id,manual:!rule,_dirty:true,selected:false,action:'新增',candidates:[],case_ids:[],evidence_ids:[],attachment_ids:[],attachments:[]};
      if (rule) {
        const existing=rows.value.find(item=>item._requiredId===rule.id);
        if (existing) return locate({row:existing});
        Object.assign(row,{_requiredId:rule.id,point:rule.text,expected:rule.text,source:'必测要求 · 第 '+(rule.part_index+1)+' 段'});
      }
      const i = base ? rows.value.indexOf(base)+1 : 0;
      rows.value.splice(i,0,row);
      locate({row});
    }
    function merge(row, targetId) {
      const target = rows.value.find(r=>r.id===targetId);
      if(!target || target===row) return;
      target.point += '，'+row.point;
      edit(target);
      markChanged(row);
      row.exclusion='并入 '+target.id;
      row.selected=false;
      locate({row:target});
    }
    function refresh(more) {
      if (readonly.value) return;
      toggleBatch(false);
      resetFilters();
      emit('refresh',props.card,more);
    }
    return {localChanges,regressionAvailable,regressionOpen,addRegression,helpOpen,showHelp,leaveHelp,closeHelp,active,actions,fields,rows,rules,gaps,preview,excerpt,selection,matrixPage,matrixPageRows,tabs,visible,readonly,pending,canSelect,edit,add,merge,refresh,
      isManual,removeManual,editorRow,openEditor,closeEditor,uploadingStepFile,stepFileInput,triggerStepUpload,onStepFilePicked,onStepPaste,onStepDrop,removeStepAttachment,isImageFile,stepRowsOf,syncStepRows,addStepRow,removeStepRow,elaboratingId,elaboratePoint,
      scenes,flows,view,showingScenes,preselection,narrow,undoNarrow,
      recovery,attention,outcomeLabel,ackOpen,basis,dirty,checked,cancelAck,recover,canPreview,
      assessment,canRefine,retained,stale,unsaved,markChanged,filters,options,systems,system,filterBy,resetFilters,editingExclusion,
      pageSize,page,pageCount,pageRows,turnPage,expanded,toggleDetail,mergeOptions,markedIds,
      locked,required,missing,analysis,status,running,batchProcess,progressLabel,startLabel,percent,number,
      root,rowName,review,locate,changeAction,restore,batching,marked,targets,allMarked,toggleBatch,applyBatch};
  },
  template:`
  <section class="card cr-review" ref="root">
    <case-step :step="flow?.steps[3]">
    <slot name="extraction"/>
    <section v-if="!card.example && (card.total_parts || analysis)" class="cr-analysis" aria-label="资料分析" :data-status="status"
      :class="{'cr-attention':!running && recovery?.reason}">
      <div class="cr-analysis-head">
        <div class="cr-progress" role="status">
          <strong>{{progressLabel}}</strong>
          <span v-if="card.total_parts">已处理 {{card.cursor || 0}} / {{card.total_parts}} 段</span>
          <b v-if="card.total_parts">{{percent}}%</b>
        </div>
        <el-button v-if="running" type="primary" plain size="small" :disabled="busy || status==='pausing'"
          @click="$emit('pause',card)">{{status==='pausing'?'正在暂停':'暂停分析'}}</el-button>
        <el-button v-else-if="pending && !locked" type="primary" size="small" :disabled="busy" @click="refresh(true)">{{startLabel}}</el-button>
      </div>
      <progress v-if="card.total_parts" aria-label="分析进度" :value="card.cursor || 0" :max="card.total_parts"></progress>
      <div v-if="recovery && !running" class="cr-usage">
        <span>模型完成 <b>{{recovery.model}}</b> 段</span>
        <span>规则回退 <b>{{recovery.fallback}}</b> 段</span>
        <span>人工核对 <b>{{recovery.verified}}</b> 段</span>
        <span>未处理 <b>{{recovery.unprocessed}}</b> 段</span>
        <span v-if="recovery.scope_verified">已人工核对范围</span>
        <span v-if="checked && dirty">以上为上次保存结果</span>
      </div>
      <div v-if="(analysis?.batches && !analysis.partial_history) || (running && card.point_count!=null)" class="cr-usage">
        <span v-if="running && card.point_count!=null">已有 <b>{{number(card.point_count)}}</b> 个测试点</span>
        <span v-if="analysis?.batches && !analysis.partial_history">已完成 <b>{{number(analysis.batches)}}</b> 批</span>
      </div>
      <template v-if="batchProcess.process?.length">
        <div class="cr-meta">{{batchProcess.loading ? '当前批次' : '自动分批记录'}} · 可展开核对每批提取结果和参考资料。</div>
        <job-process :message="batchProcess"></job-process>
      </template>
      <div v-if="analysis?.partial_history || (!analysis && card.cursor)" class="cr-meta">部分历史批次缺少记录，请对照原文核对测试点。</div>
      <div v-if="running" class="cr-meta">{{card.queued?'当前批次正在排队，接单后自动继续。':'每批完成后自动保存。暂停将在当前批次结束后生效。'}}</div>
      <div v-else-if="pending && !locked" class="cr-meta">启动后会逐批分析剩余 {{pending}} 段，会消耗任务用量。完成后由你确认生成范围。</div>
      <div v-else-if="!pending && rows.length" class="cr-meta">本步已从 {{card.total_parts || 0}} 段资料提取出 {{rows.length}} 个测试点，请在下方「第 5 步 · 审核范围」核对、编辑或补录。</div>
      <div v-if="!locked && (status==='failed' || (status==='paused' && analysis.error))"
        class="cr-warning" role="alert">{{analysis.error || '分析未完成，请重试。'}}</div>
    </section>
    <template v-if="!running">
    <section v-if="recovery?.reason" class="cr-recovery cr-warning" tabindex="-1" aria-label="资料核对">
      <strong role="alert">资料核对 · {{recovery.reason}}</strong>
      <div v-if="recovery.scope_pending && !recovery.stale">请对照原文和测试点核对范围。</div>
      <div v-if="!locked && !historical && dirty">测试点或勾选有变动，请先「保存并重新匹配」。</div>
      <div v-for="{index,part,retry} in attention" :key="index" class="cr-clause">
        <b>第 {{index+1}} 段 · {{part.title}}</b>
        <span v-if="part.range && part.range!=='无正文'"> · 字符 {{part.range}}</span>
        <div class="cr-bar">
          <span>{{outcomeLabel(part)}}<template v-if="part.reason"> · {{part.reason}}</template></span>
          <div class="cr-tools">
            <button v-if="canPreview(part)" type="button"
              class="cr-link" @click="preview(part,'recovery')">{{excerpt?.part===part && excerpt.area==='recovery'?'收起原文':'查看原文'}}</button>
            <el-button v-if="retry && !locked && !historical" size="small" plain type="primary"
              :disabled="busy || dirty || ackOpen" @click="recover(index)">缩小批次重试</el-button>
          </div>
        </div>
        <div v-if="excerpt?.part===part && excerpt.area==='recovery'" class="cr-excerpt" role="status">{{excerpt.text}}</div>
      </div>
      <template v-if="!locked && !historical">
        <div v-if="recovery.retryable.length">重试只分析所选一段，会消耗模型用量。</div>
        <div v-if="recovery.can_ack" class="cr-clause">
          <el-button v-if="!ackOpen" size="small" type="primary" :disabled="busy || dirty" @click="ackOpen=true">核对已有结果</el-button>
          <template v-else>
            <div>请逐段核实所有待核对内容和范围。确认只记录本次核对，仍需单独确认生成和采纳。</div>
            <el-input v-model="basis" type="textarea" aria-label="核对依据" :rows="2" maxlength="500" show-word-limit
              :disabled="busy" placeholder="填写核对依据，例如已逐条核对的原文、范围和补录内容" />
            <div class="cr-tools">
              <el-button size="small" type="primary" :disabled="busy || dirty || !basis.trim()" @click="recover()">确认核对</el-button>
              <el-button size="small" :disabled="busy" @click="cancelAck">取消</el-button>
            </div>
          </template>
        </div>
      </template>
    </section>
    <div class="cr-bar cr-source" v-if="card.parts?.length">
      <details>
        <summary>资料范围 · 查看分段明细</summary>
        <small>同一权限出现在多张表时，请分别核对表头、适用范围和对应原文。</small>
        <div v-for="(p,i) in card.parts" :key="i">第 {{i+1}} 段 · {{p.title}} · {{p.range==='无正文'?'无正文':'字符 '+p.range}} · {{outcomeLabel(p)}}<template v-if="p.reason"> · {{p.reason}}</template>
        <button type="button" class="cr-link" v-if="canPreview(p)"
          @click="preview(p,'card.parts')">{{excerpt?.part===p && excerpt.area==='card.parts'?'收起原文':'查看原文'}}</button>
        <div class="cr-excerpt" role="status" v-if="excerpt?.part===p && excerpt.area==='card.parts'">{{excerpt.text}}</div>
      </div>
      </details>
    </div>
    <div v-if="gaps.length" class="cr-warning">
      <b>有 {{gaps.length}} 段资料缺少依据或未提取测试点，请核对范围。</b>
      <div v-for="p in gaps">{{p.title}} · {{p.range==='无正文'?'无正文':'字符 '+p.range}} · {{p.status}}
        <button type="button" class="cr-link" v-if="canPreview(p)"
          @click="preview(p,'gaps')">{{excerpt?.part===p && excerpt.area==='gaps'?'收起原文':'查看原文'}}</button>
        <div class="cr-excerpt" role="status" v-if="excerpt?.part===p && excerpt.area==='gaps'">{{excerpt.text}}</div>
      </div>
    </div>
    <div v-if="pending" class="cr-warning cr-pending">还有 {{pending}} 段资料未分析。
      <span v-if="locked && card.skipped_reason">本轮跳过原因 · {{card.skipped_reason}}</span>
      <span v-else-if="delegated">委派任务需要完成全部分段分析。</span>
      <el-input v-else-if="!locked" v-model.trim="card.skipped_reason" @keydown.enter="$enter($event, () => !batching && !review.blockers.length && $emit('submit', card))" size="small" placeholder="如仅处理当前范围，请填写理由" :disabled="busy"/>
    </div>
    </template>
    </case-step>
    <case-step v-if="!running" :step="flow?.steps[4]">
    <div class="cr-bar">
      <strong>生成前测试范围审核 · {{rows.length}} 项</strong>
      <span v-if="card.project">{{card.project==='*'?'标准通用':card.project}}</span>
      <el-tag v-if="card.example" size="small">只读样例</el-tag>
      <el-tag v-else-if="card._submitted" type="success" size="small">已确认</el-tag>
      <el-button v-else-if="!locked && !batching && !showingScenes" size="small" :disabled="busy" @click="add()">补录测试点</el-button>
      <el-button v-if="regressionAvailable" size="small" type="primary" link
        :disabled="busy || unsaved" :aria-expanded="regressionOpen" @click="regressionOpen=!regressionOpen">
        {{regressionOpen?'收起回归建议':'流程覆盖与回归建议'}}
      </el-button>
    </div>
    <shared-decisions v-if="regressionAvailable && (!analysis || status==='completed')"
      :api="api" :card="card" :busy="readonly" :dirty="dirty" @decide="body=>$emit('decide',card,body)"/>
    <regression-suggestions v-if="regressionAvailable && regressionOpen && !unsaved"
      :api="api" :card="card" :busy="readonly" @pick="addRegression"/>
    <section v-if="required" class="cr-required" :class="{'cr-warning':required.stale || missing.length}"
      tabindex="-1" aria-label="必测要求">
      <strong v-if="required.stale" role="alert">验收资料已变化，请重新读取资料并核对范围</strong>
      <template v-else>
        <strong role="status">必测要求已覆盖 {{required.covered}} / {{required.total}} 条</strong>
        <span v-if="!locked && (localChanges || unsaved)"> · 上次保存结果</span>
        <div v-if="!locked && missing.some(item=>!item.rule.blocked)">请核对原文，补录缺项或重新勾选对应测试点，再点「保存并重新匹配」。</div>
        <div v-for="{rule,part,row} in missing" :key="rule.id" class="cr-clause">
          <b>{{rule.text}}</b>
          <div v-if="rule.blocked">{{rule.blocked}}</div>
          <div>第 {{rule.part_index+1}} 段 · {{part?.title}}
            <button v-if="canPreview(part)" type="button" class="cr-link"
              @click="preview(part,rule.id)">{{excerpt?.area===rule.id?'收起原文':'查看原文'}}</button>
            <el-button v-if="!locked && !batching && !historical && !rule.blocked" size="small" type="primary" plain :disabled="busy"
              @click="row ? locate({row}) : add(null,rule)">{{row ? (row._requiredId?'定位补录项':'定位测试点') : '补录此条'}}</el-button>
          </div>
          <div v-if="excerpt?.area===rule.id" class="cr-excerpt" role="status">{{excerpt.text}}</div>
        </div>
      </template>
    </section>
    <slot></slot>
    <details v-if="reviewMatrix?.length" open class="cr-round-matrix">
      <summary>本轮测试覆盖矩阵 · {{reviewMatrix.length}} 个测试点</summary>
      <div class="cm-grid" :key="matrixPage">
        <table aria-label="本轮测试覆盖矩阵">
          <thead><tr><th>规则 / 测试点</th><th>测试内容与依据</th><th>覆盖状态</th></tr></thead>
          <tbody>
            <tr v-for="{p,state,tag,ids} in matrixPageRows" :key="p.id">
              <td>{{p.rule_id || '补录'}}<br>
                <button type="button" :aria-label="'定位测试点 '+p.id" @click="locate({row:p})">{{p.id}} ↘</button>
              </td>
              <td>{{p.point}}
                <details v-if="p.source"><summary>{{p.dimension || '规则'}} · 查看依据</summary>
                  <p>{{p.source}}</p><p v-if="p.clarification">{{p.clarification}}</p>
                </details>
              </td>
              <td><el-tag size="small" :type="tag">{{state}}</el-tag>
                <el-button v-for="id in ids" :key="id" link type="primary" @click="$emit('open',id)">#{{id}}</el-button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <el-pagination v-if="reviewMatrix.length>20" small class="cr-pages" layout="prev, pager, next"
                     :pager-count="5" v-model:current-page="matrixPage" :page-size="20" :total="reviewMatrix.length"/>
    </details>
    <details v-if="rules.length" class="cr-detail">
      <summary>范围内规则与风险 {{rules.length}} 项 · 查看对应测试点</summary>
      <div class="cr-meta" v-for="r in rules" :key="r.id">{{r.id}} → {{r.points.join('、')}} · {{r.source}}</div>
    </details>
    <section v-if="assessment || (canRefine && !batching)" class="cr-refine" aria-label="测试点评估">
      <div class="cr-bar">
        <strong v-if="assessment" role="status">原始 {{assessment.original}} 项 → 目前剩余 {{retained}} 项</strong>
        <span v-else class="cr-meta">合并重复场景，区分业务场景与技术说明，评估测试优先级。仅调整范围，不生成用例。</span>
        <div v-if="canRefine && !batching" class="cr-tools">
          <el-button type="primary" plain size="small" :loading="card._refining==='refine'" :disabled="readonly || unsaved"
            @click="$emit('refine',card,false)">{{card._refining==='refine'?'正在精简…':assessment?'重新评估':'精简测试点'}}</el-button>
          <el-button v-if="assessment" size="small" :loading="card._refining==='undo'" :disabled="readonly || unsaved"
            @click="$emit('refine',card,true)">{{card._refining==='undo'?'正在撤销…':'撤销精简'}}</el-button>
        </div>
      </div>
      <template v-if="assessment && !showingScenes">
        <div class="cr-counts">
          <span>保留 <b>{{assessment.ready}}</b></span>
          <span>待确认 <b>{{assessment.pending}}</b></span>
          <span>合并 <b>{{assessment.merged}}</b></span>
          <span>仅参考 <b>{{assessment.technical}}</b></span>
          <span>范围外 <b>{{assessment.out_of_scope}}</b></span>
          <span>原已排除 <b>{{assessment.excluded}}</b></span>
        </div>
        <div class="cr-meta">{{assessment.method}}<template v-if="stale || unsaved"> · 上次评估剩余 {{assessment.retained}} 项</template></div>
      </template>
      <div v-if="preselection && !locked" class="cr-warning cr-bar" role="status">
        <span>已按{{preselection.title}}预选，当前已勾选 {{selection.length}} 个检查项。仅在本页生效，尚未保存。</span>
        <el-button size="small" @click="undoNarrow" :disabled="readonly || batching">撤销预选</el-button>
      </div>
      <div v-else-if="unsaved && !locked" class="cr-warning">测试点有改动，请先保存并重新匹配，再评估或撤销。</div>
      <div v-else-if="assessment && stale" class="cr-warning">审核内容已更改，以上分类和结论来自上次评估。{{locked?'':'建议重新评估。'}}</div>
      <div v-if="assessment && !batching && (scenes || canRefine)" class="cr-scene-summary">
        <div class="cr-bar">
          <strong v-if="scenes" role="status">{{scenes.original}} 个检查项 → {{scenes.total}} 个业务场景<template v-if="flows"> → {{flows.total}} 个审核项</template></strong>
          <span v-else>将同一业务流程的字段校验归入一个场景。</span>
          <div v-if="canRefine" class="cr-tools">
            <el-button v-if="!flows" size="small" :type="scenes?'default':'primary'"
              :loading="card._refining===(scenes?'ungroup':'group')" :disabled="readonly || stale || unsaved || !retained"
              @click="$emit('scenarios',card,!!scenes)">
              {{!scenes && card._refining==='group'?'正在聚合…':card._refining==='ungroup'?'正在撤销…':scenes?'撤销聚合':'聚合业务场景'}}
            </el-button>
            <el-button v-if="scenes && !flows?.risk" size="small" :type="flows?'default':'primary'"
              :loading="card._refining===(flows?'ungroup':'group')" :disabled="readonly"
              @click="$emit('flows',card,!!flows)">
              {{flows?'撤销流程聚合':'聚合端到端流程'}}
            </el-button>
            <el-button v-if="flows && !flows.risk?.impact" size="small" :type="flows.risk?'default':'primary'"
              :loading="card._refining==='risk'" :disabled="readonly" @click="$emit('risk',card,!!flows.risk)">
              {{flows.risk?'撤销策略评估':'评估测试策略'}}
            </el-button>
            <el-button v-if="flows?.risk" size="small" :type="flows.risk.impact?'default':'primary'"
              :loading="card._refining==='impact'" :disabled="readonly" @click="$emit('impact',card,!!flows.risk.impact)">
              {{flows.risk.impact?'撤销影响评估':'分析变更影响'}}
            </el-button>
          </div>
        </div>
        <div v-if="flows && view==='flows'" class="cr-counts">
          <span>保留 <b>{{flows.ready}}</b></span><span>待确认 <b>{{flows.pending}}</b></span>
          <span>多场景流程 <b>{{flows.grouped}}</b></span><span>单独审核 <b>{{flows.singles}}</b>（其中异常与边界 <b>{{flows.protected}}</b>）</span>
        </div>
        <div v-else-if="scenes" class="cr-counts">
          <span>保留 <b>{{scenes.ready}}</b></span><span>待确认 <b>{{scenes.pending}}</b></span>
          <span>多项场景 <b>{{scenes.grouped}}</b></span><span>单项场景 <b>{{scenes.singles}}</b></span>
        </div>
        <div class="cr-meta"><template v-if="scenes">按业务顺序串联场景，异常和边界单独审核。</template>保留全部检查项和原勾选状态，不提交或生成用例。</div>
      </div>
      <div v-if="card._refineError" class="cr-warning" role="alert">{{card._refineError}}</div>
    </section>
    <div v-if="scenes && !batching" class="cr-tabs" role="group" aria-label="审核视图">
      <button v-if="flows" type="button" :aria-pressed="view==='flows'" @click="view='flows'">业务流程</button>
      <button type="button" :aria-pressed="view==='scenes'" @click="view='scenes'">业务场景</button>
      <button type="button" :aria-pressed="view==='points'" @click="view='points'">原测试点</button>
    </div>
    <scenario-review v-if="showingScenes" :open-deferred="openDeferred" :key="view" :groups="scenes.groups" :flows="view==='flows'?flows:null"
      :rows="rows" :editable="canRefine" :busy="readonly" @locate="locate" @narrow="narrow"/>
    <template v-else>
    <template v-if="assessment">
      <div class="cr-systems" role="group" aria-label="系统">
        <button v-for="[name,count] in systems" :key="name" type="button" @click="filterBy('system',name)"
          :aria-pressed="name===system">{{name || '全部系统'}} <b>{{count}}</b></button>
      </div>
      <div class="cr-filters">
        <select v-for="f in options" :key="f.key" :aria-label="f.label" :value="filters[f.key] || ''" @change="filterBy(f.key,$event.target.value)">
          <option value="">全部{{f.label}}</option>
          <option v-for="value in f.choices" :key="value" :value="value">{{value}}</option>
        </select>
        <el-button size="small" type="primary" link @click="resetFilters()">重置筛选</el-button>
      </div>
    </template>
    <div class="cr-tabs">
      <button v-for="t in tabs" :key="t.name" type="button" @click="active=t.name" :aria-pressed="active===t.name">{{t.name}} {{t.items.length}}</button>
    </div>
    <p class="muted" v-if="!visible.length">本组暂无测试点</p>
    <el-pagination v-if="pageCount>1" class="cr-pages" small layout="prev, pager, next" :pager-count="5"
      :page-size="pageSize" :current-page="page" :total="visible.length" @update:current-page="turnPage"/>
    <article v-for="r in pageRows" :key="r.id" :data-point="r.id" tabindex="-1" class="cr-row"
        :class="{excluded:r.exclusion,marked:batching && markedIds.has(r.id)}">
      <div class="cr-bar">
        <label>
          <input v-if="batching" type="checkbox" v-model="marked" :value="r.id" :disabled="readonly" :aria-label="'批量选择 '+rowName(r)">
          <input v-else type="checkbox" v-model="r.selected" :disabled="readonly || (!r.selected && !canSelect(r))" :aria-label="r.point" @change="markChanged(r)">
          <b>{{r.id.startsWith('new-')?'新':r.id}}</b> · {{r.dimension}} <small v-if="!locked && card.pending_ids?.includes(r.id) && !r.exclusion && !r.selected" class="decision-needed">待你核对</small> <span v-if="r.rule_id" class="cr-meta"> / {{r.rule_id}}</span></label>
        <span v-if="locked || batching">{{r.exclusion?'已排除':r.action}}<span v-if="!r.exclusion && locked && r.action!==label(r)"> · {{label(r)}}</span></span>
        <div v-else class="cr-tools">
          <el-button v-if="isManual(r)" link type="danger" size="small" :disabled="busy || !!elaboratingId" @click="removeManual(r)">删除</el-button>
          <el-button v-if="!r._regressionPick && !r._requiredId && api && card.job_id" link type="primary" size="small" :loading="elaboratingId===r.id" :disabled="busy || (!!elaboratingId && elaboratingId!==r.id)" @click="elaboratePoint(r)">✨ AI 自动细化</el-button>
          <el-button v-if="!r._regressionPick && !r._requiredId" link type="primary" size="small" :disabled="busy" @click="openEditor(r)">弹窗细化</el-button>
          <el-select size="small" style="width:104px" :aria-label="rowName(r)+' 处理方式'"
            :model-value="r.exclusion?'忽略':r.action" :disabled="busy" @change="v=>changeAction(r,v)">
            <el-option v-for="a in actions" :key="a" :value="a" :disabled="r._dirty || (a==='复用'&&!r.case_ids?.length)"/>
            <el-option value="忽略"/>
          </el-select>
        </div>
      </div>
      <strong v-if="locked || batching || r._regressionPick || r._requiredId">{{r.point}}</strong>
      <el-input v-else v-model="r.point" type="textarea" autosize :disabled="busy" @input="edit(r)" placeholder="输入操作、条件和可观察的结果" />
      <div v-if="r.refinement" class="cr-assessment">
        <strong :data-priority="r.refinement.priority">{{r.refinement.priority}} · {{r.refinement.necessity}}</strong>
        <span>{{r.refinement.kind}} · {{r.refinement.system}}<template v-if="r.refinement.basis">（{{r.refinement.basis}}）</template></span>
        <span>{{r.refinement.decision}}</span>
        <el-button v-if="r.refinement.duplicate_of" type="primary" link size="small"
          @click="locate({row:{id:r.refinement.duplicate_of}})">并入 {{r.refinement.duplicate_of}}</el-button>
        <details v-if="r.refinement.merged_ids?.length>4">
          <summary>合并来源 {{r.refinement.merged_ids.length}} 项</summary>
          {{r.refinement.merged_ids.join('、')}}
        </details>
        <span v-else-if="r.refinement.merged_ids?.length">合并来源 {{r.refinement.merged_ids.join('、')}}</span>
        <span v-if="r.refinement.stale || r._reviewChanged" class="cr-stale">待复核</span>
        <div v-if="!r.exclusion?.includes(r.refinement.reason)">{{r.refinement.reason}}</div>
      </div>
      <div class="cr-meta">{{r.source}}</div>
      <div v-if="r._regressionPick" class="cr-bar cr-meta">
        待保存的回归建议，保存后可补充预期。
        <el-button size="small" :disabled="busy" @click="rows.splice(rows.indexOf(r),1)">撤回建议</el-button>
      </div>
      <div v-if="r.exclusion" class="cr-bar cr-meta">
        <span>已排除 · {{r.exclusion}}</span>
        <el-button v-if="!locked && !batching" link type="primary" size="small" :disabled="busy" @click="restore(r)">恢复</el-button>
      </div>
      <div v-else-if="r._requiredId" class="cr-warning">待补录的必测要求。请保存并重新匹配，核对后再生成用例。</div>
      <div v-else-if="r._dirty || r.stale_case || r.stale_evidence" class="cr-warning">内容或引用有变化，请重新匹配并核对</div>
      <div v-else-if="r.unclear && !r.clarification && r.action!=='待确认' && !locked" class="cr-warning">{{r.action==='新增' ? '按当前描述新增，请在提交前核对测试点和依据。' : '填写澄清结果并重新匹配后才能勾选，或选择忽略。'}}</div>
      <div v-else-if="!locked" class="cr-hint">{{r.reason}}</div>
      <template v-if="!batching && !r.exclusion">
      <div v-if="r.gap && locked">补充内容 · {{r.gap}}</div>
      <div v-if="r.candidates?.some(c=>c.bug_ids)" class="cr-warning">候选包含历史缺陷，请展开核对回归风险</div>
      <details v-if="r.candidates?.length" class="cr-detail">
        <summary>历史用例 {{r.candidates.length}} 条 · {{r.case_ids?.length ? '已选 #'+r.case_ids.join('、#') : '查看差异与漏测风险'}}</summary>
        <div v-for="c in r.candidates" :key="c.id" class="cr-option">
          <label><input type="checkbox" v-model="r.case_ids" :value="c.id"
             :disabled="readonly || r._dirty || c.action==='新增'" @change="r.selected=!!canSelect(r);markChanged(r)">#{{c.id}} {{c.title}} · R{{c.revision}}</label>
          <div>{{c.action}} · {{c.reason}} <a v-if="!card.example" @click="$emit('open',c.id)">查看原例</a></div>
          <div class="cr-meta">{{c.module_path}} {{c.version}} {{c.projects?.join('、')}}</div>
          <div v-if="c.bug_ids" class="cr-warning">历史缺陷 {{c.bug_ids}} · 请核对是否需要回归</div>
          <div v-if="c.precondition">前置条件 · {{c.precondition}}</div>
          <ol><li v-for="(s,i) in c.steps" :key="i">{{s.step}} → {{s.expected || '缺预期'}}</li></ol>
        </div>
      </details>
      <details v-if="r.sources?.length" class="cr-detail">
        <summary>产品规则 {{r.sources.length}} 条 · 已引用 {{r.evidence_ids.length}}</summary>
        <div class="cr-option" v-for="s in r.sources" :key="s.id">
          <label><input type="checkbox" v-model="r.evidence_ids" :value="s.id" :disabled="readonly || r._dirty" @change="markChanged(r)">{{s.title}}</label>
          <div class="cr-meta">{{s.project || '通用'}} · {{s.version || '不限版本'}} · {{s.location}} <template v-if="s.url">· R{{s.revision}} <a :href="s.url" target="_blank" rel="noopener noreferrer">原文 ↗</a></template></div>
          <rule-excerpt :source="s" :api="api" />
          <div class="cr-warning" v-if="r.conflicts?.includes(s.id) && !r.clarification">与本次需求或其他推荐规则可能冲突，请核对适用条件，在下方填写澄清结果。</div>
        </div>
      </details>
      <el-input v-if="r.action==='补充' && !locked" v-model="r.gap" @input="markChanged(r)" @keydown.enter="$enter($event, () => !batching && refresh(false))" :disabled="busy" size="small" placeholder="需补充的条件或断言" />
      </template>
      <details v-if="!batching" class="cr-detail cr-case-detail" :open="expanded.has(r.id) || (r.unclear && !locked && !r.exclusion)"
        @toggle="toggleDetail(r.id,$event.target.open)">
        <summary>{{r.unclear ? '澄清规则 · 细化测试点' : locked ? '测试点要点' : '细化测试点'}}</summary>
        <template v-if="expanded.has(r.id)">
        <template v-if="locked || r._requiredId || r._regressionPick">
          <template v-for="(name,k) in fields" :key="k">
            <p v-if="r[k]">{{name}} · {{r[k]}}</p>
          </template>
          <div v-if="r.attachments?.length" class="cr-step-files">
            <div v-for="f in r.attachments" :key="f.id" class="cr-step-file">
              <case-file-image v-if="isImageFile(f)" :file="f" :token="token" :show-copy="true" />
              <button type="button" class="cr-link" :title="'预览 '+f.filename" @click="viewAttachment(f.id)">{{f.filename}}</button>
            </div>
          </div>
        </template>
        <div v-else class="zt-case-form">
          <div class="zt-case-grid">
            <label class="zt-field"><span>业务对象</span>
              <el-input v-model="r.business_object" :disabled="busy" size="small" placeholder="例如：停车场配置 / 订单退款" @input="edit(r)" />
            </label>
            <label class="zt-field"><span>澄清结果及依据</span>
              <el-input v-model="r.clarification" :disabled="busy" size="small" placeholder="有待确认或冲突规则时填写依据" @input="edit(r)" />
            </label>
          </div>
          <label class="zt-field"><span>前置条件</span>
            <el-input v-model="r.precondition" type="textarea" :autosize="{minRows:2,maxRows:5}" :disabled="busy" size="small" placeholder="执行本用例前需满足的系统状态、账号权限或测试数据" @input="edit(r)" />
          </label>
          <div class="zt-field">
            <div class="zt-field-head">
              <span>操作步骤与预期</span>
              <div class="cr-tools">
                <el-button v-if="api && card.job_id" link type="primary" size="small" :loading="elaboratingId===r.id" :disabled="busy || (!!elaboratingId && elaboratingId!==r.id)" @click="elaboratePoint(r)">✨ AI 自动细化</el-button>
                <el-button link type="primary" size="small" :disabled="busy" @click="openEditor(r)">放大弹窗编辑 ↗</el-button>
              </div>
            </div>
            <div class="zt-steps-table">
              <div class="zt-steps-head"><span>#</span><span>步骤</span><span>预期</span><span>操作</span></div>
              <div v-for="(st,si) in stepRowsOf(r)" :key="si" class="zt-steps-row">
                <span class="zt-step-no">{{si+1}}</span>
                <el-input v-model="st.step" type="textarea" :autosize="{minRows:1,maxRows:5}" :disabled="busy" size="small" :placeholder="'步骤 '+(si+1)+'（可直接粘贴截图）'" @input="syncStepRows(r)" @paste="onStepPaste(r,$event)" />
                <el-input v-model="st.expected" type="textarea" :autosize="{minRows:1,maxRows:5}" :disabled="busy" size="small" placeholder="预期结果" @input="syncStepRows(r)" />
                <span class="zt-step-ops">
                  <button type="button" class="zt-step-btn" title="新增同级步骤" aria-label="新增步骤" :disabled="busy" @click="addStepRow(r,si)">＋</button>
                  <button type="button" class="zt-step-btn danger" title="删除此步骤" aria-label="删除步骤" :disabled="busy" @click="removeStepRow(r,si)">✕</button>
                </span>
              </div>
            </div>
          </div>
          <div v-if="api" class="zt-field">
            <span>附件</span>
            <div class="zt-dropzone" @click="triggerStepUpload(r)" @dragover.prevent @drop.prevent="onStepDrop(r,$event)">
              <strong>选择文件</strong>
              <small>可点击添加、拖拽上传或 Ctrl/Cmd+V 粘贴截图（支持直接预览和复制）</small>
            </div>
            <div v-if="r.attachments?.length" class="cr-step-files">
              <div v-for="f in r.attachments" :key="f.id" class="cr-step-file">
                <case-file-image v-if="isImageFile(f)" :file="f" :token="token" :show-copy="true" />
                <button type="button" class="cr-link" :title="'预览 '+f.filename" @click="viewAttachment(f.id)">{{f.filename}}</button>
                <el-button link type="danger" size="small" :disabled="busy" @click="removeStepAttachment(r,f.id)">移除</el-button>
              </div>
            </div>
          </div>
        </div>
        <div v-if="!locked" class="zt-case-foot">
          <el-input v-model.trim="r.exclusion" @keydown.enter="$enter($event, () => !batching && refresh(false))" clearable :disabled="busy" size="small" placeholder="排除本项时填写理由（选填）"
            @focus="editingExclusion={row:r,excluded:!!r.exclusion}" @blur="editingExclusion=null" @input="r.selected=false;markChanged(r)"/>
          <div class="cr-bar">
            <div class="cr-tools">
              <el-button v-if="!r._regressionPick && !r._requiredId" size="small" type="primary" plain @click="openEditor(r)" :disabled="busy">弹窗细化</el-button>
              <el-button v-if="isManual(r)" size="small" type="danger" plain @click="removeManual(r)" :disabled="busy">{{r.id.startsWith('new-')?'取消补录':'删除补录'}}</el-button>
              <el-button v-if="!r.id.startsWith('new-')" size="small" @click="add(r)" :disabled="busy">拆分出一项</el-button>
            </div>
            <el-select-v2 v-if="!r.regression && !r._regressionPick && !r._requiredId" placeholder="合并至其他测试点" aria-label="合并至其他测试点" filterable :model-value="null"
              :disabled="busy" size="small" style="width:180px" :options="mergeOptions.filter(t=>t.value!==r.id)"
              @change="v=>merge(r,v)"/>
          </div>
        </div>
        </template>
      </details>
    </article>
    <el-pagination v-if="pageCount>1" class="cr-pages" small layout="prev, pager, next" :pager-count="5"
      :page-size="pageSize" :current-page="page" :total="visible.length" @update:current-page="turnPage"/>
    <div class="cr-end" v-if="!locked">
      <template v-if="batching">
        <div class="cr-bar">
          <label><input type="checkbox" aria-label="全选本组" :checked="allMarked" :indeterminate="targets.length>0 && !allMarked"
            :disabled="busy || !visible.length" @change="marked=$event.target.checked?visible.map(r=>r.id):[]">全选本组 · {{active}}（{{pageCount>1?'全部页 · ':''}}{{targets.length}}/{{visible.length}}）</label>
          <el-button link type="primary" size="small" @click="toggleBatch(false)">退出批量</el-button>
        </div>
        <div class="cr-tools">
          <el-button size="small" type="primary" :disabled="busy || !targets.length" @click="applyBatch('勾选')">批量勾选</el-button>
          <el-button size="small" :disabled="busy || !targets.length" @click="applyBatch('取消勾选')">取消勾选</el-button>
          <el-dropdown trigger="click" :disabled="busy || !targets.length" @command="applyBatch">
            <el-button size="small" :disabled="busy || !targets.length">批量设置 ▾</el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item v-for="a in actions" :key="a" :command="a">设为{{a}}</el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
          <el-button size="small" :disabled="busy || !targets.some(r=>!r.exclusion)" @click="applyBatch('忽略')">批量忽略</el-button>
          <el-button v-if="targets.some(r=>r.exclusion)" size="small" :disabled="busy" @click="applyBatch('恢复')">批量恢复</el-button>
        </div>
      </template>
      <template v-else>
        <small v-if="review.blockers.length" class="cr-reason">{{review.blockers[0].row?rowName(review.blockers[0].row)+' · ':''}}{{review.blockers[0].text}}
          <button type="button" class="cr-link" v-if="review.blockers[0].pending || review.blockers[0].row || review.blockers[0].required || review.blockers[0].recovery" @click="locate(review.blockers[0])">定位 →</button>
        </small>
        <small v-else-if="assessment">当前范围 {{retained}} 项，已勾选 {{selection.length}} 项。提交包括筛选外的已勾选项。</small>
        <small v-else>已勾选 {{selection.length}} / {{rows.length}} 个测试点，只提交已勾选项。忽略项归入「已排除」，提交前可恢复。</small>
        <div class="cr-bar">
          <div class="cr-tools">
            <el-button size="small" :disabled="busy" @click="toggleBatch(true)">批量操作</el-button>
            <el-button size="small" @click="refresh(false)" :disabled="busy">保存并重新匹配</el-button>
          </div>
          <el-popover :visible="helpOpen && !!review.blockers.length" placement="top-end" :persistent="false"
            width="min(360px, 90vw)" popper-class="cr-popover">
            <template #reference>
              <span class="cr-submit" @mouseenter="showHelp" @mouseleave="leaveHelp" @focus="showHelp" @blur="leaveHelp" @keydown.esc="closeHelp" :tabindex="review.blockers.length?0:null" @click="review.blockers.length && showHelp()">
                <el-button type="primary" size="small" :disabled="!!review.blockers.length" @click="$emit('submit',card)">确认测试范围并生成用例（{{selection.length}}）</el-button>
              </span>
            </template>
            <div class="cr-explanation" @mouseenter="showHelp" @mouseleave="leaveHelp" @focusin="showHelp" @focusout="leaveHelp" @keydown.esc="closeHelp">
              <strong>暂时无法确认测试点</strong>
              <template v-for="(group,i) in [review.blockers,review.skipped]" :key="i">
                <div v-if="i && group.length" class="cr-other">另有 {{group.length}} 项未勾选{{required?'，请核对必测要求':'，不影响其他测试点提交'}}</div>
                <template v-for="issue in group" :key="issue.row?.id || issue.text">
                  <button type="button" v-if="issue.row || issue.pending || issue.required || issue.recovery" @click="locate(issue)">
                    <template v-if="issue.row"><b>{{rowName(issue.row)}}</b> {{issue.row.point?.slice(0,36)}}<br></template>
                    {{issue.text}} <span>定位 →</span>
                  </button>
                  <p v-else>{{issue.text}}</p>
                </template>
              </template>
            </div>
          </el-popover>
        </div>
      </template>
    </div>
    </template>
    </case-step>
    <input ref="stepFileInput" type="file" multiple style="display:none" @change="onStepFilePicked" />
    <el-dialog :model-value="!!editorRow" @update:model-value="v=>!v && closeEditor()" :title="editorRow ? '细化测试点 · '+rowName(editorRow) : ''" width="min(860px, 95vw)" class="cr-editor-dialog" append-to-body>
      <div v-if="editorRow" class="zt-case-form zt-case-modal">
        <div class="cr-bar" v-if="api && card.job_id">
          <small class="cr-meta">补充的细化要点将作为第 6 步生成用例草稿的直接约束。</small>
          <el-button type="primary" plain size="small" :loading="elaboratingId===editorRow.id" :disabled="busy || (!!elaboratingId && elaboratingId!==editorRow.id)" @click="elaboratePoint(editorRow)">✨ AI 自动细化</el-button>
        </div>
        <div class="zt-case-grid">
          <label class="zt-field"><span class="zt-req">测试点描述</span>
            <el-input v-model="editorRow.point" type="textarea" :autosize="{minRows:2,maxRows:4}" :disabled="busy" placeholder="输入清晰的操作场景与验证目标" @input="edit(editorRow)" />
          </label>
          <label class="zt-field"><span>业务对象</span>
            <el-input v-model="editorRow.business_object" :disabled="busy" placeholder="例如：停车场配置 / 订单退款" @input="edit(editorRow)" />
          </label>
        </div>
        <label class="zt-field"><span>前置条件</span>
          <el-input v-model="editorRow.precondition" type="textarea" :autosize="{minRows:2,maxRows:5}" :disabled="busy" placeholder="执行本测试点前需满足的系统状态、账号权限或测试数据" @input="edit(editorRow)" />
        </label>
        <div class="zt-field">
          <div class="zt-field-head">
            <span>操作步骤与预期</span>
            <small class="cr-meta">支持逐行增删步骤，在步骤框内可直接 Ctrl/Cmd+V 粘贴截图</small>
          </div>
          <div class="zt-steps-table">
            <div class="zt-steps-head"><span>#</span><span>步骤</span><span>预期</span><span>操作</span></div>
            <div v-for="(st,si) in stepRowsOf(editorRow)" :key="si" class="zt-steps-row">
              <span class="zt-step-no">{{si+1}}</span>
              <el-input v-model="st.step" type="textarea" :autosize="{minRows:2,maxRows:6}" :disabled="busy" :placeholder="'步骤 '+(si+1)" @input="syncStepRows(editorRow)" @paste="onStepPaste(editorRow,$event)" />
              <el-input v-model="st.expected" type="textarea" :autosize="{minRows:2,maxRows:6}" :disabled="busy" placeholder="预期结果" @input="syncStepRows(editorRow)" />
              <span class="zt-step-ops">
                <button type="button" class="zt-step-btn" title="新增同级步骤" aria-label="新增步骤" :disabled="busy" @click="addStepRow(editorRow,si)">＋</button>
                <button type="button" class="zt-step-btn danger" title="删除此步骤" aria-label="删除步骤" :disabled="busy" @click="removeStepRow(editorRow,si)">✕</button>
              </span>
            </div>
          </div>
        </div>
        <div v-if="api" class="zt-field">
          <span>附件 <small class="cr-meta">（已关联 {{(editorRow.attachments||[]).length}} 个）</small></span>
          <div class="zt-dropzone" @click="triggerStepUpload(editorRow)" @dragover.prevent @drop.prevent="onStepDrop(editorRow,$event)">
            <strong>{{uploadingStepFile ? '正在上传…' : '选择文件'}}</strong>
            <small>可点击添加、拖拽上传或 Ctrl/Cmd+V 粘贴截图，图片支持直接预览和复制</small>
          </div>
          <div v-if="editorRow.attachments?.length" class="cr-step-files">
            <div v-for="f in editorRow.attachments" :key="f.id" class="cr-step-file">
              <case-file-image v-if="isImageFile(f)" :file="f" :token="token" :show-copy="true" />
              <button type="button" class="cr-link" :title="'预览 '+f.filename" @click="viewAttachment(f.id)">{{f.filename}}</button>
              <el-button link type="danger" size="small" :disabled="busy" @click="removeStepAttachment(editorRow,f.id)">移除</el-button>
            </div>
          </div>
        </div>
        <div class="zt-case-grid">
          <label class="zt-field"><span>澄清结果及依据</span>
            <el-input v-model="editorRow.clarification" type="textarea" :autosize="{minRows:2,maxRows:4}" :disabled="busy" placeholder="有待确认或规则冲突时填写依据" @input="edit(editorRow)" />
          </label>
          <label class="zt-field"><span>排除理由（选填）</span>
            <el-input v-model.trim="editorRow.exclusion" clearable :disabled="busy" placeholder="排除本项时填写理由" @input="editorRow.selected=false;markChanged(editorRow)" />
          </label>
        </div>
      </div>
      <template #footer>
        <div class="cr-bar">
          <div class="cr-tools">
            <el-button v-if="editorRow && isManual(editorRow)" type="danger" plain size="small" :disabled="busy" @click="removeManual(editorRow)">{{editorRow.id.startsWith('new-')?'取消补录':'删除补录'}}</el-button>
            <el-button v-if="editorRow && !editorRow.id.startsWith('new-')" size="small" :disabled="busy" @click="add(editorRow);closeEditor()">拆分出一项</el-button>
          </div>
          <el-button type="primary" @click="closeEditor">保存并返回</el-button>
        </div>
      </template>
    </el-dialog>
  </section>`
};


// A rule pinned here is a candidate. The tester still chooses which point cites it.
window.ScopeRules = {
  props: ['card','api','libraryId','project'],
  setup(props) {
    const {ref,computed,watch} = Vue;
    const query=ref(''), hits=ref([]), error=ref(''), loading=ref(false), searched=ref(false);
    const scope=computed(()=>({library_id:props.libraryId, project:props.project,
      product:props.card.hierarchy?.product||'', version:props.card.meta?.version||''}));
    const pinned=ref([]);
    let request=0;
    watch(scope,()=>{
      request++;
      pinned.value=[]; hits.value=[]; props.card._shortlist=[];
      error.value=''; searched.value=false; loading.value=false;
    });
    function toggle(item) {
      if (pinned.value.some(s=>s.id===item.id)) pinned.value=pinned.value.filter(s=>s.id!==item.id);
      else if (item.allow_ai && pinned.value.length<3) pinned.value.push(item);
      props.card._shortlist=pinned.value.map(s=>s.id);
    }
    async function search(){
      if(!query.value.trim() || loading.value) return;
      const id=++request;
      loading.value=true; hits.value=[]; error.value=''; searched.value=false;
      try {
        const data=await props.api('/api/enterprise/search',{method:'POST',json:{...scope.value, query:query.value.trim(),limit:6}});
        if(id===request) { hits.value=data.items; searched.value=true; }
      } catch(e) {
        if(id===request) error.value=e.message || '查找失败，请重试';
      } finally { if(id===request) loading.value=false; }
    }
    return {query,hits,error,loading,searched,pinned,scope,search,toggle};
  },
  template:`
    <details class="cr-detail cr-rule-search">
      <summary>查找产品规则 · 已选 {{pinned.length}} / 3</summary>
      <div class="cr-meta">{{[scope.product,scope.project==='*'?'标准通用':scope.project,scope.version].filter(Boolean).join(' / ') || '通用资料'}} · 先加入候选，再在矩阵中按测试点引用。修改范围后请重新选择。</div>
      <el-input size="small" v-model="query" maxlength="500" placeholder="输入业务词或规则编号" @keydown.enter="$enter($event, search)">
        <template #append><el-button :loading="loading" @click="search">查规则</el-button></template>
      </el-input>
      <div v-for="s in pinned" :key="s.id" class="cr-meta">{{s.title}} · {{s.location}}
        <el-button size="small" type="primary" link @click="toggle(s)">移除</el-button>
      </div>
      <div class="cr-warning" v-if="error">{{error}}</div>
      <div v-if="searched && !hits.length" class="cr-meta">当前范围暂无相关产品规则</div>
      <div v-for="s in hits" :key="s.id" class="cr-option">
        <a :href="s.url" target="_blank" rel="noopener noreferrer">{{s.title}} ↗</a>
        <div class="cr-meta">{{s.location}} · {{s.project || '通用'}} · {{s.version || '不限版本'}} · R{{s.revision}}</div>
        <div class="cr-excerpt">{{s.text}}</div>
        <span class="cr-meta" v-if="!s.allow_ai">仅供人工参考</span>
        <span class="cr-hint" v-else-if="pinned.some(p=>p.id===s.id)">已加入候选</span>
        <el-button v-else size="small" type="primary" link :disabled="pinned.length>=3" @click="toggle(s)">加入候选</el-button>
      </div>
    </details>`
};

// Standalone fixture: never insert sample IDs into a conversation or job.
window.matrixExample = (() => {
  const rules = {
    R1:'次卡须在有效期内且剩余次数大于零，才可转赠好友。',
    R2:'转赠成功后，原持有人失去核销权限，好友继承剩余次数和到期日。',
    R3:'每张次卡只能成功转赠一次。',
    R4:'需求未说明接收方账号被冻结时如何处理。'
  };
  function point(id,rule_id,dimension,action,precondition,operation,expected,extra={}) {
    const candidate=extra.title && {
      id:'DEMO-'+id, title:extra.title, revision:1, module_path:'会员卡 / 次卡转赠',
      action, reason:extra.gap || '操作条件和预期一致', precondition,
      steps:[{step:operation,expected:extra.previous || expected}]
    };
    return {id,rule_id,dimension,action,source:rules[rule_id] || '本期仅涉及次卡',
      business_object:'次卡',precondition,operation,expected,point:operation+'，'+expected,
      selected:action!=='待确认' && !extra.exclusion,unclear:action==='待确认',
      candidates:candidate?[candidate]:[],case_ids:candidate?[candidate.id]:[],
      gap:extra.gap,exclusion:extra.exclusion};
  }
  return {example:true,_submitted:true,items:[
    point('T01','R1','正常流程','复用','甲持有有效次卡，剩余 3 次，尚未转赠','甲将次卡转赠给好友乙','乙的卡包中出现该卡',{title:'好友接收有效次卡'}),
    point('T02','R2','核销权限','复用','乙已收到甲转赠的次卡','甲出示转赠前保存的核销码','系统拒绝核销，乙的剩余次数不变',{title:'转赠后旧核销码失效'}),
    point('T03','R2','权益继承','补充','转赠前剩余 3 次，到期日为 2027-06-30','乙打开收到的次卡详情','剩余 3 次，到期日仍为 2027-06-30',{title:'接收后核对次数',previous:'剩余 3 次',gap:'原用例只校验次数，需增加到期日不变的断言。'}),
    point('T04','R1','次数边界','新增','卡未过期且尚未转赠','甲尝试转赠剩余 0 次的卡','系统拒绝转赠，卡仍归甲所有'),
    point('T05','R3','重复转赠','新增','乙已收到甲转赠的卡','乙尝试将同一张卡转赠给丙','转赠被拒绝，卡仍归乙所有'),
    point('T06','R3','并发请求','新增','同一张卡符合转赠条件','甲同时向乙和丙提交转赠','只成功一次，只有一人获得该卡'),
    point('T07','R4','异常处理','待确认','乙的账号已冻结','甲向被冻结的乙转赠次卡','需确认是立即拒绝还是等待解冻后领取'),
    point('T08',null,'范围外','已排除','甲持有储值卡','甲尝试转赠储值卡','按储值卡独立规则验证',{exclusion:'储值卡不属于本次次卡需求，不计入覆盖率。'})
  ]};
})();

window.MaterialList = {
  props:['api','card'],
  setup(props) {
    const extra=Vue.ref([]), loading=Vue.ref(false);
    const rows=Vue.computed(()=>[...props.card.materials.items,...extra.value]);
    async function more() {
      if (loading.value) return;
      loading.value=true;
      const card=props.card;
      try {
        const page=1+Math.ceil(rows.value.length/card.materials.items.length);
        const data=await props.api('/api/jobs/'+encodeURIComponent(card.job_id)+'/materials?page='+page);
        if (card===props.card) extra.value.push(...data.items);
      } finally { loading.value=false; }
    }
    Vue.watch(()=>props.card,()=>{extra.value=[]});
    return {rows,more,loading,labels:{complete:'已读取',recovered:'已补取',missing:'未读取',partial:'未读全'}};
  },
  template:`
    <details class="design-references material-list" :open="!!(card.materials.blocked || card.materials.stale)">
      <summary>资料读取清单 · {{card.materials.total}} 份<span v-if="card.materials.recovered"> · 已补取 {{card.materials.recovered}} 份</span>
        <span v-if="card.materials.blocked"> · 未读全 {{card.materials.blocked}} 份</span>
      </summary>
      <div v-if="card.materials.stale" role="alert">资料版本已变化，请重新读取并确认范围。</div>
      <ul><li v-for="item in rows" :key="item.id">
        <b>{{item.title}}</b> · {{labels[item.status]}} · {{item.read_range}} · 修订 {{item.version.slice(0,8)}}
        <div v-if="item.missing" class="decision-needed">未读 {{item.missing}}。{{item.reason}}。{{item.action}}。</div>
      </li></ul>
      <el-button v-if="rows.length<card.materials.total && !card.materials.stale" size="small" :loading="loading" @click="more">加载更多资料</el-button>
      <small>此处记录原文读取范围。长文首轮按目录和节选分析，各段处理进度请查看测试点。追问可写明文件名及页码、行号或字符位置。旧版 Word 补读只核对正文，内嵌图片请另核原图。</small>
    </details>`
};

window.TaskUsage = {
  props:['api','jobId'],
  setup(props) {
    const open=Vue.ref(false), usage=Vue.ref(null), report=Vue.ref(null), pending=Vue.ref(false);
    const money=x=>x==null?'暂无计价':'¥'+x.toFixed(6);
    const pct=x=>(x*100).toFixed(1)+'%';
    const labels={'kasiqa.analyze':'首轮分析','kasiqa.coverage':'提取测试点','kasiqa.generate':'草稿生成',
      'kasiqa.review':'自检','kasiqa.chat':'追问'};
    async function load(groups=false) {
      if (pending.value) return;
      open.value=true;
      pending.value=true;
      try {
        if (groups) report.value=await props.api('/api/task-usage/observation');
        else usage.value=await props.api('/api/jobs/'+encodeURIComponent(props.jobId)+'/usage');
      } finally { pending.value=false; }
    }
    return {usage,report,pending,open,load,labels,money,pct};
  },
  template:`
    <el-button size="small" @click="load()">任务用量</el-button>
    <el-dialog append-to-body v-model="open" title="任务用量" width="min(620px,94vw)" class="task-usage">
      <div v-if="usage">
        <b>已调用 {{usage.calls}} 次 · 已计价 {{money(usage.cost)}}</b>
        <p>失败 {{usage.errors}} 次 · 重试 {{usage.retries}} 次 · 路由回退 {{usage.fallbacks}} 次 · 超限未发送 {{usage.blocked}} 次</p>
        <div>已知输入 {{usage.input_tokens}} · 已知输出 {{usage.output_tokens}} · 估算输入 {{usage.estimated_input??'暂无'}} Token</div>
        <div>用量未知 {{usage.unknown_usage}} 次 · 未定价 {{usage.unpriced}} 次</div>
        <p v-if="usage.models.length">{{usage.models.join('、')}}</p>
        <div v-for="(stage,key) in usage.stages" :key="key" class="usage-row">
          <b>{{labels[key]||key}}</b> · {{stage.calls}} 次 · {{money(stage.cost)}}
          <div>已知输入 / 输出 {{stage.input_tokens}} / {{stage.output_tokens}} · 未知 {{stage.unknown_usage}} 次 · 重试 {{stage.retries}} 次</div>
        </div>
        <p class="muted">累计用量仅供观察。估算不计入实耗，未知用量和未定价请求不能按零费用处理。</p>
      </div>
      <div v-if="report">
        <b>近 {{report.days}} 天首次调用的个人任务</b>
        <p>按任务类型、资料份数和模型分组，依次显示 P50 / P95 / 最大值。用量不全的任务不计入分位数，费用仅统计已完整计价的任务。</p>
        <div v-if="!report.groups.length">暂无已调用的任务。</div>
        <div v-for="g in report.groups" class="usage-row">
          <b>{{g.task_type}} · {{g.document_count||'未知'}} 份 · {{g.models.join('、')}}</b>
          <div>{{g.tasks}} 个任务 · 用量未知 {{g.unknown_tasks}} 个 · 未定价 {{g.unpriced_tasks}} 个</div>
          <div>{{g.calls}} 次调用 · 失败率 {{pct(g.error_rate)}} · 重试占比 {{pct(g.retry_rate)}}</div>
          <div>Token　{{g.tokens_p50??'—'}} / {{g.tokens_p95??'—'}} / {{g.tokens_max??'—'}}</div>
          <div>费用　{{money(g.cost_p50)}} / {{money(g.cost_p95)}} / {{money(g.cost_max)}}</div>
        </div>
      </div>
      <div v-if="pending" role="status">正在读取用量…</div>
      <template #footer>
        <el-button :disabled="pending" @click="load(true)">近日统计</el-button>
        <el-button :disabled="pending" @click="load()">刷新用量</el-button>
        <el-button type="primary" @click="open=false">关闭</el-button>
      </template>
    </el-dialog>`
};
