// Reuse the exact same scope and download code as the standard case export.
window.ClientExcel = {
  props: ['api','exportCases','scope','count','loading','classification'],
  data() {
    return {visible:false, busy:false, layouts:[], fields:{}, selected:0, draft:null, baseline:'', sample:null};
  },
  computed: {
    current() { return this.layouts[this.selected]; },
    dirty() { return this.draft && JSON.stringify(this.draft) !== this.baseline; },
    issues() {
      if (!this.draft) return '';
      if (!this.draft.name.trim()) return '请填写模板名称';
      if (this.draft.priorities.some(v => !v.trim())) return '请填写 P1 至 P4 对应的导出值';
      const names = this.draft.columns.map(c => c.label.trim());
      if (names.some(name => !name)) return '请填写每一列的导出列名';
      if (new Set(names).size !== names.length) return '导出列名不能重复';
      return '';
    },
  },
  methods: {
    async perform(fn) {
      if (this.busy) return;
      this.busy = true;
      try { await fn(); }
      catch (e) {
        // The shared API handler has already reported HTTP errors.
        if (e instanceof TypeError) this.$message.error('操作失败，请检查连接后重试');
      } finally { this.busy = false; }
    },
    open() {
      this.perform(async () => {
        const catalog = await this.api('/api/export-templates');
        this.fields = catalog.fields;
        this.layouts = [...catalog.presets, ...catalog.templates];
        this.choose(0);
        this.visible = true;
      });
    },
    choose(index) {
      this.selected = index;
      const {name,per_step,priorities,columns} = this.current;
      this.draft = {name,per_step,priorities:[...priorities],columns:columns.map(c=>({...c}))};
      this.baseline = JSON.stringify(this.draft);
      this.sample = null;
    },
    async confirm(message) {
      try {
        await this.$confirm(message, '客户模板', {confirmButtonText:'确定', cancelButtonText:'取消',
          type:'warning', closeOnClickModal:false});
        return true;
      } catch { return false; }
    },
    async switchLayout(event) {
      const index = Number(event.target.value);
      event.target.value = this.selected;
      if (!this.dirty || await this.confirm('切换模板将放弃尚未保存的修改，继续切换？')) this.choose(index);
    },
    async close() {
      if (!this.busy && (!this.dirty || await this.confirm('尚未保存修改，确定关闭？'))) this.visible = false;
    },
    existingUrl() {
      return '/api/export-templates/' + this.current.id + '?revision=' + this.current.revision;
    },
    async save(copy) {
      const json = JSON.parse(JSON.stringify(this.draft));
      const update = !copy && this.current.id;
      if (copy) {
        try {
          const name = await this.$prompt('请输入新名称', '另存为模板', {
            inputValue:(this.draft.name.slice(0,75) + ' 副本'), inputValidator:v => !!v?.trim() && v.length <= 80,
            inputErrorMessage:'名称须为 1 至 80 个字符',confirmButtonText:'保存',cancelButtonText:'取消'});
          json.name = name.value;
        } catch { return; }
      }
      await this.perform(async () => {
        const item = await this.api(update ? this.existingUrl() : '/api/export-templates',
          {method:update?'PUT':'POST', json});
        if (update) this.layouts[this.selected] = item;
        else this.layouts.push(item);
        this.choose(update ? this.selected : this.layouts.length-1);
        this.$message.success('已保存到我的模板');
      });
    },
    async remove() {
      if (!await this.confirm('确定删除模板「'+this.current.name+'」？用例数据保持不变。')) return;
      this.perform(async () => {
        await this.api(this.existingUrl(), {method:'DELETE'});
        this.layouts.splice(this.selected,1);
        this.choose(0);
      });
    },
    changeField(col, key) {
      if (col.label === this.fields[col.key] || !col.label.trim()) col.label = this.fields[key];
      col.key = key;
      if (key !== 'fixed') col.value = '';
    },
    move(i, delta) {
      const [col] = this.draft.columns.splice(i, 1);
      this.draft.columns.splice(i+delta, 0, col);
    },
    addColumn() {
      this.draft.columns.push({key:'fixed',label:'',value:''});
      this.$nextTick(() => this.$refs.columnList.querySelector('.cx-column:last-child input').focus());
    },
    preview() {
      if (this.issues || !this.count || this.loading) return;
      this.perform(async () => { this.sample = await this.exportCases(this.draft, true); });
    },
    download() {
      this.perform(async () => {
        await this.exportCases(this.draft);
        this.visible = false;
      });
    }
  },
  template:`
  <el-button :disabled="loading" :loading="busy && !visible" @click="open">客户模板</el-button>
  <el-dialog v-model="visible" :title="sample ? '预览 · '+draft.name : '客户模板导出'"
      class="client-excel" width="min(960px, 96vw)" top="5vh" append-to-body destroy-on-close
      :before-close="close" :close-on-click-modal="false">
    <div class="cx-summary">
      <strong>{{scope}} · {{sample ? sample.case_count : count}} 条</strong>
      <span v-if="classification">{{classification}}</span>
      <span v-if="sample">共 {{sample.row_count}} 行 · 预览前 {{sample.rows.length}} 行</span>
      <span v-else>仅调整导出格式，保留原用例</span>
    </div>
    <div v-if="sample" class="cx-table">
      <table aria-label="客户模板导出预览">
        <thead><tr><th v-for="h in sample.headers" :key="h">{{h}}</th></tr></thead>
        <tbody><tr v-for="(row,i) in sample.rows" :key="i">
          <td v-for="(value,j) in row" :key="j">{{value}}</td>
        </tr></tbody>
      </table>
    </div>
    <fieldset v-else-if="draft" :disabled="busy" class="cx-editor">
      <div class="cx-actions">
        <select aria-label="选择模板" class="cx-presets" :value="selected" @change="switchLayout">
          <optgroup label="示例模板">
            <template v-for="(item,i) in layouts" :key="i">
              <option v-if="!item.id" :value="i">{{item.name}}</option>
            </template>
          </optgroup>
          <optgroup label="我的模板" v-if="layouts.some(item=>item.id)">
            <template v-for="(item,i) in layouts" :key="i">
              <option v-if="item.id" :value="i">{{item.name}}</option>
            </template>
          </optgroup>
        </select>
        <input class="cx-name" v-model="draft.name" @keydown.enter="$enter($event, preview)" maxlength="80" aria-label="模板名称" placeholder="模板名称"/>
        <el-button :disabled="!!issues || busy" @click="save(false)">保存模板</el-button>
        <el-button v-if="current.id" link type="primary" :disabled="!!issues || busy" @click="save(true)">另存为</el-button>
        <el-button v-if="current.id" link type="danger" :disabled="busy" @click="remove">删除模板</el-button>
      </div>
      <div class="cx-options">
        <div class="cx-mode" role="group" aria-label="步骤排版">
          <button type="button" :aria-pressed="!draft.per_step" @click="draft.per_step=false">每例一行</button>
          <button type="button" :aria-pressed="draft.per_step" @click="draft.per_step=true">每步一行</button>
        </div>
        <div class="cx-priority">
          <b>优先级映射</b>
          <label v-for="(p,i) in draft.priorities" :key="i">P{{i+1}}
            <input :aria-label="'P'+(i+1)+' 映射'" v-model="draft.priorities[i]" @keydown.enter="$enter($event, preview)" maxlength="80"/>
          </label>
        </div>
      </div>
      <div class="cx-heading"><b>列顺序与内容</b>
        <el-button size="small" @click="addColumn" :disabled="busy || draft.columns.length>=48">添加列</el-button>
      </div>
      <div class="cx-columns" ref="columnList">
        <div class="cx-legend"><span>#</span><span>用例字段</span><span>导出列名</span><span>调整顺序</span></div>
        <div class="cx-column" v-for="(col,i) in draft.columns" :key="i">
          <span>{{i+1}}</span>
          <select :value="col.key" aria-label="用例字段" @change="changeField(col,$event.target.value)">
            <option v-for="(label,key) in fields" :key="key" :value="key">{{label}}</option>
          </select>
          <div class="cx-values">
            <input v-model="col.label" @keydown.enter="$enter($event, preview)" aria-label="导出列名" placeholder="填写列名" maxlength="80"/>
            <input v-if="col.key==='fixed'" v-model="col.value" @keydown.enter="$enter($event, preview)" aria-label="固定值内容" placeholder="固定值，留空为空列" maxlength="1024"/>
          </div>
          <div class="cx-ops">
            <button type="button" aria-label="上移" title="上移" @click="move(i,-1)" :disabled="i===0">↑</button>
            <button type="button" aria-label="下移" title="下移" @click="move(i,1)" :disabled="i===draft.columns.length-1">↓</button>
            <button type="button" aria-label="移除列" title="移除列" @click="draft.columns.splice(i,1)" :disabled="draft.columns.length===1">×</button>
          </div>
        </div>
      </div>
    </fieldset>
    <template #footer>
      <div class="cx-footer">
        <span :class="{'cx-error':issues}">{{issues || (sample ? '导出当前范围的全部数据' : '我的模板仅当前账号可用')}}</span>
        <el-button v-if="sample" @click="sample=null" :disabled="busy">返回配置</el-button>
        <el-button v-else @click="close" :disabled="busy">取消</el-button>
        <el-button v-if="!sample" type="primary" :disabled="!!issues || !count || loading" :loading="busy" @click="preview">预览导出</el-button>
        <el-button v-else type="primary" :disabled="loading" :loading="busy" @click="download">确认导出</el-button>
      </div>
    </template>
  </el-dialog>`
};
