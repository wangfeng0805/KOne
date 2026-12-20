// Files remain at case level. Each revision records which of them belong to each step.
window.CaseStepFiles = {
  props: ['step', 'files', 'token', 'busy'],
  emits: ['upload', 'change'],
  computed: {
    linked() {
      const byId = new Map(this.files.map(file => [file.id, file]));
      return this.step.attachment_ids.map(id => byId.get(id)).filter(Boolean);
    },
    available() {
      return this.files.filter(file => !this.step.attachment_ids.includes(file.id));
    },
  },
  methods: {
    link(file) {
      return '/api/attachments/' + file.id + '/file?token=' + encodeURIComponent(this.token);
    },
    async copyImage(file) {
      const { ElMessage } = ElementPlus;
      if (!navigator.clipboard?.write || !window.ClipboardItem) {
        ElMessage.info('此环境不支持直接复制图片，可右键图片复制');
        return;
      }
      // Supply the promise during the click for browsers that require a user gesture.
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
        const item = new ClipboardItem({'image/png': png(this.link(file))});
        await navigator.clipboard.write([item]);
        ElMessage.success('图片已复制');
      } catch {
        ElMessage.warning('浏览器未能复制，请右键图片复制或检查剪贴板权限');
      }
    },
  },
  template: `
    <div class="step-files">
      <div class="step-file-actions">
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
        <template v-if="f.mime.startsWith('image/')">
          <el-image :src="link(f)" :alt="f.filename" :title="'预览 '+f.filename"
                    :preview-src-list="[link(f)]" preview-teleported fit="cover"/>
          <el-button link type="primary" size="small" @click="copyImage(f)">复制图片</el-button>
        </template>
        <a :href="link(f)" :title="'打开 '+f.filename" target="_blank" rel="noopener noreferrer">{{ f.filename }}</a>
        <el-button link size="small" title="解除步骤关联" aria-label="解除步骤关联"
           @click="$emit('change',step.attachment_ids.filter(id=>id!==f.id))">✕</el-button>
      </div>
    </div>`,
};
