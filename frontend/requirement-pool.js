window.RequirementPool = {
  props:['user','api','libraryId','busy'], emits:['lookup','view-case','resume'],
  setup(props,{emit}){
    const {ref,reactive,watch}=Vue;
    const defs=[['title','需求 / 产品'],['story_status','禅道状态'],['done_count','任务进度'],['analysis','分析进度'],['case_count','关联信息'],['operation','操作']];
    let saved;try{saved=JSON.parse(localStorage.getItem('kasi.requirementColumns')||'null');}catch(_){}
    const columns=ref(defs.map(([key,label],i)=>({key,label,index:i,visible:true})));
    if(Array.isArray(saved))columns.value.sort((a,b)=>saved.findIndex(c=>c.key===a.key)-saved.findIndex(c=>c.key===b.key));
    columns.value.forEach(c=>c.visible=saved?.find(x=>x.key===c.key)?.visible!==false);
    const drag=ref(''),sort=ref({key:'',direction:1});
    function saveColumns(){try{localStorage.setItem('kasi.requirementColumns',JSON.stringify(columns.value));}catch(_){}}
    function moveColumn(key){const a=columns.value.findIndex(c=>c.key===drag.value),b=columns.value.findIndex(c=>c.key===key);if(a<0||b<0)return;columns.value.splice(b,0,columns.value.splice(a,1)[0]);saveColumns();}
    function columnStyle(i){const c=columns.value.find(c=>c.index===i);return {order:columns.value.indexOf(c),display:c.visible?'':'none'};}
    const gridStyle=Vue.computed(()=>({gridTemplateColumns:columns.value.filter(c=>c.visible).map(c=>c.index===0?'minmax(210px,2fr)':'minmax(90px,1fr)').join(' ')}));
    const sortedItems=Vue.computed(()=>[...list.value.items].sort((a,b)=>{if(!sort.value.key)return 0;const x=a[sort.value.key],y=b[sort.value.key];return (typeof x==='number'&&typeof y==='number'?x-y:String(x??'').localeCompare(String(y??''),'zh-CN',{numeric:true}))*sort.value.direction;}));
    function sortColumn(key){if(key==='operation')return;sort.value={key,direction:sort.value.key===key?-sort.value.direction:1};}
    const base='/api/platform/requirement-pool';
    const list=ref({items:[],total:0,statuses:[],analyses:[],projects:[],products:[]}), page=ref(1), size=15;
    const filters=reactive({q:'',status:'',analysis:'',project:'',product:''});
    const error=ref(''), loading=ref(false), opened=ref(false), detail=ref(null), detailError=ref('');
    const states={active:'激活',draft:'草稿',reviewing:'评审中',changing:'变更中',closed:'已关闭',
      launched:'已发布',developing:'研发中',developed:'研发完毕',testing:'测试中',tested:'测试完毕',
      projected:'已立项',planned:'已计划',wait:'未开始',verified:'已验收',released:'已发布',unknown:'未获取'};
    const closedReasons={done:'已完成',subdivided:'已细分',duplicate:'重复',postponed:'延期',
      willnotdo:'不做',cancel:'已取消',bydesign:'设计如此'};
    const analyses={queued:'排队中',reading:'读取中',tasks:'待确认资料',analysis:'分析中',decision:'待确认信息',coverage:'待确认测试点',
      generating:'生成中',reviewing:'自检中',drafts:'草稿待审核',partial:'部分完成',completed:'处理完成',failed:'处理失败',interrupted:'已中断',none:'无分析记录'};
    const files={ok:'已读取',pending:'待处理',failed:'读取失败',skipped:'已跳过',error:'读取失败'};
    const label=(map,k)=>map[k]||k||'—';
    const time=value=>value?.replace('T',' ').slice(0,16)||'—';
    const code=r=>r.external ? (/^\d+$/.test(r.external)?'#':'')+r.external : '未编号';
    const progress=r=>'待处理附件 '+r.pending_files+' 份';
    let request=0, selection=0;
    const types={all:'全部需求',UR:'用户需求',SR:'研发需求'};
    const kind=ref('all'), demoMode=ref(!props.user.agents.kasiqa), picked=ref(null);
    const demo=requirementDemoFor(props.user);
    const childrenOf=id=>demo.stories.value.filter(s=>s.ur===id);
    const parentOf=story=>demo.users.find(u=>u.id===story.ur);
    const demoRows=Vue.computed(()=>[
      ...(kind.value==='SR'?[]:demo.users),
      ...(kind.value==='UR'?[]:demo.stories.value)
    ]);
    function kindOf(row){
      if(row.kind)return row.kind;
      const match=String(row.external||'').trim().match(/^(UR|SR)[- _]?[0-9]+$/i);
      // Other IDs can come from the case library's 研发需求 ID field or untyped analysis history.
      return match ? match[1].toUpperCase() : row.case_count>0 ? 'SR' : '';
    }
    function chooseKind(value){
      kind.value=value;
      picked.value=null;
      load();
    }
    function switchSource(){
      ++request; ++selection;
      demoMode.value=!demoMode.value;
      opened.value=false;
      error.value='';
      loading.value=false;
      clear();
    }
    async function load(n=1){
      if(demoMode.value || !props.user.agents.kasiqa)return;
      const id=++request, category=kind.value;
      error.value=''; loading.value=true;
      const params=new URLSearchParams({...filters,library_id:props.libraryId,page:n,size});
      if(category && category!=='all') params.set('kind', category);
      try{
        const data=await props.api(base+'?'+params);
        if(id!==request)return;
        if(!data.items.length && n>1)return load();
        list.value={projects:[],products:[],...data}; page.value=n;
      }catch(e){if(id===request)error.value=e.message;}
      finally{if(id===request)loading.value=false;}
    }
    function clear(){
      Object.assign(filters,{q:'',status:'',analysis:'',project:'',product:''});
      chooseKind('all');
    }
    watch(()=>props.libraryId,()=>{opened.value=false; clear();},{immediate:true});
    async function show(row){
      const id=++selection;
      opened.value=true; detail.value=null; detailError.value='';
      try{
        const data=await props.api(base+'/detail?'+new URLSearchParams({key:row.key,library_id:props.libraryId}));
        if(id===selection) detail.value=data;
      }catch(e){if(id===selection)detailError.value=e.message;}
    }
    function jump(target,id){
      opened.value=false;
      emit(target,id);
    }
    function externalLinkGroups(d){
      const links=d?.external_links||{};
      return [
        ['语雀文档', links.yuque||[]],
        ['飞书文档', links.feishu||[]],
        ['Figma 设计稿', links.figma||[]],
        ['其他链接', links.other||[]],
      ].filter(([,arr])=>arr.length);
    }
    const detailRef=ref(null);
    const canDownload=Vue.computed(()=>Boolean(props.user?.role==='admin' || props.user?.transfer?.download));
    function extractZentaoFileId(src){
      const s=String(src||'').trim();
      const m=s.match(/[?&]fileID=(\d+)/i) || s.match(/file-(?:read|download)-(\d+)/i);
      return m ? Number(m[1]) : 0;
    }
    function resolveImageHref(src, storyUrl){
      const s=String(src||'').trim();
      if(/^https?:\/\//i.test(s)) return s;
      if(storyUrl){
        try{ return new URL(s, storyUrl).href; }catch(_){}
      }
      return '';
    }
    function renderRich(raw, emptyText='禅道暂无描述'){
      if(!raw || !String(raw).trim()) return `<p class="rp-muted">${emptyText}</p>`;
      const esc=s=>String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
      const storyUrl=detail.value?.story_url||'';
      const allowImg=canDownload.value;
      const codeBlocks=[];
      const stripped=String(raw).replace(/\r\n?/g,'\n').replace(/```[^\n]*\n([\s\S]*?)```/g,(_,c)=>{
        const i=codeBlocks.length;
        codeBlocks.push(`<pre class="rp-code">${esc(c)}</pre>`);
        return `\n@@CODE_${i}@@\n`;
      });
      function renderImageTag(alt, rawSrc){
        const src=String(rawSrc||'').replace(/&amp;/g,'&').trim();
        const fid=extractZentaoFileId(src);
        const href=resolveImageHref(src, storyUrl);
        const linkHtml=href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">打开禅道原图 ↗</a>` : '';
        if(fid){
          if(allowImg){
            const openHref=href ? ` href="${esc(href)}"` : '';
            return `<figure class="rp-img-fig"><a class="rp-img-link"${openHref} target="_blank" rel="noopener noreferrer"><img data-zt-file-id="${fid}" alt="${esc(alt||'需求图片 #'+fid)}"/></a><figcaption class="rp-img-cap"><span>图片 #${fid}</span>${linkHtml}</figcaption></figure>`;
          }
          return `<div class="rp-img-fallback">图片 #${fid}（内嵌预览需「下载原件」权限）${linkHtml ? ' · '+linkHtml : ''}</div>`;
        }
        if(/^https?:\/\//i.test(src)){
          return `<figure class="rp-img-fig"><a class="rp-img-link" href="${esc(src)}" target="_blank" rel="noopener noreferrer"><img src="${esc(src)}" alt="${esc(alt||'需求图片')}" loading="lazy" referrerpolicy="no-referrer"/></a></figure>`;
        }
        return `<div class="rp-img-fallback">${esc(alt||'图片')}${linkHtml ? ' · '+linkHtml : ''}</div>`;
      }
      function inline(s){
        const tokens=[];
        const hold=h=>{const i=tokens.length; tokens.push(h); return `@@TOK_${i}@@`;};
        let t=String(s||'');
        t=t.replace(/\[图片:([^\]\s]+)\]/g,(_,src)=>hold(renderImageTag('',src)));
        t=t.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g,(_,alt,src)=>hold(renderImageTag(alt,src)));
        t=t.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,(_,lbl,u)=>hold(`<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(lbl)} ↗</a>`));
        let out=esc(t);
        out=out.replace(/`([^`]+)`/g,'<code>$1</code>');
        out=out.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');
        out=out.replace(/(https?:\/\/[^\s<>"'，。；、）)\]]+)/g,u=>`<a href="${u}" target="_blank" rel="noopener noreferrer">${u} ↗</a>`);
        return out.replace(/@@TOK_(\d+)@@/g,(_,i)=>tokens[Number(i)]);
      }
      const isSep=r=>/^\|?[\s:|-]+\|?$/.test(r.trim()) && r.includes('-');
      const isTableRow=r=>{const tr=r.trim(); return tr.includes('|') && tr.split('|').length>=3;};
      const lines=stripped.split('\n');
      const html=[];
      let inList='', tableRows=[];
      function flushList(){if(inList){html.push(`</${inList}>`); inList='';}}
      function flushTable(){
        if(!tableRows.length)return;
        const rows=tableRows.filter(r=>!isSep(r));
        if(rows.length){
          html.push('<div class="rp-table-wrap"><table class="rp-table">');
          rows.forEach((row,ri)=>{
            const cells=row.trim().replace(/^\||\|$/g,'').split('|');
            const tag=ri===0?'th':'td';
            if(ri===0) html.push('<thead>');
            else if(ri===1) html.push('<tbody>');
            html.push('<tr>'+cells.map(c=>`<${tag}>${inline(c.trim())}</${tag}>`).join('')+'</tr>');
            if(ri===0) html.push('</thead>');
          });
          if(rows.length>1) html.push('</tbody>');
          html.push('</table></div>');
        }
        tableRows=[];
      }
      for(const rawLine of lines){
        const line=rawLine.trim();
        if(/^@@CODE_(\d+)@@$/.test(line)){
          flushList(); flushTable();
          html.push(codeBlocks[Number(line.match(/\d+/)[0])]);
          continue;
        }
        if(isTableRow(line)){
          flushList();
          if(isSep(line) && tableRows.length>=2){
            const nextHeader=tableRows.pop();
            flushTable();
            tableRows.push(nextHeader, rawLine);
          } else {
            tableRows.push(rawLine);
          }
          continue;
        }
        flushTable();
        if(!line){flushList(); continue;}
        const h=line.match(/^(#{1,4})\s+(.+)$/);
        if(h){flushList(); html.push(`<h${Math.min(h[1].length+3,6)}>${inline(h[2])}</h${Math.min(h[1].length+3,6)}>`); continue;}
        const ul=line.match(/^[-*•]\s+(.+)$/);
        if(ul){if(inList!=='ul'){flushList(); html.push('<ul>'); inList='ul';} html.push(`<li>${inline(ul[1])}</li>`); continue;}
        const ol=line.match(/^\d+[.)、]\s+(.+)$/);
        if(ol){if(inList!=='ol'){flushList(); html.push('<ol>'); inList='ol';} html.push(`<li>${inline(ol[1])}</li>`); continue;}
        flushList();
        html.push(`<p>${inline(line)}</p>`);
      }
      flushList(); flushTable();
      return html.join('');
    }
    watch([opened, detail], ([isOpen, d], _, cleanup)=>{
      if(!isOpen || !d || !canDownload.value)return;
      const controller=new AbortController(), urls=[];
      const token=localStorage.getItem('tc_token')||'';
      Vue.nextTick(()=>{
        const root=detailRef.value;
        if(!root)return;
        root.querySelectorAll('img[data-zt-file-id]').forEach(async img=>{
          const fid=img.getAttribute('data-zt-file-id');
          if(!fid || img.dataset.loaded)return;
          img.dataset.loaded='1';
          try{
            const resp=await fetch(base+'/image?file_id='+encodeURIComponent(fid),{
              headers:token?{Authorization:'Bearer '+token}:{},
              signal:controller.signal
            });
            if(!resp.ok) throw Error('status '+resp.status);
            const blob=await resp.blob();
            if(controller.signal.aborted)return;
            const u=URL.createObjectURL(blob);
            urls.push(u);
            img.src=u;
            const link=img.closest('a.rp-img-link');
            if(link && !link.getAttribute('href')) link.href=u;
          }catch(_){
            if(controller.signal.aborted)return;
            img.style.display='none';
            const fig=img.closest('.rp-img-fig');
            if(fig) fig.classList.add('is-broken');
          }
        });
      });
      cleanup(()=>{
        controller.abort();
        urls.forEach(u=>URL.revokeObjectURL(u));
      });
    },{flush:'post'});
    return {types,kind,kindOf,demoMode,demoRows,childrenOf,parentOf,picked,chooseKind,switchSource,
            columns, drag, saveColumns, moveColumn, columnStyle, gridStyle, sortedItems, sortColumn, sort, list,filters,error,loading,page,size,clear,load,show,opened,detail,detailError,detailRef,
            code,progress,label,time,states,closedReasons,analyses,files,jump,externalLinkGroups,renderRich};
  },
  template:`
  <div class="rp">
    <div class="rp-caption">
      <h1>需求池 <small v-if="!error">{{demoMode?'演示数据 · ':''}}{{demoMode?demoRows.length:list.total}} 条</small></h1>
      <div v-if="user.agents.kasiqa">
        <el-button link type="primary" @click="switchSource">{{demoMode?'返回真实数据':'查看演示数据'}}</el-button>
        <el-button v-if="!demoMode" @click="load(page)" :loading="loading">刷新列表</el-button>
      </div>
    </div>
    <p>项目团队提出用户需求（UR），产品团队据此拆分研发需求（SR）并编写 PRD。研发需求用于生成测试用例和技术文档。</p>
    <div class="rp-types" role="group" aria-label="需求分类">
      <button v-for="(name,key) in types" :key="key" :aria-pressed="kind===key" @click="chooseKind(key)">{{name}}</button>
      <el-popover v-if="!demoMode" trigger="click" :width="280" placement="bottom">
        <template #reference><el-button link>分类说明</el-button></template>
        汇总当前库已导入的禅道需求（UR / SR）、我的分析记录和用例关联。优先按导入层级或 UR、SR 编号分类，其他出现在用例「研发需求 ID」中的编号归入研发需求。层级待确认的记录只显示在全部需求中。禅道状态和任务进展以最近读取或导入的记录为准。
      </el-popover>
    </div>
    <article v-if="demoMode" class="rp-panel">
      <div class="rp-example-note">演示数据来自项目 Agent 和产品 Agent，刷新页面后重置，不计入真实需求统计。</div>
      <section v-if="picked" class="rp-example-detail">
        <el-button link type="primary" @click="picked=null">返回分类列表</el-button>
        <h2>{{picked.id}} · {{picked.title}}</h2>
        <template v-if="picked.ur">
          <h3>来源用户需求</h3>
          <button @click="picked=parentOf(picked)">{{picked.ur}} · {{parentOf(picked).title}}</button>
          <p v-if="picked.sample">演示拆分 · PRD 和验收标准为本地示例。</p>
          <h3>PRD 正文</h3><p>{{picked.prd || '待补充'}}</p>
          <h3>验收标准</h3><p>{{picked.checks || '待补充'}}</p>
          <h3>后续交付</h3><p>研发需求确认后，以 PRD 和验收标准为依据生成测试用例和技术文档。</p>
        </template>
        <template v-else>
          <h3>{{picked.url?'需求摘录':'客户原话'}} · {{picked.requester}}</h3><p>{{picked.quote}}</p>
          <a v-if="picked.url" :href="picked.url" target="_blank" rel="noopener noreferrer">查看禅道原文 ↗</a>
          <h3>业务目标</h3><p>{{picked.goal}}</p>
          <h3>关联研发需求</h3>
          <button v-for="sr in childrenOf(picked.id)" :key="sr.id" @click="picked=sr">{{sr.id}} · {{sr.title}}</button>
        </template>
      </section>
      <button v-else v-for="r in demoRows" :key="r.id" class="rp-example-row" @click="picked=r">
        <span class="rp-kind" :data-kind="r.ur?'SR':'UR'">{{r.ur?'研发需求':'用户需求'}}</span>
        <b>{{r.id}}　{{r.title}}</b>
        <span>{{r.ur?'来源 '+r.ur:childrenOf(r.id).length+' 条研发需求'}}</span>
        <span>{{r.status}}</span><span>查看详情 ›</span>
      </button>
    </article>
    <article v-else class="rp-panel">
      <form class="rp-filters" @submit.prevent="load()">
        <el-input aria-label="搜索需求" v-model="filters.q" clearable maxlength="512"
          placeholder="搜索编号、标题、项目、产品或迭代" @clear="load()"/>
        <el-select v-if="list.projects?.length" aria-label="年份项目" v-model="filters.project" placeholder="年份/项目" clearable filterable :value-on-clear="''" @change="load()">
          <el-option v-for="p in list.projects" :key="p" :value="p" :label="p"/>
        </el-select>
        <el-select v-if="list.products?.length" aria-label="所属产品" v-model="filters.product" placeholder="所属产品" clearable filterable :value-on-clear="''" @change="load()">
          <el-option v-for="p in list.products" :key="p" :value="p" :label="p"/>
        </el-select>
        <el-select aria-label="禅道状态" v-model="filters.status" placeholder="禅道状态" clearable :value-on-clear="''" @change="load()">
          <el-option v-for="s in list.statuses" :key="s" :value="s" :label="label(states,s)"/>
        </el-select>
        <el-select aria-label="分析进度" v-model="filters.analysis" placeholder="分析进度" clearable :value-on-clear="''" @change="load()">
          <el-option v-for="s in list.analyses" :key="s" :value="s" :label="label(analyses,s)"/>
        </el-select>
        <div><el-button native-type="submit" type="primary">查询</el-button><el-button @click="clear">重置</el-button></div>
      </form>
      <div v-if="error" role="alert">{{error}} <el-button link @click="load()">重试</el-button></div>
      <div v-else v-loading="loading" class="rp-body">
        <el-popover trigger="click" :width="480"><template #reference><el-button size="small">自定义列</el-button></template><p>勾选显示，拖动调整顺序；排序作用于当前页。</p><div style="display:flex;gap:8px;flex-wrap:wrap"><div v-for="c in columns" :key="c.key" draggable="true" @dragstart="drag=c.key" @dragover.prevent @drop.prevent="moveColumn(c.key)"><el-checkbox v-model="c.visible" @change="saveColumns">{{c.label}}</el-checkbox></div></div></el-popover>
        <div v-if="list.items.length" class="rp-grid rp-head" :style="gridStyle">
          <span v-for="c in columns.filter(c=>c.visible)" :key="c.key" @click="sortColumn(c.key)" :style="{cursor:c.key==='operation'?'default':'pointer'}">{{c.label}} {{sort.key===c.key?(sort.direction===1?'↑':'↓'):(c.key==='operation'?'':'↕')}}</span>
        </div>
        <div v-for="r in sortedItems" class="rp-grid rp-row" :style="gridStyle" :key="r.key">
          <div class="rp-name" :style="columnStyle(0)"><b><span class="rp-kind" :data-kind="kindOf(r)">{{types[kindOf(r)] || '层级待确认'}}</span> {{code(r)}}</b> {{r.title || ''}}
            <small>{{[r.project,r.product,r.executions].filter(Boolean).join(' / ') || (r.job_count?'我的分析':'用例关联')}} · {{time(r.updated_at)}}</small>
          </div>
          <div :style="columnStyle(1)"><span class="rp-mobile">禅道状态</span><span class="rp-state" :class="{known:r.story_status,closed:r.story_status==='closed'}">{{label(states,r.story_status||'unknown')}}</span>
            <small v-if="r.closed_reason">{{label(closedReasons,r.closed_reason)}}</small>
          </div>
          <div :style="columnStyle(2)"><span class="rp-mobile">任务进度</span>
            <template v-if="r.task_count">
              <span :title="'已完成或关闭 '+r.done_count+' 项，共 '+r.task_count+' 项'">{{r.done_count}} / {{r.task_count}}</span>
              <progress aria-label="已完成或关闭的任务" :max="r.task_count" :value="r.done_count"></progress>
            </template><span v-else>—</span>
          </div>
          <div :style="columnStyle(3)"><span class="rp-mobile">分析进度</span><span :class="{'rp-warning':r.analysis==='failed'}">{{label(analyses,r.analysis||'none')}}</span>
            <small v-if="r.pending_files" class="rp-warning">{{progress(r)}}</small>
            <small v-if="r.job_count>1">{{r.job_count}} 次分析</small>
          </div>
          <div :style="columnStyle(4)"><span class="rp-mobile">关联信息</span>{{r.case_count}} 条用例
            <small v-if="r.doc_link_count">{{r.doc_link_count}} 份外链文档</small>
            <small v-if="r.job_count">{{r.doc_count}} 份文档 · {{r.file_count}} 个附件</small>
          </div>
          <el-button :style="columnStyle(5)" link type="primary" @click="show(r)">查看详情</el-button>
        </div>
        <div v-if="!list.items.length && !loading" class="rp-empty">
          <template v-if="filters.q||filters.status||filters.analysis||filters.project||filters.product">没有符合条件的需求 <el-button link type="primary" @click="clear">清空条件</el-button></template>
          <template v-else-if="kind!=='all'"><strong>暂无{{types[kind]}}</strong><p>层级待确认的记录可在「全部需求」中查看。</p></template>
          <template v-else><strong>暂无需求</strong><p>在小卡助手中读取需求，或在用例中填写研发需求编号后，记录会出现在这里。</p></template>
        </div>
        <el-pagination v-if="list.total>size" layout="prev, pager, next" :pager-count="5" :page-size="size" :current-page="page" :total="list.total" @current-change="load"/>
      </div>
    </article>
    <el-drawer v-if="!demoMode" v-model="opened" title="需求详情" size="min(680px, 100vw)" destroy-on-close class="rp-detail">
      <p v-if="detailError" role="alert">{{detailError}}</p>
      <p v-else-if="!detail">正在读取需求…</p>
      <template v-else>
        <h2><span class="rp-kind" :data-kind="kindOf(detail)">{{types[kindOf(detail)] || '层级待确认'}}</span> {{code(detail)}} {{detail.title}}</h2>
        <div class="rp-line">
          <span>禅道状态 · {{label(states,detail.story_status||'unknown')}}</span>
          <span v-if="detail.stage && detail.stage!==detail.story_status">阶段 · {{label(states,detail.stage)}}</span>
          <span v-if="detail.closed_reason">关闭原因 · {{label(closedReasons,detail.closed_reason)}}</span>
          <span v-if="detail.priority">优先级 P{{detail.priority}}</span>
          <a v-if="detail.story_url" :href="detail.story_url" target="_blank" rel="noopener noreferrer">打开禅道 ↗</a>
        </div>
        <p>{{[detail.project,detail.product,detail.product_line].filter(Boolean).join(' / ')}}　更新于 {{time(detail.updated_at)}}</p>
        <p v-if="detail.executions || detail.opened_by || detail.assigned_to" style="font-size:13px;color:#586b83">
          <span v-if="detail.executions">关联迭代：{{detail.executions}}　</span>
          <span v-if="detail.opened_by">创建：{{detail.opened_by}} ({{detail.opened_date || '—'}})　</span>
          <span v-if="detail.assigned_to">指派：{{detail.assigned_to}}</span>
        </p>
        <section v-if="externalLinkGroups(detail).length">
          <h3>关联外部文档</h3>
          <div v-for="[groupName, urls] in externalLinkGroups(detail)" :key="groupName" style="margin-bottom:6px">
            <strong style="font-size:13px">{{groupName}} ({{urls.length}})</strong>
            <div v-for="u in urls" :key="u" style="font-size:13px;word-break:break-all">
              <a :href="u" target="_blank" rel="noopener noreferrer">{{u}} ↗</a>
            </div>
          </div>
        </section>
        <section v-if="detail.imported_at" ref="detailRef">
          <h3>{{kindOf(detail)==='UR'?'用户需求描述':'需求描述'}}</h3>
          <div class="rp-md" v-html="renderRich(detail.description)"></div>
          <p v-if="detail.requested_date">客户期望上线日期　{{detail.requested_date}}</p>
          <h3>验收标准</h3>
          <div class="rp-md" v-html="renderRich(detail.acceptance)"></div>
          <small>禅道快照 · {{time(detail.imported_at)}} 导入</small>
        </section>
        <section v-if="detail.job_count">
          <h3>最近分析 · {{label(analyses,detail.analysis)}}</h3>
          <span class="rp-warning" v-if="detail.pending_files">{{progress(detail)}}</span>
          <div class="rp-line"><span>{{detail.points}} 个测试点</span><span>{{detail.drafts}} 条草稿</span><span>已采纳 {{detail.accepted}} 条</span></div>
          <h3>关联研发任务 · {{detail.task_count}}</h3>
          <small v-if="detail.task_count">已完成或关闭 {{detail.done_count}} 项，共 {{detail.task_count}} 项</small>
          <div class="rp-line" v-for="t in detail.tasks" :key="t.id">
            <a v-if="t.url" :href="t.url" target="_blank" rel="noopener noreferrer">#{{t.id}} {{t.name}} ↗</a>
            <b v-else>#{{t.id}} {{t.name}}</b>
            <span>{{t.owner}}</span><span>{{t.status || '状态未知'}}</span>
          </div>
          <h3 v-if="detail.doc_count || detail.file_count">文档与附件</h3>
          <div class="rp-line" v-for="s in detail.sources">
            <a v-if="s.url" :href="s.url" target="_blank" rel="noopener noreferrer">{{s.title}} ↗</a>
            <span v-else>{{s.title}}</span><span>{{label(files,s.status)}}</span>
          </div>
          <div class="rp-line" v-for="f in detail.files">
            <span>{{f.name}}</span><span>{{label(files,f.status)}}</span>
          </div>
        </section>
        <h3>当前关联用例 · {{detail.case_count}}</h3>
        <p v-if="!detail.case_count">当前库暂无关联用例</p>
        <div v-for="c in detail.cases" :key="c.id" class="rp-case">
          <div class="rp-line">
            <small>#{{c.id}} · R{{c.revision}}</small>
            <el-button type="primary" link @click="jump('view-case',c.id)">{{c.title}}</el-button>
          </div>
          <small v-if="c.bug_ids">关联缺陷 · {{c.bug_ids}}</small>
          <small v-for="url in c.story_urls" :key="url">研发需求（Story） · {{url}}</small>
          <small v-for="url in c.task_urls" :key="url">研发任务（Task） · {{url}}</small>
          <small v-if="c.prd_doc">产品文档 · {{c.prd_doc}}</small>
          <small v-if="c.design_doc">技术方案 · {{c.design_doc}}</small>
        </div>
        <h3 v-if="detail.job_count">我的分析记录 · {{detail.job_count}}</h3>
        <div class="rp-line" v-for="j in detail.jobs" :key="j.id">
          <span>{{time(j.updated_at)}}</span><span>{{label(analyses,j.status)}}</span>
          <el-button link type="primary" :disabled="busy" @click="jump('resume',j.id)">打开分析</el-button>
        </div>
      </template>
    </el-drawer>
  </div>`
};
