// The run owns one draft. Never replay a creation request after a lost response.
window.ExecutionDefect = {
  name: 'ExecutionDefect',
  props: {api: Function, run: Object},
  emits: ['changed', 'retest'],
  setup(props, {emit}) {
    const {ref, computed, watch, onBeforeUnmount, nextTick} = Vue
    const saved = ref(null), form = ref({}), busy = ref(''), action = ref('')
    const error = ref(''), note = ref(''), number = ref(''), copyBox = ref(null), manualCopy = ref('')
    const fields = ['title', 'steps', 'priority', 'severity', 'opened_build']
    const dirty = computed(() => saved.value && fields.some(k => form.value[k] !== saved.value[k]))
    const bugId = computed(() => Number(number.value.trim().match(/^(?:bug\s*-?\s*)?#?([1-9]\d{0,9})$/i)?.[1]))
    const levels = ['致命','严重','一般','轻微']
    const states = {active:'激活', resolved:'已解决', closed:'已关闭'}
    const reasons = {fixed:'已修复', duplicate:'重复单', bydesign:'设计如此', external:'外部原因',
      notrepro:'无法重现', postponed:'延期处理', willnotfix:'不予解决', tostory:'转为需求'}
    let generation = 0
    function load(data) {
      saved.value = data
      form.value = {...data}
      action.value = number.value = error.value = note.value = manualCopy.value = ''
    }
    watch(() => props.run.id, () => {
      generation++
      busy.value = ''
      load(props.run.defect)
    }, {immediate:true})
    onBeforeUnmount(() => generation++)
    watch(() => props.run.defect, data => {
      if (!data || busy.value || data.revision < (saved.value?.revision || 0)) return
      if (saved.value?.revision === data.revision && saved.value.status === data.status) return
      if (dirty.value && data.status === 'draft') {
        error.value = '草稿已在其他页面更新。请先复制当前内容，再重新打开记录核对。'
        return
      }
      load(data)
    })
    async function request(op, json) {
      if (busy.value) return
      const mark = generation
      busy.value = op
      error.value = note.value = ''
      const path = '/api/execution/runs/' + props.run.id + '/defect'
      try {
        const data = await props.api(op === 'save' ? path : path + '/' + op,
          {method:op === 'save' ? 'PUT' : 'POST', json, quiet:true})
        if (mark !== generation) return
        load(data)
        if (op === 'save') note.value = '草稿已保存，请核对脱敏后的内容。'
        emit('changed')
      } catch (e) {
        if (mark !== generation) return
        error.value = e.message || '未收到操作结果，请重新打开运行记录核对。'
        if (op === 'submit') {
          action.value = ''
          if (!e.status || (e.status >= 500 && e.status !== 503)) {
            saved.value = {...saved.value, status:'submitting'}
            error.value = '请先核对提交结果。' + (e.message || '')
          }
          emit('changed')
        }
      } finally {
        if (mark === generation) busy.value = ''
      }
    }
    function save() {
      const data = form.value
      if (!data.title.trim() || !data.steps.trim()) {
        error.value = '请填写标题和复现说明。'
        return
      }
      if (!/^(?:[1-9]\d{0,9}|trunk)?$/.test(data.opened_build.trim())) {
        error.value = '影响版本请填禅道版本编号或 trunk，也可以留空。'
        return
      }
      const json = {revision:saved.value.revision, product_id:saved.value.product_id}
      fields.forEach(k => { json[k] = data[k] })
      request('save', json)
    }
    function confirm() {
      if (dirty.value || !action.value) return
      const json = {revision:saved.value?.revision || 0, confirmed:true}
      if (action.value === 'link') {
        if (!bugId.value || bugId.value > 2147483647) {
          error.value = '请输入有效的禅道 Bug 编号，如 #123。'
          return
        }
        json.bug_id = bugId.value
      }
      request(action.value, json)
    }
    async function copy() {
      const data = form.value, mark = generation
      const text = [data.title, 'P' + data.priority + ' · ' + levels[data.severity - 1] +
        (data.opened_build ? ' · 影响版本 ' + data.opened_build : ''), data.steps].join('\n\n')
      try {
        await navigator.clipboard.writeText(text)
        if (mark === generation) note.value = '已复制草稿。'
      } catch {
        if (mark !== generation) return
        manualCopy.value = text
        note.value = '浏览器未允许自动复制，请手动复制选中的草稿。'
        await nextTick()
        copyBox.value?.select()
      }
    }
    return {saved, form, busy, action, dirty, error, note, number, manualCopy, copyBox,
      levels, states, reasons, request, save, confirm, copy}
  },
  template: `
    <section class="execution-defect" aria-label="禅道缺陷" :aria-busy="!!busy">
      <div class="xd-line">
        <strong>禅道缺陷</strong>
        <template v-if="!saved">
          <el-button v-if="!action" type="primary" plain :loading="busy==='draft'" @click="request('draft')">起草禅道缺陷</el-button>
          <el-button v-if="!action" :disabled="!!busy" @click="action='link'">关联已有 Bug</el-button>
        </template>
        <template v-else-if="saved.status==='linked'">
          <a :href="saved.url" target="_blank" rel="noopener noreferrer">Bug #{{ saved.bug_id }} ↗</a>
          <span>{{ states[saved.bug_status] }}{{ saved.resolution ? ' · ' + (reasons[saved.resolution] || saved.resolution) : '' }}</span>
        </template>
        <span v-else>{{ saved.status==='submitting' ? '提交中' : saved.status==='unknown' ? '待核对' :
          (saved.source==='ai' ? 'AI 起草' : '按执行记录整理') + (dirty ? ' · 未保存' : ' · 待审核') }}</span>
      </div>
      <p v-if="!saved">根据本次失败证据整理草稿，核对后再决定是否提交。截图和附件不会上传。</p>
      <template v-else-if="saved.status==='linked'">
        <p v-if="saved.fix_version">修复版本 <strong>{{ saved.fix_version }}</strong> · 复测会保留本次失败记录。</p>
        <p v-else>禅道标明已修复并填写解决版本后，刷新即可发起复测。</p>
        <div class="xd-line">
          <el-button :loading="busy==='refresh'" @click="request('refresh')">刷新修复版本</el-button>
          <el-button v-if="saved.fix_version" type="primary" :disabled="!!busy || !!error"
           @click="$emit('retest',saved.fix_version)">复测原用例</el-button>
        </div>
      </template>
      <template v-else-if="saved.status==='submitting'">
        <p>正在等待禅道回执，请稍后核对，勿重复提单。</p>
        <el-button :loading="!!busy" @click="request('draft')">查看提交结果</el-button>
      </template>
      <template v-else>
        <template v-if="saved.status==='draft'">
          <p>禅道产品 {{ saved.product_id ? '#' + saved.product_id : '尚未映射' }} · 提交前请核对证据并移除敏感信息。</p>
          <el-form class="xd-form" label-position="top" :disabled="!!busy || !!action" @submit.prevent>
            <el-form-item label="缺陷标题"><el-input v-model="form.title" maxlength="255" /></el-form-item>
            <el-form-item label="复现步骤、实际结果、预期与证据">
              <el-input type="textarea" v-model="form.steps" :autosize="{minRows:5,maxRows:12}" maxlength="20000" />
            </el-form-item>
            <div class="xd-fields">
              <el-form-item label="优先级">
                <el-select v-model="form.priority"><el-option v-for="n in 4" :key="n" :label="'P'+n" :value="n" /></el-select>
              </el-form-item>
              <el-form-item label="严重程度">
                <el-select v-model="form.severity"><el-option v-for="(v,i) in levels" :key="i" :label="v" :value="i+1" /></el-select>
              </el-form-item>
              <el-form-item label="影响版本（选填）">
                <el-input v-model="form.opened_build" placeholder="版本编号或 trunk" maxlength="10" />
              </el-form-item>
            </div>
          </el-form>
          <p v-if="!saved.submit_enabled && !saved.error">可保存或复制草稿。在线提交需要管理员配置禅道地址、产品映射和专用写入账号。</p>
          <p v-else-if="dirty">修改后请先保存，再提交或关联。</p>
        </template>
        <div v-if="!action" class="xd-line xd-actions">
          <el-button v-if="saved.status==='draft'" :type="dirty ? 'primary' : 'default'" :disabled="!!busy" :loading="busy==='save'" @click="save">保存草稿</el-button>
          <el-button :disabled="!!busy" @click="copy">复制草稿</el-button>
          <el-button v-if="saved.status==='draft' && saved.submit_enabled" type="primary" :disabled="!!busy || dirty" @click="action='submit'">提交到禅道</el-button>
          <el-button :disabled="!!busy || dirty" @click="action='link'">关联已有 Bug</el-button>
        </div>
      </template>
      <div v-if="action" class="xd-confirm">
        <p v-if="action==='submit'">将在禅道产品 #{{ saved.product_id }} 中创建「{{ saved.title }}」。只发送已保存的文字和缺陷属性，不上传截图或附件。</p>
        <template v-else>
          <p>关联后不能改绑。请核对同一产品下的 Bug 编号，系统仅查询原单。</p>
          <el-input v-model="number" aria-label="禅道 Bug 编号" placeholder="如 #123" :disabled="!!busy" />
        </template>
        <div class="xd-line">
          <el-button :disabled="!!busy" @click="action='';error=''">取消</el-button>
          <el-button type="primary" :loading="!!busy" @click="confirm">{{ action==='link' ? '确认关联' : '确认提交' }}</el-button>
        </div>
      </div>
      <p v-if="error || saved?.error" class="xd-warning" role="alert">{{ error || saved.error }}</p>
      <p v-if="note" role="status">{{ note }}</p>
      <textarea v-if="manualCopy" ref="copyBox" aria-label="手动复制草稿" rows="4" readonly :value="manualCopy" />
    </section>`
}
