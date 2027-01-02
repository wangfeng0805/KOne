// A report belongs to one open dialog and the exact inputs confirmed by the user.
window.PrdPrecheck = {
  props: ['api','path','request','delivery','disabled','restricted'],
  emits: ['decision','reload'],
  setup(p, {emit}) {
    const {ref,computed,watch,onBeforeUnmount,inject}=Vue
    const mode=inject('modelMode', ref('hybrid'))
    const modeName=computed(()=>({local:'本地',cloud:'云端',hybrid:'混合',chatgpt:'ChatGPT'})[mode.value])
    const report=ref(null), error=ref(null), busy=ref(false), skipped=ref(false), changed=ref(false)
    const blocked=computed(()=>p.disabled || !p.request || busy.value)
    let active
    function clear() {
      active?.abort()
      active=null
      busy.value=false
      skipped.value=false
      report.value=null
      error.value=null
      emit('decision',null)
    }
    watch([()=>p.request,()=>p.path,()=>p.restricted],()=>{
      if (report.value || busy.value || skipped.value) changed.value=true
      clear()
    })
    onBeforeUnmount(()=>active?.abort())
    function skip() {
      if(blocked.value || !p.delivery || report.value || skipped.value)return
      clear()
      changed.value=false
      skipped.value=true
      emit('decision',{request:p.request})
    }
    async function run(event) {
      if(blocked.value || p.restricted || event.detail>1)return
      if(p.delivery && !event.currentTarget.form.reportValidity())return
      clear()
      changed.value=false
      busy.value=true
      const request=p.request
      const controller=active=new AbortController()
      try {
        const result=await p.api(p.path,{
          method:'POST',json:{...request,confirmed:true},quiet:true,signal:controller.signal,
        })
        // 用户可能在分析期间换版。即使旧请求已经返回，也不能用它解锁新版本的提交按钮。
        if(controller.signal.aborted)return
        if(!['local','ai'].includes(result?.mode) || !Array.isArray(result.findings)
          || !Array.isArray(result.warnings) || (p.delivery && !result.token))throw Error('预检结果不完整，请重试。')
        const cited=new Map()
        for(const item of result.findings){
          const rule=item.rule
          if(rule?.title)cited.set(JSON.stringify([rule.title,rule.revision,rule.location]),
            {kind:'rule',title:rule.title,revision:rule.revision,location:rule.location,usage:'cite'})
        }
        report.value={...result,sources:[...cited.values()]}
        emit('decision',{request,token:result.token})
      } catch(e) {
        if(controller.signal.aborted)return
        error.value={message:e.message || '预检失败，请重试。',status:e.status}
      } finally {
        if(active===controller){busy.value=false;active=null}
      }
    }
    return {mode,modeName,report,error,busy,skipped,changed,blocked,run,skip}
  },
  template:`
    <section class="prd-check" aria-label="PRD 预检">
      <div class="prd-check-head">
        <strong>{{ delivery ? '送审前检查' : '检查已保存的 PRD 正文' }}</strong>
        <div class="prd-check-actions">
          <el-button type="primary" :plain="!!report || skipped" :disabled="blocked || restricted" @click="run">
            {{ busy ? '预检中…' : error ? '重试' : report ? '重新预检' : delivery ? 'AI 预检' : '开始预检' }}
          </el-button>
          <el-button v-if="delivery && !report" :disabled="blocked || skipped" @click="skip">跳过预检</el-button>
        </div>
      </div>
      <slot/>
      <p v-if="restricted">预检需要平台产品、测试或管理员权限。可跳过预检并人工核对。</p>
      <template v-else>
        <p>当前模型模式为{{ modeName }}。预检使用{{ delivery ? '需求、验收标准及 PRD 正文' : '正文' }}的脱敏文字节选和有权引用的现行规则，只在本机分析，不会发送到云端模型。模型不可用时，仅按规则检查。</p>
        <p v-if="!report && !skipped">检查规则冲突、需求漏项和异常边界。不会发送图片、读取外链、修改正文或自动送审。</p>
      </template>
      <p v-if="delivery && !request && !disabled">请填写 PRD 正文或链接，或添加评审版本。</p>
      <p v-if="error" role="alert" class="prd-check-error">
        {{ error.message }}
        <el-button v-if="!delivery && error.status===409" type="primary" link @click="$emit('reload')">重新加载正文</el-button>
      </p>
      <div role="status">
        <p v-if="busy">正在核对文字节选与现行规则…</p>
        <p v-else-if="skipped">本次已跳过预检，请人工核对后确认提交。</p>
        <p v-else-if="changed && delivery" class="prd-check-warn">送审材料已变化，请重新预检或跳过。</p>
        <p v-else-if="report" class="prd-check-summary">
          <strong>{{ report.mode==='ai' ? 'AI 预检' : '本地检查' }}</strong> · {{ report.rule_count ? '匹配 '+report.rule_count+' 条规则' : '未匹配到可引用的现行规则' }} · {{ report.findings.length }} 项待核对
        </p>
      </div>
      <template v-if="report">
        <ai-receipt :result="report" :sources="report.sources"></ai-receipt>
        <div v-if="report.warnings.length" class="prd-check-warn">
          <p v-for="(warning,i) in report.warnings" :key="i">{{ warning }}</p>
        </div>
        <p v-if="!report.findings.length">本次检查未列出具体问题，仍需人工核对完整需求。</p>
        <article class="prd-check-item" v-for="(item,i) in report.findings" :key="i">
          <div class="prd-check-title">
            <span :data-level="item.level">{{ item.level }}风险</span>
            <b>{{ item.category }}</b><strong>{{ item.title }}</strong>
          </div>
          <p>{{ item.detail }}</p>
          <blockquote v-if="item.quote">
            <b>原文 · {{ item.document }}</b>
            <p>{{ item.quote }}</p>
          </blockquote>
          <blockquote v-if="item.rule">
            <b>现行规则 · {{ [item.rule.title, item.rule.location, item.rule.version, 'R'+item.rule.revision].filter(Boolean).join(' · ') }}</b>
            <p>{{ item.rule.quote }}</p>
          </blockquote>
          <p class="prd-check-advice"><b>修改建议</b>　{{ item.suggestion }}</p>
        </article>
        <p>预检结果仅供参考。{{ delivery ? '请核对风险后确认提交，或修改材料后重新预检。' : '请返回编辑器核对并手动修改。' }}</p>
      </template>
    </section>`
}
