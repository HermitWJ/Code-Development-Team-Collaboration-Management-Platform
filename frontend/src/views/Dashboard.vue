<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { storyApi } from '../api/story'
import CountUp from '../components/CountUp.vue'
import {
  PRIORITY_LABELS,
  STATUS_GLYPHS,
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

// 工作台把看板作为页签嵌入，标题与面包屑由工作台统一提供
defineProps({
  embedded: { type: Boolean, default: false },
})

const stats = ref(null)
const loading = ref(false)
const error = ref('')

const teamId = computed(() => Number(route.params.teamId) || 0)
const CIRCUMFERENCE = 2 * Math.PI * 54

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
  return [
    { key: 'total', label: '需求总数', value: data.total ?? '—', color: 'var(--ink)' },
    { key: 'in_progress', label: '进行中', value: data.in_progress ?? '—', color: 'var(--status-developing)' },
    { key: 'pending_accept', label: '待验收', value: data.pending_accept ?? '—', color: 'var(--status-pending-accept)' },
    { key: 'released', label: '已发布', value: data.released ?? '—', color: 'var(--status-released)' },
    { key: 'rate', label: '完成率', value: percent(data.completion_rate), color: 'var(--accent)' },
  ]
})

const donutSegments = computed(() => {
  const rows = stats.value?.status_distribution || []
  const total = rows.reduce((sum, row) => sum + row.count, 0)
  let offset = 0
  return rows
    .filter((row) => row.count > 0)
    .map((row) => {
      const length = total ? (row.count / total) * CIRCUMFERENCE : 0
      const segment = { ...row, length, offset, color: toneVar(row.status) }
      offset += length
      return segment
    })
})

const trend = computed(() => stats.value?.trend || [])
const trendMax = computed(() =>
  Math.max(1, ...trend.value.flatMap((day) => [day.created, day.released]))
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
  <div class="board" :class="{ 'is-embedded': embedded }">
    <div v-if="!embedded" class="board__head">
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
    <div v-if="embedded" class="board__bar">
      <div class="board__scope">
        <span class="u-label">项目</span>
        <span class="board__project">{{ project.currentProject?.name || '未选择' }}</span>
      </div>
      <button class="btn btn--sm" :disabled="loading" @click="load">
        {{ loading ? '刷新中…' : '刷新数据' }}
      </button>
    </div>
    <div v-if="!embedded" class="board__rule"></div>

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
      <div class="kpi-grid">
        <div v-for="item in kpis" :key="item.key" class="kpi">
          <div class="kpi__label u-label">{{ item.label }}</div>
          <div class="kpi__value u-num" :style="{ color: item.color }">
            <CountUp :value="item.value" />
          </div>
        </div>
      </div>

      <div class="board__grid">
        <!-- 状态分布 -->
        <section class="card">
          <div class="card__head">
            <h2 class="card__title">01 / 状态分布</h2>
            <span class="u-label">主线五态 · 旁路两态</span>
          </div>
          <div class="donut-wrap">
            <svg class="donut" viewBox="0 0 140 140" role="img" aria-label="需求状态分布环形图">
              <circle cx="70" cy="70" r="54" fill="none" stroke="var(--line-hair)" stroke-width="16" />
              <g class="donut__ring">
                <circle
                  v-for="segment in donutSegments"
                  :key="segment.status"
                  class="donut__seg"
                  :class="{
                    'is-active': hoverStatus === segment.status,
                    'is-dim': hoverStatus && hoverStatus !== segment.status,
                  }"
                  cx="70" cy="70" r="54"
                  fill="none"
                  :stroke="segment.color"
                  stroke-width="16"
                  :stroke-dasharray="`${segment.length + 1.2} ${CIRCUMFERENCE - segment.length - 1.2}`"
                  :stroke-dashoffset="`-${segment.offset}`"
                  transform="rotate(-90 70 70)"
                  @mouseenter="hoverStatus = segment.status"
                  @mouseleave="hoverStatus = ''"
                >
                  <title>{{ statusLabel(segment.status) }} · {{ segment.count }}</title>
                </circle>
              </g>
              <template v-if="hoverRow">
                <text x="70" y="68" text-anchor="middle" class="donut__num">{{ hoverRow.count }}</text>
                <text x="70" y="88" text-anchor="middle" class="donut__label">{{ statusLabel(hoverRow.status) }}</text>
              </template>
              <template v-else>
                <text x="70" y="68" text-anchor="middle" class="donut__num">{{ stats.total }}</text>
                <text x="70" y="88" text-anchor="middle" class="donut__label">需求总数</text>
              </template>
            </svg>
            <div class="legend">
              <div
                v-for="row in stats.status_distribution"
                :key="row.status"
                class="legend__row"
                :class="{
                  'is-active': hoverStatus === row.status,
                  'is-dim': hoverStatus && hoverStatus !== row.status,
                }"
                @mouseenter="hoverStatus = row.status"
                @mouseleave="hoverStatus = ''"
              >
                <span class="legend__dot" :style="{ background: toneVar(row.status) }"></span>
                <span class="status-chip" :data-tone="STATUS_TONES[row.status]">
                  <span class="status-chip__glyph">{{ STATUS_GLYPHS[row.status] }}</span>
                  {{ statusLabel(row.status) }}
                </span>
                <span class="legend__num u-num">{{ row.count }}</span>
              </div>
            </div>
          </div>
        </section>

        <!-- 近 7 天趋势 -->
        <section class="card">
          <div class="card__head">
            <h2 class="card__title">02 / 近 7 天趋势</h2>
            <span class="u-label">
              <span class="legend__dot legend__dot--inline" style="background: var(--status-developing)"></span>
              新建
              <span class="legend__dot legend__dot--inline" style="background: var(--status-released)"></span>
              发布
            </span>
          </div>
          <svg class="trend" viewBox="0 0 420 170" role="img" aria-label="近七天新建与发布趋势">
            <line v-for="n in 4" :key="`grid-${n}`" x1="16" :y1="20 + (n - 1) * 34" x2="410"
              :y2="20 + (n - 1) * 34" stroke="var(--line-hair)" stroke-width="1" />
            <g
              v-for="(day, index) in trend"
              :key="day.date"
              class="trend__day"
              @mouseenter="hoverDay = day"
              @mouseleave="hoverDay = null"
            >
              <rect
                v-if="hoverDay === day"
                class="trend__band"
                :x="20 + index * 56" y="16" width="56" height="124" rx="8"
              />
              <rect
                class="trend__bar"
                :class="{ 'is-dim': hoverDay && hoverDay !== day }"
                :style="{ animationDelay: `${index * 60}ms` }"
                :x="24 + index * 56" :y="136 - (day.created / trendMax) * 110"
                width="16" :height="(day.created / trendMax) * 110"
                fill="var(--status-developing)" rx="2"
              />
              <rect
                class="trend__bar"
                :class="{ 'is-dim': hoverDay && hoverDay !== day }"
                :style="{ animationDelay: `${index * 60 + 40}ms` }"
                :x="44 + index * 56" :y="136 - (day.released / trendMax) * 110"
                width="16" :height="(day.released / trendMax) * 110"
                fill="var(--status-released)" rx="2"
              />
              <text :x="42 + index * 56" y="154" text-anchor="middle" class="trend__label">
                {{ day.date.slice(5) }}
              </text>
              <rect
                :x="20 + index * 56" y="16" width="56" height="134"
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
            <h2 class="card__title">03 / 成员负载</h2>
            <span class="u-label">未分配 {{ stats.unassigned }} 条 · 我在最前</span>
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
            <h2 class="card__title">04 / 优先级与类型</h2>
            <span class="u-label">当前项目</span>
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

      <!-- 个人指标 -->
      <section class="card mine">
        <div class="card__head">
          <h2 class="card__title">05 / 我的指标</h2>
          <span class="u-label">{{ mine.user.display_name }} · 当前项目内</span>
        </div>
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
    </template>
  </div>
</template>

<style scoped>
.board {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-12) var(--margin) var(--space-16);
}
/* 嵌入工作台页签时去掉重复的页边距与标题区 */
.board.is-embedded {
  max-width: none;
  padding: 0;
}
.board__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-8);
}
.board__crumb { margin-bottom: var(--space-4); }
.board__lead { margin-top: var(--space-2); }
.board__head-right {
  display: flex;
  align-items: center;
  gap: var(--space-4);
}
.board__scope {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  text-align: right;
}
.board__project { font-weight: 600; }
/* 嵌入工作台时的精简工具栏：保留项目上下文与刷新 */
.board__bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--space-4);
  margin-bottom: var(--space-4);
}
.board__rule {
  height: 1px;
  margin-bottom: var(--space-8);
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--accent) 55%, transparent),
    color-mix(in srgb, var(--accent-blue) 35%, transparent) 38%,
    var(--line-hair) 78%
  );
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-6);
}
.kpi {
  position: relative;
  overflow: hidden;
  padding: var(--space-4) var(--space-6);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  transition: transform var(--t-hover) var(--ease-spring),
    border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.kpi::after {
  content: "";
  position: absolute;
  top: 0;
  left: var(--space-6);
  width: 28px;
  height: 2px;
  border-radius: var(--radius-pill);
  background: var(--accent-grad);
  opacity: 0.75;
}
.kpi:hover {
  transform: translateY(-2px);
  border-color: var(--line-lit);
  box-shadow: var(--shadow-2);
}
.kpi__value {
  font-size: clamp(26px, 2.2vw, 34px);
  line-height: 1.18;
  font-weight: 650;
  letter-spacing: -0.03em;
  margin-top: var(--space-2);
  text-shadow: 0 0 26px color-mix(in srgb, currentColor 32%, transparent);
}
.board__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-6);
  margin-bottom: var(--space-6);
}
.card {
  position: relative;
  overflow: hidden;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-6);
  transition: transform 220ms var(--ease-spring),
    border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.card:hover {
  border-color: var(--line-lit);
  box-shadow: var(--shadow-2);
}
.card::before {
  content: "";
  position: absolute;
  inset: 0 0 auto 0;
  height: 1px;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--accent) 26%, transparent),
    transparent 46%
  );
  pointer-events: none;
}
.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-6);
}
.card__title {
  font-size: var(--fs-h2);
  line-height: var(--lh-h2);
  font-weight: 600;
}
.card__foot {
  margin-top: var(--space-3);
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.donut-wrap {
  display: flex;
  align-items: center;
  gap: var(--space-8);
}
.donut {
  width: 160px;
  height: 160px;
  flex: 0 0 160px;
  filter: drop-shadow(0 6px 24px rgba(91, 157, 249, 0.22));
}
.donut__num {
  fill: var(--ink);
  font-size: 26px;
  font-weight: 600;
  font-family: var(--font-ui);
}
.donut__label { fill: var(--ink-3); font-size: 10px; }
/* 环体入场：轻微旋转放大；悬停扇区加粗、其余变淡 */
.donut__ring {
  transform-box: view-box;
  transform-origin: 50% 50%;
  animation: donut-in 820ms var(--ease-out) backwards;
}
.donut__seg {
  cursor: pointer;
  transition: stroke-width 220ms var(--ease-standard),
    opacity 220ms var(--ease-standard);
}
.donut__seg.is-active { stroke-width: 22; }
.donut__seg.is-dim { opacity: 0.26; }
@keyframes donut-in {
  from {
    transform: scale(0.9) rotate(-14deg);
    opacity: 0;
  }
}
.legend { flex: 1; min-width: 0; }
.legend__row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: 3px var(--space-2);
  border-radius: var(--radius-sm);
  transition: background-color var(--t-fast) var(--ease-standard),
    opacity var(--t-fast) var(--ease-standard);
}
.legend__row.is-active {
  background: color-mix(in srgb, var(--ink) 5%, transparent);
}
.legend__row.is-dim { opacity: 0.4; }
.legend__dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: 0 0 8px;
}
.legend__dot--inline { margin: 0 4px 0 8px; vertical-align: 0; }
.legend__num { margin-left: auto; font-variant-numeric: tabular-nums; }
.trend { width: 100%; height: auto; }
.trend__label { fill: var(--ink-3); font-size: 10px; }
/* 柱状图：进入时从底部生长；悬停高亮当天并压暗其它天 */
.trend__day { cursor: crosshair; }
.trend__bar {
  transform-box: fill-box;
  transform-origin: bottom center;
  animation: bar-rise 640ms var(--ease-out) backwards;
  transition: opacity 200ms var(--ease-standard);
}
.trend__bar.is-dim { opacity: 0.3; }
.trend__band { fill: color-mix(in srgb, var(--accent-blue) 9%, transparent); }
@keyframes bar-rise {
  from { transform: scaleY(0); }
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
  border: 1px solid color-mix(in srgb, var(--accent) 55%, transparent);
  border-radius: var(--radius-pill);
  color: var(--accent);
  font-size: 10px;
  line-height: 15px;
}

.bar-row__track {
  height: 8px;
  overflow: hidden;
  border-radius: var(--radius-pill);
  background: var(--bg-sunken);
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.35);
}
.bar-row__fill {
  display: block;
  height: 100%;
  min-width: 2px;
  border-radius: var(--radius-pill);
  box-shadow: 0 0 12px -3px currentColor;
  transition: width 600ms var(--ease-out);
}
.bar-row__meta { font-size: 11px; color: var(--ink-3); white-space: nowrap; }
.type-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: var(--space-6);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.type-pill {
  padding: 3px 10px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--accent-blue) 7%, transparent);
  color: var(--ink-2);
  font-size: 11px;
}
.mine { margin-top: var(--space-6); }
.mine__kpis {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-8);
}
.mine__kpi {
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--line-hair);
  border-left: 2px solid color-mix(in srgb, var(--accent) 55%, transparent);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-sunken) 72%, transparent);
  transition: border-color var(--t-hover) var(--ease-standard);
}
.mine__kpi:hover {
  border-color: color-mix(in srgb, var(--accent) 40%, transparent);
}
.mine__num { font-size: 24px; line-height: 32px; font-weight: 600; }
.mine__split {
  display: grid;
  grid-template-columns: 1fr 1.4fr;
  gap: var(--space-8);
}
.mine__sub { margin-bottom: var(--space-3); }
.stack {
  display: flex;
  height: 12px;
  overflow: hidden;
  border-radius: var(--radius-pill);
  background: var(--bg-sunken);
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.35);
}
.stack__seg { display: block; height: 100%; }
.stack__seg + .stack__seg { box-shadow: -1px 0 0 rgba(0, 0, 0, 0.45); }
.mine__legend {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
  margin-top: var(--space-3);
  font-size: var(--fs-label);
  color: var(--ink-2);
}
.mine__legend-item { display: inline-flex; align-items: center; gap: 4px; }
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
@media (max-width: 1200px) {
  .donut-wrap {
    justify-content: center;
    gap: var(--space-8);
  }
  .legend {
    flex: 0 1 340px;
  }
}
@media (max-width: 860px) {
  .kpi-grid,
  .mine__kpis {
    grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  }
  .donut-wrap {
    justify-content: center;
  }
  .legend {
    flex: 1 1 auto;
  }
}
@media (max-width: 992px) {
  .board__grid, .mine__split { grid-template-columns: 1fr; }
  .board__head { flex-direction: column; align-items: flex-start; }
  .board__head-right {
    align-items: flex-end;
    flex-wrap: wrap;
    gap: var(--space-6);
  }
  .board__scope { text-align: left; }
}
</style>
