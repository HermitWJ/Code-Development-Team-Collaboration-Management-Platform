<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { agentApi } from '../../api/agent'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'
import { copyText } from '../../utils/clipboard'

// 系统提示词模板库：把团队反复使用的角色设定沉淀下来，配置智能体时直接套用。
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

const form = reactive({
  id: 0,
  name: '',
  scene: '',
  description: '',
  tagsText: '',
  content: '',
})

const editing = computed(() => Boolean(form.id))
const sceneOptions = computed(() => scenes.value || [])
const filterLabel = computed(
  () =>
    sceneOptions.value.find((item) => item.value === sceneFilter.value)?.label ||
    '全部场景'
)

// 团队成员都能读；只有负责人能改，避免半成品模板被别人误用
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

function pick(row) {
  form.id = row.id
  form.name = row.name || ''
  form.scene = row.scene || ''
  form.description = row.description || ''
  form.tagsText = (row.tags || []).join('，')
  form.content = row.content || ''
}

// 场景预置模板：一键带出推荐内容，保存后成为团队自己的模板
function applyPreset() {
  const hit = sceneOptions.value.find((item) => item.value === form.scene)
  if (!hit) {
    toast.notify('先选择接入场景，再套用推荐内容', { tone: 'error' })
    return
  }
  if (!hit.prompt_template) {
    toast.notify('该场景暂无推荐模板，可直接写自己的提示词', { tone: 'error' })
    return
  }
  if (form.content.trim() && !window.confirm('将覆盖当前内容，继续？')) return
  if (!form.name.trim()) form.name = `${hit.label}模板`
  form.content = hit.prompt_template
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
      const row = await agentApi.promptTemplates.update(
        teamId.value,
        form.id,
        payload()
      )
      pick(row)
      toast.notify('模板已保存', { tone: 'success' })
    } else {
      const row = await agentApi.promptTemplates.create(teamId.value, payload())
      pick(row)
      toast.notify('模板已创建', { tone: 'success' })
    }
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function remove(row, event) {
  if (!canManage.value) return
  if (!window.confirm(`确定删除模板「${row.name}」吗？`)) return
  event?.stopPropagation()
  try {
    await agentApi.promptTemplates.remove(teamId.value, row.id)
    if (form.id === row.id) resetForm()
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
        <button v-if="canManage" class="btn btn--primary btn--sm" @click="resetForm">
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
          v-for="item in sceneOptions"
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

    <div class="layout">
      <section class="card card--list">
        <div class="card__head">
          <h2 class="card__title">模板库</h2>
          <span class="u-label">{{ loading ? '加载中…' : '按场景筛选' }}</span>
        </div>

        <div v-if="rows.length" class="tpl-list">
          <article
            v-for="row in rows"
            :key="row.id"
            class="tpl"
            :class="{ 'is-active': form.id === row.id }"
            @click="pick(row)"
          >
            <div class="tpl__head">
              <span class="tpl__name">{{ row.name }}</span>
              <span class="chip">{{ row.scene_label || '通用' }}</span>
            </div>
            <p class="tpl__desc">{{ row.description || '没有描述。' }}</p>
            <div class="tpl__meta u-label u-mono">
              {{ row.content.length }} 字 · {{ row.owner?.display_name || '—' }}
            </div>
            <div class="tpl__ops">
              <button class="btn btn--quiet btn--sm" @click="copy(row, $event)">
                复制内容
              </button>
              <button
                v-if="canManage"
                class="btn btn--quiet btn--sm btn--danger"
                @click="remove(row, $event)"
              >
                删除
              </button>
            </div>
          </article>
        </div>
        <div v-else class="empty">
          <p class="u-muted">
            {{
              keyword || sceneFilter
                ? '没有匹配的模板。'
                : '还没有模板，从右侧新建一个，或先选场景套用推荐内容。'
            }}
          </p>
        </div>
      </section>

      <section class="card card--editor">
        <div class="card__head">
          <h2 class="card__title">{{ editing ? '编辑模板' : '新建模板' }}</h2>
          <span class="u-label u-mono">{{ editing ? `#${form.id}` : '未保存' }}</span>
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
              <option v-for="item in sceneOptions" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <button class="btn btn--sm" @click="applyPreset">套用场景推荐</button>
          </div>
          <span class="field__hint">
            场景只用于归类与筛选；智能体引用模板时仍以模板内容为准。
          </span>
        </div>
        <div class="field">
          <span class="field__label">描述</span>
          <input
            v-model="form.description"
            class="underline-input"
            placeholder="这个模板适合哪些智能体"
          />
        </div>
        <div class="field">
          <span class="field__label">标签</span>
          <input v-model="form.tagsText" class="underline-input" placeholder="逗号分隔，最多 5 个" />
        </div>
        <div class="field field--grow">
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

        <div class="editor__ops">
          <button
            v-if="editing"
            class="btn btn--quiet btn--sm"
            @click="resetForm"
          >
            新建而不是修改
          </button>
          <button
            class="btn btn--primary btn--sm"
            :disabled="busy || !canManage"
            :title="canManage ? '' : '只有团队负责人可以维护模板'"
            @click="save"
          >
            {{ busy ? '保存中…' : '保存模板' }}
          </button>
        </div>
      </section>
    </div>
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
.layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);
  gap: var(--space-4);
  align-items: start;
}
.card {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-5);
}
.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-4);
}
.card__title { font-size: var(--fs-h2); line-height: var(--lh-h2); font-weight: 600; }
.tpl-list { display: flex; flex-direction: column; gap: var(--space-2); }
.tpl {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--bg-sunken) 55%, transparent);
  cursor: pointer;
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.tpl:hover { border-color: var(--line-lit); }
.tpl.is-active {
  border-color: color-mix(in srgb, var(--accent) 45%, transparent);
  background: var(--accent-grad-soft);
  box-shadow: inset 3px 0 0 var(--accent);
}
.tpl__head { display: flex; align-items: center; gap: var(--space-2); }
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
.tpl__meta { color: var(--ink-3); font-size: 10px; }
.tpl__ops { display: flex; gap: var(--space-2); }
.chip {
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  font-size: 10px;
  color: var(--ink-2);
}
.card--editor { display: flex; flex-direction: column; gap: var(--space-4); position: sticky; top: var(--space-4); }
.field { display: flex; flex-direction: column; gap: var(--space-2); }
.field--grow { flex: 1; }
.field__label { font-size: var(--fs-label); color: var(--ink-2); }
.field__row { display: flex; align-items: center; gap: var(--space-3); }
.field__hint { font-size: var(--fs-label); color: var(--ink-3); line-height: 1.6; }
.tpl__content { min-height: 300px; resize: vertical; }
.editor__ops {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  padding-top: var(--space-3);
  border-top: 1px solid var(--line-hair);
}
.empty { padding: var(--space-8) 0; }
@media (max-width: 992px) {
  .layout { grid-template-columns: 1fr; }
  .card--editor { position: static; }
  .page__head { flex-direction: column; align-items: flex-start; }
}
</style>
