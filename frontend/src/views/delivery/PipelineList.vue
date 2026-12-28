<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import PipelineFormModal from './components/PipelineFormModal.vue'
import RunPipelineModal from './components/RunPipelineModal.vue'
import { codeApi } from '../../api/code'
import { deliveryApi } from '../../api/delivery'
import {
  DEPLOY_ENV_LABELS,
  DEPLOY_STATUS_LABELS,
  DEPLOY_STATUS_TONES,
  formatDuration,
  formatTime,
} from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const pipelines = ref([])
const servers = ref([])
const summary = ref({ total: 0, enabled: 0, running: 0, failed_last: 0 })
const presets = ref([])
const selectedId = ref(null)
const detail = ref(null)
const loading = ref(false)
const detailLoading = ref(false)
const error = ref('')
const formOpen = ref(false)
const editing = ref(null)
const runOpen = ref(false)
const busy = ref(false)
const syncing = ref(false)

const selected = computed(
  () => pipelines.value.find((row) => row.id === selectedId.value) || null
)
const current = computed(() => detail.value?.pipeline || selected.value)
const recent = computed(() => detail.value?.recent || [])
const stages = computed(() => current.value?.stages || [])

function statusLabel(status) {
  if (status === 'never') return '未运行'
  return DEPLOY_STATUS_LABELS[status] || status
}

function statusTone(status) {
  if (status === 'never') return 'planning'
  return DEPLOY_STATUS_TONES[status] || 'planning'
}

function envLabel(env) {
  return DEPLOY_ENV_LABELS[env] || env || '—'
}

async function load({ keepSelection = true } = {}) {
  if (!teamId.value) return
  if (!project.currentProjectId) {
    pipelines.value = []
    servers.value = []
    selectedId.value = null
    detail.value = null
    summary.value = { total: 0, enabled: 0, running: 0, failed_last: 0 }
    return
  }
  loading.value = true
  try {
    const [data, serverData] = await Promise.all([
      deliveryApi.pipelines(teamId.value, { project_id: project.currentProjectId }),
      deliveryApi.servers(teamId.value),
    ])
    pipelines.value = data.results || []
    servers.value = serverData.results || []
    summary.value = data.summary || summary.value
    presets.value = data.stage_presets || []
    error.value = ''
    const exists = pipelines.value.some((row) => row.id === selectedId.value)
    if (!keepSelection || !exists) {
      selectedId.value = pipelines.value[0]?.id || null
    }
    await loadDetail()
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function loadDetail() {
  if (!selectedId.value) {
    detail.value = null
    return
  }
  detailLoading.value = true
  try {
    detail.value = await deliveryApi.pipeline(teamId.value, selectedId.value, {
      project_id: project.currentProjectId,
    })
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    detailLoading.value = false
  }
}

async function syncProjectBranches() {
  const projectId = current.value?.project_id || current.value?.project
  if (!projectId) {
    toast.notify('当前流水线没有绑定项目，无法同步分支', { tone: 'error' })
    return
  }
  syncing.value = true
  try {
    const result = await codeApi.syncNow(teamId.value, { project_id: projectId })
    const count = (result.synced || []).length
    toast.notify(count ? `同步完成：更新 ${count} 条分支` : '已是最新，无需同步')
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    syncing.value = false
  }
}

function select(id) {
  if (selectedId.value === id) return
  selectedId.value = id
  loadDetail()
}

function openCreate() {
  editing.value = null
  formOpen.value = true
}

function openEdit() {
  if (!current.value) return
  editing.value = current.value
  formOpen.value = true
}

async function onSaved(saved) {
  formOpen.value = false
  selectedId.value = saved?.id || selectedId.value
  await load()
}

async function toggleEnabled() {
  if (!current.value) return
  busy.value = true
  try {
    await deliveryApi.updatePipeline(teamId.value, current.value.id, {
      enabled: !current.value.enabled,
      project_id: project.currentProjectId,
    })
    toast.notify(current.value.enabled ? '流水线已停用' : '流水线已启用')
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function removePipeline() {
  if (!current.value) return
  if (!window.confirm(`确定删除流水线「${current.value.name}」吗？历史部署记录会保留。`)) {
    return
  }
  try {
    await deliveryApi.removePipeline(teamId.value, current.value.id, {
      project_id: project.currentProjectId,
    })
    toast.notify('流水线已删除')
    selectedId.value = null
    await load({ keepSelection: false })
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

function openRun() {
  if (!current.value || !current.value.enabled) return
  runOpen.value = true
}

async function onRunStarted() {
  await load()
}

async function onRunFinished() {
  await load()
}

function openRecord(id) {
  router.push({
    name: 'deployments',
    params: { teamId: teamId.value },
    query: { open: id, project_id: project.currentProjectId },
  })
}

onMounted(load)
watch(
  () => [team.epoch, project.epoch],
  () => {
    selectedId.value = null
    detail.value = null
    load()
  }
)
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 交付部署 / 流水线</nav>
        <h1 class="display">流水线</h1>
        <p class="u-muted page__lead">
          当前项目下的可发布单元：按项目隔离展示与互斥执行，选分支、按阶段发布并实时看日志。
        </p>
      </div>
      <div class="page__head-right">
        <span class="engine-state" :data-running="summary.running > 0">
          <span class="engine-state__dot"></span>
          {{ summary.running > 0 ? `${summary.running} 个任务执行中` : '执行队列空闲' }}
        </span>
        <button
          class="btn btn--sm"
          :disabled="syncing || !current?.project_id"
          @click="syncProjectBranches"
        >
          {{ syncing ? '同步中…' : '同步最新' }}
        </button>
        <button class="btn btn--sm" :disabled="loading" @click="load()">刷新</button>
        <button v-if="team.canManage" class="btn btn--primary btn--sm" @click="openCreate">
          ＋ 新建流水线
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">流水线没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load()">重试加载</button>
    </div>

    <div v-else-if="!project.currentProjectId" class="state-block">
      <div class="state-block__title">还没有选择项目</div>
      <div class="state-block__desc">流水线按项目隔离。请在顶部下拉选择项目，或到「项目管理」创建。</div>
      <button class="btn btn--primary" @click="router.push({ name: 'projects', params: { teamId } })">前往项目管理</button>
    </div>

    <div v-else-if="!pipelines.length && !loading" class="state-block">
      <div class="state-block__title">当前项目还没有流水线</div>
      <div class="state-block__desc">
        创建第一条流水线，把服务器上的发布命令固化成可审计的阶段。
      </div>
      <button v-if="team.canManage" class="btn btn--primary" @click="openCreate">
        新建流水线
      </button>
    </div>

    <div v-else class="board">
      <aside class="board__list" data-tour="pipeline-list">
        <div class="board__list-head">
          <span class="u-label">{{ project.currentProject?.name || '当前项目' }} · 流水线</span>
          <span class="u-mono">{{ pipelines.length }}</span>
        </div>
        <button
          v-for="row in pipelines"
          :key="row.id"
          class="pipe"
          :class="{ 'is-active': row.id === selectedId }"
          @click="select(row.id)"
        >
          <span class="pipe__top">
            <span class="env-tag" :data-env="row.environment">{{ envLabel(row.environment) }}</span>
            <span v-if="row.is_busy" class="pipe__live">
              <span class="pulse-dot"></span>部署中
            </span>
            <span v-else class="pipe__status" :data-status="row.last_status">
              {{ statusLabel(row.last_status) }}
            </span>
          </span>
          <span class="pipe__name">{{ row.name }}</span>
          <span class="pipe__meta">
            {{ row.project_name || '未绑定项目' }} · {{ (row.stages || []).length }} 阶段
          </span>
          <span class="pipe__meta pipe__server">
            {{ row.server_name || '平台本机执行' }}
          </span>
          <span class="pipe__foot">
            <span class="u-mono">{{ row.work_dir }}</span>
            <span v-if="row.stats.success_rate !== null" class="pipe__rate u-mono">
              {{ row.stats.success_rate }}%
            </span>
          </span>
        </button>
      </aside>

      <section v-if="current" class="board__main" :aria-busy="detailLoading">
        <header class="detail__head">
          <div class="detail__identity">
            <div class="detail__eyebrow">
              <span class="env-tag" :data-env="current.environment">
                {{ envLabel(current.environment) }}
              </span>
              <span v-if="!current.enabled" class="detail__off">已停用</span>
              <span class="u-mono">{{ current.project_name || project.currentProject?.name || '当前项目' }}</span>
              <span class="u-mono detail__server">
                {{ current.server_name || '本机执行' }}
              </span>
            </div>
            <h2 class="detail__title">{{ current.name }}</h2>
            <p v-if="current.description" class="detail__desc">{{ current.description }}</p>
          </div>
          <div class="detail__actions">
            <button class="btn btn--sm" :disabled="busy" @click="toggleEnabled">
              {{ current.enabled ? '停用' : '启用' }}
            </button>
            <button v-if="team.canManage" class="btn btn--sm" @click="openEdit">编辑</button>
            <button
              class="btn btn--primary btn--sm"
              :disabled="!current.enabled || current.is_busy"
              @click="openRun"
            >
              {{ current.is_busy ? '部署进行中' : '▶ 运行流水线' }}
            </button>
          </div>
        </header>

        <div class="detail__stats">
          <div>
            <span class="u-label">最近状态</span>
            <span class="status-chip" :data-tone="statusTone(current.last_status)">
              {{ statusLabel(current.last_status) }}
            </span>
          </div>
          <div>
            <span class="u-label">成功率</span>
            <span class="u-num detail__stat">
              {{ current.stats.success_rate === null ? '—' : `${current.stats.success_rate}%` }}
            </span>
          </div>
          <div>
            <span class="u-label">成功次数</span>
            <span class="u-num detail__stat">
              {{ current.stats.success }}<em>/{{ current.stats.total }}</em>
            </span>
          </div>
          <div>
            <span class="u-label">平均耗时</span>
            <span class="u-num detail__stat">{{ formatDuration(current.stats.avg_duration_ms) }}</span>
          </div>
          <div>
            <span class="u-label">最近发布</span>
            <span class="detail__stat-text">
              {{ current.last_operator || '—' }} · {{ formatTime(current.last_run_at) }}
            </span>
          </div>
        </div>

        <div class="detail__target">
          <span class="u-label">工作目录</span>
          <span class="u-mono">{{ current.work_dir }}</span>
          <span v-if="current.engine_script" class="u-label detail__target-script">引擎 {{ current.engine_script }}</span>
        </div>

        <section class="detail__section">
          <div class="detail__section-head">
            <h3 class="detail__section-title">发布阶段</h3>
            <span class="u-label">{{ stages.length }} 步 · 串行执行</span>
          </div>
          <ol class="flow">
            <li
              v-for="(stage, index) in stages"
              :key="stage.key || index"
              class="flow__item"
              :data-type="stage.type"
              :title="stage.command"
            >
              <span class="flow__index u-mono">{{ String(index + 1).padStart(2, '0') }}</span>
              <div class="flow__body">
                <span class="flow__name">{{ stage.name }}</span>
                <span class="flow__cmd u-mono">{{ stage.command }}</span>
              </div>
              <div class="flow__meta">
                <span class="flow__type u-mono">{{ stage.type === 'http' ? 'HTTP' : 'SHELL' }}</span>
                <span class="u-mono">{{ stage.timeout }}s</span>
              </div>
            </li>
          </ol>
        </section>

        <section class="detail__section">
          <div class="detail__section-head">
            <h3 class="detail__section-title">最近发布</h3>
            <button
              class="btn btn--sm btn--quiet"
              @click="router.push({ name: 'deployments', params: { teamId }, query: { project_id: project.currentProjectId } })"
            >
              查看全部记录 →
            </button>
          </div>
          <div v-if="recent.length" class="recent">
            <button
              v-for="row in recent"
              :key="row.id"
              class="recent__row"
              @click="openRecord(row.id)"
            >
              <span class="recent__id u-mono">#{{ row.id }}</span>
              <span class="status-chip" :data-tone="statusTone(row.status)">
                {{ statusLabel(row.status) }}
              </span>
              <span class="u-mono recent__branch">{{ row.branch }}</span>
              <span class="u-mono recent__sha">{{ row.commit_short || '—' }}</span>
              <span class="recent__operator">{{ row.operator_name || '—' }}</span>
              <span class="recent__time">{{ formatTime(row.started_at) }}</span>
              <span class="u-mono recent__duration">{{ formatDuration(row.duration_ms) }}</span>
            </button>
          </div>
          <div v-else class="recent__empty">这条流水线还没有发布记录。</div>
        </section>

        <footer v-if="team.canManage" class="detail__footer">
          <button class="btn btn--sm btn--danger" @click="removePipeline">删除流水线</button>
          <span class="u-label">删除后历史部署记录仍会保留</span>
        </footer>
      </section>

      <section v-else class="board__main board__main--empty">
        <div class="state-block__title">选择左侧的一条流水线</div>
        <div class="state-block__desc">查看阶段编排、成功率与最近发布记录。</div>
      </section>
    </div>

    <PipelineFormModal
      v-if="formOpen"
      :team-id="teamId"
      :pipeline="editing"
      :presets="presets"
      :servers="servers"
      :default-project-id="project.currentProjectId"
      @close="formOpen = false"
      @saved="onSaved"
    />

    <RunPipelineModal
      v-if="runOpen && current"
      :team-id="teamId"
      :pipeline="current"
      @close="runOpen = false"
      @started="onRunStarted"
      @finished="onRunFinished"
    />
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-8) var(--margin) var(--space-12);
}
.page__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-6);
}
.page__crumb { margin-bottom: var(--space-4); }
.page__lead { margin-top: var(--space-2); max-width: 68ch; }
.page__head-right { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.page__rule {
  height: 1px;
  background: var(--line-hair);
  margin-bottom: var(--space-4);
}
.engine-state {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: 4px 10px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.engine-state__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ink-3);
}
.engine-state[data-running="true"] {
  border-color: color-mix(in srgb, var(--accent) 46%, transparent);
  color: var(--accent);
}
.engine-state[data-running="true"] .engine-state__dot {
  background: var(--accent);
  box-shadow: 0 0 10px var(--accent);
  animation: live-pulse 1.4s var(--ease-standard) infinite;
}
.board {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: var(--space-6);
  align-items: start;
}
.board__list {
  position: sticky;
  top: calc(var(--topbar-h) + var(--space-4));
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  max-height: calc(100vh - var(--topbar-h) - 120px);
  overflow-y: auto;
  padding-right: 2px;
}
.board__list-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  padding: 0 var(--space-2) var(--space-2);
  border-bottom: 1px solid var(--line-hair);
}
.pipe {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--space-4);
  text-align: left;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--card-fill);
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard),
    transform var(--t-hover) var(--ease-standard);
  position: relative;
  overflow: hidden;
}
.pipe::before {
  content: "";
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 2px;
  background: transparent;
  transition: background-color var(--t-hover) var(--ease-standard);
}
.pipe:hover { border-color: var(--line-base); transform: translateX(2px); }
.pipe.is-active {
  border-color: color-mix(in srgb, var(--accent) 46%, transparent);
  background: linear-gradient(100deg, color-mix(in srgb, var(--accent) 8%, transparent), transparent 70%), var(--card-fill);
}
.pipe.is-active::before { background: var(--accent-grad); }
.pipe__top { display: flex; align-items: center; gap: var(--space-2); }
.pipe__status { margin-left: auto; font-size: 11px; color: var(--ink-3); }
.pipe__status[data-status="failed"] { color: var(--signal-error); }
.pipe__status[data-status="success"] { color: var(--accent); }
.pipe__live { margin-left: auto; display: inline-flex; align-items: center; gap: 5px; font-size: 11px; color: var(--accent); }
.pipe__name { font-size: var(--fs-body); font-weight: 600; color: var(--ink); }
.pipe__meta { font-size: 11px; color: var(--ink-3); }
.pipe__server {
  color: var(--accent-blue);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.detail__server {
  padding-left: var(--space-2);
  border-left: 1px solid var(--line-base);
  color: var(--accent-blue);
}
.pipe__foot { display: flex; gap: var(--space-2); align-items: center; justify-content: space-between; }
.pipe__foot .u-mono {
  font-size: 10px;
  color: var(--ink-3);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.pipe__rate { color: var(--accent-blue) !important; }
.env-tag {
  display: inline-flex;
  padding: 0 7px;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-xs);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 17px;
  letter-spacing: 0.08em;
  color: var(--ink-2);
  text-transform: uppercase;
}
.env-tag[data-env="production"] {
  border-color: color-mix(in srgb, var(--signal-warn) 55%, transparent);
  color: var(--signal-warn);
  background: color-mix(in srgb, var(--signal-warn) 10%, transparent);
}
.env-tag[data-env="staging"] {
  border-color: color-mix(in srgb, var(--accent-blue) 50%, transparent);
  color: var(--accent-blue);
}
.env-tag[data-env="test"] { border-style: dashed; }

.board__main {
  min-width: 0;
  padding: var(--space-6);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
}
.board__main--empty { padding: var(--space-16); }
.detail__head {
  display: flex;
  justify-content: space-between;
  gap: var(--space-6);
  align-items: flex-start;
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--line-hair);
}
.detail__identity { min-width: 0; }
.detail__eyebrow {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-2);
  color: var(--ink-3);
}
.detail__off { font-size: 11px; color: var(--signal-warn); }
.detail__title { font-size: var(--fs-h2); line-height: var(--lh-h2); font-weight: 650; }
.detail__desc { margin-top: var(--space-1); color: var(--ink-2); font-size: var(--fs-label); }
.detail__actions { display: flex; gap: var(--space-2); flex-wrap: wrap; justify-content: flex-end; }
.detail__stats {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: var(--space-4);
  padding: var(--space-4) 0;
  border-bottom: 1px dashed var(--line-hair);
}
.detail__stats > div { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }
.detail__stat { font-size: 18px; font-weight: 600; color: var(--ink); }
.detail__stat em { font-style: normal; font-size: 11px; color: var(--ink-3); }
.detail__stat-text { font-size: var(--fs-label); color: var(--ink-2); }
.detail__target {
  display: flex;
  align-items: baseline;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  margin-top: var(--space-4);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  overflow-wrap: anywhere;
}
.detail__target-script { margin-left: auto; font-size: 10px; }
.detail__section { margin-top: var(--space-6); }
.detail__section-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: var(--space-3);
}
.detail__section-title { font-size: var(--fs-body); font-weight: 600; }
.flow {
  display: flex;
  gap: var(--space-2);
  overflow-x: auto;
  padding-bottom: var(--space-2);
}
.flow__item {
  flex: 1 0 168px;
  display: grid;
  grid-template-columns: auto 1fr;
  grid-template-rows: 1fr auto;
  gap: var(--space-1) var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  position: relative;
}
.flow__item::after {
  content: "";
  position: absolute;
  right: -9px;
  top: 50%;
  width: 8px;
  height: 1px;
  background: var(--line-base);
}
.flow__item:last-child::after { display: none; }
.flow__index { color: var(--accent-blue); font-size: 11px; line-height: 16px; }
.flow__body { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.flow__name { font-size: var(--fs-label); color: var(--ink); font-weight: 600; }
.flow__cmd {
  font-size: 10px;
  color: var(--ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.flow__meta {
  grid-column: 1 / -1;
  display: flex;
  justify-content: space-between;
  font-size: 10px;
  color: var(--ink-3);
  border-top: 1px dashed var(--line-hair);
  padding-top: 4px;
}
.flow__type { color: var(--accent-blue); }
.flow__item[data-type="http"] .flow__type { color: var(--accent); }
.recent { display: flex; flex-direction: column; }
.recent__row {
  display: grid;
  grid-template-columns: 58px 84px minmax(90px, 1.2fr) 70px 70px 96px 64px;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border: 0;
  border-bottom: 1px solid var(--line-hair);
  border-radius: 0;
  background: transparent;
  text-align: left;
  transition: background-color var(--t-fast) var(--ease-standard);
}
.recent__row:hover { background: color-mix(in srgb, var(--accent-blue) 6%, transparent); }
.recent__row:last-child { border-bottom: 0; }
.recent__id { color: var(--ink-3); }
.recent__branch { color: var(--ink); overflow: hidden; text-overflow: ellipsis; }
.recent__sha { color: var(--ink-3); }
.recent__operator, .recent__time, .recent__duration { font-size: 11px; color: var(--ink-2); }
.recent__duration { text-align: right; }
.recent__empty { padding: var(--space-6); text-align: center; color: var(--ink-3); font-size: var(--fs-label); }
.detail__footer {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-top: var(--space-8);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.pulse-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  animation: live-pulse 1.4s var(--ease-standard) infinite;
}
@keyframes live-pulse {
  0%, 100% { opacity: 0.45; }
  50% { opacity: 1; }
}
@media (max-width: 1180px) {
  .board { grid-template-columns: 1fr; }
  .board__list { position: static; max-height: none; flex-direction: row; flex-wrap: wrap; }
  .board__list-head { width: 100%; }
  .pipe { flex: 1 1 240px; }
  .detail__stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .recent__row { grid-template-columns: 52px 78px minmax(80px, 1fr) 64px 88px; }
  .recent__sha, .recent__duration { display: none; }
}
@media (max-width: 720px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .detail__head { flex-direction: column; }
  .detail__actions { justify-content: flex-start; }
}
</style>
