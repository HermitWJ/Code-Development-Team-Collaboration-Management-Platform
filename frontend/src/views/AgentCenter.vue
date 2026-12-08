<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { agentApi } from '../api/agent'
import { useTeamStore } from '../stores/team'
import { useToastStore } from '../stores/toast'
import { restoreShatter, shatter } from '../utils/shatter'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const tab = ref('all')
const keyword = ref('')
const agents = ref([])
const counts = ref({ all: 0, mine: 0, starred: 0, archived: 0 })
const canManage = ref(false)
const loading = ref(false)
const busyId = ref(null)

const TABS = [
  { key: 'all', label: '全部' },
  { key: 'mine', label: '我创建的' },
  { key: 'starred', label: '我收藏的' },
  { key: 'archived', label: '已归档' },
]

const STATUS_LABELS = { draft: '草稿', published: '已发布', archived: '已归档' }

async function loadAgents() {
  if (!teamId.value) return
  loading.value = true
  try {
    const data = await agentApi.list(teamId.value, {
      tab: tab.value,
      q: keyword.value.trim(),
    })
    agents.value = data.results || []
    counts.value = data.counts || counts.value
    canManage.value = !!data.can_manage
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    loading.value = false
  }
}

function switchTab(key) {
  tab.value = key
  loadAgents()
}

function openCreate() {
  router.push({ name: 'agent-new', params: { teamId: teamId.value } })
}

function openConfig(row) {
  router.push({
    name: 'agent-edit',
    params: { teamId: teamId.value, agentId: row.id },
  })
}

async function toggleStar(row) {
  busyId.value = row.id
  try {
    const data = row.is_starred
      ? await agentApi.unstar(teamId.value, row.id)
      : await agentApi.star(teamId.value, row.id)
    row.is_starred = data.starred
    row.star_count = data.star_count
    counts.value.starred += data.starred ? 1 : -1
    if (tab.value === 'starred') await loadAgents()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyId.value = null
  }
}

async function publish(row) {
  busyId.value = row.id
  try {
    await agentApi.publish(teamId.value, row.id, 'publish')
    toast.notify(`「${row.name}」已发布`, { tone: 'success' })
    await loadAgents()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyId.value = null
  }
}

async function archive(row) {
  if (!window.confirm(`确定归档「${row.name}」吗？归档后不再出现在使用方选择器中。`)) {
    return
  }
  busyId.value = row.id
  try {
    await agentApi.publish(teamId.value, row.id, 'archive')
    toast.notify('已归档', { tone: 'success' })
    await loadAgents()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyId.value = null
  }
}

async function removeAgent(row, event) {
  if (!window.confirm(`确定删除「${row.name}」吗？不可恢复。`)) return
  const el = event?.currentTarget?.closest('.agent-card') || null
  busyId.value = row.id
  await shatter(el)
  try {
    await agentApi.remove(teamId.value, row.id)
    toast.notify('已删除', { tone: 'success' })
    await loadAgents()
  } catch (err) {
    restoreShatter(el)
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyId.value = null
  }
}

function onSearch() {
  loadAgents()
}

onMounted(async () => {
  await team.loadTeams().catch(() => {})
  await loadAgents()
})
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 智能能力 / 智能体平台</nav>
        <h1 class="display">智能体</h1>
        <p class="u-muted page__lead">
          每个智能体独立配置指令、工具授权、运行限额与模型，发布后生成不可变版本；
          调用量、成功率、Token、工具使用与人工采纳率都可度量。
        </p>
      </div>
      <div class="page__head-right">
        <button
          class="btn btn--quiet btn--sm"
          @click="router.push({ name: 'prompt-templates', params: { teamId } })"
        >
          提示词模板
        </button>
        <button
          class="btn btn--quiet btn--sm"
          @click="router.push({ name: 'capability-modules', params: { teamId } })"
        >
          能力模块
        </button>
        <button v-if="canManage" class="btn btn--primary btn--sm" @click="openCreate">
          新建智能体
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="tabs">
      <button
        v-for="item in TABS"
        :key="item.key"
        class="tab"
        :class="{ 'is-active': tab === item.key }"
        @click="switchTab(item.key)"
      >
        {{ item.label }}
        <span class="tab__n">{{ counts[item.key] || 0 }}</span>
      </button>
      <div class="tabs__gap"></div>
      <input
        v-model="keyword"
        class="underline-input tabs__search"
        placeholder="搜索名称、英文名或描述"
        @keyup.enter="onSearch"
      />
      <button class="btn btn--quiet btn--sm" @click="onSearch">搜索</button>
    </div>

    <div v-if="agents.length" class="agent-grid">
      <article v-for="row in agents" :key="row.id" class="agent-card">
        <div class="agent-card__head">
          <div class="agent-card__mark">{{ (row.name || 'A').slice(0, 1) }}</div>
          <div class="agent-card__title">
            <div class="agent-card__name">
              {{ row.name }}
              <span class="chip" :data-status="row.status">
                {{ STATUS_LABELS[row.status] || row.status }}
              </span>
              <span v-if="row.is_default" class="chip chip--accent">默认</span>
            </div>
            <div class="u-label u-mono">
              {{ row.slug }} · v{{ row.active_version?.label || '0.0' }} ·
              {{ row.kind_label }} · {{ row.owner?.display_name || '—' }}
            </div>
          </div>
        </div>

        <p class="agent-card__desc">
          {{ row.description || '这个智能体还没有描述。' }}
        </p>

        <div v-if="row.tags?.length" class="agent-card__tags">
          <span v-for="tag in row.tags" :key="tag" class="tag">{{ tag }}</span>
        </div>

        <div class="agent-card__meta u-label u-mono">
          {{ row.runtime_label }} · {{ row.provider_label }} ·
          {{ row.model || '未选模型' }} · 工具 {{ row.tools?.length || 0 }} ·
          ★ {{ row.star_count }} · 使用 {{ row.use_count }}
        </div>

        <div class="agent-card__ops">
          <button class="btn btn--sm" @click="openConfig(row)">配置调试</button>
          <button
            v-if="row.status === 'published'"
            class="btn btn--quiet btn--sm"
            @click="router.push({ name: 'code-reviews', params: { teamId } })"
          >
            去使用
          </button>
          <button
            v-else-if="canManage"
            class="btn btn--quiet btn--sm"
            :disabled="busyId === row.id"
            @click="publish(row)"
          >
            发布
          </button>
          <button
            class="btn btn--quiet btn--sm"
            :disabled="busyId === row.id"
            @click="toggleStar(row)"
          >
            {{ row.is_starred ? '取消收藏' : '收藏' }}
          </button>
          <button
            v-if="canManage && row.status !== 'archived'"
            class="btn btn--quiet btn--sm"
            :disabled="busyId === row.id"
            @click="archive(row)"
          >
            归档
          </button>
          <button
            v-if="canManage"
            class="btn btn--quiet btn--sm btn--danger"
            :disabled="busyId === row.id"
            @click="removeAgent(row, $event)"
          >
            删除
          </button>
        </div>
      </article>
    </div>

    <div v-else-if="!loading" class="empty">
      <p class="u-muted">
        {{ keyword ? '没有匹配的智能体。' : '还没有智能体。新建一个，发布后就能在代码评审里选它。' }}
      </p>
      <button v-if="canManage && !keyword" class="btn btn--primary btn--sm" @click="openCreate">
        新建智能体
      </button>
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
.page__head-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
  white-space: nowrap;
}
.page__lead { margin-top: var(--space-2); max-width: 760px; }
.page__rule { height: 1px; background: linear-gradient(90deg, color-mix(in srgb, var(--accent) 52%, transparent), color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%, var(--line-hair) 82%); margin-bottom: var(--space-6); }

.tabs {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  margin-bottom: var(--space-6);
  border-bottom: 1px solid var(--line-base);
}
.tab {
  padding: var(--space-2) 0;
  border: 0;
  border-bottom: 2px solid transparent;
  background: none;
  font: inherit;
  font-size: var(--fs-label);
  color: var(--ink-2);
  cursor: pointer;
}
.tab.is-active { color: var(--ink); border-bottom-color: var(--accent); font-weight: 600; }
.tab__n { margin-left: 4px; color: var(--ink-3); font-size: 10px; }
.tabs__gap { flex: 1; }
.tabs__search { width: 260px; }

.agent-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: var(--space-4);
}
.agent-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  transition: transform var(--t-hover) var(--ease-spring),
    border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.agent-card:hover {
  transform: translateY(-2px);
  border-color: var(--line-lit);
  box-shadow: var(--shadow-2);
}
.agent-card__head { display: flex; align-items: flex-start; gap: var(--space-3); }
.agent-card__mark {
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  display: grid;
  place-items: center;
  border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent);
  border-radius: var(--radius-sm);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.agent-card__title { min-width: 0; }
.agent-card__name {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-weight: 600;
}
.agent-card__desc {
  margin: 0;
  min-height: 40px;
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.7;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.agent-card__tags { display: flex; flex-wrap: wrap; gap: 4px; }
.tag {
  padding: 1px 6px;
  border: 1px solid var(--line-hair);
  font-size: 10px;
  color: var(--ink-2);
}
.agent-card__meta { color: var(--ink-3); font-size: 10px; }
.agent-card__ops {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding-top: var(--space-3);
  border-top: 1px solid var(--line-hair);
}
.chip {
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  font-size: 10px;
  color: var(--ink-2);
}
.chip[data-status='published'] { border-color: var(--status-released); color: var(--status-released); }
.chip[data-status='draft'] { border-style: dashed; }
.chip--accent { border-color: var(--accent); color: var(--accent); }
.empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-3);
  padding: var(--space-12) 0;
}
</style>
