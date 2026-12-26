// 员工个人长期记忆管理抽屉（仅读写当前账号自己的记忆）
window.UserMemoryDrawer = {
  props: { api: Function },
  emits: ['close'],
  setup(props, { emit }) {
    const { ref, reactive, watch, onMounted } = Vue;
    const { ElMessage, ElMessageBox } = ElementPlus;

    const visible = ref(true);
    const loading = ref(false);
    const saving = ref(false);
    const enabled = ref(true);
    const autoExtract = ref(true);
    const category = ref('');
    const keyword = ref('');
    const items = ref([]);
    const counts = ref({ all: 0, profile: 0, episode: 0 });

    const adding = ref(false);
    const draft = reactive({ category: 'profile', product: '', content: '' });
    const editingId = ref(null);
    const editForm = reactive({ category: 'profile', product: '', content: '' });

    let searchTimer = null;

    async function load() {
      loading.value = true;
      try {
        const qs = new URLSearchParams();
        if (category.value) qs.set('category', category.value);
        if (keyword.value.trim()) qs.set('q', keyword.value.trim());
        const suffix = qs.toString() ? '?' + qs.toString() : '';
        const data = await props.api('/api/memories' + suffix, { quiet: true });
        enabled.value = Boolean(data.enabled);
        autoExtract.value = Boolean(data.auto_extract);
        counts.value = data.counts || { all: 0, profile: 0, episode: 0 };
        items.value = data.items || [];
      } catch (e) {
        ElMessage.error(e.message || '读取个人记忆失败');
      } finally {
        loading.value = false;
      }
    }

    async function saveSettings() {
      try {
        const res = await props.api('/api/memories/settings', {
          method: 'PUT',
          json: { enabled: enabled.value, auto_extract: autoExtract.value },
        });
        enabled.value = Boolean(res.enabled);
        autoExtract.value = Boolean(res.auto_extract);
        ElMessage.success('记忆设置已更新');
      } catch (e) {
        ElMessage.error(e.message || '更新设置失败');
        load();
      }
    }

    async function submitAdd() {
      const text = draft.content.trim();
      if (text.length < 2) return ElMessage.warning('请填写至少 2 个字的记忆内容');
      saving.value = true;
      try {
        await props.api('/api/memories', {
          method: 'POST',
          json: {
            category: draft.category,
            product: draft.product.trim(),
            content: text,
            pinned: draft.category === 'profile',
          },
        });
        draft.content = '';
        draft.product = '';
        adding.value = false;
        ElMessage.success('已添加到我的记忆');
        await load();
      } catch (e) {
        ElMessage.error(e.message || '添加失败');
      } finally {
        saving.value = false;
      }
    }

    function startEdit(item) {
      editingId.value = item.id;
      editForm.category = item.category;
      editForm.product = item.product || '';
      editForm.content = item.content || '';
    }

    async function saveEdit(id) {
      const text = editForm.content.trim();
      if (text.length < 2) return ElMessage.warning('记忆内容至少 2 个字');
      saving.value = true;
      try {
        await props.api('/api/memories/' + id, {
          method: 'PUT',
          json: {
            category: editForm.category,
            product: editForm.product.trim(),
            content: text,
            pinned: editForm.category === 'profile',
          },
        });
        editingId.value = null;
        ElMessage.success('记忆已更新');
        await load();
      } catch (e) {
        ElMessage.error(e.message || '更新失败');
      } finally {
        saving.value = false;
      }
    }

    async function removeItem(item) {
      try {
        await props.api('/api/memories/' + item.id, { method: 'DELETE' });
        ElMessage.success('已删除该条记忆');
        await load();
      } catch (e) {
        ElMessage.error(e.message || '删除失败');
      }
    }

    async function clearEpisodes() {
      try {
        await ElMessageBox.confirm(
          '将清空所有由对话自动沉淀的工作记忆，个人偏好与职责不会被删除。是否继续？',
          '清空对话记忆',
          { type: 'warning', confirmButtonText: '确认清空', cancelButtonText: '取消' }
        );
      } catch {
        return;
      }
      try {
        await props.api('/api/memories?category=episode', { method: 'DELETE' });
        ElMessage.success('已清空对话工作记忆');
        await load();
      } catch (e) {
        ElMessage.error(e.message || '清空失败');
      }
    }

    function fmtDate(iso) {
      if (!iso) return '';
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return '';
      return d.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' });
    }

    function onSearchInput() {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(load, 260);
    }

    watch(category, load);
    watch(visible, v => { if (!v) emit('close'); });
    onMounted(load);

    return {
      visible, loading, saving, enabled, autoExtract, category, keyword, items, counts,
      adding, draft, editingId, editForm,
      load, saveSettings, submitAdd, startEdit, saveEdit, removeItem, clearEpisodes, fmtDate, onSearchInput,
    };
  },
  template: `
  <el-drawer v-model="visible" title="我的长期记忆" size="min(94vw, 560px)" append-to-body destroy-on-close class="um-drawer">
    <div class="um-wrap">
      <div class="um-banner">
        个人记忆仅对你本人可见，用于跨周对话关联与输出偏好；如与公司现行 PRD 冲突，系统始终以 AI 知识库为准。
      </div>

      <div class="um-switches">
        <label class="um-switch-item">
          <div>
            <strong>启用个人长期记忆</strong>
            <small>对话时自动关联你的职责偏好与历史相关话题</small>
          </div>
          <el-switch v-model="enabled" @change="saveSettings" />
        </label>
        <label class="um-switch-item">
          <div>
            <strong>从对话自动沉淀记忆</strong>
            <small>在后台将有复用价值的业务讨论提炼为个人记忆卡片</small>
          </div>
          <el-switch v-model="autoExtract" :disabled="!enabled" @change="saveSettings" />
        </label>
      </div>

      <div class="um-toolbar">
        <div class="um-tabs" role="tablist">
          <button type="button" :aria-pressed="category===''" @click="category=''">全部 ({{ counts.all }})</button>
          <button type="button" :aria-pressed="category==='profile'" @click="category='profile'">偏好与职责 ({{ counts.profile }})</button>
          <button type="button" :aria-pressed="category==='episode'" @click="category='episode'">对话记忆 ({{ counts.episode }})</button>
        </div>
        <el-button size="small" type="primary" @click="adding=!adding">{{ adding ? '收起' : '+ 新增记忆' }}</el-button>
      </div>

      <div v-if="adding" class="um-add-card">
        <div class="um-form-row">
          <select v-model="draft.category" class="um-select" aria-label="记忆类型">
            <option value="profile">个人偏好与职责（每次对话常驻）</option>
            <option value="episode">历史工作记忆（按话题自动关联）</option>
          </select>
          <input v-model="draft.product" class="um-input" maxlength="128" placeholder="所属产品/模块（选填，如：会员卡 / 次卡）" />
        </div>
        <textarea v-model="draft.content" class="um-textarea" rows="3" maxlength="500"
          placeholder="例如：我主要负责会员卡和西九小程序测试；生成用例时优先按 P0/P1 分级，重点覆盖退款与并发边界。"></textarea>
        <div class="um-form-actions">
          <el-button size="small" @click="adding=false">取消</el-button>
          <el-button size="small" type="primary" :loading="saving" @click="submitAdd">保存记忆</el-button>
        </div>
      </div>

      <div class="um-search">
        <el-input v-model="keyword" size="small" clearable placeholder="搜索记忆内容或产品标签…" @input="onSearchInput" @clear="load" />
        <el-button v-if="counts.episode > 0" size="small" link type="danger" @click="clearEpisodes">清空对话记忆</el-button>
      </div>

      <div class="um-list" v-loading="loading">
        <div v-if="!loading && !items.length" class="um-empty">
          <p>暂无符合条件的个人记忆。</p>
          <p>你可以点击上方「+ 新增记忆」录入自己的负责产品与输出偏好，或在与小卡对话时自动沉淀。</p>
        </div>
        <article v-for="item in items" :key="item.id" class="um-item">
          <template v-if="editingId === item.id">
            <div class="um-form-row">
              <select v-model="editForm.category" class="um-select">
                <option value="profile">偏好与职责</option>
                <option value="episode">对话记忆</option>
              </select>
              <input v-model="editForm.product" class="um-input" maxlength="128" placeholder="产品/模块（选填）" />
            </div>
            <textarea v-model="editForm.content" class="um-textarea" rows="3" maxlength="500"></textarea>
            <div class="um-form-actions">
              <el-button size="small" @click="editingId=null">取消</el-button>
              <el-button size="small" type="primary" :loading="saving" @click="saveEdit(item.id)">保存</el-button>
            </div>
          </template>
          <template v-else>
            <div class="um-item-head">
              <span class="um-tag" :class="item.category==='profile' ? 'is-profile' : 'is-episode'">
                {{ item.category === 'profile' ? '偏好与职责' : '对话记忆' }}
              </span>
              <span v-if="item.product" class="um-tag is-product">{{ item.product }}</span>
              <span class="um-meta">{{ fmtDate(item.updated_at) }} · 已关联 {{ item.hit_count }} 次</span>
            </div>
            <p class="um-item-body">{{ item.content }}</p>
            <div class="um-item-foot">
              <span v-if="item.source_query" class="um-source" :title="item.source_query">源自提问：{{ item.source_query }}</span>
              <span v-else></span>
              <div class="um-item-ops">
                <button type="button" @click="startEdit(item)">编辑</button>
                <button type="button" class="danger" @click="removeItem(item)">删除</button>
              </div>
            </div>
          </template>
        </article>
      </div>
    </div>
  </el-drawer>`
};
