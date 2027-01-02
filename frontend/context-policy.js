(() => {
  const url = '/api/home/context-policy'
  const defaults = {active_days: 180, history_days: 365, knowledge_days: 0, experience_days: 0}
  const fields = [
    {key: 'active_days', label: '活跃上下文', min: 1},
    {key: 'history_days', label: '完整历史', min: 1},
    {key: 'knowledge_days', label: '项目知识', min: 0},
    {key: 'experience_days', label: '已审核经验', min: 0},
  ]

  window.ContextPolicy = {
    props: {api: {type: Function, required: true}},
    emits: ['saved'],
    setup(props, {emit}) {
      const {ref, computed, onMounted} = Vue
      const current = ref(null), form = ref({})
      const busy = ref(false), conflict = ref(false), error = ref(''), saved = ref(false)
      const dirty = computed(() => current.value && fields.some(({key}) => form.value[key] !== current.value[key]))
      const invalid = computed(() => {
        if (!current.value) return ''
        for (const {key, label, min} of fields) {
          const value = form.value[key]
          if (!Number.isInteger(value) || value < min || value > 3650) {
            return label + '请填写 ' + min + ' 至 3650 之间的整数'
          }
        }
        return form.value.active_days > form.value.history_days ? '完整历史天数不能少于活跃天数' : ''
      })
      const canSave = computed(() => dirty.value && !invalid.value && !busy.value && !conflict.value)
      function edit() {
        saved.value = false
        error.value = ''
      }
      function reset(values) {
        edit()
        form.value = {...current.value, ...values}
      }
      async function request(write = false) {
        if (busy.value || (write && !canSave.value)) return
        busy.value = true
        edit()
        try {
          const options = write ? {method: 'PUT', json: {...form.value}} : {cache: 'no-store'}
          current.value = await props.api(url, {...options, quiet: true})
          reset()
          conflict.value = false
          if (write) {
            saved.value = true
            emit('saved', {...current.value})
          }
        } catch (err) {
          if (err.status === 409) conflict.value = true
          error.value = err.message || (write ? '保存策略失败，请重试' : '读取策略失败，请重试')
        } finally {
          busy.value = false
        }
      }
      onMounted(() => request())
      return {fields, defaults, current, form, busy, conflict, error, saved, dirty, invalid, canSave, edit, reset, request}
    },
    template: `
      <form class="k-context-policy" novalidate :aria-busy="busy" @submit.prevent="request(true)">
        <h3>上下文保留策略</h3>
        <p>适用于所有用户。活跃期和完整历史均从任务最后活动时间算起，完整历史包含活跃期。</p>
        <p>首页「最近」最长支持一年（365 天）。完整历史期限较短时，按完整历史期限展示。</p>
        <template v-if="current">
          <div class="k-context-policy-fields">
            <label v-for="field in fields" :key="field.key">
              {{field.label}}
              <span>
                <input type="number" :name="field.key" :aria-label="field.label + '天数'"
                  v-model.number="form[field.key]" :min="field.min" max="3650" step="1"
                  :disabled="busy || conflict" @input="edit" required>
                {{field.min === 0 && form[field.key] === 0 ? '长期' : '天'}}
              </span>
            </label>
          </div>
          <p>项目知识和已审核经验填 0 表示长期保留。这两项的天数只限制任务中的推荐和引用，原始业务记录仍保留。</p>
          <p v-if="!invalid && form.history_days < current.history_days" role="alert">
            缩短完整历史后，超期任务将从「最近」移除。清理后的任务上下文无法恢复。
          </p>
        </template>
        <div class="k-context-policy-actions">
          <span v-if="error || invalid" role="alert">{{error || invalid}}</span>
          <span v-else role="status">{{busy ? '处理中…' : saved ? '策略已保存' : dirty ? '尚未保存' : ''}}</span>
          <button v-if="!current || conflict" type="button" :disabled="busy" @click="request()">重新加载</button>
          <template v-if="current">
            <button type="button" :disabled="busy || conflict" @click="reset(defaults)">恢复默认</button>
            <button type="button" :disabled="!dirty || busy || conflict" @click="reset()">撤销更改</button>
            <button type="submit" :disabled="!canSave">保存策略</button>
          </template>
        </div>
      </form>`,
  }
})()
