<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { storyApi } from '../../api/story'
import { useProjectStore } from '../../stores/project'
import { useStoryStore } from '../../stores/story'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'
import { copyText } from '../../utils/clipboard'
import { restoreShatter, shatter } from '../../utils/shatter'
import StoryCreateModal from './components/StoryCreateModal.vue'
import StoryDrawer from './components/StoryDrawer.vue'
import StoryFilter from './components/StoryFilter.vue'
import StoryTable from './components/StoryTable.vue'

const route = useRoute()
const story = useStoryStore()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const createOpen = ref(false)
const filterOpen = ref(false)
// 需求单与缺陷页复用同一套列表/详情，靠路由 meta 区分分类
const category = computed(() => route.meta.category || 'story')
const isBug = computed(() => category.value === 'bug')
const pageTitle = computed(() => (isBug.value ? '缺陷' : '需求单'))
const itemLabel = computed(() => (isBug.value ? '缺陷单' : '需求单'))
const activeFilterCount = computed(
  () =>
    Object.entries(story.filters).filter(
      ([key, value]) =>
        !['ordering', 'project_id', 'category'].includes(key) && value
    ).length
)

// 每次加载都把当前项目写进筛选条件；没有项目时用 0，后端返回空而不是全团队数据
function reload() {
  const projectId = project.currentProjectId || 0
  if (story.filters.project_id !== projectId) {
    story.filters.project_id = projectId
  }
  if (story.filters.category !== category.value) {
    story.filters.category = category.value
    story.setPage(1)
  }
  // 缺陷只有 fix，清掉从需求页带来的类型筛选，避免筛出空列表
  if (category.value === 'bug' && story.filters.type) {
    story.filters.type = ''
  }
  story.loadList(teamId.value)
}

watch(() => team.epoch, reload)
watch(() => project.epoch, reload)

function openStoryFromQuery() {
  // 通知、看板等入口都用 ?story=<id> 直达详情；同路由的 query 变化也要响应
  const storyId = Number(route.query.story) || 0
  if (!storyId || story.selectedId === storyId) return
  story
    .openDetail(teamId.value, storyId)
    .catch((err) => toast.notify(err.message, { tone: 'error' }))
}

onMounted(() => {
  // 兼容从项目卡片带来的链接：项目已在列表时同步顶部下拉
  const queryProjectId = Number(route.query.project_id) || 0
  if (queryProjectId && project.projects.some((row) => row.id === queryProjectId)) {
    project.switchProject(queryProjectId)
  }
  filterOpen.value = activeFilterCount.value > 0
  reload()
  openStoryFromQuery()
})

watch(() => route.query.story, openStoryFromQuery)

function changePage(delta) {
  const next = story.page + delta
  if (next < 1 || (next - 1) * story.pageSize >= story.total) return
  story.setPage(next)
  reload()
}

const pageCount = computed(() => Math.max(1, Math.ceil(story.total / story.pageSize)))

function formatTime(iso) {
  if (!iso) return '—'
  const date = new Date(iso)
  return date.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  })
}

const lastUpdate = computed(() => {
  if (!story.list.length) return '—'
  const newest = story.list.reduce((a, b) =>
    a.updated_at > b.updated_at ? a : b
  )
  return formatTime(newest.updated_at)
})

async function doCopy(text) {
  if (!text) return
  const ok = await copyText(text)
  toast.notify(
    ok ? 'commit 标题已复制' : '复制失败，请在详情里手动选中标题',
    { tone: ok ? 'info' : 'error' }
  )
}

function onCreated(created) {
  createOpen.value = false
  reload()
  toast.notify(`已创建 ${created.story_no}`, {
    timeout: 8000,
    action: {
      label: '复制 commit 标题',
      onClick: () => doCopy(created.commit_title),
    },
  })
}

async function removeStory(row, el) {
  if (!window.confirm(`确定删除 ${row.story_no}「${row.title}」吗？\n删除后列表与详情都不再显示，历史流水保留。`)) {
    return
  }
  await shatter(el)
  try {
    await storyApi.remove(teamId.value, row.id)
    if (story.selectedId === row.id) story.closeDetail()
    reload()
    toast.notify(`${row.story_no} 已删除`)
  } catch (err) {
    restoreShatter(el)
    toast.notify(err.message, { tone: 'error' })
  }
}
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div class="page__title-block">
        <nav class="page__crumb u-label" aria-label="面包屑">
          协作平台 / 项目管理 / {{ pageTitle }}
        </nav>
        <h1 class="display">{{ pageTitle }}</h1>
        <p class="page__lead u-muted">
          {{ isBug ? '当前项目下的缺陷单，与需求单共用状态流转与评审链路。' : '当前项目下的需求单，找到那一单，看进度，复制提交标题。' }}
        </p>
      </div>
      <div class="page__meta">
        <div class="page__meta-cell">
          <span class="u-label">当前项目</span>
          <span>{{ project.currentProject?.name || '未选择' }}</span>
        </div>
        <div class="page__meta-cell">
          <span class="u-label">{{ pageTitle }}总数</span>
          <span class="u-num page__meta-num">{{ story.total }}</span>
        </div>
        <div class="page__meta-cell">
          <span class="u-label">本页最近更新</span>
          <span class="u-mono">{{ lastUpdate }}</span>
        </div>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="page__toolbar">
      <div class="page__toolbar-left">
        <button
          class="btn btn--quiet btn--sm filter-toggle"
          :class="{ 'is-on': filterOpen }"
          type="button"
          data-tour="story-filter-toggle"
          :aria-expanded="filterOpen"
          @click="filterOpen = !filterOpen"
        >
          <svg class="page__tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M4 6h16M7 12h10M10 18h4" />
          </svg>
          筛选
          <span v-if="activeFilterCount" class="filter-toggle__count u-mono">
            {{ activeFilterCount }}
          </span>
          <span class="filter-toggle__chevron" aria-hidden="true">▾</span>
        </button>
        <span class="page__toolbar-hint">
          {{ filterOpen ? '条件已展开，修改后自动刷新' : '按状态、类型、负责人或关键字筛选' }}
        </span>
      </div>
      <button
        class="btn btn--primary"
        type="button"
        data-tour="story-create"
        @click="createOpen = true"
      >
        <svg class="page__tool-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
          <path d="M12 5v14M5 12h14" />
        </svg>
        新建{{ itemLabel }}
      </button>
    </div>
    <div v-if="filterOpen" class="filter-tray">
      <StoryFilter :team-id="teamId" :category="category" @change="reload" />
    </div>

    <div v-if="!project.currentProjectId" class="state-block">
      <div class="state-block__title">还没有选择项目</div>
      <div class="state-block__desc">
        {{ pageTitle }}按项目隔离，请先在顶部下拉选择项目，或到「项目管理」创建。
      </div>
    </div>

    <StoryTable
      v-else
      :team-id="teamId"
      :category="category"
      @reload="reload"
      @copy="doCopy"
      @delete="removeStory"
    />

    <div class="page__pager">
      <span class="u-mono">{{ story.total }} 条 · 第 {{ story.page }} / {{ pageCount }} 页</span>
      <div class="page__pager-actions">
        <button class="btn btn--sm" :disabled="story.page <= 1" @click="changePage(-1)">上一页</button>
        <button
          class="btn btn--sm"
          :disabled="story.page >= pageCount"
          @click="changePage(1)"
        >
          下一页
        </button>
      </div>
    </div>

    <StoryCreateModal
      v-if="createOpen"
      :team-id="teamId"
      :category="category"
      @close="createOpen = false"
      @created="onCreated"
    />
    <StoryDrawer :team-id="teamId" @reload="reload" />
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-8) var(--margin) var(--space-12);
}
.page__head {
  display: grid;
  grid-template-columns: 8fr 4fr;
  gap: var(--gutter);
  align-items: end;
  padding-bottom: var(--space-6);
}
.page__crumb {
  margin-bottom: var(--space-4);
}
.page__lead {
  margin-top: var(--space-2);
}
.page__meta {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--glass-border);
  border-radius: 14px;
  background: var(--surface-glass);
  box-shadow: var(--shadow-1);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
}
.page__meta-cell {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  text-align: left;
  white-space: nowrap;
  min-width: 0;
}
.page__meta-cell + .page__meta-cell {
  padding-left: var(--space-3);
  border-left: 1px solid var(--line-hair);
}
.page__meta-num {
  font-size: var(--fs-h2);
  line-height: var(--lh-h2);
}
.page__rule {
  height: 1px;
  background: linear-gradient(90deg, var(--line-base), transparent);
  margin-bottom: var(--space-5);
}
.page__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  margin-bottom: var(--space-4);
  padding: 7px 8px;
  border: 1px solid var(--glass-border);
  border-radius: 14px;
  background: color-mix(in srgb, var(--glass-card-bg) 86%, transparent);
  box-shadow: var(--shadow-1);
  backdrop-filter: var(--blur-glass-soft);
  -webkit-backdrop-filter: var(--blur-glass-soft);
}
.page__toolbar-left {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  min-width: 0;
}
.page__toolbar-hint {
  color: var(--ink-3);
  font-size: var(--fs-label);
}
.page__tool-icon {
  width: 14px;
  height: 14px;
  flex: 0 0 14px;
}
.filter-toggle {
  border: 1px solid var(--glass-border);
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  background: var(--glass-input-bg);
}
.filter-toggle.is-on {
  border-color: color-mix(in srgb, var(--accent) 44%, transparent);
  background: var(--accent-soft);
  color: var(--ink);
}
.filter-toggle__count {
  min-width: 16px;
  padding: 0 5px;
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--accent) 18%, transparent);
  color: var(--accent-strong);
  font-size: 10px;
  line-height: 16px;
}
.filter-toggle__chevron {
  font-size: 11px;
  color: var(--ink-3);
  transition: transform var(--t-hover) var(--ease-standard);
}
.filter-toggle.is-on .filter-toggle__chevron {
  transform: rotate(180deg);
}
.filter-tray {
  margin-bottom: var(--space-4);
  padding: var(--space-4) var(--space-5);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  animation: rise-in 200ms var(--ease-out);
}
.page__pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: var(--space-4);
  color: var(--ink-2);
}
.page__pager-actions {
  display: flex;
  gap: var(--space-2);
}
@media (max-width: 992px) {
  .page__head {
    grid-template-columns: 1fr;
  }
  .page__meta {
    text-align: left;
  }
  .page__meta-cell {
    text-align: left;
  }
  .page__toolbar {
    flex-wrap: wrap;
    align-items: center;
  }
  .page__toolbar-hint {
    display: none;
  }
}
@media (max-width: 720px) {
  .page {
    padding: var(--space-5) var(--space-4) var(--space-8);
  }
  .page__meta {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .page__meta-cell:nth-child(3) {
    grid-column: 1 / -1;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    padding: var(--space-2) 0 0;
    border-left: 0;
    border-top: 1px solid var(--line-hair);
  }
}
</style>
