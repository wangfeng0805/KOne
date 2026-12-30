// A status refresh is local. Only the explicit confirmation can send a ZIP to Feishu.
window.ReportArchive = {
  name: 'ReportArchive',
  props: {api: Function, report: Object},
  setup(props) {
    const {ref, watch, onBeforeUnmount} = Vue
    const info = ref(null), busy = ref(''), error = ref(''), open = ref(false), consent = ref(false)
    const labels = {uploading:'上传中', unknown:'回执待核对', unverified:'待核验', mismatch:'内容不一致', verified:'已核验'}
    const hints = {
      disabled:'当前资料库未启用飞书归档。可按原权限本地导出。',
      unknown:'请在目标文件夹按文件名核对。系统不会重复上传。',
      unverified:'文件已上传，请核对飞书下载权限后重新核验。',
      mismatch:'请检查飞书文件是否被替换。系统不会覆盖原件。',
      uploading:'请稍后刷新归档状态，勿重复上传。'
    }
    let generation = 0
    function close() {
      open.value = consent.value = false
    }
    function useReceipt(data) {
      if (data.version !== props.report.version || data.revision !== props.report.revision) {
        throw new Error('报告版本已变化，请重新打开报告。')
      }
      info.value = data
    }
    async function request(action) {
      if (busy.value || props.report.status !== 'signed') return
      if (action === 'upload' && (!open.value || !consent.value || info.value?.status !== 'ready')) return
      if (action === 'verify' && !info.value?.can_verify) return
      const mark = generation, path = '/api/execution/reports/' + props.report.id + '/archive'
      const opts = {quiet:true}
      if (action !== 'load') {
        const {revision, version, destination} = info.value
        Object.assign(opts, {method:'POST', json:{revision, version, destination, confirmed:true}})
      }
      busy.value = action
      error.value = ''
      try {
        const data = await props.api(action === 'verify' ? path + '/verify' : path, opts)
        if (mark === generation) useReceipt(data)
      } catch (err) {
        if (mark !== generation) return
        info.value = null
        error.value = err.message || '未收到归档结果，请刷新归档状态。'
        // A lost response may follow a successful upload. Never retry a write.
        if (action !== 'load' && err.status !== 403 && err.status !== 401) {
          try {
            const data = await props.api(path, {quiet:true})
            if (mark === generation) useReceipt(data)
          } catch { /* Leave the last error and a manual status retry. */ }
        }
      } finally {
        if (mark === generation) {
          close()
          busy.value = ''
        }
      }
    }
    watch([() => props.report.id, () => props.report.revision, () => props.report.version,
      () => props.report.status, () => props.report.library_id], () => {
      generation++
      info.value = null
      busy.value = error.value = ''
      close()
      request('load')
    }, {immediate:true})
    onBeforeUnmount(() => generation++)
    return {info, busy, error, open, consent, labels, hints, close, request}
  },
  template: `
    <section v-if="report.status==='signed'" class="report-archive" aria-label="飞书归档" :aria-busy="!!busy">
      <div class="ec-actions" aria-live="polite">
        <strong>飞书归档</strong>
        <span v-if="!info && busy">正在读取归档状态…</span>
        <span v-if="info && labels[info.status]" :class="['ec-mode',info.status==='verified'?'ec-passed':'ec-blocked']">{{labels[info.status]}}</span>
        <el-button v-if="info?.status==='ready'" :disabled="!!busy" type="primary" plain @click="open=true">归档到飞书</el-button>
        <el-button v-if="info?.can_verify" :loading="busy==='verify'" @click="request('verify')">重新核验</el-button>
        <el-button v-if="(!info && !busy) || info?.status==='uploading'" :loading="busy==='load'" @click="request('load')">刷新归档状态</el-button>
      </div>
      <p v-if="error" class="ec-error" role="alert">{{error}}</p>
      <p v-if="info && hints[info.status] && !error">{{hints[info.status]}}</p>
      <template v-if="info?.filename">
        <p>{{info.folder}} · {{info.filename}}</p>
        <p v-if="!info.can_verify && !['unknown','uploading'].includes(info.status)">原归档目标当前不可用，请联系管理员核对。</p>
        <details>
          <summary>查看归档记录</summary>
          <p>版本 {{info.version}} · 修订 R{{info.revision}} · {{info.size.toLocaleString()}} 字节</p>
          <p v-if="info.verified_at">核验时间 {{new Date(info.verified_at * 1000).toLocaleString()}}</p>
          <p>签核包 SHA-256 <code>{{info.sha256}}</code></p>
        </details>
      </template>
      <el-dialog v-if="info?.status==='ready'" v-model="open" title="确认归档到飞书" class="ra-dialog"
        width="min(94vw,480px)" append-to-body :show-close="!busy" :close-on-press-escape="!busy"
        :close-on-click-modal="false" @close="close">
        <p><strong>{{report.name}}</strong> · {{report.version}} · 修订 R{{report.revision}}</p>
        <p>目标文件夹 <strong>{{info.folder}}</strong></p>
        <p>将上传已签核的报告和证据 ZIP，含已保存的截图。请先在本地核对文字和图片均已脱敏，并确认文件夹成员可查看这些内容。</p>
        <label><input type="checkbox" v-model="consent" :disabled="!!busy">我已核对报告和截图，授权上传到上述文件夹</label>
        <template #footer>
          <el-button :disabled="!!busy" @click="close">取消</el-button>
          <el-button type="primary" :loading="busy==='upload'" :disabled="!consent" @click="request('upload')">确认上传</el-button>
        </template>
      </el-dialog>
    </section>`
}
