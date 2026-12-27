// One file, one preview and one confirmed write for both entry points.
window.SmartImport = {
  props: {
    api: { type: Function, required: true },
    confirmWrite: { type: Function, required: true },
    file: File, libraryId: Number, moduleId: Number,
  },
  emits: ['close', 'done', 'directory'],
  setup(props, {emit}) {
    const {ref, reactive, computed, watch, onBeforeUnmount} = Vue;
    const picker = ref(null), file = ref(null), dragging = ref(false);
    const destination = ref(props.libraryId), libraries = ref([]), modules = ref([]);
    const libraryError = ref(''), moduleError = ref('');
    const blank = () => ({source:'auto', status:'active', module_id:'', sheet:'', columns:{}});
    const choices = reactive(blank()), settings = ref(false);
    const pending = ref(''), result = ref(null), analysis = ref(null), error = ref(''), done = ref(false);
    const rowIndex = ref(0), errorsShown = ref(50), warningsShown = ref(50);
    const row = computed(() => result.value?.preview?.[rowIndex.value]);
    const locked = computed(() => ['confirm','write'].includes(pending.value));
    const selected = computed(() => libraries.value.find(l => l.id === destination.value));
    const current = computed(() => props.libraryId === destination.value && modules.value.find(m=>m.id===props.moduleId));
    const last = computed(()=>{
      const saved=window.AssistMemory?.get('importFolder');
      if(!saved || saved.library!==destination.value || props.libraryId!==destination.value)return null;
      return modules.value.find(m=>m.id===saved.id && m.label===saved.label);
    });
    const target = computed(()=>analysis.value?.missing_module===result.value?.total && choices.module_id>0 ? choices.module_id : null);
    const folder = computed(() => choices.module_id === 0 ? '暂不分模块' : modules.value.find(m => m.id === choices.module_id)?.label);
    const questions = computed(() => {
      const items = result.value?.analysis?.questions || [];
      // Other questions refer to the provisional sheet. Ask them only once the sheet is known.
      const sheet = items.find(item=>item.key==='sheet');
      return sheet ? [sheet] : items;
    });
    const canImport = computed(() => !!(selected.value && file.value && !pending.value && !done.value &&
      !error.value && result.value?.analysis?.ready && !questions.value.length &&
      result.value.analysis.token && result.value.created + result.value.updated > 0));
    const statusLabel = computed(() => choices.status === 'draft' ? '草稿（需评审）'
      : analysis.value?.source === 'zentao' ? '正常，保留禅道状态' : '正常');
    const sourceOptions = [{value:'import', label:'普通表格 · 按内容匹配'}, {value:'zentao', label:'禅道导出 · 优先按编号匹配'}];

    // Never pair a late preview with a newer file, destination or column choice.
    let generation = 0, directoryVersion = 0, previewRequest, disposed = false;
    function invalidate() {
      ++generation;
      previewRequest?.abort();
      previewRequest = null;
      pending.value = '';
      result.value = null;
      rowIndex.value = 0;
      errorsShown.value = warningsShown.value = 50;
      error.value = '';
    }
    onBeforeUnmount(() => {
      disposed = true;
      ++directoryVersion;
      invalidate();
    });
    async function loadLibraries() {
      libraryError.value = '';
      try {
        const list = await props.api('/api/libraries', {quiet:true});
        if (disposed) return;
        libraries.value = list;
        if (!list.length) { libraryError.value = '还没有可用的用例库，请联系管理员。'; return; }
        if (!selected.value) destination.value = list.length===1 ? list[0].id : null;
        if (selected.value) { loadModules(); analyze(); }
      } catch(e) { libraryError.value = e.message; }
    }
    async function loadModules() {
      const version = ++directoryVersion;
      moduleError.value = '';
      modules.value = [];
      try {
        const rows = await props.api('/api/libraries/'+destination.value+'/modules', {quiet:true});
        if (version !== directoryVersion) return;
        const flatten = (nodes, prefix='') => nodes.flatMap(node => {
          const label = prefix + node.name;
          return [{id:node.id, label}, ...flatten(node.children||[], label+' / ')];
        });
        modules.value = flatten(rows);
      } catch(e) { if (version===directoryVersion) moduleError.value=e.message; }
    }
    function chooseLibrary(value) {
      if (locked.value || done.value) return;
      destination.value = Number(value);
      choices.module_id = '';
      loadModules();
      analyze();
    }
    function chooseFiles(files) {
      if (!files?.length || locked.value || done.value) return;
      invalidate();
      analysis.value = null;
      settings.value = false;
      Object.assign(choices, blank(), {status:choices.status});
      file.value = null;
      if (files.length!==1 || !/\.(csv|xlsx)$/i.test(files[0].name)) {
        error.value = '请选择一个 .xlsx 或 .csv 文件。';
        return;
      }
      file.value = files[0];
      analyze();
    }
    function drop(event) {
      dragging.value = false;
      chooseFiles(event.dataTransfer.files);
    }
    function choose(key, value) {
      if (locked.value || done.value) return;
      if (key === 'sheet') {
        // A sheet change invalidates any decisions based on the previous headers.
        Object.assign(choices, blank(), {sheet:value, status:choices.status});
        // Keep the list available if the chosen sheet is empty or unreadable.
        analysis.value = {...analysis.value, sheet:value, columns:{}, fields:[], headers:[], missing_module:0};
      } else if (key==='module_id') choices.module_id = Number(value);
      else if (key==='source' || key==='status') choices[key] = value;
      else {
        const index = Number(value);
        for (const [other, col] of Object.entries(choices.columns)) {
          if (index>=0 && index===col) delete choices.columns[other];
        }
        choices.columns[key]=index;
      }
      analyze();
    }
    function form(dry) {
      const fd = new FormData();
      fd.append('file',file.value);
      fd.append('library_id',destination.value);
      fd.append('smart','true');
      fd.append('dry_run',dry);
      for (const [key,value] of Object.entries(choices)) {
        if (value!=='') fd.append(key, key==='columns'?JSON.stringify(value):value);
      }
      if (!dry) fd.append('token',result.value.analysis.token);
      return fd;
    }
    async function analyze() {
      if (locked.value || done.value) return;
      invalidate();
      if (!file.value || !selected.value) return;
      const version = generation;
      pending.value='preview';
      previewRequest = new AbortController();
      try {
        const response = await props.api('/api/imports/excel', {
          method:'POST', body:form(true), quiet:true, signal:previewRequest.signal,
        });
        if (version!==generation) return;
        if (!response.analysis) throw new Error('当前服务不支持智能导入，请刷新页面后重试。');
        analysis.value = response.analysis;
        result.value = response;
      } catch(e) {
        if (version===generation) {
          error.value=e.message;
          if (analysis.value) settings.value=true;
        }
      } finally {
        if (version===generation) { pending.value=''; previewRequest=null; }
      }
    }
    async function submit() {
      if (!canImport.value) return;
      const version = generation, preview = result.value;
      const summary = '新增 '+preview.created+'，更新 '+preview.updated+'，跳过 '+preview.skipped+'，错误 '+preview.errors.length+'。';
      pending.value='confirm';
      try {
        const approved = await props.confirmWrite(
          '将「'+file.value.name+'」导入「'+selected.value.name+'」？'+summary+
          '入库状态为'+statusLabel.value+'。'+(preview.updated ? '将修改匹配到的已有导入用例。':'')+
          (preview.errors.length ? '有错误的行不会写入。':''),
          '确认导入用例');
        if (!approved || version!==generation) return;
        pending.value='write';
        const response = await props.api('/api/imports/excel', {method:'POST',body:form(false),quiet:true});
        if (version!==generation) return;
        result.value = response;
        analysis.value = response.analysis;
        done.value = true;
        if (!disposed && destination.value===props.libraryId && choices.module_id>0 && folder.value &&
            preview.analysis.missing_module && response.created+response.updated>0) {
          window.AssistMemory?.set('importFolder',{library:destination.value,id:choices.module_id,label:folder.value});
        }
        settings.value = false;
        emit('done',{libraryId:destination.value,file:file.value,result:response});
      } catch(e) {
        if (version===generation) {
          result.value=null; // e.g. a concurrent edit requires a fresh preview.
          error.value=e.message;
        }
      } finally { if (version===generation) pending.value=''; }
    }
    const chooseColumn = key => choices.columns[key] ?? analysis.value?.columns?.[key] ?? '';
    function columnLabel(header,i) {
      return '第 '+(i+1)+' 列 · '+(header || '未命名');
    }
    function close() {
      if (locked.value) return;
      invalidate();
      emit('close');
    }
    watch(()=>props.file, value=>{ if(value) chooseFiles([value]); }, {immediate:true});
    loadLibraries();
    return {picker,file,dragging,choices,settings,selected,libraries,destination,modules,folder,current,last,target,
      libraryError,moduleError,loadLibraries,loadModules,pending,result,analysis,error,locked,done,canImport,
      row,rowIndex,errorsShown,warningsShown,sourceOptions,questions,statusLabel,chooseFiles,chooseLibrary,choose,chooseColumn,columnLabel,drop,analyze,submit,close};
  },
  template: `
    <el-dialog class="smart-import" title="智能导入用例" width="min(94vw, 860px)" top="5vh"
       :model-value="true" append-to-body :show-close="!locked" :close-on-press-escape="!locked"
       :close-on-click-modal="!locked && !file" :before-close="close">
      <input ref="picker" type="file" accept=".xlsx,.csv" hidden :disabled="locked || done"
        @change="chooseFiles($event.target.files); $event.target.value=''"/>
      <div class="si-target">
        <span>导入到</span>
        <select v-if="libraries.length>1 && !done" aria-label="导入到" :value="destination" :disabled="locked"
          @change="chooseLibrary($event.target.value)">
          <option disabled value="">选择用例库</option>
          <option v-for="lib in libraries" :key="lib.id" :value="lib.id">{{lib.name}}</option>
        </select>
        <strong v-else-if="selected">{{selected.name}}</strong>
        <span v-else-if="!libraryError">正在读取用例库…</span>
        <span v-if="libraryError" role="alert">{{libraryError}} <button class="si-link" @click="loadLibraries">重试</button></span>
        <button v-if="analysis && !done" type="button" class="si-link si-settings" :aria-expanded="settings"
          :disabled="locked" @click="settings=!settings">{{settings?'收起设置':'导入设置'}}</button>
      </div>
      <div class="si-drop" :class="{'si-dragging':dragging, 'si-picked':file}"
        @dragover.prevent="dragging=!locked&&!done" @dragleave.prevent="dragging=false" @drop.prevent="drop">
        <button type="button" class="si-upload" v-if="!file" @click="picker.click()">
          <svg viewBox="0 0 44 44" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M7 28v6a4 4 0 0 0 4 4h22a4 4 0 0 0 4-4v-6M22 29V6m-9 9 9-9 9 9"/>
          </svg>
          <strong>选择用例文件，或拖放到这里</strong>
          <span>支持 Excel（.xlsx）和 CSV，每次一份</span>
        </button>
        <template v-else>
          <svg width="28" height="32" viewBox="0 0 28 32" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true">
            <path d="M3 2h14l8 8v20H3zM17 2v8h8M8 15h12v10H8zM8 20h12m-7.5-5v10"/>
          </svg>
          <div class="si-file">
            <strong>{{file.name}}</strong>
            <div v-if="pending==='preview'" role="status">正在识别表头、目录和重复用例…</div>
            <div class="si-meta" v-else-if="result && questions[0]?.key!=='sheet'">
              <span v-if="analysis.sheet">{{analysis.sheet}}</span>
              <span v-if="analysis.header_row">第 {{analysis.header_row}} 行表头</span>
              <span v-if="!questions.some(q=>q.key==='source')">{{analysis.source==='zentao'?'禅道导出':'普通表格'}}</span>
              <span>{{statusLabel}}</span>
            </div>
          </div>
          <button type="button" v-if="!done" class="si-link" :disabled="locked" @click="picker.click()">更换文件</button>
        </template>
      </div>
      <p v-if="!file" class="si-caption">系统会识别表头和所属模块，检查重复用例。你确认后才会写入用例库。</p>
      <div v-if="error" role="alert" class="si-error">{{error}}
        <button type="button" v-if="file" class="si-link" @click="analyze">重新分析</button>
      </div>

      <section v-if="analysis && !done && (settings || questions.length)" class="si-decisions">
        <div v-if="questions.length" class="si-questions" aria-live="polite">
          <h3>请确认<span v-if="questions.length>1"> · {{questions.length}} 项</span></h3>
          <div v-for="q in questions" :key="q.key" class="si-question">
            <span>{{q.label}}</span>
            <select :aria-label="q.label" value="" @change="choose(q.key,$event.target.value)">
              <option disabled value="">请选择</option>
              <template v-if="q.key==='sheet'">
                <option v-for="sheet in analysis.sheets" :key="sheet" :value="sheet">{{sheet}}</option>
              </template>
              <template v-else-if="q.key==='source'">
                <option v-for="source in sourceOptions" :key="source.value" :value="source.value">{{source.label}}</option>
              </template>
              <template v-else-if="q.key==='module_id'">
                <option v-for="m in modules" :key="m.id" :value="m.id">{{m.label}}</option>
                <option value="0">暂不分模块</option>
              </template>
              <template v-else>
                <option v-for="(h,i) in analysis.headers" :key="i" :value="i">{{columnLabel(h,i)}}</option>
                <option v-if="q.key!=='title'" value="-1">忽略此项</option>
              </template>
            </select>
            <div v-if="q.key==='module_id'" class="si-shortcuts">
              <button v-if="last && last.id!==current?.id" type="button" class="si-link" @click="choose('module_id',last.id)">上次导入 · {{last.label}}</button>
              <button v-if="current" type="button" class="si-link" @click="choose('module_id',current.id)">使用当前模块 · {{current.label}}</button>
              <button type="button" class="si-link" @click="choose('module_id',0)">暂不分模块</button>
              <small>仅影响无法判断归属的用例，其他用例沿用表中模块。</small>
            </div>
          </div>
        </div>
        <div v-if="analysis.missing_module && moduleError" role="alert">
          {{moduleError}} <button type="button" class="si-link" @click="loadModules">重新加载模块</button>
        </div>
        <fieldset v-if="settings" :disabled="locked" class="si-options">
          <label>数据来源
            <select aria-label="数据来源" :value="choices.source" @change="choose('source',$event.target.value)">
              <option value="auto">自动识别</option>
              <option v-for="s in sourceOptions" :key="s.value" :value="s.value">{{s.label}}</option>
            </select>
          </label>
          <label>入库状态
            <select aria-label="入库状态" :value="choices.status" @change="choose('status',$event.target.value)">
              <option value="active">正常</option><option value="draft">草稿（需评审）</option>
            </select>
          </label>
          <label v-if="analysis.sheets.length>1">工作表
            <select aria-label="工作表" :value="choices.sheet || analysis.sheet" @change="choose('sheet',$event.target.value)">
              <option v-for="sheet in analysis.sheets" :key="sheet" :value="sheet">{{sheet}}</option>
            </select>
          </label>
          <label v-if="analysis.missing_module && choices.module_id!==''">未识别模块的用例放到
            <select aria-label="未识别模块的用例放到" :value="choices.module_id" @change="choose('module_id',$event.target.value)">
              <option value="0">暂不分模块</option>
              <option v-for="m in modules" :key="m.id" :value="m.id">{{m.label}}</option>
            </select>
          </label>
          <details v-if="analysis.fields.length" class="si-mapping">
            <summary>调整列匹配</summary>
            <p>每列只能对应一个字段。按表格中的列号选择，不需要修改原文件。</p>
            <div class="si-grid">
              <label v-for="field in analysis.fields" :key="field.key">{{field.label}}
                <select :aria-label="field.label" :value="chooseColumn(field.key)" @change="choose(field.key,$event.target.value)">
                  <option value="" disabled>未匹配</option>
                  <option v-for="(h,i) in analysis.headers" :key="i" :value="i">{{columnLabel(h,i)}}</option>
                  <option v-if="field.key!=='title'" value="-1">忽略此项</option>
                </select>
              </label>
            </div>
          </details>
        </fieldset>
      </section>

      <section v-if="result && !questions.length" class="si-result">
        <div class="si-counts" role="status">
          <strong>{{done?'导入完成':'预计导入'}} · 共 {{result.total}} 行</strong>
          <span>新增 <b>{{result.created}}</b></span>
          <span>更新 <b>{{result.updated}}</b></span>
          <span>跳过 <b>{{result.skipped}}</b></span>
          <span>错误 <b>{{result.errors.length}}</b></span>
        </div>
        <p class="si-explain">
          {{analysis.reason}}<template v-if="analysis.missing_module && folder">。{{analysis.missing_module}} 条未识别模块的用例{{choices.module_id===0?'暂不分模块':'放到「'+folder+'」'}}</template>
        </p>
        <p class="si-explain" v-for="note in analysis.notes" :key="note">{{note}}</p>
        <div v-if="result.errors.length" class="si-errors">
          <strong>以下行未通过检查，不会写入</strong>
          <div v-for="(err,i) in result.errors.slice(0,errorsShown)" :key="i">{{err}}</div>
          <button type="button" v-if="result.errors.length>errorsShown" class="si-link" @click="errorsShown+=50">显示更多错误</button>
        </div>
        <details class="si-warnings" v-if="result.warnings.length">
          <summary>查重与质量提醒 · {{result.warnings.length}} 行</summary>
          <p v-for="w in result.warnings.slice(0,warningsShown)" :key="w.row">第 {{w.row}} 行 · {{w.issues.join('。')}}</p>
          <button type="button" v-if="result.warnings.length>warningsShown" class="si-link" @click="warningsShown+=50">显示更多提醒</button>
        </details>
        <div v-if="result.preview.length">
          <p class="si-explain">用例预览 · 显示前 {{result.preview.length}} 条</p>
          <slot name="preview" :importPreview="result"></slot>
          <details v-if="row" class="si-steps">
            <summary>查看步骤与预期</summary>
            <select v-model.number="rowIndex" aria-label="选择预览用例">
              <option v-for="(item,i) in result.preview" :key="i" :value="i">
                {{ item.row ? '第 '+item.row+' 行 · ' : '' }}{{item.title}}
              </option>
            </select>
            <p v-if="row.precondition">前置条件 · {{row.precondition}}</p>
            <p v-if="!row.steps.length">没有步骤。请核对「导入设置」中的列匹配。</p>
            <ol v-else>
              <li v-for="(step,i) in row.steps" :key="i">
                <span>{{step.step || '未填写操作'}}</span>
                <div>预期 · <span>{{step.expected || '未填写'}}</span></div>
                <div v-for="(rule,j) in step.expected_overrides" :key="j">
                  {{[rule.customer,rule.project,rule.environment].filter(Boolean).join(' / ')}} · {{rule.expected}}
                </div>
              </li>
            </ol>
          </details>
        </div>
      </section>

      <template #footer>
        <span v-if="!done" class="si-footer-text">{{questions.length?'请先确认以上信息':file && !error?'确认前不会写入用例库':''}}</span>
        <el-button v-if="done && destination===libraryId" type="primary" @click="$emit('directory',target)">{{target?'查看导入目录':'查看用例库'}}</el-button>
        <el-button :disabled="locked" @click="close">{{ done?'完成':'取消' }}</el-button>
        <el-button v-if="file && !done" type="primary" :disabled="!canImport"
          :loading="pending==='write'" @click="submit">确认导入</el-button>
      </template>
    </el-dialog>`,
};
