<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import DeployLog from './components/DeployLog.vue'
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
const rows = ref([])
const summary = ref({})
const pipelines = ref([])
const page = ref(1)
const pageSize = ref(20)
const count = ref(0)
const loading = ref(false)
const error = ref('')
const polling = ref(false)

const filters = ref({
  status: '',
  pipeline_id: '',
  branch: '',
  days: '30',
})

const openId = ref(null)
const detail = ref(null)
const detailLoading = ref(false)
const acting = ref(false)

const statusFilters = [
  { key: '', label: '全部' },
  { key: 'success', label: '成功' },
  { key: 'failed', label: '失败' },
  { key: 'running', label: '进行中' },
]

const totalPages = computed(() => Math.max(1, Math.ceil(count.value / pageSize.value)))
const activeCount = computed(
  () => rows.value.filter((row) => ['queued', 'running'].includes(row.status)).length
)
const stageStates = computed(() => detail.value?.stage_states || [])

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

function params() {
  const value = {
    page: page.value,
    page_size: pageSize.value,
    project_id: project.currentProjectId || 0,
  }
  if (filters.value.status === 'running') value.status = 'queued,running'
  else if (filters.value.status) value.status = filters.value.status
  if (filters.value.pipeline_id) value.pipeline_id = filters.value.pipeline_id
  if (filters.value.branch.trim()) value.branch = filters.value.branch.trim()
  if (filters.value.days) value.days = filters.value.days
  return value
}

async function load({ silent = false } = {}) {
  if (!teamId.value || !project.currentProjectId) {
    if (!project.currentProjectId) {
      rows.value = []
      count.value = 0
      summary.value = {}
    }
    return
  }
  if (!silent) loading.value = true
  try {
    const data = await deliveryApi.deployments(teamId.value, params())
    rows.value = data.results || []
    summary.value = data.summary || {}
    count.value = data.count || 0
    error.value = ''
  } catch (err) {
    if (!silent) error.value = err.message
  } finally {
    if (!silent) loading.value = false
  }
}

async function loadPipelines() {
  try {
    const data = await deliveryApi.pipelines(teamId.value, {
      project_id: project.currentProjectId || 0,
    })
    pipelines.value = data.results || []
  } catch {
    pipelines.value = []
  }
}

function applyFilters() {
  page.value = 1
  load()
}

function setStatus(key) {
  filters.value.status = key
  applyFilters()
}

function goPage(delta) {
  const next = page.value + delta
  if (next < 1 || next > totalPages.value) return
  page.value = next
  load()
}

let initializing = true
let detailSeq = 0

async function openDetail(id) {
  if (detailLoading.value && openId.value === id) return
  const seq = ++detailSeq
  const requestProjectId = project.currentProjectId
  openId.value = id
  if (Number(route.query.open) !== id) {
    router.replace({
      name: 'deployments',
      params: { teamId: teamId.value },
      query: { open: id, project_id: project.currentProjectId || undefined },
    })
  }
  detailLoading.value = true
  try {
    const data = await deliveryApi.deployment(teamId.value, id, {
      project_id: requestProjectId,
    })
    if (seq !== detailSeq || requestProjectId !== project.currentProjectId) return
    detail.value = data
  } catch (err) {
    if (seq !== detailSeq) return
    toast.notify(err.message, { tone: 'error' })
    closeDetail()
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

function closeDetail() {
  detailSeq += 1
  detailLoading.value = false
  openId.value = null
  detail.value = null
  if (route.query.open) {
    router.replace({
      name: 'deployments',
      params: { teamId: teamId.value },
      query: project.currentProjectId ? { project_id: project.currentProjectId } : {},
    })
  }
}

function onLogUpdate(dep) {
  if (dep) detail.value = dep
}

function onLogFinished() {
  load({ silent: true })
  if (openId.value) {
    deliveryApi
      .deployment(teamId.value, openId.value, { project_id: project.currentProjectId })
      .then((dep) => {
        detail.value = dep
      })
      .catch(() => {})
  }
}

async function rollback() {
  if (!detail.value) return
  if (
    !window.confirm(
      '确定回退吗？会重新发布生产分支的最新代码，并生成一条新的部署记录。'
    )
  ) {
    return
  }
  acting.value = true
  try {
    const dep = await deliveryApi.rollback(teamId.value, detail.value.id, {
      project_id: project.currentProjectId,
    })
    toast.notify(`回退任务 #${dep.id} 已开始`)
    await load({ silent: true })
    await openDetail(dep.id)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    acting.value = false
  }
}

async function cancel() {
  if (!detail.value) return
  acting.value = true
  try {
    await deliveryApi.cancel(teamId.value, detail.value.id, {
      project_id: project.currentProjectId,
    })
    toast.notify('已发送取消请求')
    await load({ silent: true })
    const dep = await deliveryApi.deployment(teamId.value, detail.value.id, {
      project_id: project.currentProjectId,
    })
    detail.value = dep
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    acting.value = false
  }
}

let timer = null
function startPolling() {
  timer = setInterval(() => {
    if (document.hidden) return
    if (activeCount.value || detail.value?.is_active) {
      polling.value = true
      load({ silent: true }).finally(() => {
        polling.value = false
      })
    }
  }, 5000)
}

onMounted(async () => {
  try {
    const queryProjectId = Number(route.query.project_id)
    if (!project.projects.length) {
      try {
        await project.loadProjects(teamId.value)
      } catch {
        // 项目列表加载失败时仍尝试按当前上下文渲染
      }
    }
    if (queryProjectId && project.projects.some((row) => row.id === queryProjectId)) {
      project.switchProject(queryProjectId)
    }
    await Promise.all([load(), loadPipelines()])
    const queryId = Number(route.query.open)
    if (queryId) await openDetail(queryId)
  } finally {
    initializing = false
  }
  startPolling()
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})

watch(
  () => [team.epoch, project.epoch],
  async () => {
    // 冷启动初始化期间由 onMounted 统一加载和打开深链，避免 loadProjects 的 epoch 变化抢先清空 open
    if (initializing) return
    page.value = 1
    filters.value.pipeline_id = ''
    // 冷启动时 AppShell 异步补齐团队/项目列表会多次触发 epoch；深链目标仍属于当前项目时保留 open 参数
    const deepLinkId = Number(route.query.open) || 0
    const deepLinkProjectId = Number(route.query.project_id) || 0
    const keepDeepLink =
      deepLinkId && (!deepLinkProjectId || deepLinkProjectId === project.currentProjectId)
    if (!keepDeepLink) closeDetail()
    await Promise.all([load(), loadPipelines()])
    if (keepDeepLink && route.query.open) openDetail(deepLinkId)
  }
)
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 交付部署 / 部署记录</nav>
        <h1 class="display">部署记录</h1>
        <p class="u-muted page__lead">
          当前项目「{{ project.currentProject?.name || '未选择' }}」的发布留痕：分支、提交、操作人、阶段结果与完整日志。
        </p>
      </div>
      <div class="page__head-right">
        <span v-if="polling" class="u-label live-hint">自动刷新中…</span>
        <button class="btn btn--sm" :disabled="loading" @click="load()">刷新</button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="summary-row">
      <div class="summary-row__item">
        <span class="u-label">记录总数</span>
        <span class="u-num summary-row__value">{{ summary.total || 0 }}</span>
      </div>
      <div class="summary-row__item">
        <span class="u-label">成功率</span>
        <span class="u-num summary-row__value accent">
          {{ summary.success_rate === null || summary.success_rate === undefined ? '—' : `${summary.success_rate}%` }}
        </span>
      </div>
      <div class="summary-row__item">
        <span class="u-label">平均耗时</span>
        <span class="u-num summary-row__value">{{ formatDuration(summary.avg_duration_ms) }}</span>
      </div>
      <div class="summary-row__item">
        <span class="u-label">失败</span>
        <span class="u-num summary-row__value danger">{{ summary.failed || 0 }}</span>
      </div>
      <div class="summary-row__item">
        <span class="u-label">执行中</span>
        <span class="u-num summary-row__value">{{ summary.running || 0 }}</span>
      </div>
    </div>

    <div class="filter-row">
      <div class="seg">
        <button
          v-for="item in statusFilters"
          :key="item.key"
          class="seg__item"
          :data-active="filters.status === item.key"
          @click="setStatus(item.key)"
        >
          {{ item.label }}
        </button>
      </div>
      <select v-model="filters.pipeline_id" class="underline-select" @change="applyFilters">
        <option value="">全部流水线</option>
        <option v-for="row in pipelines" :key="row.id" :value="row.id">{{ row.name }}</option>
      </select>
      <input
        v-model="filters.branch"
        class="underline-input"
        placeholder="按分支搜索"
        @keyup.enter="applyFilters"
      />
      <select v-model="filters.days" class="underline-select" @change="applyFilters">
        <option value="7">近 7 天</option>
        <option value="30">近 30 天</option>
        <option value="">全部时间</option>
      </select>
      <button class="btn btn--sm" @click="applyFilters">筛选</button>
    </div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">部署记录没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load()">重试加载</button>
    </div>

    <div v-else-if="!rows.length && !loading" class="state-block">
      <div class="state-block__title">这个时间段还没有部署记录</div>
      <div class="state-block__desc">去「流水线」页运行一次，记录会自动出现在这里。</div>
      <button
        class="btn btn--primary"
        @click="router.push({ name: 'pipelines', params: { teamId } })"
      >
        前往流水线
      </button>
    </div>

    <template v-else>
      <div class="table-wrap">
        <table class="data-table deploy-table" data-tour="deploy-table">
          <thead>
            <tr>
              <th style="width: 74px">记录</th>
              <th style="width: 190px">流水线</th>
              <th style="width: 76px">环境</th>
              <th style="width: 168px">分支</th>
              <th style="width: 84px">提交</th>
              <th style="width: 92px">状态</th>
              <th style="width: 88px">操作人</th>
              <th style="width: 84px">触发</th>
              <th style="width: 112px">开始时间</th>
              <th style="width: 84px" class="num">耗时</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in rows"
              :key="row.id"
              :class="{ 'is-selected': row.id === openId }"
              @click="openDetail(row.id)"
            >
              <td class="u-mono">#{{ row.id }}</td>
              <td>
                <span class="deploy-table__pipeline">{{ row.pipeline_name }}</span>
                <span class="deploy-table__stages u-mono">
                  {{ row.stage_summary.done }}/{{ row.stage_summary.total }}
                  · {{ row.server_name || '本机' }}
                </span>
              </td>
              <td>
                <span class="env-tag" :data-env="row.environment">{{ envLabel(row.environment) }}</span>
              </td>
              <td class="u-mono deploy-table__branch" :title="row.branch">{{ row.branch }}</td>
              <td class="u-mono deploy-table__sha" :title="row.commit_after || row.commit_before">
                {{ row.commit_short || '—' }}
              </td>
              <td>
                <span class="status-chip" :data-tone="statusTone(row.status)">
                  {{ statusLabel(row.status) }}
                </span>
              </td>
              <td>{{ row.operator_name || '—' }}</td>
              <td class="deploy-table__trigger">{{ row.trigger_label }}</td>
              <td class="deploy-table__time">{{ formatTime(row.started_at) }}</td>
              <td class="num u-mono">{{ formatDuration(row.duration_ms) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="pager">
        <span class="u-label">共 {{ count }} 条 · 第 {{ page }} / {{ totalPages }} 页</span>
        <div class="pager__ops">
          <button class="btn btn--sm" :disabled="page <= 1" @click="goPage(-1)">上一页</button>
          <button class="btn btn--sm" :disabled="page >= totalPages" @click="goPage(1)">下一页</button>
        </div>
      </div>
    </template>

    <div
      v-if="openId"
      class="overlay overlay--drawer"
      @click.self="closeDetail"
    >
      <aside class="drawer record-drawer" role="dialog" aria-modal="true">
        <div class="drawer__head">
          <div>
            <div class="u-label">部署记录</div>
            <div class="drawer__title">#{{ openId }}</div>
            <div class="drawer__sub">{{ detail?.pipeline_name || '加载中…' }}</div>
          </div>
          <div class="record-drawer__head-right">
            <span v-if="detail" class="status-chip" :data-tone="statusTone(detail.status)">
              {{ statusLabel(detail.status) }}
            </span>
            <button class="btn btn--sm btn--quiet" aria-label="关闭" @click="closeDetail">✕</button>
          </div>
        </div>

        <div v-if="detailLoading" class="record-drawer__loading">正在读取记录…</div>

        <template v-else-if="detail">
          <div v-if="detail.error_message" class="record-drawer__error">
            {{ detail.error_message }}
          </div>

          <div class="meta-grid record-drawer__meta">
            <div>
              <div class="meta-grid__key">环境 / 项目</div>
              <div class="meta-grid__value">
                {{ envLabel(detail.environment) }} · {{ detail.project_name || '未绑定项目' }}
              </div>
            </div>
            <div>
              <div class="meta-grid__key">执行位置</div>
              <div class="meta-grid__value">
                {{ detail.server_name || '平台本机' }} · {{ detail.executor_label }}
              </div>
            </div>
            <div>
              <div class="meta-grid__key">触发方式</div>
              <div class="meta-grid__value">{{ detail.trigger_label }}</div>
            </div>
            <div>
              <div class="meta-grid__key">目标分支</div>
              <div class="meta-grid__value u-mono">{{ detail.branch }}</div>
            </div>
            <div>
              <div class="meta-grid__key">操作人</div>
              <div class="meta-grid__value">{{ detail.operator_name || '—' }}</div>
            </div>
            <div>
              <div class="meta-grid__key">提交</div>
              <div class="meta-grid__value u-mono">
                {{ detail.commit_after || detail.commit_before || '—' }}
              </div>
            </div>
            <div>
              <div class="meta-grid__key">耗时 / 退出码</div>
              <div class="meta-grid__value u-mono">
                {{ formatDuration(detail.duration_ms) }} · {{ detail.exit_code ?? '—' }}
              </div>
            </div>
            <div class="meta-grid__full">
              <div class="meta-grid__key">提交标题</div>
              <div class="meta-grid__value">{{ detail.commit_subject || '—' }}</div>
            </div>
            <div v-if="detail.note" class="meta-grid__full">
              <div class="meta-grid__key">备注</div>
              <div class="meta-grid__value">{{ detail.note }}</div>
            </div>
          </div>

          <section class="record-drawer__section">
            <div class="record-drawer__section-head">
              <h3>阶段结果</h3>
              <span class="u-label">{{ detail.stage_summary?.done || 0 }}/{{ detail.stage_summary?.total || 0 }}</span>
            </div>
            <ol class="timeline">
              <li
                v-for="(stage, index) in stageStates"
                :key="stage.key || index"
                class="timeline__item"
                :data-status="stage.status"
              >
                <span class="timeline__dot"></span>
                <span class="timeline__num u-mono">{{ String(index + 1).padStart(2, '0') }}</span>
                <span class="timeline__name">{{ stage.name }}</span>
                <span class="timeline__meta u-mono">
                  {{ stage.duration_ms ? formatDuration(stage.duration_ms) : '—' }}
                  <template v-if="stage.exit_code !== null && stage.exit_code !== undefined">
                    · exit {{ stage.exit_code }}
                  </template>
                </span>
              </li>
            </ol>
          </section>

          <section class="record-drawer__section">
            <div class="record-drawer__section-head">
              <h3>执行日志</h3>
              <span class="u-label">{{ detail.log_lines || 0 }} 行</span>
            </div>
            <DeployLog
              v-if="detail.has_log"
              :team-id="teamId"
              :deployment-id="detail.id"
              :project-id="project.currentProjectId"
              @update="onLogUpdate"
              @finished="onLogFinished"
            />
            <div v-else class="record-drawer__empty">
              这条记录没有保留日志文件（演示数据或日志目录被清理）。
            </div>
          </section>

          <div class="record-drawer__actions">
            <button
              v-if="detail.is_active"
              class="btn btn--danger btn--sm"
              :disabled="acting"
              @click="cancel"
            >
              取消部署
            </button>
            <button
              v-if="detail.can_rollback"
              class="btn btn--sm"
              :disabled="acting"
              @click="rollback"
            >
              回退到生产分支
            </button>
            <button class="btn btn--sm" @click="closeDetail">关闭</button>
          </div>
        </template>
      </aside>
    </div>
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
.page__head-right { display: flex; align-items: center; gap: var(--space-3); }
.page__rule {
  height: 1px;
  background: var(--line-hair);
  margin-bottom: var(--space-4);
}
.live-hint { color: var(--accent-blue); }
.summary-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-8);
  padding: var(--space-3) 0;
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-4);
}
.summary-row__item { display: flex; align-items: baseline; gap: var(--space-2); }
.summary-row__value { font-size: 18px; font-weight: 600; color: var(--ink); }
.summary-row__value.accent { color: var(--accent); }
.summary-row__value.danger { color: var(--signal-error); }
.filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-4);
}
.seg {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: var(--bg-sunken);
}
.seg__item {
  padding: 3px 12px;
  border: 0;
  border-radius: var(--radius-pill);
  background: transparent;
  font-size: var(--fs-label);
  line-height: 18px;
  color: var(--ink-3);
  transition: background-color var(--t-fast) var(--ease-standard),
    color var(--t-fast) var(--ease-standard);
}
.seg__item[data-active="true"] {
  background: var(--accent-soft);
  color: var(--accent-strong);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--accent) 34%, transparent);
}
.underline-select,
.underline-input {
  height: 34px;
  min-height: 34px;
  padding: 0 var(--space-3);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-sm);
  background-color: var(--glass-input-bg);
  color: var(--ink);
  font-size: var(--fs-label);
  min-width: 124px;
}
.underline-select {
  padding-right: 28px;
}
.underline-input { min-width: 170px; }
.underline-select:focus,
.underline-input:focus {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 14%, transparent);
}
.deploy-table { min-width: 1040px; }
.deploy-table__pipeline { display: block; overflow: hidden; text-overflow: ellipsis; }
.deploy-table__stages { font-size: 10px; color: var(--ink-3); }
.deploy-table__branch { overflow: hidden; text-overflow: ellipsis; }
.deploy-table__sha { color: var(--ink-3); }
.deploy-table__trigger { font-size: 11px; color: var(--ink-2); }
.deploy-table__time { font-size: 11px; color: var(--ink-2); }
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
.pager {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: var(--space-4);
}
.pager__ops { display: flex; gap: var(--space-2); }
.record-drawer { width: min(760px, 100%); }
.record-drawer__head-right { display: flex; align-items: center; gap: var(--space-2); }
.record-drawer__loading { color: var(--ink-3); padding: var(--space-6) 0; }
.record-drawer__error {
  margin-bottom: var(--space-4);
  padding: var(--space-3);
  border: 1px solid color-mix(in srgb, var(--signal-error) 40%, transparent);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--signal-error) 8%, transparent);
  color: var(--signal-error);
  font-size: var(--fs-label);
}
.record-drawer__meta { margin-bottom: var(--space-6); }
.record-drawer__section { margin-bottom: var(--space-6); }
.record-drawer__section-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: var(--space-3);
}
.record-drawer__section-head h3 { font-size: var(--fs-body); font-weight: 600; }
.record-drawer__empty {
  padding: var(--space-6);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-md);
  color: var(--ink-3);
  font-size: var(--fs-label);
  text-align: center;
}
.record-drawer__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.timeline { display: flex; flex-direction: column; }
.timeline__item {
  display: grid;
  grid-template-columns: 12px 40px 1fr auto;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) 0;
  border-bottom: 1px dashed var(--line-hair);
}
.timeline__item:last-child { border-bottom: 0; }
.timeline__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  border: 1px solid var(--line-base);
  background: transparent;
}
.timeline__item[data-status="success"] .timeline__dot {
  border-color: var(--accent);
  background: var(--accent);
  box-shadow: 0 0 8px -1px var(--accent);
}
.timeline__item[data-status="failed"] .timeline__dot {
  border-color: var(--signal-error);
  background: var(--signal-error);
}
.timeline__item[data-status="running"] .timeline__dot {
  border-color: var(--accent-blue);
  background: var(--accent-blue);
  animation: live-pulse 1.4s var(--ease-standard) infinite;
}
.timeline__num { font-size: 10px; color: var(--ink-3); }
.timeline__name { font-size: var(--fs-label); color: var(--ink-2); }
.timeline__item[data-status="success"] .timeline__name { color: var(--ink); }
.timeline__meta { font-size: 10px; color: var(--ink-3); }
@keyframes live-pulse {
  0%, 100% { opacity: 0.45; }
  50% { opacity: 1; }
}
@media (max-width: 900px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .summary-row { gap: var(--space-4); }
}
</style>
