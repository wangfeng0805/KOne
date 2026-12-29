// Attachment links identify a file, never a session. Only authenticated fetches
// read the file. Release temporary object URLs on close, replacement and logout.
(() => {
  const fileHash = /^#step-file\/([1-9]\d*)$/;
  const isImage = f => /^image\/(png|jpe?g|gif|webp|bmp|avif)$/i.test(f.mime || '') ||
    /\.(png|jpe?g|gif|webp|bmp|avif)$/i.test(f.filename);
  async function request(id, token, suffix = '', signal) {
    const response = await (window.workspaceFetch || window.fetch)('/api/attachments/' + id + suffix, {
      headers: {Authorization: 'Bearer ' + token}, signal, cache: 'no-store',
    });
    if (!response.ok) {
      const reason = {401:'登录已过期，请重新登录', 403:'当前账号没有查看此附件的权限', 404:'附件不存在或当前账号无权查看'};
      throw new Error(reason[response.status] || '附件加载失败，请稍后重试');
    }
    return response;
  }

  const FileActions = {
    props: ['file', 'token'],
    inject: ['canDownloadOriginal'],
    data: () => ({manual: '', saving: false}),
    methods: {
      async copyLink() {
        const link = location.origin + location.pathname + '#step-file/' + this.file.id;
        try {
          await navigator.clipboard.writeText(link);
          this.manual = '';
          ElementPlus.ElMessage.success('链接已复制，接收者需登录并有测试权限，查看原件还需下载授权');
        } catch {
          this.manual = link;
          await Vue.nextTick();
          this.$refs.link?.focus();
          this.$refs.link?.select();
        }
      },
      async download() {
        if (this.saving) return;
        this.saving = true;
        try {
          const file = this.file;
          const res = await request(file.id, this.token, '/file?download=true');
          const url = URL.createObjectURL(await res.blob());
          const a = document.createElement('a');
          a.href = url;
          a.download = file.filename;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 30000);
        } catch (e) {
          ElementPlus.ElMessage.error(e.message);
        } finally {
          this.saving = false;
        }
      },
    },
    template: `
      <el-button link type="primary" size="small" @click="copyLink">复制链接</el-button>
      <el-button v-if="canDownloadOriginal" link type="primary" size="small" :loading="saving" @click="download">下载</el-button>
      <span v-else class="muted">原件未授权</span>
      <label v-if="manual" class="step-copy-link">
        浏览器限制了自动复制，请手动复制下方链接。接收者需登录并有测试权限，查看原件还需下载授权。
        <input ref="link" readonly :value="manual" @click="$event.target.select()" aria-label="手动复制附件链接" />
      </label>`,
  };

  window.CaseFileImage = {
    props: ['file', 'token', 'showCopy'],
    setup(props) {
      const url = Vue.ref(''), failed = Vue.ref(false);
      const canDownload = Vue.inject('canDownloadOriginal', Vue.ref(false));
      Vue.watch(() => [props.file.id, props.token, canDownload.value], async ([id, token, granted], _, cleanup) => {
        url.value = '';
        if (!granted) return;
        const controller = new AbortController();
        let src;
        cleanup(() => {
          controller.abort();
          if (src) URL.revokeObjectURL(src);
        });
        failed.value = false;
        try {
          const response = await request(id, token, '/file', controller.signal);
          const blob = await response.blob();
          if (!controller.signal.aborted) url.value = src = URL.createObjectURL(blob);
        } catch {
          if (!controller.signal.aborted) failed.value = true;
        }
      }, {immediate:true});
      return {url, failed};
    },
    methods: {
      async copyImage() {
        const { ElMessage } = ElementPlus;
        if (!navigator.clipboard?.write || !window.ClipboardItem) {
          ElMessage.info('此环境不支持直接复制图片，可右键图片复制');
          return;
        }
        async function png(url) {
          const image = new Image();
          image.src = url;
          await image.decode();
          const canvas = document.createElement('canvas');
          canvas.width = image.naturalWidth;
          canvas.height = image.naturalHeight;
          canvas.getContext('2d').drawImage(image, 0, 0);
          return new Promise((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(), 'image/png'));
        }
        try {
          // Start the write during the click, before asynchronous decoding.
          await navigator.clipboard.write([new ClipboardItem({'image/png': png(this.url)})]);
          ElMessage.success('图片已复制');
        } catch {
          ElMessage.warning('浏览器未能复制，请右键图片复制或检查剪贴板权限');
        }
      },
    },
    template: `
      <span v-if="failed" class="muted">图片加载失败</span>
      <el-image v-else-if="url" :src="url" :alt="file.filename" :title="'预览 '+file.filename"
                :preview-src-list="[url]" preview-teleported fit="cover" @error="failed=true"/>
      <el-button v-if="showCopy && url && !failed" link type="primary" size="small"
                 :disabled="!url" @click="copyImage">复制图片</el-button>`,
  };

  window.CaseFileViewer = {
    props: ['token'],
    inject: ['canDownloadOriginal'],
    components: {FileActions, CaseFileImage: window.CaseFileImage},
    data: () => ({visible:false, file:null, pdf:'', error:'', pending:null}),
    mounted() {
      window.addEventListener('hashchange', this.fromLink);
      this.fromLink();
    },
    beforeUnmount() {
      window.removeEventListener('hashchange', this.fromLink);
      this.release();
    },
    methods: {
      isImage,
      fromLink() {
        const id = location.hash.match(fileHash)?.[1];
        if (id && Number.isSafeInteger(Number(id))) this.open(Number(id));
      },
      release() {
        this.pending?.abort();
        this.pending = null;
        if (this.pdf) URL.revokeObjectURL(this.pdf);
        this.pdf = '';
        this.file = null;
        this.error = '';
      },
      close() {
        this.release();
        if (fileHash.test(location.hash)) history.replaceState(history.state, '', location.pathname + location.search);
      },
      async open(id) {
        this.release();
        this.visible = true;
        const controller = new AbortController();
        const {signal} = controller;
        this.pending = controller;
        try {
          const file = await (await request(id, this.token, '', signal)).json();
          if (signal.aborted) return;
          this.file = file;
          if (this.canDownloadOriginal && (file.mime === 'application/pdf' || /\.pdf$/i.test(file.filename)) && navigator.pdfViewerEnabled !== false) {
            const res = await request(id, this.token, '/file', signal);
            const blob = await res.blob();
            const signature = await blob.slice(0,5).text();
            if (signature === '%PDF-' && !signal.aborted) {
              this.pdf = URL.createObjectURL(blob.slice(0, blob.size, 'application/pdf'));
            }
          }
        } catch (e) {
          if (!signal.aborted) this.error = e.message;
        } finally {
          if (!signal.aborted) this.pending = null;
        }
      },
    },
    template: `
      <el-dialog v-model="visible" class="case-file-preview" title="附件预览" append-to-body
                 width="min(840px, 94vw)" top="6vh" destroy-on-close @close="close">
        <div v-if="file" class="step-file-heading">{{ file.filename }}</div>
        <div v-if="pending" class="muted">正在加载附件…</div>
        <div v-else-if="error" role="alert">{{ error }}</div>
        <template v-else-if="file">
          <div v-if="!canDownloadOriginal" class="muted">仅显示可用的文字摘录。查看原文件或图片，请联系管理员授权「下载原件」。</div>
          <iframe v-if="pdf" :src="pdf" :title="file.filename" referrerpolicy="no-referrer"></iframe>
          <case-file-image v-else-if="isImage(file)" :file="file" :token="token" :show-copy="true" />
          <template v-else-if="file.preview">
            <div v-if="canDownloadOriginal" class="muted">文字摘录 · 最多 4000 字，完整内容和排版请下载原文件查看。</div>
            <pre>{{ file.preview }}</pre>
          </template>
          <div v-else-if="canDownloadOriginal">此附件无法在线预览，请下载原文件查看。</div>
        </template>
        <template #footer>
          <file-actions v-if="file" :key="file.id" :file="file" :token="token"/>
          <el-button @click="visible=false">关闭</el-button>
        </template>
      </el-dialog>`,
  };

  window.CaseStepFiles = {
    props: {step:Object, files:Array, token:String, busy:Boolean, readonly:Boolean},
    emits: ["upload", "change"],
    components: {FileActions, CaseFileImage: window.CaseFileImage},
    inject: ['viewAttachment'],
    computed: {
      linked() {
        const byId = new Map(this.files.map(file => [file.id, file]));
        return (this.step.attachment_ids || []).map(id => byId.get(id)).filter(Boolean);
      },
      available() {
        return this.files.filter(file => !this.step.attachment_ids.includes(file.id));
      },
    },
    methods: {isImage},
    template: `
      <div class="step-files">
        <div v-if="!readonly" class="step-file-actions">
          <el-button link type="primary" size="small" :disabled="busy" @click="$emit('upload')">
            <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">
              <path d="M20.5 11 11 20.5a6 6 0 0 1-8.5-8.5L13 1.5a4 4 0 0 1 5.7 5.7L8.2 17.7a2 2 0 0 1-2.9-2.8L15 5.3"/>
            </svg>添加附件
          </el-button>
          <el-dropdown v-if="available.length" trigger="click" :max-height="220"
            @command="id=>$emit('change', [...step.attachment_ids,id])">
            <el-button link size="small">关联已有 ▾</el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item v-for="f in available" :key="f.id" :command="f.id">
                <span class="step-existing" :title="f.filename">{{f.filename}}</span>
              </el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
        </div>
        <div v-for="f in linked" :key="f.id" class="step-file">
          <case-file-image v-if="isImage(f)" :file="f" :token="token" :show-copy="true"/>
          <button type="button" class="step-file-name" :title="'预览 '+f.filename" @click="viewAttachment(f.id)">{{ f.filename }}</button>
          <file-actions :file="f" :token="token" />
          <el-button v-if="!readonly" link size="small" title="解除步骤关联" aria-label="解除步骤关联"
             @click="$emit('change',step.attachment_ids.filter(id=>id!==f.id))">✕</el-button>
        </div>
      </div>`,
  };
})();
