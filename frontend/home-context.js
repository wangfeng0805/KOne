// The rail is an index. Fetch a fresh, permission-checked detail before every preview;
// only the display preference is written to browser storage.
window.HomeContext = (() => {
  const {ref, computed, watch, onBeforeUnmount, nextTick, h} = Vue;
  const labels = {chat:'首页对话',job:'测试任务',product:'产品问题',document:'文档分析',import:'导入记录'};
  const tools = {prompt:'常用提问',skill:'技能',all:'全部功能',memory:'我的记忆'};
  const icons = {
    pane:'M3 3h18v18H3zM9 3v18', add:'M5 12h14M12 5v14',
    write:'M20 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h7M8 16l1-4 10-10 3 3-10 10z',
    search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6',
    grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
    arrow:'m9 6 6 6-6 6', folder:'M2 5h7l3 3h10v12H2z',
    pin:'m14 3 7 7-3 1-4 4v4l-9-9h4l4-4zM9 15l-6 6',
    trash:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
    chat:'M4 4h16v13H9l-5 4zM8 9h8m-8 4h4',
    job:'M3 6l2 2 4-4M3 16l2 2 4-4M13 7h8m-8 10h8',
    document:'M5 3h10l4 4v14H5zM14 3v5h5M9 12h6m-6 4h5',
    refresh:'M20 4v6h-6m6 0a8 8 0 1 0-1.5 7', more:'M5 12h.1M12 12h.1M19 12h.1'
  };
  const HcxIcon = ({name}) => h('svg',{viewBox:'0 0 24 24','aria-hidden':true},
    h('path',{d:icons[name]||icons.chat,'stroke-width':name==='more'?3.5:1.75}));
  const shortDate = new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric'});
  const fullDate = new Intl.DateTimeFormat('zh-CN');
  function stamp(value){
    if(!value)return '';
    const date=new Date(value);
    return (date.getFullYear()===new Date().getFullYear()?shortDate:fullDate).format(date);
  }
  const days = n => n ? n+' 天' : '长期';
  const blank = () => ({items:[],total:0,folders:[],projects:[],policy:null});
  const pageSize=30;

  return {
    components:{HcxIcon,LocalEditor:window.HomeLocal.Editor},
    props:['api','user','libraryId','state','desk','canQa','capabilities','locked','hasAttachment','confirmWrite'],
    emits:['tool','start','resume','updated','removed'],
    setup(p,{emit,expose}){
      const local=Vue.inject('homeLocal');
      const editor=ref(null);
      const granting=computed(()=>!!editor.value?.granting);
      const media=window.matchMedia('(max-width:1023px)');
      const narrow=ref(media.matches), collapsed=ref(false), drawer=ref(false), toolOpen=ref(false);
      const open=computed(()=>narrow.value?drawer.value:!collapsed.value);
      const storageKey=()=> 'kone.context.folded.'+p.user.id;
      const resize=()=>{narrow.value=media.matches; drawer.value=false};
      media.addEventListener('change',resize);
      function toggle(){
        if(narrow.value) drawer.value=!drawer.value;
        else {
          collapsed.value=!collapsed.value;
          try {localStorage.setItem(storageKey(),collapsed.value?'1':'0')} catch {}
        }
      }
      function runTool(key){
        drawer.value=false;
        emit('tool',key);
      }

      const visibleTools=computed(()=>p.capabilities.length?tools:{skill:tools.skill,all:tools.all,memory:tools.memory});
      const data=ref(blank()), query=ref(''), folderId=ref(0);
      const appending=ref(false), sentinel=ref(null);
      const loading=ref(false), problem=ref(''), more=ref(false), searchBox=ref(null), scroll=ref(null);
      const folder=id=>data.value.folders.find(f=>f.id===id);
      const visibleFolders=computed(()=>data.value.folders.filter((f,i)=>i<4 || f.id===folderId.value || more.value));
      const mode=ref(''), detail=ref(null), form=ref({}), saving=ref(false), error=ref('');
      const currentFolder=computed(()=>folder(detail.value?.folder_id));
      const dialogTitle=computed(()=>({
        view:'任务详情',edit:'编辑任务',rename:'重命名对话',fork:'以此新建',folder:form.value.id?'编辑项目':'新建项目'
      })[mode.value]);
      let timer, fetchId=0, session=0, previewId=0;
      const url=(suffix='',args={})=>'/api/home/contexts'+suffix+'?'+new URLSearchParams({library_id:p.libraryId,...args});
      const taskPath=(row=detail.value)=>'/'+encodeURIComponent(row.key);
      const read=path=>p.api(path,{quiet:true});
      const write=(path,method,json)=>p.api(path,{method,json,quiet:true});

      // A single menu for all rows, always bound to the clicked row and its revision.
      const menu=ref(null), menuBox=ref(null), renameInput=ref(null);
      function dismissMenu(restore=false){
        const anchor=menu.value?.anchor;
        menu.value=null;
        if(restore)anchor?.focus({preventScroll:true});
      }
      watch([open,loading,()=>p.locked],()=>dismissMenu());
      watch(menu,(value,_,cleanup)=>{
        if(!value)return;
        const outside=e=>{
          // Let the trigger's click close its own menu; pointerdown would reopen it.
          if(value.anchor.hasAttribute('aria-haspopup')&&value.anchor.contains(e.target))return;
          if(!menuBox.value?.contains(e.target))dismissMenu();
        };
        const hide=()=>dismissMenu();
        document.addEventListener('pointerdown',outside,true);
        document.addEventListener('focusin',outside,true);
        window.addEventListener('resize',hide);
        cleanup(()=>{
          document.removeEventListener('pointerdown',outside,true);
          document.removeEventListener('focusin',outside,true);
          window.removeEventListener('resize',hide);
        });
      });
      async function showMenu(row,event){
        if(saving.value||loading.value)return;
        const anchor=event.currentTarget;
        if(menu.value?.anchor===anchor&&event.type==='click')return dismissMenu(true);
        const rect=anchor.getBoundingClientRect();
        const pointer=event.type==='contextmenu'&&(event.clientX||event.clientY);
        const x=pointer?event.clientX:rect.right, y=pointer?event.clientY:rect.bottom;
        menu.value={row,anchor};
        await nextTick();
        const box=menuBox.value;
        if(!box||menu.value?.anchor!==anchor)return;
        box.style.left=Math.max(6,Math.min(x,innerWidth-box.offsetWidth-6))+'px';
        box.style.top=Math.max(6,Math.min(y,innerHeight-box.offsetHeight-6))+'px';
        (box.querySelector('button:enabled')||box).focus({preventScroll:true});
      }
      function stepMenu(direction){
        const items=[...menuBox.value.querySelectorAll('button:enabled')];
        items[(items.indexOf(document.activeElement)+direction+items.length)%items.length]?.focus();
      }
      function menuAction(action){
        const row=menu.value.row;
        dismissMenu(true);
        if(action==='pin')return saveTask({pinned:!row.pinned},row);
        if(action==='delete')return remove(false,row);
        detail.value=row;
        form.value={title:row.title};
        mode.value='rename'; error.value='';
      }

      function refresh(){
        clearTimeout(timer);
        if(scroll.value)scroll.value.scrollTop=0;
        return fetchList(false);
      }
      function loadMore(){
        if(!loading.value&&!appending.value&&data.value.has_more)return fetchList(true);
      }
      // Observe only the end of this rail, including when the mobile drawer reopens.
      // Keep a keyboard-accessible button as a fallback on browsers without an observer.
      watch(sentinel,(el,_,cleanup)=>{
        if(!el||!window.IntersectionObserver)return;
        const observer=new IntersectionObserver(([entry])=>{
          if(entry.isIntersecting&&el===sentinel.value&&open.value)loadMore();
        },{root:scroll.value,rootMargin:'0px 0px 150px'});
        observer.observe(el);
        cleanup(()=>observer.disconnect());
      },{flush:'post'});
      async function fetchList(append){
        const request=++fetchId;
        const params={scope:'recent',q:query.value.trim(),folder_id:folderId.value,page_size:pageSize};
        if(append)params.after=data.value.items.at(-1).key;
        loading.value=!append; appending.value=append; problem.value='';
        try{
          const list=await read(url('',params));
          if(request!==fetchId)return;
          if(append){
            const seen=new Set(data.value.items.map(r=>r.key));
            // Another window may have moved the anchor or removed a task from this list.
            // Restart instead of rendering stale rows or requesting the same batch again.
            if(list.policy.history_days!==data.value.policy.history_days||list.total<data.value.total||
              list.items.some(r=>seen.has(r.key))){
              clearRows();
              return refresh();
            }
            list.items=data.value.items.concat(list.items);
          }
          data.value=list;
          if(folderId.value&&!folder(folderId.value))return selectFolder(0);
        }catch(e){
          if(request!==fetchId)return;
          if(folderId.value&&e.status===404){
            if(p.state.folderId===folderId.value&&!p.state.threadKey)p.state.folderId=0;
            return selectFolder(0);
          }
          // The anchor may have expired, moved or become inaccessible since the last batch.
          if(append&&e.status===409){
            clearRows();
            return refresh();
          }
          if(!append||e.status===401||e.status===403)data.value=blank();
          problem.value=data.value.items.length?'加载更多任务失败。':e.message||'加载任务失败。';
        }finally{
          if(request===fetchId)loading.value=appending.value=false;
        }
      }
      expose({refresh,folder,editFolder});
      function clearRows(){
        data.value={...data.value,items:[],has_more:false,total:0};
        loading.value=true; appending.value=false; problem.value='';
      }
      function selectFolder(id){
        folderId.value=id;
        query.value='';
        clearRows();
        refresh();
      }
      // A task can also be resumed from history, without clicking its project.
      watch(()=>p.state.folderId,id=>{
        if(folderId.value!==id)selectFolder(id||0);
      });
      async function enterFolder(id){
        const token=session;
        if(saving.value||p.locked)return;
        if(id!==p.state.folderId){
          if(!await canLeave()||token!==session||p.locked)return;
          emit('start',id);
        }
        selectFolder(id);
      }
      function search(){
        ++fetchId; clearTimeout(timer);
        clearRows(); timer=setTimeout(refresh,220);
      }
      function focusSearch(){
        if(!open.value)toggle();
        nextTick(()=>searchBox.value?.focus());
      }
      function close(){
        ++previewId; mode.value=''; detail.value=null; form.value={}; error.value='';
      }
      // Ignore late responses after changing libraries, switching account or leaving home.
      function reset(){
        ++fetchId; ++session; clearTimeout(timer); dismissMenu(); close();
        saving.value=false; data.value=blank(); drawer.value=toolOpen.value=more.value=false;
      }
      onBeforeUnmount(()=>{reset(); media.removeEventListener('change',resize)});
      watch(()=>[p.libraryId,p.user.id],()=>{
        reset();
        try{collapsed.value=localStorage.getItem(storageKey())==='1'}catch{collapsed.value=false}
        selectFolder(0);
      },{immediate:true});

      async function preview(row){
        const id=++previewId;
        mode.value='view'; detail.value=null; error.value='';
        try{
          const result=await read(url('/'+encodeURIComponent(row.key)));
          if(id===previewId)detail.value=result;
        }catch(e){
          if(id===previewId){
            error.value=e.message;
            if(e.status===404 || e.status===403)refresh();
          }
        }
      }
      function editFolder(f){
        if(saving.value)return;
        form.value=f?{...f}:{name:'',project_id:0,knowledge:''};
        mode.value='folder'; error.value='';
      }
      function editTask(fork){
        const d=detail.value;
        // Fork with a positive field list. No implicit transfer of target, approvals, IDs or answers.
        form.value=fork ? {title:'',draft:'',version:'',folder_id:d.folder_id,method:d.method||''} :
          {title:d.title,version:d.version||'',folder_id:d.folder_id,method:d.method||'',progress:d.progress||'',next_step:d.next_step||''};
        mode.value=fork?'fork':'edit'; error.value='';
      }
      async function mutate(action){
        if(saving.value)return;
        const token=session;
        saving.value=true; error.value='';
        const valid=()=>token===session;
        try{await action(valid)}
        catch(e){
          if(valid()){
            error.value=e.message;
            if(!mode.value||e.status===404 || e.status===403){
              // Permission may have been revoked while the editor was open.
              detail.value=null; form.value={}; mode.value='view';
              refresh();
            }else if(e.status===409)refresh();
          }
        }finally{if(valid())saving.value=false}
      }
      async function canLeave(){
        return !p.locked&&(!p.state.input?.trim()||await p.confirmWrite(
          '切换任务会清除输入框里尚未发送的内容，确定切换吗？','当前有未发送的内容','清除并切换'));
      }
      function start(){
        mutate(async valid=>{
          if(await canLeave()&&valid()&&!p.locked){
            drawer.value=false;
            emit('start',folderId.value);
          }
        });
      }
      function resume(fork){
        mutate(async valid=>{
          if(!await canLeave()||!valid()||p.locked)return;
          const payload={revision:detail.value.revision};
          if(fork){
            const {title,version,folder_id,method,draft}=form.value;
            if(!draft.trim())return;
            Object.assign(payload,{title:title.trim()||Array.from(draft.trim()).slice(0,100).join(''),version,folder_id,method,draft:draft.trim()});
          }
          const result=await write(url(taskPath()+(fork?'/fork':'/resume')),'POST',payload);
          if(!valid())return;
          if(p.locked){error.value='当前任务正在处理，请稍后从侧栏继续。';refresh();return}
          close(); drawer.value=false;
          if(fork)selectFolder(result.folder_id||0);
          else refresh();
          emit('resume',result);
        });
      }
      function saveFolder(addSources=false){
        if(granting.value)return;
        mutate(async valid=>{
          const {name,project_id,knowledge,id,revision}=form.value;
          const fields={name:name.trim(),knowledge};
          const saved=id?await write(url('/folders/'+id),'PUT',{...fields,revision}):
            await write(url('/folders'),'POST',{...fields,project_id});
          if(!valid())return;
          if(addSources)form.value=saved;
          else close();
          // Editing a different folder must not move the active chat or its next question.
          if(!p.locked&&!p.state.input.trim()&&(!id||(!p.state.task&&!p.state.turns.length))){
            if(p.state.folderId!==saved.id)emit('start',saved.id);
            selectFolder(saved.id);
          }else refresh();
        });
      }
      function saveTask(fields,row=detail.value){
        mutate(async valid=>{
          const changed={revision:row.revision};
          for(const [key,value] of Object.entries(fields)){
            if(value!==(row[key]??''))changed[key]=value;
          }
          if(Object.keys(changed).length>1){
            const saved=await write(url(taskPath(row)),'PUT',changed);
            if(!valid())return;
            if(mode.value&&mode.value!=='rename')detail.value=saved;
            emit('updated',saved);
            refresh();
          }
          if(!mode.value||mode.value==='rename')return close();
          mode.value='view';
        });
      }
      function remove(project,row=project?form.value:detail.value){
        mutate(async valid=>{
          const msg=project?'项目知识将一并删除。请先移出近期任务。超出「最近」展示范围的任务会自动移出项目，原任务和业务记录保留。若已授权，请先在各设备的「本地资料」移除来源以清理索引。':
            '个人历史删除后无法恢复。已有业务记录将保留。';
          if(!await p.confirmWrite('确定删除「'+(project?row.name:row.title)+'」？'+msg,
            project?'删除项目':'删除个人历史','确认删除')||!valid())return;
          await write(url(project?'/folders/'+row.id:taskPath(row),{revision:row.revision,...(project?{detach_expired:true}:{})}),'DELETE');
          if(!valid())return;
          close();
          // A blank task can still be pointing at the just-deleted empty folder.
          // Clear that scope only, preserving any unsent input in the composer.
          if(project)local.changed(row.id,null);
          if(project&&p.state.folderId===row.id)p.state.folderId=0;
          if(project&&row.id===folderId.value)selectFolder(0);
          else refresh();
          if(!project)emit('removed',row.key);
        });
      }
      function assets(){
        close(); runTool('assets');
      }
      return {labels,stamp,days,visibleTools,narrow,open,drawer,toolOpen,toggle,runTool,focusSearch,searchBox,scroll,
        data,query,folderId,folder,currentFolder,visibleFolders,more,loading,appending,sentinel,problem,search,refresh,
        loadMore,enterFolder,mode,dialogTitle,form,detail,saving,error,preview,editFolder,editTask,close,
        menu,menuBox,showMenu,dismissMenu,menuAction,stepMenu,renameInput,editor,granting,
        start,resume,saveTask,saveFolder,remove,assets};
    },
    template:`
      <button v-if="drawer" class="hcx-shade" aria-label="关闭工作侧栏" @click="toggle" tabindex="-1"></button>
      <aside aria-label="工作侧栏" class="hcx-rail" :class="{compact:!open}" @keydown.esc="drawer=false">
        <div class="hcx-actions">
          <button class="hcx-icon" :aria-label="open?'收起侧栏':'展开侧栏'" :title="open?'收起侧栏':'展开侧栏'"
            :aria-expanded="open" aria-controls="hcx-index" @click="toggle"><hcx-icon name="pane"/></button>
          <button class="hcx-new" aria-label="新任务" :title="folder(folderId)?'在「'+folder(folderId).name+'」中新建任务':'新任务'"
            :disabled="locked||saving" @click="start"><hcx-icon name="write"/><span v-if="open||narrow">新任务</span></button>
          <button v-if="!open" aria-label="查找任务" title="查找任务" @click="focusSearch"><hcx-icon name="search"/></button>
        </div>
        <div id="hcx-index" v-show="open">
          <label class="hcx-search">
            <hcx-icon name="search"/>
            <input type="search" v-model="query" ref="searchBox" aria-label="搜索任务标题或版本" placeholder="搜索任务标题或版本"
              maxlength="100" @input="search" @keydown.enter.prevent="refresh">
          </label>
          <div ref="scroll" class="hcx-scroll" @scroll="dismissMenu()">
            <button class="hcx-tools" :aria-expanded="toolOpen" @click="toolOpen=!toolOpen">
              <hcx-icon name="grid"/>常用工具<hcx-icon name="arrow"/>
            </button>
            <div v-if="toolOpen" class="hcx-tool-list">
              <button v-for="(label,key) in visibleTools" :key="key" :disabled="locked" :aria-label="'打开'+label" @click="runTool(key)">{{label}}</button>
              <button v-if="canQa" :disabled="locked" aria-label="打开测试资产" @click="runTool('assets')">测试资产</button>
            </div>
            <div class="hcx-heading">
              <h3>我的项目</h3>
              <button v-if="folderId" :disabled="locked||saving" @click="enterFolder(0)" class="hcx-all">全部任务</button>
              <button @click="editFolder()" class="hcx-icon" aria-label="新建项目" title="新建项目"><hcx-icon name="add"/></button>
            </div>
            <div v-for="f in visibleFolders" :key="f.id" class="hcx-folder" :class="{chosen:folderId===f.id}">
              <button :aria-pressed="folderId===f.id" :title="f.name" :disabled="locked||saving" @click="enterFolder(folderId===f.id?0:f.id)">
                <hcx-icon name="folder"/><span>{{f.name}}</span>
              </button>
              <button class="hcx-icon" :aria-label="'编辑项目 '+f.name" title="编辑项目、项目知识与本地资料" @click="editFolder(f)"><hcx-icon name="more"/></button>
            </div>
            <button v-if="data.folders.length>4" class="hcx-fold" @click="more=!more">{{more?'收起项目':'查看全部 '+data.folders.length+' 个项目'}}</button>
            <p class="hcx-note" v-if="!loading&&!problem&&!data.folders.length">用项目归类任务，添加本地文件和文件夹。</p>
            <div class="hcx-rows" :aria-busy="loading||appending">
              <div class="hcx-recent-head">
                <h3 v-if="query.trim()">搜索结果<span v-if="!loading&&!problem"> · {{data.total}}</span></h3>
                <h3 v-else>最近</h3>
                <span v-if="data.policy" :title="'按最后活动时间计算，最长支持一年（365 天） · 项目知识 '+days(data.policy.knowledge_days)+' · 已审核经验 '+days(data.policy.experience_days)">
                  {{data.policy.history_days<365?'最近 '+days(data.policy.history_days):'最长支持一年'}}
                </span>
                <button @click="refresh" :disabled="loading" title="刷新任务列表" aria-label="刷新任务列表" class="hcx-icon"><hcx-icon name="refresh"/></button>
              </div>
              <div v-for="r in data.items" :key="r.key" class="hcx-row" :class="{chosen:menu?.row.key===r.key,pinned:r.pinned}">
                <button class="hcx-task" :aria-current="state.threadKey===r.key?'true':null"
                  :title="r.title" :disabled="loading||saving" @click="preview(r)"
                  @contextmenu.prevent="showMenu(r,$event)" @keydown.shift.f10.prevent="showMenu(r,$event)"
                  @keydown.context-menu.prevent="showMenu(r,$event)">
                  <hcx-icon :name="r.pinned?'pin':r.kind==='import'?'document':r.kind"/>
                  <span><b>{{r.title}}</b>
                    <small>{{labels[r.kind]}}{{r.version?' · '+r.version:''}} · {{stamp(r.updated)}}</small>
                  </span>
                </button>
                <button class="hcx-icon" :aria-label="'对话操作 '+r.title" title="对话操作" aria-haspopup="menu"
                  :aria-expanded="menu?.row.key===r.key" :disabled="loading||saving"
                  @click="showMenu(r,$event)" @contextmenu.prevent="showMenu(r,$event)"><hcx-icon name="more"/></button>
              </div>
              <div v-if="problem" class="hcx-error" role="alert">
                {{problem}}<button @click="data.items.length?loadMore():refresh()">重试</button>
              </div>
              <p class="hcx-note" v-else-if="appending||loading" role="status">{{appending?'正在加载更多任务…':'正在加载任务…'}}</p>
              <p class="hcx-note" v-else-if="!data.items.length">
                {{query.trim()?'没有找到匹配的任务，试试其他标题或版本。':folderId?'此项目暂无近期任务，点「新任务」开始。':'开始对话后，可以在这里继续任务。'}}
              </p>
              <button v-else-if="data.has_more" class="hcx-more" ref="sentinel" @click="loadMore">加载更多</button>
            </div>
          </div>
        </div>
        <div v-if="menu" ref="menuBox" class="hcx-menu" role="menu" aria-label="对话操作" tabindex="-1"
          @keydown.esc.stop.prevent="dismissMenu(true)" @keydown.tab="dismissMenu(true)"
          @keydown.down.prevent="stepMenu(1)" @keydown.up.prevent="stepMenu(-1)" @contextmenu.prevent>
          <button role="menuitem" tabindex="-1" :disabled="menu.row.archived&&!menu.row.pinned" @click="menuAction('pin')">
            <hcx-icon name="pin"/>{{menu.row.pinned?'取消置顶':'置顶'}}
          </button>
          <button role="menuitem" tabindex="-1" :disabled="menu.row.archived" @click="menuAction('rename')">
            <hcx-icon name="write"/>重命名
          </button>
          <button role="menuitem" tabindex="-1" class="hcx-delete" :disabled="locked||menu.row.kind==='job'"
            :title="menu.row.kind==='job'?'测试任务请在测试工作台管理':'删除个人历史'" @click="menuAction('delete')">
            <hcx-icon name="trash"/>删除
          </button>
        </div>
      </aside>

      <el-dialog :model-value="!!mode" :title="dialogTitle" width="min(94vw,630px)" top="6vh" class="hcx-dialog"
        append-to-body destroy-on-close :close-on-click-modal="false" :show-close="!saving&&!granting"
        :close-on-press-escape="!saving&&!granting" @update:model-value="close" @open-auto-focus="renameInput?.select()">
        <div v-if="mode==='view'&&detail" class="hcx-preview">
          <div class="hcx-meta">
            <span v-if="currentFolder">{{currentFolder.name}} · </span>{{labels[detail.kind]}}
            <span v-if="detail.version"> · {{detail.version}}</span>
            <span v-if="detail.updated"> · {{new Date(detail.updated).toLocaleString('zh-CN',{year:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})}}</span>
          </div>
          <h2>{{detail.title}}</h2>
          <p class="hcx-tip" v-if="hasAttachment">请先移除临时附件，再切换任务。</p>
          <p class="hcx-tip" v-if="detail.archived">已超过完整历史保留期，仅可查看摘要或以此新建。</p>
          <dl v-else>
            <dt>上次进度</dt><dd>{{detail.progress||'尚未记录'}}</dd>
            <dt>下一步</dt><dd class="hcx-next">{{detail.next_step||'尚未记录'}}</dd>
            <template v-if="detail.method"><dt>复用方法</dt><dd>{{detail.method}}</dd></template>
            <template v-if="detail.draft"><dt>任务目标</dt><dd>{{detail.draft}}</dd></template>
            <template v-if="currentFolder?.knowledge&&currentFolder.knowledge_active!==false"><dt>项目知识</dt><dd>{{currentFolder.knowledge}}</dd></template>
          </dl>
          <section v-if="detail.references?.length || detail.unavailable" class="hcx-assets">
            <strong>已确认的任务参考</strong>
            <p v-if="detail.unavailable">{{detail.unavailable}} 条参考已失效或无权查看。</p>
            <details v-for="r in detail.references" :key="r.id">
              <summary>{{r.reason}} · {{r.title}} {{r.version}}</summary>
              <p style="white-space:pre-wrap;overflow-wrap:anywhere">{{r.content}}</p>
            </details>
          </section>
          <section v-if="detail.experiences?.length" class="hcx-assets">
            <strong>已审核经验</strong>
            <div v-for="a in detail.experiences" :key="a.kind+a.id">{{a.kind==='rule'?'规则':'脚本'}} · {{a.title}} {{a.version}}</div>
            <el-button v-if="canQa" type="primary" :disabled="locked||saving" text @click="assets">查看测试资产</el-button>
          </section>
          <details v-if="detail.turns?.length" class="hcx-turns">
            <summary>历史对话 · {{detail.turns.length}} 条</summary>
            <div v-for="(turn,index) in detail.turns" :key="index">
              <b>{{turn.label||(turn.role==='user'?'我':'助手')}}</b><p>{{turn.text}}</p>
            </div>
          </details>
          <template v-if="!detail.archived">
            <p class="hcx-meta" v-if="detail.kind==='job'">继续原任务会打开对应的测试工作区。</p>
            <p class="hcx-meta" v-if="detail.kind==='product'">继续后可编辑原问题，重新查询当前有权查看的产品知识。</p>
            <p class="hcx-meta" v-if="detail.kind==='document'||detail.kind==='import'">这里只保留摘要。如需重新分析，请再次上传原文件。</p>
          </template>
        </div>
        <p v-else-if="mode==='view'&&!error" role="status">正在核对任务权限与最新进度…</p>
        <form v-if="mode==='folder'" :inert="saving" class="hcx-form" id="hcx-folder-form" @submit.prevent="saveFolder()">
          <label>项目名称<input v-model="form.name" maxlength="60" required placeholder="例如，会员卡系统"></label>
          <label>关联研发项目
            <select v-model="form.project_id" :disabled="!!form.id">
              <option :value="0">不关联</option>
              <option v-for="f in data.projects" :key="f.id" :value="f.id">{{f.name}}</option>
            </select>
          </label>
          <local-editor ref="editor" v-if="form.id" :id="form.id" :key="form.id"/>
          <section class="hl-editor" v-else>
            <div class="hl-bar"><strong>本地资料</strong><span class="spacer"></span>
              <button type="button" class="hl-add" :disabled="saving||!form.name.trim()" @click="saveFolder(true)">创建并添加资料</button>
            </div>
            <p>可添加多个本地文件或文件夹，项目对话自动检索，无需关联研发项目。</p>
          </section>
          <label>项目知识<textarea v-model="form.knowledge" rows="3" maxlength="2000" placeholder="记录业务术语、约定和注意事项，方便下次继续。"></textarea></label>
          <p class="hcx-tip" v-if="form.knowledge_active===false">这条项目知识已超过参考期限，仅在项目编辑时可见。核对并更新内容后可再次用于任务参考。</p>
          <p class="hcx-tip" v-else>项目分组与知识仅自己可见，继续任务时展示。关联不会修改研发项目或成员权限。</p>
        </form>
        <form v-if="mode==='rename'" :inert="saving" class="hcx-form" id="hcx-rename-form"
          @submit.prevent="form.title.trim()&&saveTask({title:form.title.trim()})">
          <label>任务标题<input ref="renameInput" v-model="form.title" required maxlength="100"></label>
        </form>
        <form v-if="mode==='edit'||mode==='fork'" :inert="saving" class="hcx-form" id="hcx-task-form" @submit.prevent="mode==='edit'?saveTask(form):resume(true)">
          <template v-if="mode==='fork'">
            <p class="hcx-tip">请重新核对需求、版本、环境和权限。只复用下方的方法与项目归属，原任务编号、授权、结论和对话不会带入。</p>
            <label>新目标<textarea v-model="form.draft" rows="3" maxlength="2000" required placeholder="这次需要完成什么？"></textarea></label>
          </template>
          <label>任务标题<input v-model="form.title" :required="mode==='edit'" maxlength="100" placeholder="留空使用新目标"></label>
          <div class="hcx-pair">
            <label>所属项目<select v-model="form.folder_id">
              <option :value="0">未归类</option><option v-for="f in data.folders" :key="f.id" :value="f.id">{{f.name}}</option>
            </select></label>
            <label>目标版本<input v-model="form.version" maxlength="64" placeholder="例如 V2.6 · UAT"></label>
          </div>
          <template v-if="mode==='edit'">
            <label>上次进度<textarea v-model="form.progress" maxlength="1500" rows="3" placeholder="已确认的事项、待核对的细节"></textarea></label>
            <label>下一步<textarea v-model="form.next_step" maxlength="800" rows="2" placeholder="下次从哪里继续？"></textarea></label>
          </template>
          <label>复用方法<textarea v-model="form.method" maxlength="1500" rows="3" placeholder="仅记录通用步骤，避免写入旧任务编号、账号或测试结论"></textarea></label>
        </form>
        <div v-if="error" class="hcx-error" role="alert">{{error}}</div>

        <template #footer>
          <div class="hcx-foot" v-if="mode==='view'&&detail">
            <el-button text v-if="!detail.archived||detail.pinned" :disabled="saving" @click="saveTask({pinned:!detail.pinned})">{{detail.pinned?'取消置顶':'置顶'}}</el-button>
            <el-button text v-if="detail.archived&&detail.folder_id" :disabled="saving" @click="saveTask({folder_id:0})">移出项目</el-button>
            <el-button text v-if="!detail.archived" :disabled="saving" @click="editTask(false)">编辑任务</el-button>
            <el-button text type="danger" v-if="detail.kind!=='job'" :disabled="saving||locked" @click="remove(false)">删除个人历史</el-button>
            <span class="spacer"></span>
            <el-button :disabled="saving||locked" @click="editTask(true)">以此新建</el-button>
            <el-button type="primary" v-if="!detail.archived" :disabled="saving||locked" @click="resume(false)">继续原任务</el-button>
          </div>
          <div class="hcx-foot" v-if="mode==='folder'">
            <el-button v-if="form.id" text type="danger" :disabled="saving||granting" @click="remove(true)">删除项目</el-button>
            <span class="spacer"></span>
            <el-button :disabled="saving||granting" @click="close">取消</el-button>
            <el-button form="hcx-folder-form" native-type="submit" type="primary" :disabled="saving||granting||!form.name.trim()">{{form.id?'保存项目':'创建项目'}}</el-button>
          </div>
          <div class="hcx-foot" v-if="mode==='rename'">
            <el-button :disabled="saving" @click="close">取消</el-button>
            <el-button form="hcx-rename-form" native-type="submit" type="primary" :disabled="saving||!form.title.trim()">保存修改</el-button>
          </div>
          <div class="hcx-foot" v-if="mode==='edit'||mode==='fork'">
            <el-button :disabled="saving" @click="mode='view';error=''">返回</el-button>
            <el-button form="hcx-task-form" native-type="submit" type="primary"
              :disabled="saving||(mode==='edit'?!form.title.trim():locked||!form.draft.trim())">{{mode==='edit'?'保存修改':'创建新任务'}}</el-button>
          </div>
        </template>
      </el-dialog>
    `
  };
})();
