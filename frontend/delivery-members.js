// Only the single reviewed member is saved. The comparison list stays in this component.
;(() => {
  const key = s => (s || '').trim().toLowerCase()
  function compare(u, info, users, rows, reserved) {
    const account = key(info.zentao)
    if (!rows.length) return {issue:account ? '' : '未填禅道账号', hint:account ? '尚未核对' : ''}
    const exact = account ? rows.filter(r=>key(r.account)===account) : []
    if (exact.length>1) return {issue:'名单中账号重复'}
    if (exact.length && key(exact[0].name)===key(u.name)) return {hint:'一致'}
    const matching=rows.filter(r=>key(r.name)===key(u.name))
    const ambiguous=matching.length>1 || users.filter(m=>key(m.name)===key(u.name)).length>1
    if (ambiguous) return {issue:'姓名重复，请人工核对账号'}
    const hit=matching[0]
    if (!hit) return {issue:exact.length?'账号对应的姓名不符':'名单中未找到该姓名'}
    if (rows.filter(r=>key(r.account)===key(hit.account)).length!==1) return {issue:'名单中账号重复'}
    if (reserved.has(key(hit.account))) return {issue:'建议账号已被其他成员使用'}
    return {issue:account?'账号与名单不符':'未填禅道账号',suggestion:hit.account}
  }
  window.DeliveryMembers={
    props:['d','manager','act','busy','configure'],
    setup(p){
      const {ref,computed,watch}=Vue
      const draft=ref(null), roster=ref([]), comparing=ref(false), raw=ref(''), error=ref('')
      const only=ref(false), team=ref(''), query=ref('')
      const members=computed(()=>{
        const project=p.d.project
        const users=p.d.users.filter(u=>project.roles[u.id])
        const directory=project.member_info||{}
        const reserved=new Set(Object.values(directory).map(v=>key(v.zentao)).filter(Boolean))
        return users.map(u=>{
          const info=directory[u.id]||{}
          const roles=project.roles[u.id],shared=roles.includes('公共账号')||project.shared===u.id
          const tracked=!shared && info.tracked!==false
          const check=p.manager&&!shared?compare(u,info,users,roster.value,reserved):{}
          return {...u,roles,shared,tracked,leader:!!info.leader,region:info.region||'',team:info.team||'',zentao:info.zentao||'',...check}
        })
      })
      const teams=computed(()=>[...new Set(members.value.map(m=>m.team).filter(Boolean))])
      const group=computed(()=>members.value.filter(m=>!team.value||m.team===team.value))
      const issues=computed(()=>group.value.filter(m=>m.issue).length)
      const rows=computed(()=>group.value.filter(m=>(!only.value||m.issue)&&key([m.name,m.username,m.team,m.region,...m.roles].join(' ')).includes(key(query.value))))
      watch(teams,v=>{if(!v.includes(team.value))team.value=''})
      watch(()=>p.manager,ok=>{if(!ok){draft.value=null;comparing.value=false;raw.value='';roster.value=[];only.value=false}})
      function compareList(){
        const lines=raw.value.trim().split(/\r?\n/).filter(x=>x.trim())
        const parsed=[]
        for(const s of lines){
          const parts=s.split(/[\t,，]/).map(v=>v.trim())
          if(!parsed.length&&['账号','禅道账号'].includes(parts[0])&&parts[1]==='姓名')continue
          if(parts.length!==2 || !parts[1] || !parts[0] || /\s/.test(parts[0]) || parts[0].length>100){
            error.value='请逐行提供账号和姓名两列，按制表符或逗号分隔。错误行 '+(lines.indexOf(s)+1)
            return
          }
          parsed.push({account:parts[0],name:parts[1]})
        }
        if(!parsed.length){error.value='请粘贴至少一条有效记录';return}
        roster.value=parsed;comparing.value=false;raw.value=''
      }
      async function save(){
        const {id,leader,region,team,tracked,zentao}=draft.value
        if(await p.act({op:'member_update',id,leader,region,team,tracked,zentao}))draft.value=null
      }
      return {draft,roster,comparing,raw,error,only,team,query,teams,group,issues,rows,save,compareList}
    },
    template:`
    <section class="rd-panel rm-directory">
      <div class="rd-bar">
        <h3>组织成员</h3>
        <span class="rd-tag">{{group.length}} 人 / 统计 {{group.filter(m=>m.tracked).length}} 人</span>
        <span class="rd-spacer"></span>
        <button v-if="manager" class="rd-btn" @click="raw='';error='';comparing=true">核对禅道名单</button>
        <button v-if="manager" class="rd-btn primary" @click="configure(false)">增减成员与岗位</button>
      </div>
      <div class="rd-bar rm-filters">
        <select v-model="team" aria-label="按团队筛选"><option value="">全部团队</option><option v-for="t in teams" :key="t">{{t}}</option></select>
        <input type="search" v-model="query" placeholder="搜索姓名、账号、职能或区域">
        <label v-if="manager"><input type="checkbox" v-model="only">只看有问题的</label>
        <span class="rd-spacer"></span><span class="rd-muted">显示 {{rows.length}} 人</span>
      </div>
      <div v-if="manager" class="rm-notice rd-bar" :class="{warn:issues}">
        <strong>数据检查 · {{issues}} 人需核对</strong>
        <span>{{roster.length?'正在与本页粘贴的 '+roster.length+' 条名单比对。':'暂未载入名单，仅检查个人账号是否已填。'}}</span>
        <button v-if="roster.length" class="rd-link" @click="roster=[]">清除名单</button>
      </div>
      <div class="rd-scroll"><table class="rd-table rm-table">
        <thead><tr><th>姓名</th><th>团队</th><th>职能</th><th>区域</th><th>标记</th><template v-if="manager"><th>数据检查</th><th>操作</th></template></tr></thead>
        <tbody><tr v-for="m in rows" :key="m.id">
          <td><b>{{m.name}}</b><div class="rd-muted">{{m.username}}</div></td>
          <td>{{m.team||'—'}}</td><td>{{m.roles.join('、')}}</td><td>{{m.region||'—'}}</td>
          <td><span v-if="m.leader" class="rd-tag rm-lead">负责人</span> <span :class="m.tracked?'rd-tag':'rd-muted'">{{m.tracked?'统计':'不统计'}}</span></td>
          <template v-if="manager"><td><span :class="m.issue?'rm-issue':'rd-muted'">{{m.issue||m.hint||'—'}}</span><div v-if="m.suggestion" class="rd-muted">建议 {{m.suggestion}}</div></td>
          <td><button class="rd-btn small" @click="draft={...m}">编辑</button></td></template>
        </tr></tbody>
      </table></div>
      <p v-if="!rows.length" class="rd-empty">没有符合筛选条件的成员</p>
      <p class="rd-muted">负责人名下的未完成任务计入待指派，标记本身不授予管理权限。统计标记影响成员负载和个人报表，不改变成员权限、任务归属和整体进度。</p>
      <el-dialog v-model="comparing" width="min(94vw,540px)" append-to-body class="rd-dialog" title="核对禅道名单" @closed="raw=''">
        <form class="rd-fields" @submit.prevent="compareList">
          <div class="rd-wide">从有权使用的名单复制「账号、姓名」两列，用制表符或逗号分隔。只在此页核对，不会上传名单或连接外部服务。请勿粘贴密码。</div>
          <label class="rd-wide">账号和姓名<textarea rows="7" maxlength="120000" v-model="raw" placeholder="demo01,示例成员"></textarea></label>
          <div v-if="error" role="alert" class="rd-wide rm-issue">{{error}}</div>
          <div class="rd-wide rd-bar"><button class="rd-btn primary" type="submit">开始核对</button><button class="rd-btn" type="button" @click="comparing=false">取消</button></div>
        </form>
      </el-dialog>
      <el-dialog :model-value="!!draft" @close="draft=null" :close-on-click-modal="false" title="编辑成员资料" append-to-body width="min(94vw,560px)" class="rd-dialog">
        <form v-if="draft" class="rd-fields" @submit.prevent="save">
          <div class="rd-wide"><b>{{draft.name}}</b>　{{draft.roles.join('、')}}</div>
          <label>所属团队<input maxlength="80" v-model.trim="draft.team"></label>
          <label>所在区域<input maxlength="80" v-model.trim="draft.region"></label>
          <label class="rd-wide">禅道账号<input maxlength="100" v-model.trim="draft.zentao" autocomplete="off"></label>
          <div class="rd-wide rd-bar" v-if="draft.issue">{{draft.issue}} <template v-if="draft.suggestion"><strong>{{draft.suggestion}}</strong>
          <button type="button" class="rd-link" @click="draft.zentao=draft.suggestion">采用建议值</button></template></div>
          <label class="rm-flag"><input type="checkbox" v-model="draft.leader">标记为负责人</label>
          <label class="rm-flag"><input type="checkbox" :disabled="draft.shared" v-model="draft.tracked">计入个人统计</label>
          <div class="rd-wide rd-bar"><button class="rd-btn primary" type="submit" :disabled="busy">保存资料</button><button type="button" class="rd-btn" @click="draft=null">取消</button></div>
        </form>
      </el-dialog>
    </section>`
  }
})()
