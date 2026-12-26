// The draft belongs to one stable step. Preview always resolves on the server.
window.CaseExpectations = (() => {
  const blank = () => ({customer:'', project:'', environment:''});
  const distinct = values => [...new Set(values.filter(Boolean))];
  const owner = project => project?.includes('/') ? project.split('/')[0].trim() : '';
  const ScopeFields = {
    props: ['value','options','prefix'],
    methods: {
      setCustomer(name) {
        this.value.customer = name || '';
        if (owner(this.value.project) && name !== owner(this.value.project)) this.value.project = '';
      },
      setProject(project) {
        this.value.project = project || '';
        if (owner(project)) this.value.customer = owner(project);
      }
    },
    template: `
      <div class="expectation-scope">
        <label>客户
          <el-select :model-value="value.customer" @change="setCustomer" clearable filterable allow-create default-first-option
                     :aria-label="prefix+'客户'" placeholder="不限客户">
            <el-option v-for="name in options.customers" :key="name" :value="name" :label="name"/>
          </el-select>
        </label>
        <label>项目
          <el-select :model-value="value.project" @change="setProject" clearable filterable allow-create default-first-option
                     :aria-label="prefix+'项目'" placeholder="不限项目">
            <el-option v-for="name in options.projects" :key="name" :value="name" :label="name"/>
          </el-select>
        </label>
        <label>环境
          <el-select v-model="value.environment" clearable filterable allow-create default-first-option
                     :aria-label="prefix+'环境'" placeholder="不限环境">
            <el-option v-for="name in options.environments" :key="name" :value="name" :label="name"/>
          </el-select>
        </label>
      </div>`
  };
  return {
    components:{ScopeFields},
    props:['item','catalog','filters','api'],
    data() {
      return {open:false, step:null, number:'', rules:[], context:blank(), result:null, error:'', pending:false, requestId:0};
    },
    computed:{
      options() {
        const all = this.item.steps.flatMap(s => s.expected_overrides || []);
        const projects = distinct([...(this.item.projects||[]), ...all.map(r=>r.project), ...this.catalog.projects])
          .filter(p => !['*','?','标准通用'].includes(p));
        return {
          projects,
          customers:distinct([...projects.map(owner), ...all.map(r=>r.customer), ...this.catalog.customers]),
          environments:distinct([...(this.item.environments||[]), ...all.map(r=>r.environment), ...(this.catalog.environments||[])]),
        };
      }
    },
    watch:{
      item(){ this.open=false; },
      context:{deep:true,handler(){ this.resetResult(); }},
      open(show){ if (!show) this.resetResult(); }
    },
    methods:{
      resetResult(){
        this.requestId++;
        this.result=null;
        this.error='';
        this.pending=false;
      },
      edit(step, number){
        this.step=step;
        this.number=number;
        this.rules=step.expected_overrides.map(r=>({...r}));
        if(!this.rules.length) this.add();
        this.open=true;
      },
      add(){
        this.rules.push({...blank(),expected:''});
        this.$nextTick(()=>this.$refs.entries?.lastElementChild?.scrollIntoView({block:'nearest'}));
      },
      apply(){
        const rules=this.rules.map(rule=>Object.fromEntries(
          ['customer','project','environment','expected'].map(k=>[k,(rule[k]||'').trim()])));
        const seen=new Set();
        for (const [i,r] of rules.entries()) {
          const warn=message=>ElementPlus.ElMessage.warning('规则 '+(i+1)+' '+message);
          if (!r.customer && !r.project && !r.environment) return warn('请至少指定客户、项目或环境');
          if (!r.expected) return warn('请填写定制预期');
          if ([r.customer,r.project,r.environment].some(v=>v.length>96)) return warn('客户、项目和环境分别最多 96 字');
          const project = r.customer && r.project && !owner(r.project) ? r.customer+'/'+r.project : r.project;
          const key=JSON.stringify([r.customer,project,r.environment]);
          if (seen.has(key)) return warn('与前面的适用范围重复');
          seen.add(key);
        }
        this.step.expected_overrides=rules;
        this.open=false;
      },
      showPreview(){
        this.step=null;
        this.resetResult();
        const project = ['*','?'].includes(this.filters.project) ? '' : this.filters.project;
        this.context = {customer:owner(project)||this.filters.customer||'', project:project||'', environment:this.filters.environment||''};
        this.open=true;
      },
      async preview(){
        this.resetResult();
        const id=this.requestId;
        this.pending=true;
        try {
          const {steps,projects,environments}=this.item;
          const result=await this.api('/api/cases/preview-expectations',{
            method:'POST',quiet:true,json:{...this.context,steps,projects,environments}
          });
          if(this.requestId===id) this.result=result;
        } catch(e) {
          if(this.requestId===id) this.error=e.message;
        } finally {
          if(this.requestId===id) this.pending=false;
        }
      }
    },
    template:`
      <el-button link type="primary" @click="showPreview">预览生效预期</el-button>
      <el-dialog class="expectation-modal" :title="step ? '步骤 '+number+' · 定制预期' : '预览生效预期'"
                 v-model="open" append-to-body destroy-on-close width="min(94vw, 720px)" top="8vh" :close-on-click-modal="false">
        <template v-if="step">
          <div class="expectation-standard">
            <div>{{step.step || '尚未填写操作步骤'}}</div>
            <b>标准预期</b> {{step.expected || '未填写'}}
          </div>
          <p class="expectation-help">每条规则至少指定一项。优先匹配项目，其次客户，最后仅环境。同一范围优先匹配指定环境，未命中时沿用标准预期。</p>
          <div ref="entries" class="expectation-list">
            <section v-for="(r,i) in rules" :key="i">
              <header><strong>规则 {{i+1}}</strong><el-button link type="danger" @click="rules.splice(i,1)">删除规则</el-button></header>
              <scope-fields :value="r" :options="options" prefix="规则"/>
              <el-input v-model="r.expected" type="textarea" aria-label="定制预期内容" :autosize="{minRows:2,maxRows:5}"
                        maxlength="4000" placeholder="填写该范围下的预期结果"/>
            </section>
          </div>
          <el-button plain type="primary" :disabled="rules.length>=64" @click="add">添加规则</el-button>
        </template>
        <template v-else>
          <span>选择测试计划的适用范围，核对每一步的实际预期。预览包含尚未保存的修改。</span>
          <scope-fields :value="context" :options="options" prefix="预览"/>
          <el-alert v-if="error" type="error" :title="error" :closable="false"/>
          <el-alert v-else-if="result?.applicable===false" type="warning" title="此用例不适用于所选范围，请调整项目或环境。" :closable="false"/>
          <div v-else-if="result" class="expectation-list">
            <section v-for="(s,i) in result.steps" :key="s.step_id || i">
              <header><strong>{{i+1}}. {{s.step}}</strong>
                <el-tag :type="s.matched_override?'success':'info'">{{s.matched_override?'定制预期':'标准预期'}}</el-tag>
              </header>
              <div v-if="s.matched_override" class="expectation-help">
                标准预期 {{s.standard_expected || '未填写'}}<br>
                命中规则 {{[s.matched_override.project || s.matched_override.customer, s.matched_override.environment].filter(Boolean).join(' · ')}}
              </div>
              <div class="expectation-result">{{s.expected || '未填写'}}</div>
            </section>
          </div>
        </template>
        <template #footer>
          <template v-if="step">
            <span class="expectation-note">应用后仍需保存用例</span>
            <el-button @click="open=false">取消</el-button><el-button type="primary" @click="apply">应用到步骤</el-button>
          </template>
          <template v-else>
            <el-button @click="open=false">关闭预览</el-button><el-button type="primary" :loading="pending" @click="preview">查看结果</el-button>
          </template>
        </template>
      </el-dialog>`
  };
})();
