<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { agentApi } from '../../api/agent'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'
import { copyText } from '../../utils/clipboard'

// 系统提示词模板库：列表 + 弹窗编辑，避免右侧常驻表单把页面撑出视口。
const route = useRoute()
const team = useTeamStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)

const rows = ref([])
const scenes = ref([])
const canManage = ref(false)
const loading = ref(false)
const busy = ref(false)
const keyword = ref('')
const sceneFilter = ref('')

const modalOpen = ref(false)
const form = reactive({
  id: 0,
  name: '',
  scene: '',
  description: '',
  tagsText: '',
  content: '',
})

const editing = computed(() => Boolean(form.id))
const filterLabel = computed(
  () =>
    scenes.value.find((item) => item.value === sceneFilter.value)?.label ||
    '全部场景'
)
const currentScene = computed(
  () => scenes.value.find((item) => item.value === form.scene) || null
)

async function load() {
  if (!teamId.value) return
  loading.value = true
  try {
    const data = await agentApi.promptTemplates.list(teamId.value, {
      q: keyword.value.trim(),
      scene: sceneFilter.value,
    })
    rows.value = data.results || []
    scenes.value = data.scenes || []
    canManage.value = !!data.can_manage
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    loading.value = false
  }
}

function resetForm() {
  form.id = 0
  form.name = ''
  form.scene = ''
  form.description = ''
  form.tagsText = ''
  form.content = ''
}

function openCreate() {
  resetForm()
  modalOpen.value = true
}

function openEdit(row) {
  form.id = row.id
  form.name = row.name || ''
  form.scene = row.scene || ''
  form.description = row.description || ''
  form.tagsText = (row.tags || []).join('，')
  form.content = row.content || ''
  modalOpen.value = true
}

function closeModal() {
  if (busy.value) return
  modalOpen.value = false
}

// 场景预置模板：一键带出推荐内容，保存后成为团队自己的模板
function applyPreset() {
  if (!currentScene.value) {
    toast.notify('先选择接入场景，再套用推荐内容', { tone: 'error' })
    return
  }
  if (!currentScene.value.prompt_template) {
    toast.notify('该场景暂无推荐模板，可直接写自己的提示词', { tone: 'error' })
    return
  }
  if (form.content.trim() && !window.confirm('将覆盖当前内容，继续？')) return
  if (!form.name.trim()) form.name = `${currentScene.value.label}模板`
  form.content = currentScene.value.prompt_template
}

function payload() {
  return {
    name: form.name.trim(),
    scene: form.scene.trim(),
    description: form.description.trim(),
    tags: form.tagsText
      .split(/[,，\s]+/)
      .map((item) => item.trim())
      .filter(Boolean)
      .slice(0, 5),
    content: form.content,
  }
}

async function save() {
  if (!canManage.value) return
  if (!form.name.trim()) {
    toast.notify('模板名称必填', { tone: 'error' })
    return
  }
  if (!form.content.trim()) {
    toast.notify('模板内容不能为空', { tone: 'error' })
    return
  }
  busy.value = true
  try {
    if (editing.value) {
      await agentApi.promptTemplates.update(teamId.value, form.id, payload())
      toast.notify('模板已保存', { tone: 'success' })
    } else {
      await agentApi.promptTemplates.create(teamId.value, payload())
      toast.notify('模板已创建', { tone: 'success' })
    }
    modalOpen.value = false
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function remove(row, event) {
  if (!canManage.value) return
  event?.stopPropagation()
  if (!window.confirm(`确定删除模板「${row.name}」吗？`)) return
  try {
    await agentApi.promptTemplates.remove(teamId.value, row.id)
    await load()
    toast.notify('模板已删除', { tone: 'success' })
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

async function copy(row, event) {
  event?.stopPropagation()
  const ok = await copyText(row.content || '')
  toast.notify(ok ? '模板内容已复制' : '复制失败，请打开模板手动选择', {
    tone: ok ? 'success' : 'error',
  })
}

function setSceneFilter(value) {
  sceneFilter.value = value
  load()
}

watch(teamId, load)
onMounted(async () => {
  await team.loadTeams().catch(() => {})
  await load()
})
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 智能能力 / 提示词模板</nav>
        <h1 class="display">系统提示词模板</h1>
        <p class="u-muted page__lead">
          把团队反复使用的角色设定沉淀成模板，新建智能体时一键套用；
          模板随智能体配置一起保存，不做自动注入。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">共 {{ rows.length }} 个 · {{ filterLabel }}</span>
        <button v-if="canManage" class="btn btn--primary btn--sm" @click="openCreate">
          新建模板
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="toolbar">
      <div class="toolbar__filters">
        <button
          class="filter"
          :class="{ 'is-active': sceneFilter === '' }"
          @click="setSceneFilter('')"
        >
          全部场景
        </button>
        <button
          v-for="item in scenes"
          :key="item.value"
          class="filter"
          :class="{ 'is-active': sceneFilter === item.value }"
          @click="setSceneFilter(item.value)"
        >
          {{ item.label }}
        </button>
      </div>
      <div class="toolbar__search">
        <input
          v-model="keyword"
          class="underline-input"
          placeholder="搜索名称、描述或内容"
          @keyup.enter="load"
        />
        <button class="btn btn--quiet btn--sm" @click="load">搜索</button>
      </div>
    </div>

    <div v-if="rows.length" class="tpl-grid">
      <article
        v-for="row in rows"
        :key="row.id"
        class="tpl"
        :class="{ 'is-editable': canManage }"
        @click="canManage && openEdit(row)"
      >
        <div class="tpl__head">
          <span class="tpl__name">{{ row.name }}</span>
          <span class="chip">{{ row.scene_label || '通用' }}</span>
        </div>
        <p class="tpl__desc">{{ row.description || '没有描述。' }}</p>
        <p class="tpl__preview">{{ row.content || '（空模板）' }}</p>
        <div class="tpl__foot">
          <span class="u-label u-mono">
            {{ row.content.length }} 字 · {{ row.owner?.display_name || '—' }}
          </span>
          <div class="tpl__ops" @click.stop>
            <button class="btn btn--quiet btn--sm" @click="copy(row, $event)">
              复制
            </button>
            <button
              v-if="canManage"
              class="btn btn--quiet btn--sm"
              @click="openEdit(row)"
            >
              编辑
            </button>
            <button
              v-if="canManage"
              class="btn btn--quiet btn--sm btn--danger"
              @click="remove(row, $event)"
            >
              删除
            </button>
          </div>
        </div>
      </article>
    </div>

    <div v-else-if="!loading" class="empty">
      <p class="u-muted">
        {{
          keyword || sceneFilter
            ? '没有匹配的模板。'
            : '还没有模板。新建一个，或在弹窗里选场景套用推荐内容。'
        }}
      </p>
      <button v-if="canManage && !keyword && !sceneFilter" class="btn btn--primary btn--sm" @click="openCreate">
        新建模板
      </button>
    </div>

    <Transition name="panel" appear>
      <div v-if="modalOpen" class="overlay overlay--modal" @click.self="closeModal">
        <div class="modal tpl-modal">
          <div class="modal__head">
            <div>
              <div class="u-label">{{ editing ? '编辑模板' : '新建模板' }}</div>
              <div class="modal__title">{{ form.name || '系统提示词模板' }}</div>
            </div>
            <button class="btn btn--quiet btn--sm" @click="closeModal">关闭 ×</button>
          </div>

          <div class="field">
            <span class="field__label">模板名称</span>
            <input v-model="form.name" class="underline-input" placeholder="如：审计日志评审员" />
          </div>
          <div class="field">
            <span class="field__label">接入场景</span>
            <div class="field__row">
              <select v-model="form.scene" class="underline-select">
                <option value="">通用（不限场景）</option>
                <option v-for="item in scenes" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
              <button class="btn btn--sm" @click="applyPreset">套用场景推荐</button>
            </div>
            <span class="field__hint">
              场景只用于归类与筛选；智能体引用模板时以模板内容为准。
            </span>
          </div>
          <div class="field__row">
            <label class="field field--half">
              <span class="field__label">描述</span>
              <input
                v-model="form.description"
                class="underline-input"
                placeholder="这个模板适合哪些智能体"
              />
            </label>
            <label class="field field--half">
              <span class="field__label">标签</span>
              <input v-model="form.tagsText" class="underline-input" placeholder="逗号分隔，最多 5 个" />
            </label>
          </div>
          <div class="field">
            <div class="field__row">
              <span class="field__label">系统提示词内容</span>
              <span class="u-label">{{ form.content.length }} 字</span>
            </div>
            <textarea
              v-model="form.content"
              class="textarea tpl__content"
              placeholder="写下角色、关注点与表达要求；硬规则仍由运行时强制执行。"
            ></textarea>
          </div>

          <div class="modal__actions">
            <button class="btn btn--quiet btn--sm" @click="closeModal">取消</button>
            <button
              class="btn btn--primary btn--sm"
              :disabled="busy || !canManage"
              @click="save"
            >
              {{ busy ? '保存中…' : editing ? '保存修改' : '创建模板' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-12) var(--margin) var(--space-16);
}
.page__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-8);
}
.page__crumb { margin-bottom: var(--space-4); }
.page__lead { margin-top: var(--space-2); max-width: 760px; }
.page__head-right {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  white-space: nowrap;
}
.page__rule {
  height: 1px;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--accent) 52%, transparent),
    color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%,
    var(--line-hair) 82%
  );
  margin-bottom: var(--space-6);
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
  margin-bottom: var(--space-6);
}
.toolbar__filters { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.filter {
  padding: 3px 10px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: transparent;
  color: var(--ink-2);
  font: inherit;
  font-size: var(--fs-label);
  cursor: pointer;
}
.filter.is-active {
  border-color: color-mix(in srgb, var(--accent) 55%, transparent);
  background: var(--accent-grad-soft);
  color: var(--ink);
}
.toolbar__search { display: flex; align-items: center; gap: var(--space-3); }
.toolbar__search .underline-input { width: 240px; }
/* 列表自身滚动：数量多时也不会把页面撑高 */
.tpl-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: var(--space-3);
  max-height: calc(100vh - 320px);
  overflow-y: auto;
  padding-right: 2px;
}
.tpl {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  transition: border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.tpl.is-editable { cursor: pointer; }
.tpl:hover {
  border-color: var(--line-lit);
  box-shadow: var(--shadow-2);
}
.tpl__head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.tpl__name { font-weight: 600; }
.tpl__desc {
  margin: 0;
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.tpl__preview {
  margin: 0;
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  color: var(--ink-3);
  font-size: 11px;
  line-height: 1.7;
  white-space: pre-wrap;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.tpl__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  margin-top: auto;
  padding-top: var(--space-2);
  border-top: 1px solid var(--line-hair);
}
.tpl__foot .u-label { color: var(--ink-3); font-size: 10px; }
.tpl__ops { display: flex; gap: var(--space-1); }
.chip {
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  font-size: 10px;
  color: var(--ink-2);
}
.empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-3);
  padding: var(--space-12) 0;
}
.tpl-modal { width: min(720px, 100%); }
.field { display: flex; flex-direction: column; gap: var(--space-2); margin-bottom: var(--space-4); }
.field--half { flex: 1; min-width: 200px; }
.field__label { font-size: var(--fs-label); color: var(--ink-2); }
.field__row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.field__hint { font-size: var(--fs-label); color: var(--ink-3); line-height: 1.6; }
.tpl__content { min-height: 200px; max-height: 40vh; resize: vertical; }
@media (max-width: 992px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .tpl-grid { max-height: none; grid-template-columns: 1fr; }
}
</style>
