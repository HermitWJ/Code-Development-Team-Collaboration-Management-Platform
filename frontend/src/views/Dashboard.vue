<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { storyApi } from '../api/story'
import CollapsePanel from '../components/CollapsePanel.vue'
import CountUp from '../components/CountUp.vue'
import {
  PRIORITY_LABELS,
  STATUS_LABELS,
  STATUS_TONES,
  formatTime,
} from '../config/constants'
import { useProjectStore } from '../stores/project'
import { useTeamStore } from '../stores/team'
import { useToastStore } from '../stores/toast'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()

const stats = ref(null)
const loading = ref(false)
const error = ref('')

const teamId = computed(() => Number(route.params.teamId) || 0)

const KPI_ICONS = {
  total: ['M6 3.5h9L19 7.5V20a.5.5 0 0 1-.5.5h-12a.5.5 0 0 1-.5-.5z', 'M14.5 3.5v4.5H19', 'M9 12.5h6M9 16h4'],
  in_progress: ['M12 7v5l3.5 2', 'M20.5 12a8.5 8.5 0 1 1-2.5-6'],
  pending_accept: ['M4 12.5l4.5 4.5L20 5.5', 'M13 18.5h8'],
  released: ['M12 16V4', 'M7 9l5-5 5 5', 'M4 20h16'],
  rate: ['M4 18a8 8 0 1 1 16 0', 'm12 18 4.5-6'],
}

function kpiIcon(key) {
  return KPI_ICONS[key] || []
}

const TONE_VARS = {
  planning: '--status-planning',
  developing: '--status-developing',
  pending_test: '--status-pending-test',
  pending_accept: '--status-pending-accept',
  released: '--status-released',
  cancelled: '--status-branch',
  suspended: '--status-branch',
}

function toneVar(status) {
  return `var(${TONE_VARS[status] || '--status-planning'})`
}

function statusLabel(status) {
  return STATUS_LABELS[status] || status
}

function percent(value) {
  return `${Math.round((value || 0) * 100)}%`
}

async function load() {
  // 没有当前项目时不请求全团队数据，避免看板跨项目混杂
  if (!teamId.value || !project.currentProjectId) {
    stats.value = null
    error.value = ''
    loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    stats.value = await storyApi.stats(teamId.value, {
      project_id: project.currentProjectId,
    })
  } catch (err) {
    error.value = err.message
    toast.notify(err.message, { tone: 'error' })
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => team.epoch, load)
watch(() => project.epoch, load)
watch(teamId, load)

const kpis = computed(() => {
  const data = stats.value || {}
  const total = data.total || 0
  return [
    {
      key: 'total',
      label: '需求总数',
      value: data.total ?? '—',
      note: `未分配 ${data.unassigned ?? 0} 条`,
      accent: false,
    },
    {
      key: 'in_progress',
      label: '进行中',
      value: data.in_progress ?? '—',
      note: total ? `占全部需求 ${Math.round(((data.in_progress || 0) / total) * 100)}%` : '当前研发队列',
      accent: false,
    },
    {
      key: 'pending_accept',
      label: '待验收',
      value: data.pending_accept ?? '—',
      note: '等待验收确认',
      accent: false,
    },
    {
      key: 'released',
      label: '已发布',
      value: data.released ?? '—',
      note: '累计交付上线',
      accent: false,
    },
    {
      key: 'rate',
      label: '完成率',
      value: percent(data.completion_rate),
      note: '发布 / 总数',
      accent: true,
    },
  ]
})

const statusRows = computed(() => {
  const rows = stats.value?.status_distribution || []
  const total = rows.reduce((sum, row) => sum + row.count, 0) || 1
  return rows.map((row) => ({
    ...row,
    ratio: row.count / total,
    color: toneVar(row.status),
  }))
})

const trend = computed(() => stats.value?.trend || [])
const trendMax = computed(() =>
  Math.max(1, ...trend.value.flatMap((day) => [day.created, day.released]))
)
const TREND_LEFT = 24
const TREND_RIGHT = 436
const TREND_BASE = 138
const TREND_HEIGHT = 112

function buildTrendPoints(field) {
  const rows = trend.value
  const span = TREND_RIGHT - TREND_LEFT
  const step = rows.length > 1 ? span / (rows.length - 1) : 0
  return rows.map((day, index) => ({
    x: TREND_LEFT + index * step,
    y: TREND_BASE - (day[field] / trendMax.value) * TREND_HEIGHT,
  }))
}

function smoothPath(points) {
  if (!points.length) return ''
  return points.reduce((path, point, index) => {
    if (index === 0) return `M ${point.x.toFixed(1)} ${point.y.toFixed(1)}`
    const prev = points[index - 1]
    const mid = ((prev.x + point.x) / 2).toFixed(1)
    return `${path} C ${mid} ${prev.y.toFixed(1)}, ${mid} ${point.y.toFixed(1)}, ${point.x.toFixed(1)} ${point.y.toFixed(1)}`
  }, '')
}

function areaPath(points) {
  if (!points.length) return ''
  const last = points[points.length - 1]
  const first = points[0]
  return `${smoothPath(points)} L ${last.x.toFixed(1)} ${TREND_BASE} L ${first.x.toFixed(1)} ${TREND_BASE} Z`
}

const createdPoints = computed(() => buildTrendPoints('created'))
const releasedPoints = computed(() => buildTrendPoints('released'))
const createdLine = computed(() => smoothPath(createdPoints.value))
const releasedLine = computed(() => smoothPath(releasedPoints.value))
const createdArea = computed(() => areaPath(createdPoints.value))
const releasedArea = computed(() => areaPath(releasedPoints.value))
const trendStep = computed(() =>
  trend.value.length > 1 ? (TREND_RIGHT - TREND_LEFT) / (trend.value.length - 1) : 56
)
const memberMax = computed(() =>
  Math.max(1, ...(stats.value?.member_load || []).map((row) => row.total))
)
const priorityMax = computed(() =>
  Math.max(1, ...(stats.value?.priority_distribution || []).map((row) => row.count))
)
const mine = computed(() => stats.value?.mine || null)
const mineTotal = computed(() =>
  Math.max(1, ...(mine.value?.status_distribution || []).map((row) => row.count))
)
const mineSegments = computed(() =>
  (mine.value?.status_distribution || []).filter((row) => row.count > 0)
)

// 图表交互：悬停环上扇区 / 趋势柱，联动图例与中心文案
const hoverStatus = ref('')
const hoverDay = ref(null)
const hoverRow = computed(
  () =>
    (stats.value?.status_distribution || []).find(
      (row) => row.status === hoverStatus.value
    ) || null
)
</script>

<template>
  <div class="board">
    <div class="board__head">
      <div>
        <nav class="u-label board__crumb">协作平台 / 工作台 / 工作看板</nav>
        <h1 class="display">工作看板</h1>
        <p class="u-muted board__lead">当前项目下，整个团队在做什么、我做完了什么，一屏看清。</p>
      </div>
      <div class="board__head-right">
        <div class="board__scope">
          <span class="u-label">团队</span>
          <span>{{ team.currentTeam?.name || '—' }}</span>
        </div>
        <div class="board__scope">
          <span class="u-label">项目</span>
          <span class="board__project">{{ project.currentProject?.name || '未选择' }}</span>
        </div>
        <button class="btn btn--sm" :disabled="loading" @click="load">
          {{ loading ? '刷新中…' : '刷新数据' }}
        </button>
      </div>
    </div>
    <div class="board__rule"></div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">看板没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load">重试加载</button>
    </div>

    <div v-else-if="!project.currentProjectId" class="state-block">
      <div class="state-block__title">还没有选择项目</div>
      <div class="state-block__desc">
        看板按当前项目隔离。请在顶部下拉选择项目，或到「项目管理」创建。
      </div>
      <button
        class="btn btn--primary"
        @click="router.push({ name: 'projects', params: { teamId } })"
      >
        前往项目管理
      </button>
    </div>

    <div v-else-if="!stats && loading" class="state-block">
      <div class="state-block__desc">正在汇总当前项目与个人的指标…</div>
    </div>

    <template v-else-if="stats">
      <!-- 团队 KPI -->
      <div class="kpi-grid" data-tour="dashboard-kpis">
        <div
          v-for="item in kpis"
          :key="item.key"
          class="kpi"
          :class="{ 'kpi--accent': item.accent }"
        >
          <div class="kpi__top">
            <span class="kpi__icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
                <path v-for="d in kpiIcon(item.key)" :key="d" :d="d" />
              </svg>
            </span>
            <span class="kpi__label">{{ item.label }}</span>
          </div>
          <div class="kpi__value u-num">
            <CountUp :value="item.value" />
          </div>
          <div class="kpi__note">{{ item.note }}</div>
        </div>
      </div>

      <CollapsePanel
        title="团队运行明细"
        subtitle="状态分布 · 近 7 天趋势 · 成员负载 · 优先级"
        class="board__panel"
        bare
        default-open
        data-tour="dashboard-detail"
      >
        <div class="board__grid">
        <!-- 状态分布 -->
        <section class="card">
          <div class="card__head">
            <h2 class="card__title">状态分布</h2>
            <span class="card__meta">主线五态 · 旁路两态</span>
          </div>
          <div class="dist">
            <div class="dist__summary">
              <span class="dist__total u-num">{{ hoverRow ? hoverRow.count : stats.total }}</span>
              <span class="dist__caption">
                {{ hoverRow ? `${statusLabel(hoverRow.status)} · 占比 ${Math.round((hoverRow.count / Math.max(1, stats.total)) * 100)}%` : '当前项目需求总数' }}
              </span>
            </div>
            <div class="dist__track" role="img" aria-label="需求状态占比分布">
              <span
                v-for="row in statusRows.filter((item) => item.count > 0)"
                :key="row.status"
                :style="{
                  width: `${row.ratio * 100}%`,
                  background: row.color,
                  opacity: hoverStatus && hoverStatus !== row.status ? 0.25 : 1,
                }"
                @mouseenter="hoverStatus = row.status"
                @mouseleave="hoverStatus = ''"
              >
                <title>{{ statusLabel(row.status) }} · {{ row.count }}</title>
              </span>
            </div>
            <div class="dist__list">
              <div
                v-for="row in statusRows"
                :key="row.status"
                class="dist__row"
                :class="{
                  'is-active': hoverStatus === row.status,
                  'is-dim': hoverStatus && hoverStatus !== row.status,
                }"
                @mouseenter="hoverStatus = row.status"
                @mouseleave="hoverStatus = ''"
              >
                <span class="legend__dot" :style="{ background: row.color }"></span>
                <span class="dist__name">{{ statusLabel(row.status) }}</span>
                <span class="dist__pct u-mono">{{ Math.round(row.ratio * 100) }}%</span>
                <span class="dist__num u-num">{{ row.count }}</span>
              </div>
            </div>
          </div>
        </section>

        <!-- 近 7 天趋势 -->
        <section class="card">
          <div class="card__head">
            <h2 class="card__title">近 7 天趋势</h2>
            <div class="trend-legend">
              <span><i class="legend__dot" style="background: var(--accent-blue)"></i>新建</span>
              <span><i class="legend__dot" style="background: var(--status-released)"></i>发布</span>
            </div>
          </div>
          <svg class="trend" viewBox="0 0 460 172" role="img" aria-label="近七天新建与发布趋势">
            <defs>
              <linearGradient id="trend-fill-created" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="var(--accent-blue)" stop-opacity="0.16" />
                <stop offset="100%" stop-color="var(--accent-blue)" stop-opacity="0" />
              </linearGradient>
              <linearGradient id="trend-fill-released" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="var(--status-released)" stop-opacity="0.16" />
                <stop offset="100%" stop-color="var(--status-released)" stop-opacity="0" />
              </linearGradient>
            </defs>
            <line
              v-for="n in 4"
              :key="`grid-${n}`"
              x1="24"
              :y1="26 + (n - 1) * 37"
              x2="436"
              :y2="26 + (n - 1) * 37"
              stroke="var(--line-hair)"
              stroke-width="1"
            />
            <path :d="createdArea" fill="url(#trend-fill-created)" />
            <path :d="releasedArea" fill="url(#trend-fill-released)" />
            <path
              :d="createdLine"
              fill="none"
              stroke="var(--accent-blue)"
              stroke-width="2"
              stroke-linecap="round"
            />
            <path
              :d="releasedLine"
              fill="none"
              stroke="var(--status-released)"
              stroke-width="2"
              stroke-linecap="round"
            />
            <g
              v-for="(day, index) in trend"
              :key="day.date"
              class="trend__day"
              @mouseenter="hoverDay = day"
              @mouseleave="hoverDay = null"
            >
              <line
                v-if="hoverDay === day"
                class="trend__crosshair"
                :x1="createdPoints[index].x"
                :x2="createdPoints[index].x"
                y1="14"
                y2="138"
              />
              <template v-if="hoverDay === day">
                <circle :cx="createdPoints[index].x" :cy="createdPoints[index].y" r="4" fill="var(--accent-blue)" stroke="var(--bg-surface)" stroke-width="2" />
                <circle :cx="releasedPoints[index].x" :cy="releasedPoints[index].y" r="4" fill="var(--status-released)" stroke="var(--bg-surface)" stroke-width="2" />
              </template>
              <text :x="createdPoints[index].x" y="160" text-anchor="middle" class="trend__label">
                {{ day.date.slice(5) }}
              </text>
              <rect
                :x="createdPoints[index].x - trendStep / 2"
                y="14"
                :width="trendStep"
                height="126"
                fill="transparent"
              />
            </g>
          </svg>
          <div class="card__foot">
            <template v-if="hoverDay">
              {{ hoverDay.date }} · 新建 {{ hoverDay.created }} 条 · 发布 {{ hoverDay.released }} 条
            </template>
            <template v-else>
              新建合计 {{ trend.reduce((sum, day) => sum + day.created, 0) }} 条 · 发布合计
              {{ trend.reduce((sum, day) => sum + day.released, 0) }} 条
            </template>
          </div>
        </section>

        <!-- 成员负载 -->
        <section class="card">
          <div class="card__head">
            <h2 class="card__title">成员负载</h2>
            <span class="card__meta">未分配 {{ stats.unassigned }} 条 · 我在最前</span>
          </div>
          <div v-if="stats.member_load.length" class="bars">
            <div
              v-for="row in stats.member_load"
              :key="row.user.id"
              class="bar-row"
              :class="{ 'is-me': row.is_me }"
            >
              <div class="bar-row__name">
                {{ row.user.display_name }}
                <span v-if="row.is_me" class="bar-row__me">我</span>
              </div>
              <div class="bar-row__track">
                <span
                  class="bar-row__fill"
                  :style="{
                    width: `${(row.total / memberMax) * 100}%`,
                    background: 'var(--status-developing)',
                  }"
                ></span>
              </div>
              <div class="bar-row__meta u-mono">
                {{ row.total }} / 在做 {{ row.doing }} / 完成 {{ row.released }}
              </div>
            </div>
          </div>
          <div v-else class="field__hint">还没有分配需求单。</div>
        </section>

        <!-- 优先级 / 类型 -->
        <section class="card">
          <div class="card__head">
            <h2 class="card__title">优先级与类型</h2>
            <span class="card__meta">当前项目</span>
          </div>
          <div class="bars">
            <div
              v-for="row in stats.priority_distribution"
              :key="row.priority"
              class="bar-row"
            >
              <div class="bar-row__name">{{ PRIORITY_LABELS[row.priority] || row.priority }}</div>
              <div class="bar-row__track">
                <span
                  class="bar-row__fill"
                  :style="{
                    width: `${(row.count / priorityMax) * 100}%`,
                    background: 'var(--status-pending-accept)',
                  }"
                ></span>
              </div>
              <div class="bar-row__meta u-mono">{{ row.count }}</div>
            </div>
          </div>
          <div class="type-row">
            <span
              v-for="row in stats.type_distribution"
              :key="row.type"
              class="type-pill u-mono"
            >
              {{ row.type }} · {{ row.count }}
            </span>
          </div>
        </section>
        </div>
      </CollapsePanel>

      <!-- 个人指标 -->
      <CollapsePanel
        title="我的指标"
        :subtitle="`${mine.user.display_name} · 当前项目内`"
        data-tour="dashboard-mine"
      >
        <section class="mine mine--panel">
        <div class="mine__kpis">
          <div class="mine__kpi">
            <div class="u-label">我创建</div>
            <div class="mine__num u-num"><CountUp :value="mine.created" /></div>
          </div>
          <div class="mine__kpi">
            <div class="u-label">我负责</div>
            <div class="mine__num u-num"><CountUp :value="mine.assigned" /></div>
          </div>
          <div class="mine__kpi">
            <div class="u-label">进行中</div>
            <div class="mine__num u-num" style="color: var(--status-developing)">
              <CountUp :value="mine.in_progress" />
            </div>
          </div>
          <div class="mine__kpi">
            <div class="u-label">已发布</div>
            <div class="mine__num u-num" style="color: var(--status-released)">
              <CountUp :value="mine.released" />
            </div>
          </div>
          <div class="mine__kpi">
            <div class="u-label">我操作的流转</div>
            <div class="mine__num u-num"><CountUp :value="mine.transitions" /></div>
          </div>
        </div>

        <div class="mine__split">
          <div>
            <div class="u-label mine__sub">我负责的需求 · 状态分布</div>
            <div class="stack">
              <span
                v-for="row in mineSegments"
                :key="row.status"
                class="stack__seg"
                :style="{
                  width: `${(row.count / mineTotal) * 100}%`,
                  background: toneVar(row.status),
                }"
                :title="`${statusLabel(row.status)} ${row.count}`"
              ></span>
            </div>
            <div class="mine__legend">
              <span v-for="row in mineSegments" :key="row.status" class="mine__legend-item">
                <span class="legend__dot" :style="{ background: toneVar(row.status) }"></span>
                {{ statusLabel(row.status) }} {{ row.count }}
              </span>
            </div>
          </div>
          <div>
            <div class="u-label mine__sub">最近更新 · 我负责的</div>
            <div v-if="mine.recent.length" class="recent">
              <div v-for="row in mine.recent" :key="row.id" class="recent__row">
                <span class="u-mono recent__no">{{ row.story_no }}</span>
                <span class="recent__title">{{ row.title }}</span>
                <span class="status-chip" :data-tone="STATUS_TONES[row.status]">
                  {{ statusLabel(row.status) }}
                </span>
                <span class="u-mono recent__time">{{ formatTime(row.updated_at) }}</span>
              </div>
            </div>
            <div v-else class="field__hint">还没有分配给你的需求单。</div>
          </div>
        </div>
        <div class="mine__foot">
          <button
            class="btn btn--sm"
            @click="router.push({ name: 'stories', params: { teamId: teamId } })"
          >
            去需求单列表 →
          </button>
        </div>
        </section>
      </CollapsePanel>
    </template>
  </div>
</template>

<style scoped>
.board {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-8) var(--margin) var(--space-12);
}
.board__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-5);
}
.board__panel {
  margin-bottom: var(--space-6);
}
.board__crumb {
  margin-bottom: 10px;
  font-size: var(--fs-label);
  letter-spacing: 0.04em;
}
.board__lead {
  margin-top: var(--space-2);
  font-size: 13px;
}
.board__head-right {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  padding: 7px 8px 7px 16px;
  border: 1px solid var(--glass-border);
  border-radius: 14px;
  background: var(--surface-glass);
  box-shadow: var(--shadow-1);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
}
.board__scope {
  display: flex;
  flex-direction: column;
  gap: 1px;
  text-align: left;
}
.board__project { font-weight: 600; }
.board__rule {
  height: 1px;
  margin-bottom: var(--space-5);
  background: linear-gradient(90deg, var(--line-base), transparent);
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: var(--space-5);
}
.kpi {
  position: relative;
  overflow: hidden;
  padding: 18px 20px;
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  backdrop-filter: var(--blur-glass-soft);
  -webkit-backdrop-filter: var(--blur-glass-soft);
}
.kpi--accent {
  border-color: color-mix(in srgb, var(--accent) 32%, var(--glass-border));
  background:
    linear-gradient(
      150deg,
      color-mix(in srgb, var(--accent) 14%, transparent) 0%,
      transparent 72%
    ),
    var(--card-fill);
}
.kpi__top {
  display: flex;
  align-items: center;
  gap: 10px;
}
.kpi__icon {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border: 1px solid var(--line-hair);
  border-radius: 8px;
  background: color-mix(in srgb, var(--ink) 4%, transparent);
  color: var(--ink-2);
}
.kpi__icon svg {
  width: 15px;
  height: 15px;
}
.kpi--accent .kpi__icon {
  border-color: color-mix(in srgb, var(--accent) 28%, transparent);
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.kpi__label {
  font-size: 13px;
  color: var(--ink-2);
}
.kpi__value {
  margin-top: 12px;
  font-size: clamp(28px, 2.2vw, 34px);
  line-height: 1.15;
  font-weight: 650;
  letter-spacing: -0.03em;
  color: var(--ink);
}
.kpi--accent .kpi__value {
  color: var(--accent-strong);
}
.kpi__note {
  margin-top: 6px;
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.board__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
}
.card {
  position: relative;
  overflow: hidden;
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  backdrop-filter: var(--blur-glass-soft);
  -webkit-backdrop-filter: var(--blur-glass-soft);
  padding: 22px;
}
.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-4);
}
.card__title {
  font-size: 16px;
  line-height: 24px;
  font-weight: 620;
  letter-spacing: -0.01em;
}
.card__meta {
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.card__foot {
  margin-top: var(--space-2);
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.dist__summary {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 14px;
}
.dist__total {
  font-size: 30px;
  line-height: 1.15;
  font-weight: 650;
  letter-spacing: -0.03em;
}
.dist__caption {
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.dist__track {
  display: flex;
  height: 10px;
  overflow: hidden;
  border-radius: var(--radius-pill);
  background: var(--bg-sunken);
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.3);
  margin-bottom: var(--space-3);
}
.dist__track > span {
  display: block;
  height: 100%;
  transition: opacity var(--t-hover) var(--ease-standard);
}
.dist__list {
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.dist__row {
  display: grid;
  grid-template-columns: 10px 1fr 44px 34px;
  align-items: center;
  gap: 10px;
  padding: 5px 8px;
  border-radius: 8px;
  transition: background-color var(--t-fast) var(--ease-standard),
    opacity var(--t-fast) var(--ease-standard);
}
.dist__row.is-active {
  background: color-mix(in srgb, var(--ink) 6%, transparent);
}
.dist__row.is-dim {
  opacity: 0.5;
}
.dist__name {
  font-size: var(--fs-label);
  color: var(--ink-2);
}
.dist__pct {
  font-size: 11px;
  color: var(--ink-3);
  text-align: right;
}
.dist__num {
  font-weight: 600;
  text-align: right;
}
.legend__dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: 0 0 8px;
}
.trend-legend {
  display: flex;
  align-items: center;
  gap: 14px;
  font-size: var(--fs-label);
  color: var(--ink-2);
}
.trend-legend > span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.trend {
  display: block;
  width: 100%;
  height: auto;
}
.trend__label {
  fill: var(--ink-3);
  font-family: var(--font-mono);
  font-size: 10.5px;
}
.trend__crosshair {
  stroke: var(--line-lit);
  stroke-width: 1;
  stroke-dasharray: 3 3;
}
.trend__day {
  cursor: crosshair;
}
.bars { display: flex; flex-direction: column; gap: var(--space-3); }
.bar-row {
  display: grid;
  grid-template-columns: 96px 1fr auto;
  align-items: center;
  gap: var(--space-3);
}
.bar-row__name {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  font-size: var(--fs-body);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.bar-row.is-me .bar-row__name { color: var(--ink); font-weight: 600; }
.bar-row.is-me .bar-row__track {
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--accent) 45%, transparent);
}
.bar-row__me {
  flex: 0 0 auto;
  padding: 0 5px;
  border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
  border-radius: var(--radius-pill);
  color: var(--accent);
  font-size: 10px;
  line-height: 15px;
}
.bar-row__track {
  height: 7px;
  overflow: hidden;
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--bg-sunken) 80%, transparent);
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.25);
}
.bar-row__fill {
  display: block;
  height: 100%;
  min-width: 2px;
  border-radius: var(--radius-pill);
  transition: width 360ms var(--ease-out);
}
.bar-row__meta { font-size: 11px; color: var(--ink-3); white-space: nowrap; }
.type-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: var(--space-5);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.type-pill {
  padding: 3px 10px;
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-pill);
  background: var(--glass-input-bg);
  color: var(--ink-2);
  font-size: 11px;
}
.mine { margin-top: var(--space-6); }
.mine--panel { margin-top: 0; }
.mine__kpis {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-6);
}
.mine__kpi {
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--glass-input-bg) 80%, transparent);
  transition: border-color var(--t-hover) var(--ease-standard);
}
.mine__kpi:hover {
  border-color: color-mix(in srgb, var(--accent) 32%, transparent);
}
.mine__num { font-size: 24px; line-height: 32px; font-weight: 600; margin-top: 4px; }
.mine__split {
  display: grid;
  grid-template-columns: 1fr 1.4fr;
  gap: var(--space-8);
}
.mine__sub { margin-bottom: var(--space-3); }
.stack {
  display: flex;
  height: 10px;
  overflow: hidden;
  border-radius: var(--radius-pill);
  background: var(--bg-sunken);
}
.stack__seg { display: block; height: 100%; }
.stack__seg + .stack__seg { box-shadow: -1px 0 0 rgba(0, 0, 0, 0.3); }
.mine__legend {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
  margin-top: var(--space-3);
  font-size: var(--fs-label);
  color: var(--ink-2);
}
.mine__legend-item { display: inline-flex; align-items: center; gap: 6px; }
.recent__row {
  display: grid;
  grid-template-columns: 88px 1fr auto auto;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) 0;
  border-bottom: 1px solid var(--line-hair);
  font-size: var(--fs-label);
}
.recent__no { color: var(--ink-3); }
.recent__title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.recent__time { color: var(--ink-3); font-size: 11px; }
.mine__foot {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--space-6);
}
@media (max-width: 1180px) {
  .kpi-grid,
  .mine__kpis {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 992px) {
  .board__grid, .mine__split { grid-template-columns: 1fr; }
  .board__head { flex-direction: column; align-items: flex-start; }
  .board__head-right {
    flex-wrap: wrap;
    gap: var(--space-4);
  }
}
@media (max-width: 720px) {
  .board {
    padding: var(--space-5) var(--space-4) var(--space-8);
  }
  .kpi-grid,
  .mine__kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .card {
    padding: var(--space-4);
  }
}
</style>
