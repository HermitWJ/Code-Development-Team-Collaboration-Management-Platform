<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import GitGraph from '../../components/GitGraph.vue'
import { codeApi } from '../../api/code'
import { formatTime, repoLinks } from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const rows = ref([])
const summary = ref({ total: 0, additions: 0, deletions: 0, files_changed: 0, authors: 0, branches: 0 })
const projects = ref([])
const loading = ref(false)
const error = ref('')
const filters = ref({ branch: '', keyword: '' })
const busy = ref(false)
const importOpen = ref(false)
const importForm = ref({
  story_id: '',
  branch_name: '',
  base_branch: '',
  raw: '',
})

// 视角：先需求单、后分支
const mode = ref('story')
const storyRows = ref([])
const selectedStoryId = ref('')

const branchRows = ref([])
const graph = ref({
  nodes: [],
  fork_point: '',
  head: '',
  status: 'pending',
  synced_at: '',
  truncated: false,
  base_branch: '',
  base_nodes: [],
  base_head: '',
  baseline: {
    sha: '',
    short_sha: '',
    source: 'live',
    outdated: false,
    pending_count: 0,
    merged_count: 0,
  },
  baseline_candidates: [],
})
const graphLoading = ref(false)
const view = ref('graph')
const selectedSha = ref('')

// 基线：默认跟随实时 merge-base；也可手动指定基线分支上的某个提交
const baselineMode = ref('auto')
const manualBase = ref('')

const baseline = computed(() => graph.value.baseline || {})
const baselineCandidates = computed(() => graph.value.baseline_candidates || [])
const baseNodes = computed(() => graph.value.base_nodes || [])

const selectedStory = computed(
  () =>
    storyRows.value.find((row) => String(row.id) === String(selectedStoryId.value)) ||
    null
)

const branches = computed(() => {
  const names = branchRows.value.map((row) => row.name)
  if (names.length) return names
  return [...new Set(rows.value.map((row) => row.branch_name).filter(Boolean))].sort()
})

const currentBranch = computed(
  () => branchRows.value.find((row) => row.name === filters.value.branch) || null
)

async function load() {
  if (!teamId.value) return
  loading.value = true
  try {
    const [data, projectRows, branchData, storyData] = await Promise.all([
      codeApi.commits(teamId.value, {
        ...filters.value,
        project_id: project.currentProjectId || 0,
      }),
      codeApi.projects(teamId.value),
      codeApi
        .branches(teamId.value, { project_id: project.currentProjectId || 0 })
        .catch(() => ({ results: [] })),
      codeApi
        .storyBranches(teamId.value, { project_id: project.currentProjectId || 0 })
        .catch(() => ({ stories: [] })),
    ])
    rows.value = data.results || []
    summary.value = data.summary || summary.value
    projects.value = projectRows
    branchRows.value = branchData.results || []
    storyRows.value = storyData.stories || []
    if (mode.value === 'story' && selectedStory.value) {
      filters.value.branch = selectedStory.value.branch_name
    } else if (!filters.value.branch && branchRows.value.length === 1) {
      filters.value.branch = branchRows.value[0].name
    }
    error.value = ''
    await loadGraph()
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function loadGraph() {
  if (!teamId.value || !project.currentProjectId || !filters.value.branch) {
    graph.value = { ...graph.value, nodes: [], base_nodes: [], baseline_candidates: [] }
    return
  }
  graphLoading.value = true
  try {
    const params = {
      project_id: project.currentProjectId,
      branch: filters.value.branch,
    }
    if (baselineMode.value === 'manual' && manualBase.value) {
      params.base_sha = manualBase.value
    }
    graph.value = await codeApi.graph(teamId.value, params)
  } catch (err) {
    error.value = err.message
  } finally {
    graphLoading.value = false
  }
}

function switchMode(next) {
  if (mode.value === next) return
  mode.value = next
  if (next === 'story' && selectedStory.value) {
    filters.value.branch = selectedStory.value.branch_name
  }
  loadGraph()
}

function onStoryChange() {
  manualBase.value = ''
  baselineMode.value = 'auto'
  const story = selectedStory.value
  if (story) {
    filters.value.branch = story.branch_name
    loadGraph()
  }
}

function onBaselineChange() {
  loadGraph()
}

onMounted(async () => {
  if (route.query.branch) {
    mode.value = 'branch'
    filters.value.branch = route.query.branch
  }
  if (route.query.story) {
    mode.value = 'story'
    selectedStoryId.value = String(route.query.story)
  }
  await load()
})

watch(() => team.epoch, load)
watch(() => project.epoch, load)
watch(
  () => route.query.branch,
  (branch) => {
    if (branch) {
      mode.value = 'branch'
      filters.value.branch = branch
      load()
    }
  }
)

function projectRepo(row) {
  const found = projects.value.find((item) => item.id === row.project)
  return found?.repo_url || ''
}

function commitLink(row) {
  if (row.url) return row.url
  return repoLinks(projectRepo(row), '', '', row.sha).commit
}

function openDetail(row) {
  selectedSha.value = row.sha
  router.push({
    name: 'code-commit-detail',
    params: { teamId: teamId.value, sha: row.sha },
    query: { project_id: project.currentProjectId },
  })
}

function openStory(row) {
  if (!row.story) return
  router.push({
    name: 'stories',
    params: { teamId: teamId.value },
    query: { story: row.story },
  })
}

async function importRows() {
  if (!project.currentProjectId) {
    toast.notify('请先在顶部选择项目', { tone: 'error' })
    return
  }
  let commits
  try {
    commits = JSON.parse(importForm.value.raw || '[]')
  } catch {
    toast.notify('commit JSON 格式不正确', { tone: 'error' })
    return
  }
  if (!Array.isArray(commits) || !commits.length) {
    toast.notify('请填写至少一条 commit 记录', { tone: 'error' })
    return
  }
  if (!importForm.value.branch_name.trim()) {
    toast.notify('请填写开发分支名', { tone: 'error' })
    return
  }
  busy.value = true
  try {
    const result = await codeApi.importCommits(teamId.value, {
      project_id: project.currentProjectId,
      story_id: Number(importForm.value.story_id) || null,
      branch_name: importForm.value.branch_name.trim(),
      base_branch: importForm.value.base_branch.trim(),
      commits,
    })
    toast.notify(`导入完成，新增 ${result.created} 条 commit`)
    importForm.value.raw = ''
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function syncFromLocal() {
  if (!importForm.value.story_id) {
    toast.notify('请填写需求单 ID 后再同步', { tone: 'error' })
    return
  }
  busy.value = true
  try {
    const result = await codeApi.syncBranch(teamId.value, {
      story_id: Number(importForm.value.story_id),
      branch_name: importForm.value.branch_name.trim(),
    })
    toast.notify(`同步完成，新增 ${result.created} 条 commit`)
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 代码工程 / 代码提交</nav>
        <h1 class="display">代码提交</h1>
        <p class="u-muted page__lead">
          先按需求单看它绑定的开发分支相对基线的提交，再按分支逐条查看；基线默认跟随最新
          {{ graph.base_branch || 'main' }}，也可手动指定。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">当前项目</span>
        <span class="page__project">{{ project.currentProject?.name || '未选择' }}</span>
        <button class="btn btn--sm" @click="load">刷新</button>
        <button v-if="team.canManage" class="btn btn--primary btn--sm" @click="importOpen = !importOpen">
          {{ importOpen ? '收起导入' : '导入 / 同步' }}
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="kpi-grid">
      <div><span class="u-label">提交数</span><span class="u-num kpi">{{ summary.total }}</span></div>
      <div><span class="u-label">新增行</span><span class="u-num kpi add">+{{ summary.additions }}</span></div>
      <div><span class="u-label">删除行</span><span class="u-num kpi del">−{{ summary.deletions }}</span></div>
      <div><span class="u-label">变更文件</span><span class="u-num kpi">{{ summary.files_changed }}</span></div>
      <div><span class="u-label">参与作者</span><span class="u-num kpi">{{ summary.authors }}</span></div>
      <div><span class="u-label">开发分支</span><span class="u-num kpi">{{ summary.branches }}</span></div>
    </div>

    <section v-if="importOpen && team.canManage" class="card import-card">
      <div class="card__head">
        <h2 class="card__title">导入 / 同步 commit</h2>
        <span class="u-label">写入当前项目：{{ project.currentProject?.slug || '未选择' }}</span>
      </div>
      <div class="import-grid">
        <input v-model="importForm.story_id" class="underline-input" placeholder="需求单 ID（可选）" />
        <input v-model="importForm.branch_name" class="underline-input u-mono" placeholder="开发分支 feature/…" />
        <input v-model="importForm.base_branch" class="underline-input u-mono" placeholder="基线分支（默认项目 main）" />
      </div>
      <textarea
        v-model="importForm.raw"
        class="underline-textarea import-json u-mono"
        placeholder='[{"sha":"…","title":"feat: …","author":"zhangsan","additions":40,"deletions":5,"files_changed":3}]'
      ></textarea>
      <div class="field__hint">
        按 (项目, 分支, SHA) 去重；同步按钮会读取项目配置的本地仓库，按 main..开发分支 生成记录。
      </div>
      <div class="card__actions">
        <button class="btn btn--sm" :disabled="busy" @click="syncFromLocal">从本地仓库同步</button>
        <button class="btn btn--primary btn--sm" :disabled="busy" @click="importRows">导入 commit</button>
      </div>
    </section>

    <div class="filter-row">
      <div class="mode-switch">
        <button class="btn btn--sm" :class="{ 'btn--primary': mode === 'story' }" @click="switchMode('story')">
          按需求单
        </button>
        <button class="btn btn--sm" :class="{ 'btn--primary': mode === 'branch' }" @click="switchMode('branch')">
          按分支
        </button>
      </div>

      <select
        v-if="mode === 'story'"
        v-model="selectedStoryId"
        class="underline-select"
        @change="onStoryChange"
      >
        <option value="">选择需求单</option>
        <option v-for="story in storyRows" :key="story.id" :value="String(story.id)">
          {{ story.story_no }} · {{ story.title }}（{{ story.branch_name }}）
        </option>
      </select>

      <select v-else v-model="filters.branch" class="underline-select" @change="loadGraph">
        <option value="">选择分支</option>
        <option v-for="branch in branches" :key="branch" :value="branch">{{ branch }}</option>
      </select>

      <input
        v-model="filters.keyword"
        class="underline-input search-input"
        placeholder="搜索标题 / SHA / 作者"
        @keyup.enter="load"
      />
      <button class="btn btn--sm" @click="load">筛选</button>
      <div class="view-switch">
        <button class="btn btn--sm" :class="{ 'btn--primary': view === 'graph' }" @click="view = 'graph'">
          提交树
        </button>
        <button class="btn btn--sm" :class="{ 'btn--primary': view === 'table' }" @click="view = 'table'">
          明细表
        </button>
      </div>
    </div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">提交记录没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load">重试加载</button>
    </div>

    <template v-else-if="view === 'graph'">
      <div v-if="!project.currentProjectId" class="state-block">
        <div class="state-block__title">还没有选择项目</div>
        <div class="state-block__desc">请在顶部下拉选择项目，提交记录按项目隔离。</div>
      </div>

      <div v-else-if="!filters.branch" class="state-block">
        <div class="state-block__title">
          {{ mode === 'story' ? '请选择一张需求单' : '请选择一条开发分支' }}
        </div>
        <div class="state-block__desc">
          {{ mode === 'story'
            ? '需求单在创建时绑定开发分支，选中后会显示该分支相对基线的提交。'
            : '分支列表来自已同步的仓库；在「分支查看」页点「查看提交树」也会直接跳到这里。' }}
        </div>
      </div>

      <template v-else>
        <div v-if="selectedStory && mode === 'story'" class="story-banner">
          <span class="u-mono story-banner__no">{{ selectedStory.story_no }}</span>
          <span class="story-banner__title">{{ selectedStory.title }}</span>
          <span class="u-label">开发分支 {{ selectedStory.branch_name }}</span>
          <span class="u-label">
            待合入 <span class="u-num pending">{{ baseline.pending_count || 0 }}</span>
            · 已合入 <span class="u-num merged">{{ baseline.merged_count || 0 }}</span>
          </span>
        </div>

        <div class="baseline-bar">
          <span class="u-label">基线</span>
          <select v-model="baselineMode" class="underline-select baseline-select" @change="onBaselineChange">
            <option value="auto">
              自动 · 跟随最新 {{ graph.base_branch || currentBranch?.base_branch || 'main' }}
            </option>
            <option value="manual" :disabled="!baselineCandidates.length">
              手动指定基线提交{{ baselineCandidates.length ? '' : '（暂无可选提交）' }}
            </option>
          </select>
          <select
            v-if="baselineMode === 'manual'"
            v-model="manualBase"
            class="underline-select baseline-select"
            @change="onBaselineChange"
          >
            <option value="">从 {{ graph.base_branch || 'main' }} 的近期提交中选一条</option>
            <option v-for="item in baselineCandidates" :key="item.sha" :value="item.sha">
              {{ item.short_sha }} · {{ item.title }}
            </option>
          </select>
          <span class="u-label baseline-sha">
            当前 <span class="u-mono">{{ baseline.short_sha || '—' }}</span>
            · {{ baseline.source === 'manual' ? '手动' : baseline.source === 'store' ? '库内快照' : '实时' }}
          </span>
          <span class="u-label">
            待合入 <span class="u-num pending">{{ baseline.pending_count || 0 }}</span>
            · 已合入 <span class="u-num merged">{{ baseline.merged_count || 0 }}</span>
          </span>
          <span v-if="baseline.outdated" class="u-label warn">库内迁出点已过期，建议点「立即同步」</span>
        </div>

        <div v-if="currentBranch" class="branch-meta">
          <span class="u-label">
            HEAD <span class="u-mono">{{ currentBranch.head_short_sha || '—' }}</span>
          </span>
          <span class="u-label">{{ currentBranch.commit_count }} commit</span>
          <span class="u-label">
            同步 {{ currentBranch.status_label }}
            <template v-if="currentBranch.last_synced_at">
              · {{ formatTime(currentBranch.last_synced_at) }}
            </template>
          </span>
        </div>

        <div class="tree-panels">
          <section class="tree-panel">
            <div class="tree-panel__head">
              <span class="u-label tree-panel__title">
                <i class="tree-panel__dot tree-panel__dot--branch"></i>
                {{ filters.branch }} · 相对基线的提交
              </span>
              <span class="u-label">
                {{ graph.nodes.length }} 条 · 待合入 {{ baseline.pending_count || 0 }}
              </span>
            </div>
            <GitGraph
              :nodes="graph.nodes"
              :fork-point="graph.fork_point"
              :head="graph.head"
              :selected="selectedSha"
              :loading="graphLoading"
              variant="branch"
              @select="openDetail"
            />
            <p v-if="graph.truncated" class="u-muted graph-hint">
              只显示最近 500 条提交，更早的请用「明细表」筛选。
            </p>
          </section>

          <section class="tree-panel">
            <div class="tree-panel__head">
              <span class="u-label tree-panel__title">
                <i class="tree-panel__dot tree-panel__dot--base"></i>
                {{ graph.base_branch || 'main' }} 最新提交
              </span>
              <span class="u-label">{{ baseNodes.length }} commit</span>
            </div>
            <GitGraph
              :nodes="baseNodes"
              :head="graph.base_head"
              :loading="graphLoading"
              variant="base"
            />
          </section>
        </div>
      </template>
    </template>

    <div v-else-if="loading && !rows.length" class="state-block">
      <div class="state-block__desc">正在读取当前项目的 commit 记录…</div>
    </div>

    <div v-else-if="!rows.length" class="state-block">
      <div class="state-block__title">当前项目没有提交记录</div>
      <div class="state-block__desc">调整筛选条件，或先在上方导入 / 同步 commit。</div>
    </div>

    <div v-else class="table-wrap">
      <table class="data-table commit-table">
        <thead>
          <tr>
            <th scope="col">SHA</th>
            <th scope="col">提交标题</th>
            <th scope="col">开发分支</th>
            <th scope="col">需求单</th>
            <th scope="col">作者</th>
            <th scope="col">提交时间</th>
            <th class="num" scope="col">变更</th>
            <th class="num" scope="col">外链</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id">
            <td>
              <button class="sha-btn u-mono" @click="openDetail(row)">{{ row.short_sha }}</button>
            </td>
            <td><span class="commit-title" :title="row.title">{{ row.title }}</span></td>
            <td><span class="u-mono branch-cell">{{ row.branch_name }}</span></td>
            <td>
              <button v-if="row.story_no" class="btn btn--quiet btn--sm u-mono" @click="openStory(row)">
                {{ row.story_no }} ↗
              </button>
              <span v-else class="u-label">—</span>
            </td>
            <td>{{ row.author || '—' }}</td>
            <td class="u-mono">{{ formatTime(row.committed_at) }}</td>
            <td class="num u-mono">
              <span class="add">+{{ row.additions }}</span> /
              <span class="del">−{{ row.deletions }}</span>
            </td>
            <td class="num">
              <a v-if="commitLink(row)" :href="commitLink(row)" target="_blank" rel="noopener"
                class="btn btn--quiet btn--sm">仓库 ↗</a>
            </td>
          </tr>
        </tbody>
      </table>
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
.page__lead { margin-top: var(--space-2); }
.page__head-right { display: flex; align-items: center; gap: var(--space-3); }
.page__project { font-weight: 600; }
.page__rule { height: 2px; background: var(--line-base); margin-bottom: var(--space-8); }
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  border: 1px solid var(--line-base);
  margin-bottom: var(--space-6);
}
.kpi-grid > div {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  padding: var(--space-3) var(--space-4);
  border-right: 1px solid var(--line-hair);
}
.kpi-grid > div:last-child { border-right: 0; }
.kpi { font-size: 22px; line-height: 30px; font-weight: 600; }
.add { color: var(--status-released); }
.del { color: var(--signal-error); }
.card {
  border: 1px solid var(--line-base);
  background: var(--bg-surface);
  padding: var(--space-6);
  margin-bottom: var(--space-6);
}
.card__head {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-4);
}
.card__title { font-size: var(--fs-h2); line-height: var(--lh-h2); font-weight: 600; }
.card__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  margin-top: var(--space-4);
}
.import-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-4);
  margin-bottom: var(--space-4);
}
.import-json { min-height: 96px; font-size: var(--fs-mono); }
.filter-row {
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: var(--space-4);
  margin-bottom: var(--space-6);
}
.filter-row .underline-select { max-width: 300px; }
.filter-row .search-input { flex: 1 1 200px; width: auto; min-width: 160px; }
.filter-row .btn,
.mode-switch .btn,
.view-switch .btn {
  flex-shrink: 0;
  white-space: nowrap;
}
.mode-switch,
.view-switch { display: flex; gap: var(--space-2); }
.view-switch { margin-left: auto; }
.story-banner {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-3);
  padding: var(--space-3) 0;
  border-top: 1px solid var(--line-hair);
}
.story-banner__no { color: var(--accent); font-size: 13px; }
.story-banner__title { font-weight: 600; }
.baseline-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-3);
  padding: var(--space-3) 0;
  border-top: 1px solid var(--line-hair);
}
.baseline-select { width: auto; min-width: 200px; max-width: 320px; }
.baseline-sha { color: var(--ink-3); }
.pending { color: var(--status-pending-accept); font-weight: 600; }
.merged { color: var(--status-released); font-weight: 600; }
.warn { color: var(--signal-warn); }
.branch-meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-4);
  padding: var(--space-3) 0;
  margin-bottom: var(--space-3);
  border-top: 1px solid var(--line-hair);
}
.graph-hint { margin-top: var(--space-3); font-size: var(--fs-label); }
.tree-panels {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
  align-items: start;
}
.tree-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--space-2) 0;
}
.tree-panel__title {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  color: var(--ink-2);
}
.tree-panel__dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.tree-panel__dot--branch { background: var(--accent); }
.tree-panel__dot--base { background: var(--status-developing); }
.commit-table { min-width: 1000px; }
.commit-table tbody td { height: 48px; }
.sha-btn {
  padding: 0;
  border: 0;
  border-bottom: 1px solid transparent;
  background: transparent;
  color: var(--accent);
}
.sha-btn:hover { border-bottom-color: var(--accent); }
.commit-title { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.branch-cell { font-size: 11px; color: var(--ink-2); }
@media (max-width: 992px) {
  .kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .import-grid { grid-template-columns: 1fr; }
  .page__head { flex-direction: column; align-items: flex-start; }
  .tree-panels { grid-template-columns: 1fr; }
}
</style>
