/* Shared team statements. Selection for product Q&A and preflight always runs on the server. */
window.BusinessRules = {
  props: ['api','libraryId','initialProduct','initialModule'],
  setup(props) {
    const {ref,computed,onMounted}=Vue;
    const base='/api/business-rules', data=ref({catalog:{},items:[]}), loading=ref(false), saving=ref(false);
    const error=ref(''), notice=ref(''), filter=ref(''), status=ref(''), product=ref(props.initialProduct || '');
    const selected=ref(null), mode=ref(''), open=ref(false), form=ref({}), results=ref(null);
    const names={create:'新建规则',revise:'修订规则',approve:'批准设计',deploy:'登记上线',retire:'停用规则',history:'版本历史',check:'核对适用规则'};
    const submitNames={create:'保存草稿',revise:'保存草稿',approve:'确认批准',deploy:'确认上线',retire:'确认停用',check:'核对范围'};
    const products=computed(()=>Object.keys(data.value.catalog));
    const modules=computed(()=>data.value.catalog[form.value.product] || []);
    const draftMode=computed(()=>['create','revise'].includes(mode.value));
    const details=r=>r.draft || r.approved || r.last;
    const scope=r=>[r.product,r.module,r.project || '标准通用',r.version,r.environment].filter(Boolean).join(' · ');
    const stamp=at=>new Date(at.endsWith('Z') || /[+-]\d\d:\d\d$/.test(at)?at:at+'Z').toLocaleString('zh-CN');
    const rows=computed(()=>data.value.items.filter(r=>{
      if(product.value && product.value!==r.product) return false;
      if(status.value==='retired' ? (r.draft||r.approved) : status.value && !r[status.value]) return false;
      const key=filter.value.trim().toLowerCase();
      return !key || [r.code,scope(r),...[r.draft,r.approved,r.deployed,r.last].filter(Boolean)
        .flatMap(v=>[v.title,v.content,v.source,v.owner])].join(' ').toLowerCase().includes(key);
    }));
    async function load(){
      loading.value=true;error.value='';
      try{
        data.value=await props.api(base+'?library_id='+props.libraryId);
        if(!products.value.includes(product.value))product.value='';
      }catch(e){error.value=e.message;data.value={items:[],catalog:{}};}
      finally{loading.value=false;}
    }
    async function show(action,row=null){
      mode.value=action;selected.value=row;notice.value='';results.value=null;
      const v=row && details(row);
      form.value={product:row?.product||product.value,module:row?.module||(!row&&product.value===props.initialProduct&&data.value.catalog[product.value]?.includes(props.initialModule)?props.initialModule:''),
        version:row?.version||'',environment:row?.environment||'',project:row?.project||'',code:row?.code||'',
        title:v?.title||'',source:v?.source||'',owner:v?.owner||'',content:v?.content||'',
        allow_ai:false,allow_product:false,evidence:'',stage:'deployed'};
      open.value=true;
      if(action==='history'){
        saving.value=true;
        try{results.value=(await props.api(base+'/'+row.id+'/history?library_id='+props.libraryId)).items;}
        catch(e){notice.value=e.message;}finally{saving.value=false;}
      }
    }
    async function submit(){
      if(saving.value)return;
      const f=form.value, action=mode.value, row=selected.value;
      const {title,owner,source,content,product:p,module,project,version,environment,stage,code}=f;
      const scope={product:p,module,project:project.trim(),version:version.trim(),environment:environment.trim()};
      if((action==='create'||action==='check')&&!p){notice.value='请选择产品';return;}
      if(action==='create'&&!/^[a-z0-9][a-z0-9_.-]{0,47}$/i.test(code.trim())){
        notice.value='编号以字母或数字开头，可含点、下划线和短横线';return;
      }
      if(draftMode.value&&[title,owner,source,content].some(x=>!x.trim())){notice.value='请填全名称、责任人、规则内容和依据';return;}
      if(['deploy','retire'].includes(action)&&!f.evidence.trim()){notice.value='请填写'+(action==='deploy'?'上线凭据':'停用原因');return;}
      saving.value=true;notice.value='';
      try{
        const json={library_id:props.libraryId};
        if(action==='check'){
          const params=new URLSearchParams({...json,...scope,stage});
          results.value=(await props.api(base+'/resolve?'+params)).items;
          return;
        }
        if(action==='create')Object.assign(json,scope,{code});
        else Object.assign(json,{action,revision:row.revision});
        if(draftMode.value)Object.assign(json,{title,owner,content,source});
        else if(action==='approve')Object.assign(json,{allow_ai:f.allow_ai,allow_product:f.allow_product});
        else json.evidence=f.evidence;
        await props.api(base+(row?'/'+row.id:''),{method:'POST',json});
        open.value=false;
        status.value='';filter.value='';
        if(action==='create')product.value=p;
        await load();
      }catch(e){notice.value=e.message;}finally{saving.value=false;}
    }
    onMounted(load);
    return {data,rows,error,loading,saving,filter,status,product,products,modules,mode,open,selected,notice,form,
      draftMode,results,names,submitNames,details,scope,stamp,load,show,submit};
  },
  template:`
    <section class="br-view" aria-label="业务规则">
      <header class="br-line">
        <div><h1>业务规则</h1><p>按产品维护标准和客户差异，分别记录已批准的设计和实际部署。</p></div>
        <div class="br-actions">
          <el-button :disabled="loading" @click="show('check')">核对适用规则</el-button>
          <el-button v-if="data.can_create" type="primary" @click="show('create')">新建规则</el-button>
        </div>
      </header>
      <div class="br-find">
        <el-input v-model="filter" clearable placeholder="搜索编号、名称、客户、内容或责任人" aria-label="搜索规则"/>
        <el-select v-model="product" clearable filterable placeholder="全部产品" aria-label="规则产品筛选">
          <el-option v-for="p in products" :key="p" :value="p" :label="p"/>
        </el-select>
        <el-select v-model="status" clearable placeholder="全部状态" aria-label="规则状态">
          <el-option v-for="(name,key) in {draft:'有草稿',approved:'设计已批准',deployed:'已有上线记录',retired:'已停用'}" :key="key" :label="name" :value="key"/>
        </el-select>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
      <div v-if="error" role="alert">{{error}}</div>
      <div v-else-if="!loading&&!rows.length" class="br-blank">
        <strong>{{data.items.length?'没有符合条件的规则':'暂无业务规则'}}</strong>
        <p v-if="data.items.length">可以清空搜索词或选择其他产品。</p>
        <p v-else-if="data.can_create">先录入一条标准规则。客户有例外时，用同一编号再建一条，指定客户项目。</p>
        <p v-else>管理员批准设计后，您可以在这里核对规则和版本历史。</p>
      </div>
      <article v-for="r in rows" :key="r.id" class="br-row">
        <div class="br-line">
          <h3><small>{{r.code}}</small> {{details(r).title}}</h3>
          <div class="br-tags">
            <el-tag size="small" v-if="r.draft" type="warning">草稿 R{{r.draft.number}}</el-tag>
            <el-tag size="small" v-if="r.approved">设计 R{{r.approved.number}}</el-tag>
            <el-tag size="small" v-if="r.deployed" type="success">已上线 R{{r.deployed.number}}</el-tag>
            <el-tag size="small" type="info" v-if="!r.draft&&!r.approved">已停用</el-tag>
          </div>
        </div>
        <p>{{scope(r)}}</p>
        <div class="br-body">{{details(r).content}}</div>
        <p>依据 · {{details(r).source}}　责任人 · {{details(r).owner}}</p>
        <div v-if="r.draft && r.approved" class="br-alt">已批准设计 R{{r.approved.number}} · {{r.approved.content}}</div>
        <div v-if="r.deployed && r.deployed.number!==r.approved.number" class="br-alt">当前上线 R{{r.deployed.number}} · {{r.deployed.content}}</div>
        <div class="br-actions">
          <el-button link type="primary" @click="show('history',r)">版本历史</el-button>
          <el-button v-if="r.can_edit" link type="primary" @click="show('revise',r)">修订规则</el-button>
          <template v-if="data.can_approve">
            <el-button link type="primary" v-if="r.draft" @click="show('approve',r)">批准设计</el-button>
            <el-button link type="primary" v-if="r.approved && r.approved.number!==r.deployed?.number" @click="show('deploy',r)">登记上线</el-button>
            <el-button link type="danger" v-if="r.approved||r.draft" @click="show('retire',r)">停用</el-button>
          </template>
        </div>
      </article>
      <el-dialog v-model="open" destroy-on-close class="br-modal" append-to-body width="min(640px,94vw)" :title="names[mode]"
        :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving">
        <template v-if="selected">
          <strong>{{selected.code}} · {{scope(selected)}}</strong>
          <p v-if="mode==='deploy'">设计 R{{selected.approved.number}} · {{selected.approved.content}}</p>
          <p v-if="mode==='approve'">草稿 R{{selected.draft.number}} · {{selected.draft.content}}</p>
          <p v-if="mode==='approve'">依据 · {{selected.draft.source}}　责任人 · {{selected.draft.owner}}</p>
        </template>
        <div v-if="mode==='create'||mode==='check'" class="br-grid" @input="results=null">
          <label>适用产品 *
            <el-select v-model="form.product" aria-label="适用产品" placeholder="选择产品" filterable @change="form.module='';results=null">
              <el-option v-for="p in products" :key="p" :label="p" :value="p"/>
            </el-select>
          </label>
          <label>模块
            <el-select v-model="form.module" aria-label="适用模块" placeholder="全部模块" filterable clearable :value-on-clear="''" @change="results=null">
              <el-option v-for="m in modules" :key="m" :label="m" :value="m"/>
            </el-select>
          </label>
          <label>客户项目<el-input aria-label="客户项目" v-model="form.project" placeholder="留空为标准通用" maxlength="128"/></label>
          <label>业务版本<el-input aria-label="业务版本" v-model="form.version" placeholder="如 V2.1" maxlength="64"/></label>
          <label>适用环境<el-input aria-label="适用环境" v-model="form.environment" placeholder="如 UAT 或生产" maxlength="64"/></label>
          <label v-if="mode==='create'">规则编号 *<el-input aria-label="规则编号" v-model="form.code" maxlength="48" placeholder="如 REFUND-01"/></label>
          <label v-else>核对口径<el-select v-model="form.stage" aria-label="核对口径" @change="results=null">
            <el-option label="已上线" value="deployed"/><el-option label="已批准设计" value="approved"/>
          </el-select></label>
        </div>
        <p v-if="mode==='create'">相同产品和编号代表同一业务规则。客户项目优先，模块、版本、环境留空表示通用。保存后适用范围固定。</p>
        <p v-if="mode==='check'">请填写精确名称，留空只查通用规则。客户项目优先，同一项目下更具体的规则优先。</p>
        <div class="br-grid" v-if="draftMode">
          <label>规则名称 *<el-input v-model="form.title" aria-label="规则名称" maxlength="128" placeholder="如 退票时限"/></label>
          <label>责任人 *<el-input v-model="form.owner" aria-label="责任人" maxlength="128"/></label>
          <label class="br-wide">规则内容 *<el-input v-model="form.content" aria-label="规则内容" type="textarea" :rows="3" maxlength="1600" show-word-limit placeholder="适用条件、处理方式和例外"/></label>
          <label class="br-wide">规则依据 *<el-input v-model="form.source" aria-label="规则依据" maxlength="500" placeholder="填写 PRD 名称、修订号和条款，或评审决议编号"/></label>
        </div>
        <p v-if="draftMode">规则将提交团队审核，请仅录入允许团队共享的内容。修订不影响已生效版本。</p>
        <div v-if="mode==='approve'">
          <p>批准后团队可查阅。小卡仅在本次委派获准使用公司知识库时引用已批准设计。产品问答还需登记上线。</p>
          <el-checkbox v-model="form.allow_ai" @change="v=>{if(!v)form.allow_product=false}">允许 PRD 预检和小卡引用</el-checkbox>
          <el-checkbox :disabled="!form.allow_ai" v-model="form.allow_product">允许产品助手引用</el-checkbox>
        </div>
        <label v-if="mode==='deploy'">上线凭据<el-input aria-label="上线凭据" v-model="form.evidence" placeholder="填写已核对的发布记录或上线单号" maxlength="500"/></label>
        <template v-if="mode==='retire'">
          <p>停用将同时撤回本范围的草稿、已批准设计及上线版本。保留历史，适用范围可能回退到通用规则。</p>
          <label>停用原因<el-input v-model="form.evidence" aria-label="停用原因" maxlength="500"/></label>
        </template>
        <p v-if="mode==='deploy'">仅登记已发生的部署，不执行发布。登记后将替代原有上线记录。</p>
        <p v-if="results&&!results.length">没有适用于此范围的规则，请核对产品、版本和环境。</p>
        <article class="br-row" v-for="v in results" :key="v.code||v.number">
          <strong>{{v.code||selected.code}} · R{{v.number}} · {{v.title}}</strong>
          <p v-if="mode==='check'">{{scope(v)}}</p>
          <div class="br-body">{{v.content}}</div>
          <p>依据 · {{v.source}}　责任人 · {{v.owner}}</p>
          <p>{{stamp(v.created_at)}} · {{v.author}} 创建</p>
          <p v-if="v.approved_at">{{stamp(v.approved_at)}} · {{v.approved_by}} 批准设计 · {{v.allow_product?'已授权预检、小卡及产品助手':v.allow_ai?'已授权测试与管理员预检及小卡引用':'仅人工查阅'}}</p>
          <p v-if="v.deployed_at">{{stamp(v.deployed_at)}} · {{v.deployed_by}} 登记上线 · {{v.evidence}}</p>
          <p v-if="v.retired_at">{{stamp(v.retired_at)}} · {{v.retired_by}} 停用 · {{v.retirement}}</p>
        </article>
        <p role="alert" v-if="notice">{{notice}}</p>
        <template #footer>
          <el-button :disabled="saving" @click="open=false">{{mode==='history'?'关闭':'取消'}}</el-button>
          <el-button v-if="mode!=='history'" type="primary" :loading="saving" @click="submit">{{submitNames[mode]}}</el-button>
        </template>
      </el-dialog>
    </section>`
};
