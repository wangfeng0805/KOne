// References belong to the task. Only the explicit insert action edits the question.
window.ContextSuggestions = (() => {
  const {ref,computed,watch,onBeforeUnmount} = Vue;
  const labels = {task:'相似历史任务',knowledge:'项目知识',experience:'已审核经验'};
  const limit = 6;

  return {
    props:{
      api:Function,libraryId:Number,goal:{type:String,default:''},folderId:{type:Number,default:0},
      version:{type:String,default:''},taskKey:{type:String,default:''},excludeKey:{type:String,default:''},
      revision:{type:Number,default:0},locked:Boolean,creating:Boolean,compact:Boolean,
      references:{type:Array,default:()=>[]},unavailable:{type:Number,default:0}
    },
    emits:['applied','insert','saving','verified'],
    setup(p,{emit}){
      const phase=ref(''), problem=ref(''), items=ref([]), checked=ref([]), saving=ref(false);
      const hasSaved=computed(()=>!!(p.references.length||p.unavailable));
      const tooLong=computed(()=>p.goal.trim().length>4000);
      const subtitle=item=>[item.project!==item.title?item.project:'',item.version].filter(Boolean).join(' · ');
      const canQuery=computed(()=>Array.from(p.goal.replace(/\s/g,'')).length>=2 || (!p.goal.trim()&&p.folderId>0));
      const editing=computed(()=>phase.value==='ready');
      const showing=computed(()=>['loading','ready','empty','error'].includes(phase.value));
      const wasSaved=item=>p.references.some(r=>r.id===item.id&&r.stamp===item.stamp);
      const groups=computed(()=>{
        const rows=showing.value?items.value:p.references;
        return Object.keys(labels).map(kind=>({kind,rows:rows.filter(item=>item.kind===kind)}))
          .filter(group=>group.rows.length);
      });
      const selected=computed(()=>items.value.filter(item=>checked.value.includes(item.id)));
      const changed=computed(()=>p.unavailable>0||selected.value.length!==p.references.length||!selected.value.every(wasSaved));
      const canApply=computed(()=>editing.value&&p.creating&&!tooLong.value&&!p.locked&&!saving.value&&p.goal.trim()&&
        changed.value&&selected.value.length<=limit);
      const target=computed(()=>({
        library:p.libraryId,
        fields:{goal:p.goal.trim(),folder_id:p.folderId,version:p.version,key:p.taskKey,exclude_key:p.excludeKey}
      }));
      const post=(action,fields={})=>p.api('/api/home/contexts/'+action+'?library_id='+target.value.library,{
        method:'POST',quiet:true,json:{...target.value.fields,...fields}
      });

      // HomeDesk is keyed by account and library. Invalidate both pending reads and
      // late save receipts when the input or draft changes, even if it changes back.
      let timer, generation=0;
      function setSaving(value){
        if(saving.value===value)return;
        saving.value=value;
        emit('saving',value);
      }
      function reset(){
        clearTimeout(timer);
        ++generation;
        items.value=[];checked.value=[];problem.value='';phase.value='';
        setSaving(false);
      }
      function ignore(){
        reset();
        phase.value='ignored';
      }
      watch([target,()=>p.revision,()=>p.creating,()=>p.locked],([now],[before])=>{
        // Clearing references changes the revision. Respect the dismissal until the goal changes.
        const dismissed=now===before&&phase.value==='ignored';
        reset();
        if(dismissed&&p.creating)phase.value='ignored';
        else if(p.libraryId&&p.creating&&!p.locked&&!hasSaved.value&&canQuery.value){
          timer=setTimeout(()=>load(false),450);
        }
      },{immediate:true});
      onBeforeUnmount(reset);

      function failed(error,writing){
        phase.value='error';
        items.value=[];checked.value=[];
        if(p.taskKey && [403,404,409].includes(error.status)){
          emit('verified',{references:[],unavailable:p.references.length+p.unavailable});
        }
        if(error.status===429)problem.value='请求过于频繁，请稍后重试。';
        else if(error.status===409)problem.value='任务或来源已变化，请重新查看推荐。若任务已更新，请从侧栏重新打开。';
        else if(error.status===403||error.status===404)problem.value='任务或参考已不可用，请重新核对项目和访问权限。';
        else if(error.status===422)problem.value='请核对任务目标和版本后重试。';
        else problem.value=writing?'未收到保存结果，请先从侧栏核对任务。':'暂时无法获取推荐，仍可继续提问。';
      }
      async function load(manual=true){
        if(p.locked||!p.creating||saving.value)return;
        reset();
        if(tooLong.value){
          problem.value='目标超过 4000 字，请精简后再查看推荐。';
          phase.value='error';
          return;
        }
        const current=generation;
        phase.value='loading';
        try{
          const result=canQuery.value||p.taskKey?await post('suggestions'):{items:[]};
          if(current!==generation)return;
          // Keep previously confirmed sources editable even if their ranking changed.
          // A new stamp on the same source requires a fresh opt-in.
          if(p.taskKey && result.revision!==p.revision){
            return failed({status:409},false);
          }
          const verified=result.references||[];
          if(p.taskKey)emit('verified',{references:verified,unavailable:result.unavailable});
          const merged=new Map(verified.map(item=>[item.id,item]));
          for(const item of result.items)merged.set(item.id,item);
          items.value=[...merged.values()];
          checked.value=verified.filter(item=>merged.get(item.id)?.stamp===item.stamp).map(item=>item.id);
          phase.value=items.value.length||hasSaved.value?'ready':manual?'empty':'';
        }catch(e){
          if(current===generation)failed(e,false);
        }
      }
      async function apply(){
        if(!canApply.value)return;
        const current=generation;
        setSaving(true);
        try{
          const selectedItems=selected.value.map(({id,stamp})=>({id,stamp}));
          const detail=await post('reuse',{revision:p.revision,confirmed:true,selected:selectedItems});
          if(current!==generation)return;
          ignore();
          emit('applied',detail);
        }catch(e){
          if(current===generation)failed(e,true);
        }finally{
          if(current===generation)setSaving(false);
        }
      }
      return {labels,limit,phase,problem,subtitle,tooLong,saving,hasSaved,editing,showing,groups,wasSaved,checked,items,
        canApply,ignore,load,apply};
    },
    template:`
      <section v-if="showing || hasSaved || phase==='ignored'" class="hcs-panel"
        :class="[showing?'hcs-suggestions':hasSaved?'hcs-references':'hcs-folded',{'hcs-compact':compact}]"
        :aria-label="showing?'推荐参考':hasSaved?'已选参考':'任务参考'">
        <div class="hcs-head">
          <strong v-if="showing">推荐参考<span v-if="editing"> · {{items.length}} 条</span></strong>
          <strong v-else-if="hasSaved">当前任务参考 · {{references.length}} 条</strong>
          <span v-if="editing" class="hcs-note">确认后保存到草稿，不会自动发送。</span>
          <button type="button" v-if="showing" :disabled="saving" @click="ignore">忽略推荐</button>
          <button type="button" v-else-if="creating" :disabled="locked" @click="load()">查看推荐</button>
        </div>
        <div class="hcs-warning" v-if="unavailable" role="status">{{unavailable}} 条参考已失效或无权查看。</div>
        <div v-if="phase==='loading'" role="status">正在查找相关资料…</div>
        <div v-else-if="phase==='empty'" role="status">暂无相关参考，可补充任务目标或直接提问。</div>
        <div v-else-if="problem" class="hcs-warning" role="alert">{{problem}}
          <button v-if="!tooLong" type="button" @click="load()">重试</button>
        </div>
        <div v-if="groups.length" class="hcs-list">
          <div v-for="group in groups" :key="group.kind" class="hcs-group" role="group" :aria-label="labels[group.kind]">
            <span class="hcs-kind">{{labels[group.kind]}}</span>
            <div class="hcs-rows">
              <div class="hcs-item" v-for="item in group.rows" :key="item.id+':'+item.stamp" :data-kind="group.kind">
                <label v-if="editing" class="hcs-pick">
                  <input type="checkbox" :value="item.id" v-model="checked" :aria-label="item.title"
                    :disabled="saving||!goal.trim()||(!checked.includes(item.id)&&checked.length>=limit)">
                </label>
                <details>
                  <summary>
                    <span>{{item.title}}</span>
                    <small v-if="editing&&wasSaved(item)">已确认</small>
                    <small v-if="subtitle(item)">{{subtitle(item)}}</small>
                    <span class="hcs-reason" v-if="item.reason">{{item.reason}}</span>
                  </summary>
                  <div class="hcs-text">{{item.content}}</div>
                  <button type="button" v-if="!showing" :disabled="locked" @click="$emit('insert',item)">插入输入框</button>
                </details>
              </div>
            </div>
          </div>
        </div>
        <div class="hcs-foot" v-if="editing">
          <span role="status">{{goal.trim()?'已选 '+checked.length+' / '+limit+' 条':'请先填写任务目标'}}</span>
          <button type="button" class="hcs-confirm" :disabled="!canApply" @click="apply">
            {{saving?'正在保存…':hasSaved&&!checked.length?'确认取消复用':'确认复用'}}
          </button>
        </div>
      </section>
    `
  };
})();
