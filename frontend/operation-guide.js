// Independent modal so opening a guide never navigates away from an in-progress task.
window.OperationGuide = {
  props: {api: {type:Function, required:true}, mode: {type:String, default:'hybrid'}, showMode: Boolean, jobId: String},
  emits: ['close'],
  setup(props, {emit}) {
    const {ref, computed, nextTick, onMounted, onBeforeUnmount} = Vue;
    const modal = ref(null), reader = ref(null), upload = ref(null), editor = ref(null), response = ref(null);
    const pane = ref('read'), articles = ref([]), active = ref(''), search = ref('');
    const faq = ref(false), expanded = ref('');
    const faqCount = computed(()=>articles.value.reduce((n,item)=>n+(item.questions?.length || 0),0));
    const fetching = ref(false), loadError = ref('');
    const question = ref(''), image = ref(null), preview = ref(''), error = ref(''), dragging = ref(false);
    const sending = ref(false), result = ref(null);
    const requests = new AbortController();
    const options = {quiet:true, signal:requests.signal};
    const byId = computed(()=>new Map(articles.value.map(item=>[item.id,item])));
    const article = computed(()=>byId.value.get(active.value));
    const related = computed(()=>(article.value?.related || []).map(id=>byId.value.get(id)).filter(Boolean));
    const groups = computed(()=>{
      const filtered = new Map(), words = search.value.trim().toLowerCase().split(/\s+/);
      const priority = item => words.every(word=>item.title.toLowerCase().includes(word)) ? 2
        : words.every(word=>(item.keywords || []).join(' ').toLowerCase().includes(word)) ? 1 : 0;
      const ordered = !faq.value && search.value.trim() ? [...articles.value].sort((a,b)=>priority(b)-priority(a)) : articles.value;
      for (const item of ordered) {
        const heading = [item.group,item.title].join(' ').toLowerCase();
        const questions = item.questions || [];
        let match = item;
        if (faq.value) {
          const hits = questions.filter(q=>words.every(word=>heading.includes(word) || q.text.toLowerCase().includes(word)));
          if (!hits.length) continue;
          match = {...item,questions:hits};
        } else {
          const text = [heading,item.summary,...(item.keywords||[]),...(item.steps||[]),...(item.tips||[]),
            ...questions.map(q=>q.text)].join(' ').toLowerCase();
          if (!words.every(word=>text.includes(word))) continue;
        }
        if (!filtered.has(item.group)) filtered.set(item.group,[]);
        filtered.get(item.group).push(match);
      }
      return [...filtered];
    });
    const faqChapters = computed(()=>groups.value.flatMap(([,items])=>items));
    const hitCount = computed(()=>faqChapters.value.reduce((n,item)=>n+item.questions.length,0));
    const faqChapter = computed(()=>faqChapters.value.find(item=>item.id===active.value) || faqChapters.value[0]);
    const current = computed(()=>faq.value ? faqChapter.value : article.value);
    const modeLabel = computed(()=>({local:'本地模式',hybrid:'混合模式',cloud:'云端模式',chatgpt:'ChatGPT 模式'})[props.mode]);
    const cloudMode = computed(()=>props.mode==='cloud'||props.mode==='chatgpt');
    const needsConsent = computed(()=>cloudMode.value && !!image.value);
    const imageConsent = ref(false);
    Vue.watch([image,()=>props.mode],()=>{imageConsent.value=false;},{flush:'sync'});
    const canSend = computed(()=>!sending.value && Boolean(question.value.trim() || image.value)
      && (!needsConsent.value || imageConsent.value));
    const answerSource = computed(()=>{
      const reply = result.value;
      if (!reply) return '';
      if (reply.route === 'data') return '需求数据直答 · 未调用模型';
      if (reply.route === 'manual') return '手册直答 · 未调用模型';
      if (reply.route === 'fallback' || reply.fallback) return '手册参考 · 模型未能作答';
      return reply.model ? '模型解答 · ' + reply.model : '模型解答';
    });

    async function load() {
      if (fetching.value) return;
      fetching.value = true;
      loadError.value = '';
      try {
        const data = await props.api('/api/guide', options);
        if (!data.articles?.length) throw Error('暂无可阅读的章节');
        articles.value = data.articles;
        active.value = data.articles[0].id;
      } catch (e) { loadError.value = e.message || '手册加载失败'; }
      finally { fetching.value = false; }
    }
    function navigate(id, showFaq=false, prompt='') {
      if (!byId.value.has(id)) return;
      if (!showFaq || !faq.value) search.value = '';
      faq.value = showFaq;
      expanded.value = prompt;
      active.value = id;
      pane.value = 'read';
      nextTick(()=>{
        reader.value?.scrollTo(0,0);
        const selected = modal.value?.querySelector('[aria-current="page"]');
        if (selected) {
          selected.closest('details').open = true;
          selected.scrollIntoView({block:'nearest'});
        }
        reader.value?.focus({preventScroll:true});
        if (prompt) reader.value?.querySelector('[aria-expanded="true"]')?.scrollIntoView({block:'nearest'});
      });
    }
    function toggleQuestion(text, button) {
      expanded.value = expanded.value===text ? '' : text;
      if (expanded.value) nextTick(()=>{
        const entry = button.parentElement;
        if (entry && reader.value) entry.scrollIntoView({block:entry.offsetHeight>reader.value.clientHeight?'start':'nearest'});
      });
    }
    function removeImage() {
      if (preview.value) URL.revokeObjectURL(preview.value);
      preview.value = '';
      image.value = null;
      error.value = '';
    }
    function attach(files) {
      if (sending.value || !files?.length) return;
      removeImage();
      const file = files[0];
      if (files.length !== 1) error.value = '一次只能上传一张截图';
      else if (!['image/png','image/jpeg','image/webp'].includes(file.type)) error.value = '仅支持 PNG、JPEG 或 WebP 图片';
      else if (!file.size || file.size > 5*1024*1024) error.value = '图片不能为空，最大 5 MB';
      else {
        image.value = file;
        preview.value = URL.createObjectURL(file);
      }
      pane.value = 'ask';
    }
    function paste(e) {
      if (!e.clipboardData?.files.length) return;
      e.preventDefault();
      attach(e.clipboardData.files);
    }
    function drag(e) {
      if (e.dataTransfer?.types.includes('Files') && !sending.value) dragging.value = true;
    }
    function drop(e) {
      dragging.value = false;
      attach(e.dataTransfer?.files);
    }
    function enter(e, action) {
      if (e.isComposing || e.keyCode===229 || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey) return;
      e.preventDefault();
      if (!e.repeat) action();
    }
    function searchFirst() {
      const first = groups.value[0]?.[1][0];
      if (first) navigate(first.id,faq.value,faq.value ? first.questions[0].text : '');
    }
    // Use only the already loaded manual while inference is queued. Never send a second request.
    const pendingTitle = ref(''), suggestions = ref([]), elapsed = ref(0);
    let timer;
    function suggest(text) {
      const tokens = new Set();
      for (const word of text.toLowerCase().match(/[a-z0-9]+|[一-鿿]+/g) || []) {
        if (/^[a-z0-9]/.test(word)) tokens.add(word);
        else for (let i=1; i<word.length; i++) tokens.add(word.slice(i-1,i+1));
      }
      const matches = articles.value.map(item=>{
        const title = item.title.toLowerCase(), keywords = (item.keywords||[]).join(' ').toLowerCase();
        let score = 0;
        for (const t of tokens) score += title.includes(t) ? 3 : keywords.includes(t) ? 2 : 0;
        return {item,score};
      }).filter(m=>m.score).sort((a,b)=>b.score-a.score);
      return matches.length ? matches.slice(0,3).map(m=>m.item) : related.value.slice(0,3);
    }
    async function ask() {
      if (!canSend.value) return;
      const text = question.value.trim(), chapter = current.value?.id || active.value;
      const body = new FormData();
      body.append('question', text);
      body.append('article_id', chapter);
      if (props.jobId && !image.value) body.append('job_id', props.jobId);
      if (image.value) body.append('image', image.value, 'screenshot.'+image.value.type.split('/')[1]);
      if (needsConsent.value) {
        body.append('allow_cloud_image','true');
        imageConsent.value=false;
      }
      pendingTitle.value = current.value?.title || '';
      suggestions.value = suggest(text);
      const start = Date.now();
      elapsed.value = 0;
      timer = setInterval(()=>{ elapsed.value = Math.floor((Date.now()-start)/1000); }, 1000);
      sending.value = true;
      response.value?.scrollTo(0,0);
      error.value = '';
      result.value = null;
      try {
        const data = await props.api('/api/guide/ask', {...options,method:'POST',body});
        if (!data.answer) throw Error('未收到回答，请重试');
        result.value = {...data, text, withImage:!!image.value,
          chapters:(data.sources||[]).map(s=>({kind:'guide',title:s.title,id:s.id,
            usage:data.route==='model'?'cite':data.route==='manual'?'read':'match'}))};
        question.value = '';
        removeImage();
      } catch (e) { error.value = e.message || '提交失败，请重试'; }
      finally {
        clearInterval(timer);
        sending.value = false;
        await nextTick();
        response.value?.scrollTo(0,0);
        if (pane.value === 'ask') editor.value?.focus({preventScroll:true});
      }
    }
    onMounted(()=>{
      modal.value.showModal();
      if (editor.value.offsetWidth) editor.value.focus({preventScroll:true});
      load();
    });
    onBeforeUnmount(()=>{
      clearInterval(timer);
      requests.abort();
      removeImage();
      modal.value?.close();
    });
    return {modal,reader,editor,upload,response,pane,faq,faqCount,faqChapter,faqChapters,hitCount,current,expanded,search,groups,byId,article,related,fetching,loadError,
      pendingTitle,suggestions,elapsed,question,image,preview,dragging,error,sending,result,modeLabel,cloudMode,needsConsent,imageConsent,canSend,answerSource,
      load,navigate,toggleQuestion,removeImage,attach,paste,drag,drop,enter,searchFirst,ask,close:()=>emit('close')};
  },
  template: `
    <dialog ref="modal" class="og-dialog" aria-labelledby="og-title" @cancel.prevent="close" @keydown.stop
      @paste.stop="paste" @dragover.prevent.stop="drag" @dragleave="!$el.contains($event.relatedTarget) && (dragging=false)" @drop.prevent.stop="drop">
      <div class="og-shell" :data-pane="pane">
        <header class="og-bar">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6c-2-2-6-3-10-2v15c4-1 8 0 10 2 2-2 6-3 10-2V4c-4-1-8 0-10 2Zm0 0v15"/></svg>
          <h2 id="og-title">系统操作指引</h2>
          <button type="button" v-if="faqCount" class="og-faq-toggle" :aria-pressed="faq"
            @click="navigate(current?.id || article.id,!faq)">常见问题 <span>{{faqCount}}</span></button>
          <button type="button" class="og-close" @click="close" aria-label="关闭操作指引" title="关闭指引（Esc）">
            <span>关闭指引</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>
          </button>
        </header>
        <div class="og-tabs">
          <button type="button" v-for="(label,key) in {nav:'目录',read:faq?'常见问题':'阅读手册',ask:'提问'}" :key="key"
            :aria-pressed="pane===key" @click="pane=key">{{label}}</button>
        </div>
        <div class="og-body">
          <nav class="og-nav" aria-label="章节目录">
            <label class="og-search">
              <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
              <input v-model="search" type="search" aria-label="搜索手册" :placeholder="faq?'搜索问题或章节':'搜索章节或关键词'" @input="expanded=''" @keydown.enter="enter($event,searchFirst)"/>
            </label>
            <div class="og-list" :key="faq">
              <div class="og-index-title" v-if="faq">共 {{faqChapters.length}} 章 · {{hitCount}} 条问题</div>
              <p v-if="!groups.length">{{fetching ? '加载中…' : loadError || (faq?'未找到相关问题':'未找到相关章节')}}</p>
              <button type="button" class="og-link" v-if="loadError && pane==='nav'" @click="load">重试</button>
              <button type="button" class="og-link" v-else-if="!groups.length && search" @click="search=''">清除搜索</button>
              <details v-for="[group,items] in groups" :key="group + (search ? '-results' : '')" open>
                <summary>{{group}}</summary>
                <button type="button" v-for="item in items" :key="item.id" :aria-current="current?.id===item.id?'page':null"
                  @click="navigate(item.id,faq)"><span>{{item.title}}</span><span v-if="faq" aria-hidden="true" class="og-count">{{item.questions.length}}</span></button>
              </details>
            </div>
          </nav>
          <article ref="reader" class="og-reader" tabindex="-1">
            <div v-if="fetching" role="status">正在加载操作手册…</div>
            <div v-else-if="loadError" role="alert" class="og-error">{{loadError}} <button type="button" class="og-link" @click="load">重试</button></div>
            <template v-else-if="faq">
              <template v-if="faqChapter">
                <div class="og-kicker">常见问题 · {{faqChapter.group}}</div>
                <h3>{{faqChapter.title}}</h3>
                <div class="og-faq-tools">
                  <span>共 {{faqChapter.questions.length}} 条，点击问题查看答案</span>
                  <button type="button" class="og-link" @click="navigate(faqChapter.id)">阅读本章 →</button>
                </div>
                <div class="og-faq-entry" v-for="q in faqChapter.questions" :key="q.text">
                  <button type="button" :aria-expanded="expanded===q.text" @click="toggleQuestion(q.text,$event.currentTarget)">
                    {{q.text}}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
                  </button>
                  <div v-if="expanded===q.text" class="og-faq-answer">
                    <p v-for="line in q.answer" :key="line">{{line}}</p>
                  </div>
                </div>
                <button type="button" class="og-link og-all-chapters" @click="pane='nav'">查看其他章节</button>
              </template>
              <div v-else>未找到相关问题<button type="button" class="og-link" @click="search=''">清除搜索</button></div>
            </template>
            <template v-else-if="article">
              <div class="og-kicker og-chapter-title">{{article.group}}
                <button v-if="article.questions?.length" type="button" class="og-link" @click="navigate(article.id,true)">本章常见问题（{{article.questions.length}}）</button>
              </div>
              <h3>{{article.title}}</h3>
              <p class="og-summary">{{article.summary}}</p>
              <section v-if="article.steps?.length">
                <h4>操作步骤</h4>
                <ol class="og-steps"><li v-for="(step,i) in article.steps" :key="i">{{step}}</li></ol>
              </section>
              <section v-if="article.tips?.length" class="og-tips">
                <h4>常见问题与提示</h4>
                <ul><li v-for="(tip,i) in article.tips" :key="i">{{tip}}</li></ul>
              </section>
              <section v-if="related.length" class="og-related">
                <h4>相关章节</h4>
                <button type="button" class="og-link" v-for="item in related" :key="item.id" @click="navigate(item.id)">{{item.title}} <span aria-hidden="true">→</span></button>
              </section>
            </template>
          </article>
          <section class="og-ask" aria-label="操作问答">
            <div class="og-assistant"><h3>小卡答疑</h3><span v-if="showMode">{{modeLabel}}</span></div>
            <div ref="response" class="og-response" aria-live="polite" :aria-busy="sending">
              <template v-if="sending">
                <p role="status">{{image ? '正在处理截图…' : '正在查阅操作手册…'}} <span aria-hidden="true">{{elapsed}} 秒</span></p>
                <p class="og-hint" v-if="elapsed >= 2">模型繁忙时可能需要等待几分钟。可先浏览相关章节，回答会显示在这里。</p>
                <div class="og-instant" v-if="suggestions.length">
                  <button v-for="item in suggestions" type="button" class="og-example" :key="item.id" @click="navigate(item.id)">{{item.title}} →</button>
                </div>
              </template>
              <template v-else-if="result">
                <p class="og-question"><span v-if="result.withImage">[截图] </span>{{result.text}}</p>
                <strong class="og-source-label">{{answerSource}}</strong>
                <div class="og-answer">{{result.answer}}</div>
                <ai-receipt :result="result" :sources="result.chapters" :locate="s=>navigate(s.id)"></ai-receipt>
                <section v-if="result.route==='data' && result.impact" class="og-impact" aria-label="暂缓明细">
                  <small>#{{result.impact.story}} · 第 {{result.impact.revision}} 版 · {{result.impact.updated_at}} 更新</small>
                  <a v-if="result.impact.items.length" target="_blank" rel="noopener noreferrer"
                    :href="'#guide-impact/'+encodeURIComponent(result.impact.job_id)+'/'+result.impact.revision">打开本次暂缓（{{result.impact.items.length}}） ↗</a>
                  <ol>
                    <li v-for="item in result.impact.items" :key="item.id">
                      <small>{{item.id}} · {{item.system}} · {{item.priority}}</small>
                      <strong>{{item.title}}</strong>
                      <span>{{item.reason}}</span>
                    </li>
                  </ol>
                </section>
                <div class="og-sources" v-if="result.sources?.length">
                  <h4>参考章节</h4>
                  <button type="button" class="og-link" v-for="item in result.sources" :key="item.id" :disabled="!byId.has(item.id)" @click="navigate(item.id)">{{item.title}} <span aria-hidden="true">→</span></button>
                </div>
              </template>
              <template v-else>
                <h4>操作遇到问题？</h4>
                <p>文字提问先查手册。想看具体的裁剪原因和暂缓清单，可带上禅道需求编号提问。这两种直答都不调用模型。其他复杂问题或截图交给模型分析。</p>
                <template v-if="!faq && article?.questions?.length">
                  <h4 class="og-sample-title">本章常见问题</h4>
                  <button v-for="q in article.questions" type="button" class="og-example" :key="q.text"
                    @click="navigate(article.id,true,q.text)">{{q.text}}</button>
                </template>
              </template>
            </div>
            <div class="og-compose">
              <div class="og-context" v-if="current">{{sending ? '提问时的章节 · ' + pendingTitle : '当前章节 · ' + current.title}}</div>
              <div class="og-input">
                <div class="og-preview" v-if="preview">
                  <img :src="preview" alt="待发送截图"/>
                  <span>{{image.name}}</span>
                  <button type="button" aria-label="移除截图" :disabled="sending" @click="removeImage">移除</button>
                </div>
                <textarea ref="editor" v-model="question" rows="3" aria-label="操作问题" placeholder="输入问题，或粘贴、拖入截图"
                  :readonly="sending" enterkeyhint="send" @keydown.enter="enter($event,ask)"></textarea>
                <label v-if="needsConsent" class="og-consent">
                  <input type="checkbox" v-model="imageConsent" :disabled="sending">
                  已遮挡敏感信息，同意本次将截图发送到云端
                </label>
                <div class="og-actions">
                  <input hidden type="file" accept="image/png,image/jpeg,image/webp" ref="upload"
                    @change="attach($event.target.files);$event.target.value=''"/>
                  <button type="button" class="og-upload" @click="upload.click()" :disabled="sending">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8" cy="9" r="1.5"/><path d="m4 18 5-5 3 3 4-5 5 6"/></svg>
                    {{preview?'更换截图':'上传截图'}}
                  </button>
                  <button type="button" class="og-send" :disabled="!canSend" @click="ask">{{sending?'发送中':'发送'}}</button>
                </div>
              </div>
              <p v-if="error" role="alert" class="og-error">{{error}}</p>
              <p class="og-hint">Enter 发送，Shift + Enter 换行。{{jobId && !image ? '纯文字提问会附带当前任务编号。' : '每次只提交当前问题、章节和所选截图。'}}</p>
              <p class="og-hint">限 1 张 PNG、JPEG 或 WebP，最大 5 MB。<strong>请先遮住敏感内容。</strong></p>
              <p class="og-hint" :class="{'og-cloud':cloudMode}">
                <template v-if="cloudMode">需求数据直答和手册直答不会发往云端。其他问题可能发送到云端。经本次授权且服务器允许后，截图将发送到配置的云端视觉模型，未配置时只显示手册参考。</template>
                <template v-else>截图仅由工作台服务器上的千问处理，不可用时显示手册参考。{{mode==='hybrid'?'未匹配的文字问题可能转到云端。':''}}</template>
              </p>
            </div>
          </section>
        </div>
        <div v-if="dragging" class="og-drop">松开添加截图</div>
      </div>
    </dialog>`
};
