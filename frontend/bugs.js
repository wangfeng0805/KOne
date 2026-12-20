// A Bug is private evidence until the user explicitly links a case or confirms a draft.
window.BugIntake = {
  props: {
    api: {type: Function, required: true}, libraryId: {type: Number, required: true},
    project: {type: String, default: ''}, disabled: Boolean
  },
  emits: ['start', 'linked'],
  setup(props, {emit, expose}) {
    const {ref, computed, watch} = Vue;
    const visible = ref(false), busy = ref(''), error = ref('');
    const url = ref(''), preview = ref(null), selected = ref([]), number = ref('');
    const found = ref(null);
    const fields = computed(() => preview.value?.facts);
    const heading = /(?:结果|实际(?:错误|结果)?|(?:正确)?(?:预期|期望)(?:结果)?|result|(?:actual|expect(?:ed)?)(?:[ \t]+results?)?)/.source;
    const resultPrefix = new RegExp('^(?:[\\[【]' + heading + '[\\]】]:?|' + heading + ':)');
    function resultKey(value) {
      // Mirror the server's comparison when users paste labelled ZenTao fields.
      return (value || '').normalize('NFKC').trim().toLowerCase()
        .replace(resultPrefix, '').replace(/[\s,。!、;:()]+/g, '');
    }
    const canStart = computed(() => {
      const form = fields.value;
      const expected = resultKey(form?.expected);
      return form && form.title.trim() && form.steps.trim() && expected
        && resultKey(form.actual) !== expected
        && (!form.story_id || /^[1-9][0-9]{0,9}$/.test(form.story_id))
        && selected.value.length <= 12 && !props.disabled;
    });
    const groups = computed(() => {
      if (!preview.value) return [];
      const linked = preview.value.linked;
      const others = (found.value || []).filter(row => !linked.some(c => c.id === row.id));
      return [
        {name: 'linked', title: '已关联 ' + linked.length + ' 条用例', items: linked},
        {name: 'other', title: '候选用例', items: others}
      ].filter(g => g.items.length);
    });
    let request = 0;
    function reset() {
      request++;
      error.value = '';
      busy.value = '';
      preview.value = null;
      found.value = null;
      number.value = '';
      selected.value = [];
    }
    watch([() => props.libraryId, () => props.project], reset);
    watch(fields, () => { found.value = null; }, {deep: true});
    function open(link = '') {
      if (props.disabled || busy.value) return;
      reset();
      url.value = link;
      visible.value = true;
      if (link) read();
    }
    expose({open});
    async function post(action, extra, done) {
      if (busy.value) return;
      const marker = ++request;
      busy.value = action;
      error.value = '';
      const json = {url: preview.value?.url || url.value.trim(), library_id: props.libraryId,
                    project: props.project, ...extra};
      try {
        const reply = await props.api('/api/bugs/' + action, {method:'POST', json});
        if (request === marker) done(reply);
      } catch (e) {
        if (request === marker) error.value = e.message || '请求失败，请重试';
      } finally {
        if (request === marker) busy.value = '';
      }
    }
    function read() {
      if (!url.value.trim() || busy.value) return;
      reset();
      return post('preview', {}, reply => { preview.value = reply; });
    }
    function compare(byId) {
      const payload = {facts:fields.value};
      if (byId) payload.case_id = Number(number.value);
      return post('compare', payload, reply => { found.value = reply.items; });
    }
    async function confirm(text, title, button) {
      const marker = request;
      try {
        await ElementPlus.ElMessageBox.confirm(text, title, {
          type:'warning', cancelButtonText:'取消', confirmButtonText:button, closeOnClickModal:false
        });
        return marker === request && visible.value && !props.disabled;
      } catch { return false; }
    }
    async function link(row) {
      const text = '将 Bug #' + preview.value.bug_id + ' 关联到用例 #' + row.id +
        ' 的当前修订，加入“线上漏测”回归清单。此操作会更新共享用例的编号关联和标签，不会附加 Bug 正文。';
      if (!await confirm(text, '确认复用已有用例', '确认关联')) return;
      return post('link', {case_id:row.id, revision:row.revision, confirmed:true}, saved => {
        preview.value.linked = [saved, ...preview.value.linked.filter(c => c.id !== saved.id)];
        ElementPlus.ElMessage.success('已关联用例 #' + saved.id);
        emit('linked', saved.id);
      });
    }
    async function start() {
      if (!canStart.value || busy.value) return;
      const count = selected.value.length;
      const text = '已核对正确预期。将保存当前内容' + (count ? '并下载所选的 ' + count + ' 个附件' : '') +
        '，供小卡分析。请确认资料允许交给当前模型处理，采纳后将随用例共享。';
      if (!await confirm(text, '分析回归缺口', '确认并分析')) return;
      const files = preview.value.files.filter(file => selected.value.includes(file.file_id));
      return post('source', {facts:fields.value, files, confirmed:true}, payload => {
        visible.value = false;
        emit('start', payload);
      });
    }
    return {visible, busy, error, url, number, preview, fields, selected, groups, found, canStart,
            reset, open, read, compare, link, start};
  },
  template: `
    <el-dialog v-model="visible" title="禅道 Bug 转回归用例" class="bug-intake"
       width="min(720px, 95vw)" top="5vh" append-to-body destroy-on-close
       :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @closed="reset">
      <form class="bi-row" @submit.prevent="read">
        <el-input v-model="url" clearable placeholder="禅道 Bug 详情链接或编号" aria-label="禅道 Bug 链接"
          :disabled="!!busy" @input="reset" />
        <el-button type="primary" :loading="busy==='preview'" :disabled="!!busy || !url.trim()" native-type="submit">读取 Bug</el-button>
      </form>
      <p class="bi-help">当前范围 · {{ project==='*' ? '标准通用' : project || '标准通用和待归类' }}　读取时只核对正文、附件清单和已关联用例。</p>
      <template v-if="preview">
        <div class="bi-section">
          <div class="bi-row">
            <a :href="preview.url" target="_blank" rel="noopener noreferrer">Bug #{{ preview.bug_id }} ↗</a>
            <span>{{ preview.linked.length ? '已有回归用例，核对后只补缺口' : '当前范围暂无关联用例' }}</span>
          </div>
          <p v-if="preview.warning" role="status" class="bi-warning">{{preview.warning}}</p>
          <el-form label-position="top" :disabled="!!busy" class="bi-form" id="bug-facts" @submit.prevent="start">
            <el-form-item label="Bug 标题">
              <el-input v-model="fields.title" maxlength="512" placeholder="例如连续提交导致重复退款" />
            </el-form-item>
            <div class="bi-grid">
              <el-form-item label="关联需求 ID">
                <el-input v-model="fields.story_id" maxlength="10" placeholder="仅填数字，可留空" />
              </el-form-item>
              <el-form-item label="影响版本">
                <el-input v-model="fields.version" maxlength="64" placeholder="可留空" />
              </el-form-item>
            </div>
            <el-form-item label="前置条件">
              <el-input v-model="fields.precondition" type="textarea" :autosize="{minRows:1,maxRows:4}" maxlength="5000" placeholder="角色、数据状态或环境" />
            </el-form-item>
            <el-form-item label="复现步骤">
              <el-input v-model="fields.steps" type="textarea" :autosize="{minRows:2,maxRows:7}" maxlength="20000" placeholder="核对触发缺陷的操作" />
            </el-form-item>
            <div class="bi-grid">
              <el-form-item label="实际错误">
                <el-input v-model="fields.actual" type="textarea" :autosize="{minRows:2,maxRows:5}" maxlength="10000" placeholder="线上观察到的异常" />
              </el-form-item>
              <el-form-item label="正确预期">
                <el-input v-model="fields.expected" type="textarea" :autosize="{minRows:2,maxRows:5}" maxlength="10000" placeholder="核对修复后的正确行为" />
              </el-form-item>
            </div>
          </el-form>
          <p v-if="!canStart" class="bi-warning">生成前请核对标题、复现步骤和正确预期。预期须与实际错误不同，关联需求 ID 仅填数字。</p>
          <template v-if="preview.files.length">
            <strong>缺陷附件</strong> · 仅下载勾选项，最多 12 个
            <p class="bi-help">所选附件随采纳的用例保存，供人工回溯。生成测试点时依据上方核对过的内容，避免把错误日志当成正确预期。</p>
            <el-checkbox-group v-model="selected" :max="12" :disabled="!!busy">
              <el-checkbox v-for="f in preview.files" :key="f.file_id" :value="f.file_id" :disabled="!!f.blocked">
                {{f.name}} {{f.size}} {{f.blocked}}
              </el-checkbox>
            </el-checkbox-group>
          </template>
        </div>
        <div class="bi-section">
          <strong>复用已有用例</strong>
          <p class="bi-help">点击查找将用标题、条件、步骤和预期进行语义检索。也可输入编号直接核对。</p>
          <form class="bi-row bi-search" @submit.prevent="compare(true)">
            <el-button plain :disabled="!!busy || !fields.title.trim()" :loading="busy==='compare'" @click="compare(false)">查找相似用例</el-button>
            <el-input v-model.trim="number" placeholder="用例编号" maxlength="10" :disabled="!!busy" aria-label="用例编号"/>
            <el-button :disabled="!!busy || !/^[1-9][0-9]*$/.test(number)" native-type="submit">按编号查找</el-button>
          </form>
          <div v-for="group in groups" :key="group.name" class="bi-group">
            <strong>{{group.title}}</strong>
            <details v-for="c in group.items" :key="c.id">
              <summary>#{{c.id}} {{c.title}} · R{{c.revision}}</summary>
              <p class="bi-help">{{[c.module_path,c.version,c.reason].filter(Boolean).join(' · ')}}</p>
              <p v-if="c.precondition">{{c.precondition}}</p>
              <ol><li v-for="(s,index) in c.steps" :key="index">{{s.step}} → {{s.expected || '预期待补充'}}</li></ol>
              <el-button v-if="group.name==='other' || !c.tags.includes('线上漏测')" size="small" type="primary"
                :disabled="!!busy || disabled" @click="link(c)">关联回归</el-button>
            </details>
          </div>
          <p v-if="found && !groups.some(g=>g.name==='other')" class="bi-help">当前范围没有其他候选用例。</p>
        </div>
      </template>
      <template #footer>
        <p v-if="error" role="alert" class="bi-warning">{{error}}</p>
        <el-button :disabled="!!busy" @click="visible=false">关闭</el-button>
        <el-button v-if="preview" type="primary" :disabled="!!busy || !canStart" :loading="busy==='source'" native-type="submit" form="bug-facts">生成回归测试点</el-button>
      </template>
    </el-dialog>
  `
};
