// Join only by the keys in the current workspace. A plan may cover several stories.
;(() => {
  const byId = list => new Map(list.map(x=>[x.id,x]))
  function group(list) {
    const result = new Map()
    for (const row of list) {
      if (!result.has(row.story_id)) result.set(row.story_id,[])
      result.get(row.story_id).push(row)
    }
    return id => result.get(id) || []
  }
  const done = t => t.status==='已完成'
  const key = v => String(v||'').trim().toLowerCase()
  const label = x => x ? '#'+x.id+' '+x.title : ''
  const describe = x => x ? label(x)+' · '+x.status : ''
  const releaseState = r => !r.s ? '' : r.s.status==='已发布' ? '已发布' :
    r.s.status!=='已验收' ? '未发布' : r.v ? '待发版' : '待关联版本'
  const outcomes = {passed:'通过',failed:'失败',blocked:'阻塞',unexecuted:'未执行',skipped:'跳过'}
  const problem = p => !p || !p.total || p.total!==p.passed
  const planLabel = p => !p ? '计划不可用' : !p.total ? '暂无用例' : p.passed+' / '+p.total+' 通过'
  const outcomeText = p => Object.entries(outcomes).map(([k,v])=>v+' '+(p[k]||0)).join(' · ')
  const chips = {
    全部:()=>true,
    未拆分:r=>!r.s && !['已拒绝','已发布'].includes(r.requests[0].status),
    未排期:r=>r.s && !r.it,
    缺测试任务:r=>r.s && !r.qa && !['已验收','已发布'].includes(r.s.status),
    未关联计划:r=>r.qa && !r.pid,
    计划未通过:r=>r.pid && problem(r.plan),
    '未关闭 Bug':r=>r.openBugs.length,
    待验收:r=>r.s?.status==='测试完毕',
    待测试:r=>r.qa.status==='未开始',
    测试中:r=>r.qa.status==='进行中',
    已完成:r=>done(r.qa),
    有失败:r=>r.plan?.failed,
    有阻塞:r=>r.plan?.blocked
  }
  function rowsOf(d,testing) {
    const users = byId(d.users), requests = byId(d.requests), iterations = byId(d.iterations)
    const versions = byId(d.versions), plans = byId(d.can_qa ? d.plans : [])
    const tasks = group(d.tasks), bugs = group(d.bugs.filter(b=>b.category==='迭代'))
    const used = new Set(), rows = []
    for (const s of d.stories) {
      const children=tasks(s.id), qa=children.find(t=>t.type==='测试')
      if (testing && !qa) continue
      const ids=[...new Set([s.request_id,...(s.linked_request_ids||[])])]
      ids.forEach(id=>used.add(id))
      const it=iterations.get(s.iteration_id), v=versions.get(it?.version_id)
      const pid=d.can_qa ? s.plan_id || qa?.tracking_plan_id : 0
      const tester=qa?.done_by || qa?.assignee
      const openBugs=bugs(s.id).filter(b=>b.status!=='已关闭')
      rows.push({s,qa,it,v,pid,plan:plans.get(pid),requests:ids.map(id=>requests.get(id)).filter(Boolean),
        owner:users.get(tester)?.name || (tester?'成员 #'+tester:'未指派'),tasks:children,bugs:bugs(s.id),openBugs,
        acceptance:children.find(t=>t.type==='产品验收'),finished:children.filter(done).length,
        canTrack:!!(qa && d.can_qa && qa.assignee===d.me && !s.plan_id && !done(qa) && it?.status==='进行中'),
        canReport:d.project.roles?.[d.me]?.length && it?.status==='进行中' && ['测试可启动','测试中','测试完毕'].includes(s.status)})
    }
    if (!testing) for (const u of d.requests) {
      if (!used.has(u.id)) rows.push({requests:[u],tasks:[],bugs:[],openBugs:[]})
    }
    for (const r of rows) {
      const objects=[...r.requests,r.s,r.it,r.v,...r.tasks,...r.bugs,r.plan]
      r.text=key([...objects.map(label), r.s?.module, r.owner].join(' '))
      r.id=r.s?.id || r.requests[0].id
    }
    return rows.sort((a,b)=>b.id-a.id)
  }

  // Keep spreadsheet applications from treating titles as formulas.
  function saveCSV(filename,rows) {
    const cell=v=>{
      let text=String(v??'')
      if (/^\s*[=+@-]/.test(text)) text="'"+text
      return '"'+text.replaceAll('"','""')+'"'
    }
    const link=document.createElement('a')
    const csv=rows.map(r=>r.map(cell).join(',')).join('\r\n')
    link.href=URL.createObjectURL(new Blob(['\uFEFF'+csv],{type:'text/csv;charset=utf-8'}))
    link.download=filename+'.csv'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(link.href),2000)
  }

  window.DeliveryTrace={
    name:'DeliveryTrace',props:['page','d','open','go','busy','act','focusId'],
    setup(p) {
      const {ref,computed,watch}=Vue
      const testing=computed(()=>p.page==='测试总览')
      const selected=ref('全部'), mine=ref(false), q=ref(''), iteration=ref(p.focusId||0)
      const limit=ref(50), editing=ref(null), choice=ref(0), error=ref(''), planSearch=ref('')
      const all=computed(()=>rowsOf(p.d,testing.value))
      const filtered=computed(()=>{
        const needle=key(q.value)
        return all.value.filter(r=>(!iteration.value || r.it?.id===iteration.value)
          && (!mine.value || r.qa?.assignee===p.d.me) && r.text.includes(needle))
      })
      const filters=computed(()=>{
        const names=testing.value?['全部','待测试','测试中','已完成']:['全部','未拆分','未排期','缺测试任务']
        if (p.d.can_qa) {
          names.push('未关联计划','计划未通过')
          if (testing.value) names.push('有失败','有阻塞')
        }
        names.push('未关闭 Bug')
        if (!testing.value) names.push('待验收')
        return names.map(name=>({name,n:filtered.value.filter(chips[name]).length}))
      })
      const rows=computed(()=>filtered.value.filter(chips[selected.value]))
      const summary=computed(()=>{
        const plans=byId(rows.value.map(r=>r.plan).filter(Boolean))
        const result={plans:plans.size,total:0}
        for (const plan of plans.values()) {
          for (const k of ['total',...Object.keys(outcomes)]) result[k]=(result[k]||0)+(plan[k]||0)
        }
        return result
      })
      watch([selected,q,iteration,mine],()=>limit.value=50)
      watch(()=>p.d.can_qa,()=>{selected.value='全部'; editing.value=null})
      const dirty=computed(()=>mine.value || iteration.value || q.value || selected.value!=='全部')
      function reset(){mine.value=false; iteration.value=0; q.value=''; selected.value='全部'}
      function edit(r) {
        editing.value=r
        choice.value=r.pid||0
        planSearch.value=''
        error.value=''
      }
      const options=computed(()=>p.d.can_qa?p.d.plans.filter(x=>x.id===choice.value ||
        key([label(x),x.product,x.version].join(' ')).includes(key(planSearch.value))):[])
      const candidate=computed(()=>options.value.find(x=>x.id===choice.value))
      async function track(){
        const row=editing.value
        if (!row || p.busy) return
        const updated=await p.act({op:'task_track_plan',id:row.qa.id,plan_id:choice.value},p.d.project)
        if (updated) editing.value=null
        else error.value='未能确认跟踪结果，请关闭窗口，刷新后核对任务及计划状态。'
      }
      function download(){
        const proj=p.d.project, project=proj.kind==='product'?'':proj.title
        const head=['产品','交付项目','用户需求','研发需求','模块','迭代','版本','任务','测试负责人']
        if (p.d.can_qa) head.push('计划关系','测试计划','计划结果')
        head.push('迭代 Bug','产品验收','发布状态')
        const list=xs=>xs.map(describe).join('、')
        saveCSV((project||proj.product)+'-'+p.page,[head,...rows.value.map(r=>{
          const cells=[proj.product,project,list(r.requests),describe(r.s),r.s?.module,describe(r.it),describe(r.v),list(r.tasks),r.owner]
          if (p.d.can_qa) cells.push(r.pid?(r.s.plan_id?'已关联':'跟踪中'):'',label(r.plan),
            r.plan?outcomeText(r.plan):r.pid?'计划不可用':'')
          return [...cells,list(r.bugs),describe(r.acceptance),releaseState(r)]
        })])
      }
      return {testing,filters,selected,mine,q,iteration,rows,summary,limit,dirty,reset,download,releaseState,label,planLabel,outcomeText,
        problem,outcomes,editing,choice,planSearch,options,candidate,error,edit,track}
    },
    template:`
    <div class="rd-trace">
      <section class="rd-panel rdt-controls">
        <div class="rd-bar">
          <input type="search" aria-label="搜索跟踪记录" placeholder="搜索编号、需求、模块、任务或计划" v-model="q">
          <select v-model="iteration" aria-label="按迭代筛选">
            <option :value="0">全部迭代</option>
            <option v-for="it in d.iterations" :key="it.id" :value="it.id">{{it.title}}</option>
          </select>
          <label v-if="testing"><input type="checkbox" v-model="mine"> 指派给我</label>
          <button class="rd-link" v-if="dirty" @click="reset">重置筛选</button>
          <span class="rd-spacer"></span>
          <button class="rd-btn" v-if="testing && d.can_qa" @click="go('测试计划')">测试计划</button>
          <button class="rd-btn" :disabled="!rows.length" @click="download">导出 CSV</button>
        </div>
        <div class="rdt-filters" role="group" aria-label="跟踪状态">
          <button v-for="f in filters" :key="f.name" :aria-label="f.name" :aria-pressed="selected===f.name"
            @click="selected=f.name">{{f.name}} <b>{{f.n}}</b></button>
        </div>
      </section>

      <section class="rdt-stats rd-panel" v-if="testing && d.can_qa && summary.plans">
        <div><span>通过用例 · {{summary.plans}} 份计划</span><strong>{{summary.passed}} / {{summary.total}}</strong></div>
        <div class="rdt-distribution">
          <div v-if="summary.total" class="rdt-track" :aria-label="outcomeText(summary)" role="img">
            <i v-for="(v,k) in outcomes" :key="k" :class="k" :style="{flex:summary[k]}"></i>
          </div>
          <div class="rdt-legend"><span v-for="(v,k) in outcomes" :key="k"><i :class="k"></i>{{v}} <b>{{summary[k]}}</b></span></div>
          <small>按当前筛选结果汇总。同一计划只计一次，跳过不算通过。</small>
        </div>
      </section>
      <section class="rd-panel rdt-grid">
        <header class="rd-bar">
          <h3>{{testing?'测试任务':'需求链路'}} <span>{{rows.length}}</span></h3>
          <span class="rd-muted" v-if="!testing || d.can_qa">{{testing?'按任务统计，测试任务执行人可在完成前跟踪计划。':'每条研发需求一行，尚未拆分的用户需求单独列出。'}}</span>
          <span v-if="!d.can_qa" class="rd-muted">查看计划结果需平台测试权限。</span>
        </header>
        <div class="rd-scroll" v-if="rows.length">
          <table class="rd-table">
            <thead><tr>
              <th v-if="!testing">用户需求</th><th>{{testing?'测试任务 / 负责人':'研发需求'}}</th>
              <th>{{testing?'研发需求 / 迭代':'迭代 / 版本'}}</th><th v-if="!testing">任务</th>
              <th v-if="d.can_qa">测试计划</th><th>迭代 Bug</th><th>{{testing?'操作':'验收 / 发布'}}</th>
            </tr></thead>
            <tbody><tr v-for="r in rows.slice(0,limit)" :key="r.id">
              <td v-if="!testing" data-col="用户需求">
                <div v-for="u in r.requests" :key="u.id">
                  <button class="rd-link" @click="open(u.id)">{{label(u)}}</button>
                  <small>{{u.status}}</small>
                </div>
              </td>
              <td v-if="testing" data-col="测试任务">
                <button class="rd-link" @click="open(r.qa.id)">{{label(r.qa)}}</button>
                <small>{{r.owner}} · {{r.qa.end||'未设截止日期'}}</small>
                <span class="rd-tag" :class="{ok:r.qa.status==='已完成'}">{{r.qa.status==='未开始'?'待测试':r.qa.status==='进行中'?'测试中':'已完成'}}</span>
                <small v-if="r.qa.status==='未开始' && (r.it?.status!=='进行中'||r.s.status!=='测试可启动')">{{r.it?.status!=='进行中'?'等待启动迭代':'等待开发或设计确认'}}</small>
              </td>
              <td :data-col="testing?'研发需求 / 迭代':'研发需求'">
                <template v-if="r.s">
                  <button class="rd-link" @click="open(r.s.id)">{{label(r.s)}}</button>
                  <small>{{r.s.module}} · {{r.s.status}}</small>
                  <button v-if="testing && r.it" class="rd-link" @click="go('执行总览',r.it.id)">{{r.it.title}}</button>
                </template>
                <button v-else class="rd-link" @click="go('需求与工单',r.id)">查看需求</button>
              </td>
              <td v-if="!testing" data-col="迭代 / 版本">
                <template v-if="r.it">
                  <button class="rd-link" @click="go('执行总览',r.it.id)">{{r.it.title}}</button>
                  <small v-if="!r.v">未关联版本</small>
                  <div v-else><button class="rd-link" @click="open(r.v.id)">{{r.v.title}}</button></div>
                </template>
                <span v-else>{{r.s?'未排期':'—'}}</span>
              </td>
              <td v-if="!testing" data-col="任务">
                <template v-if="r.s">
                  <button class="rd-link" @click="go(r.tasks.length?'任务与测试':'研发需求',r.s.id)">{{r.tasks.length?r.finished+' / '+r.tasks.length+' 完成':'未拆任务'}}</button>
                  <small v-if="!r.qa">缺测试任务</small>
                  <small v-else>测试 · {{r.qa.status}}</small>
                </template>
                <span v-else>—</span>
              </td>
              <td v-if="d.can_qa" data-col="测试计划">
                <template v-if="r.pid">
                  <button class="rd-link" v-if="r.plan" @click="go('测试计划',r.pid)">{{label(r.plan)}}</button>
                  <small>{{r.s.plan_id?'已关联':'跟踪中'}}</small>
                  <span class="rd-tag" :title="r.plan?outcomeText(r.plan):''" :class="problem(r.plan)?'warn':'ok'">{{planLabel(r.plan)}}</span>
                  <small v-if="r.plan && problem(r.plan)">{{outcomeText(r.plan)}}</small>
                </template>
                <span v-else>{{r.qa?'未关联计划':'—'}}</span>
                <div v-if="testing && r.canTrack">
                  <button class="rd-link" @click="edit(r)" :disabled="busy">{{r.pid?'调整跟踪':'跟踪计划'}}</button>
                </div>
              </td>
              <td data-col="迭代 Bug">
                <template v-if="r.bugs.length">
                  <details>
                    <summary class="rd-link">{{r.bugs.length}} 个</summary>
                    <div v-for="b in r.bugs" :key="b.id">
                      <button class="rd-link" @click="open(b.id)">{{label(b)}} · {{b.status}}</button>
                    </div>
                  </details>
                  <small v-if="!r.openBugs.length">全部关闭</small>
                  <div v-else class="rdt-alert">{{r.openBugs.length}} 未关闭</div>
                </template>
                <span v-else>—</span>
              </td>
              <td v-if="testing" data-col="操作">
                <button class="rd-btn small" @click="go('任务与测试',r.s.id)">查看任务</button>
                <div v-if="r.canReport"><button class="rd-link" @click="go('Bug 管理',-r.s.id)">提交迭代 Bug</button></div>
              </td>
              <td v-else data-col="验收 / 发布">
                <template v-if="r.s">
                  <button v-if="r.acceptance" class="rd-link" @click="open(r.acceptance.id)">{{r.acceptance.status==='已完成'?'已验收':r.s.status==='测试完毕'?'待验收':'等待测试'}}</button>
                  <small v-else>未安排验收</small>
                  <small>{{releaseState(r)}}</small>
                </template>
                <span v-else>—</span>
              </td>
            </tr></tbody>
          </table>
        </div>
        <div v-else class="rd-empty">
          <span v-if="dirty">暂无符合条件的记录。 <button class="rd-link" @click="reset">清除筛选</button></span>
          <template v-else-if="testing">暂无测试任务。<button class="rd-link" @click="go('任务与测试')">查看任务与测试</button></template>
          <template v-else>暂无需求。<button class="rd-link" @click="go('需求与工单')">查看需求与工单</button></template>
        </div>
        <button class="rd-btn" v-if="rows.length>limit" @click="limit+=50">加载更多（已显示 {{limit}} / {{rows.length}}）</button>
      </section>
      <el-dialog :model-value="!!editing" class="rd-dialog rdt-dialog" title="跟踪计划" width="min(94vw,520px)"
        append-to-body @close="editing=null" :close-on-click-modal="false">
        <form v-if="editing && d.can_qa" @submit.prevent="track">
          <strong>{{label(editing.qa)}}</strong>
          <p class="rd-muted">完成测试时将正式关联所选计划，届时须有有效用例且全部通过。此前可更换或取消跟踪。</p>
          <input type="search" aria-label="搜索测试计划" placeholder="搜索计划名称、编号、产品或版本" v-model="planSearch" @keydown.enter.prevent>
          <select v-model="choice" aria-label="选择跟踪计划">
            <option :value="0">{{editing.pid?'取消跟踪':'请选择计划'}}</option>
            <option v-if="choice && !candidate" disabled :value="choice">原计划不可用</option>
            <option v-for="plan in options" :key="plan.id" :value="plan.id">{{[label(plan),plan.product,plan.version].filter(Boolean).join(' · ')}}</option>
          </select>
          <p v-if="candidate" class="rd-context">{{candidate.total?outcomeText(candidate):'暂无用例'}}</p>
          <p role="alert" v-if="error">{{error}}</p>
          <div class="rd-bar"><span class="rd-spacer"></span>
            <button type="button" class="rd-btn" @click="editing=null">取消</button>
            <button class="rd-btn primary" :disabled="busy || choice===(editing.pid||0) || (!!choice && !candidate)">保存跟踪</button>
          </div>
        </form>
      </el-dialog>
    </div>`
  }
})()
