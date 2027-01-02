// The same system template catalog drives new files and the editor toolbar.
window.PrdTemplates = {
  props: {api:Function, modelValue:String, creating:Boolean, manageOnly:Boolean, menu:Boolean, canManage:Boolean, disabled:Boolean},
  emits: ['update:modelValue','apply'],
  setup(props,{emit}){
    const {ref, computed, watch} = Vue;
    const {ElMessage, ElMessageBox} = ElementPlus;
    const url='/api/enterprise/features/templates';
    const failed=ref(false);
    const catalog=ref(null), edit=ref(null), active=ref(''), open=ref(false), saving=ref(false);
    const viewMode=ref('preview');
    const previewRenderer=ref(null);
    const chosen=computed(()=>edit.value?.items.find(t=>t.id===active.value));
    const variables=['文档标题','产品','模块','项目','版本','文档版本','创建人','创建日期'].map(k=>'{{'+k+'}}');
    const body=ref(null);
    async function ensureRenderer(){
      if(previewRenderer.value)return;
      try {
        const mod=await import('/static/prd-editor.js?v=feishu-6');
        if(typeof mod.renderTemplatePreview==='function')previewRenderer.value=mod.renderTemplatePreview;
      } catch(e) { console.warn('template preview renderer unavailable', e); }
    }
    const previewHtml=computed(()=>{
      if(!chosen.value)return '';
      if(!previewRenderer.value)return '';
      return previewRenderer.value(chosen.value.body || '');
    });
    watch(chosen,(item)=>{
      if(!item)return;
      viewMode.value=item.builtin ? 'preview' : 'source';
    });
    function insert(tag){
      if(viewMode.value!=='source'){viewMode.value='source';}
      const input=body.value;
      if(!input)return;
      input.setRangeText(tag,input.selectionStart,input.selectionEnd,'end');
      chosen.value.body=input.value;
      input.focus();
    }
    async function load(manage=false){
      failed.value=false;
      try {
        const data=await props.api(url,{quiet:true});
        catalog.value=data;
        if(!Array.isArray(data.items)) throw new Error('模板数据不可用，请重试');
        if(manage){
          ensureRenderer();
          edit.value=JSON.parse(JSON.stringify(data));
          active.value=data.default_id || data.items[0].id;
          const first=edit.value.items.find(t=>t.id===active.value);
          viewMode.value=first?.builtin ? 'preview' : 'source';
          open.value=true;
        }else if(props.creating)emit('update:modelValue',data.default_id);
      } catch(e) { failed.value=true; ElMessage.error(e.message || '模板加载失败，请重试'); }
    }
    if(!props.manageOnly)load();
    function choose(e){
      const id=e.target.value;
      if(props.creating)emit('update:modelValue',id);
      else {
        e.target.value='';
        if(id)emit('apply',id);
      }
    }
    function add(copy){
      const id='tpl-'+Date.now();
      edit.value.items.push({id,name:copy ? chosen.value.name+' 副本' : '',body:copy ? chosen.value.body : ''});
      active.value=id;
      viewMode.value='source';
    }
    async function remove(){
      const item=chosen.value;
      if(!item || item.builtin)return;
      try{
        await ElMessageBox.confirm('移除后新文档将无法使用此模板，已保存的文档不受影响。','删除模板',{type:'warning'});
      }catch{return;}
      edit.value.items=edit.value.items.filter(t=>t.id!==item.id);
      if(edit.value.default_id===item.id)edit.value.default_id='';
      active.value=edit.value.items[0].id;
    }
    async function save(){
      if(saving.value)return;
      const settings=edit.value;
      const items=settings.items.filter(t=>!t.builtin);
      const missing=items.find(t=>!t.name.trim() || !t.body.trim());
      if(missing){active.value=missing.id;return ElMessage.warning('请填写模板名称和正文');}
      saving.value=true;
      try {
        catalog.value=await props.api(url,{method:'PUT',json:{revision:settings.revision,default_id:settings.default_id,items}});
        open.value=false;
        ElMessage.success('PRD 模板设置已保存');
      }catch(e){ElMessage.error(e.message || '保存失败');}
      finally{saving.value=false;}
    }
    return {catalog,failed,open,edit,active,chosen,load,choose,add,remove,save,saving,variables,insert,body,viewMode,previewHtml};
  },
  template:`
    <div class="pt-chooser" :class="{'pt-new':creating}" v-show="!menu">
      <select v-if="!manageOnly" :aria-label="creating?'文档模板':'加载 PRD 模板'" class="pt-select"
        :value="creating?(modelValue ?? catalog?.default_id):''" :disabled="disabled || !catalog" @change="choose">
        <option value="" :disabled="!creating">{{ !catalog?(failed?'加载失败':'加载模板中…'):creating?'空白文档':'选择模板' }}</option>
        <option v-for="item in catalog?.items" :key="item.id" :value="item.id">{{item.name}}{{item.id===catalog.default_id?'（默认）':''}}</option>
      </select>
      <button v-if="failed && !manageOnly" type="button" class="pt-manage" @click="load()">重试</button>
      <button v-if="canManage && !menu" type="button" class="pt-manage" @click="load(true)">模板管理</button>
      <el-dialog v-model="open" append-to-body title="PRD 模板管理" width="min(94vw, 940px)" destroy-on-close :close-on-click-modal="false">
        <div v-if="edit" class="pt-settings">
          <div class="pt-row">
            <label>新建文档默认使用
              <select v-model="edit.default_id" class="pt-select" aria-label="默认模板">
                <option value="">空白文档</option>
                <option v-for="t in edit.items" :value="t.id" :key="t.id">{{ t.name || '未命名模板' }}</option>
              </select>
            </label>
            <el-button size="small" type="primary" @click="add(false)">新建模板</el-button>
          </div>
          <div class="pt-layout">
            <nav aria-label="模板列表">
              <button v-for="t in edit.items" :key="t.id" type="button" :aria-pressed="active===t.id" @click="active=t.id">
                {{t.name || '未命名模板'}} <small v-if="edit.default_id===t.id">默认</small>
              </button>
            </nav>
            <section v-if="chosen">
              <div class="pt-row">
                <el-input v-model="chosen.name" aria-label="模板名称" maxlength="64" placeholder="模板名称" :readonly="chosen.builtin"/>
                <div class="pt-view-switch" role="group" aria-label="模板视图">
                  <button type="button" :aria-pressed="viewMode==='preview'" @click="viewMode='preview'">样式预览</button>
                  <button type="button" :aria-pressed="viewMode==='source'" @click="viewMode='source'">{{chosen.builtin?'Markdown 源码':'Markdown 编辑'}}</button>
                </div>
                <el-button link type="primary" @click="add(true)">复制</el-button>
                <el-button v-if="!chosen.builtin" link type="danger" @click="remove">删除</el-button>
              </div>
              <p>{{chosen.builtin?'系统内置模板，复制后可修改。':'使用 Markdown 编写正文，点击下方字段插入文档信息，可切换「样式预览」查看效果。'}}</p>
              <div v-if="!chosen.builtin && viewMode==='source'" class="pt-vars">
                <button v-for="tag in variables" :key="tag" @click="insert(tag)" type="button">{{tag}}</button>
              </div>
              <div v-if="viewMode==='preview'" class="pt-preview" aria-label="模板样式预览">
                <div v-if="previewHtml" class="pt-preview-doc" v-html="previewHtml"></div>
                <p v-else class="pt-preview-empty">暂无正文内容，请切换到「Markdown 编辑」编写模板。</p>
              </div>
              <textarea v-else ref="body" v-model="chosen.body" aria-label="模板正文" :readonly="chosen.builtin" maxlength="50000" rows="13"></textarea>
            </section>
          </div>
        </div>
        <template #footer>
          <el-button @click="open=false">取消</el-button>
          <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
        </template>
      </el-dialog>
    </div>`,
};
