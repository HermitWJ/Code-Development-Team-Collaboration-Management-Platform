<script setup>
/**
 * 分支提交树：竖排提交列表 + 左侧泳道栏（手写 SVG，不引组件库）。
 *
 * 数据来自 /code/graph/ 或仓库预览接口，节点按时间正序、带 parents。
 * 泳道规则：子提交继承第一个父的泳道，分叉/合并才开新列；
 * 旧数据 parents 为空时按时间顺序视作线性链并补连线，保证点与点相连。
 * 显示顺序：最新提交在最上面；树区域自身支持纵向滚动。
 *
 * variant 决定树的颜色：branch=开发分支（青绿），base=基线分支（蓝）。
 */
import { computed } from 'vue'

import { formatTime } from '../config/constants'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  forkPoint: { type: String, default: '' },
  head: { type: String, default: '' },
  selected: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  variant: { type: String, default: 'branch' },
})

const emit = defineEmits(['select'])

const ROW_HEIGHT = 48
// 行高亮底色：向上留 18、向下留 32，让两行文字（标题 + 元信息）在蒙版里视觉居中
const ROWBG_TOP = 18
const ROWBG_HEIGHT = 50
const LANE_GAP = 26
const LANE_X0 = 22
const PAD_TOP = 24
// 泳道配色：第 0 列用树的主色，其余 merge 进来的分支按序取色
const PALETTE = ['#4CC2A1', '#5FA8F5', '#B98AF0', '#E8AF55', '#E5786B', '#93A7BC']

/** 稳定拓扑排序：保证父提交排在子提交之前（显示在更下方），连线不逆行 */
function topoOrder(list) {
  const inList = new Set(list.map((n) => n.sha))
  const remaining = list.slice()
  const placed = new Set()
  const out = []
  while (remaining.length) {
    const idx = remaining.findIndex(
      (n) => (n.parents || []).every((p) => !inList.has(p) || placed.has(p))
    )
    if (idx === -1) {
      out.push(...remaining)
      break
    }
    const [node] = remaining.splice(idx, 1)
    placed.add(node.sha)
    out.push(node)
  }
  return out
}

function charWidth(ch) {
  return ch.charCodeAt(0) > 0xff ? 13 : 7
}

function textWidth(text) {
  let width = 0
  for (const ch of text || '') width += charWidth(ch)
  return width
}

function truncate(text, maxWidth) {
  let width = 0
  let out = ''
  for (const ch of text || '') {
    const w = charWidth(ch)
    if (width + w > maxWidth) return out + '…'
    width += w
    out += ch
  }
  return out
}

const layout = computed(() => {
  const list = topoOrder(props.nodes || [])
  // 第 0 列（主干）颜色：开发分支树用青绿，基线树用蓝
  const laneColor0 = props.variant === 'base' ? '#5FA8F5' : PALETTE[0]
  // 其余泳道取与主色不同的颜色，保证层次分明
  const laneOthers = PALETTE.filter((c) => c !== laneColor0)
  const indexBySha = new Map(list.map((node, i) => [node.sha, i]))
  const laneOf = new Map()
  const laneTail = []
  const childTaken = new Map()
  const rows = []
  const edges = []

  const xOf = (lane) => LANE_X0 + lane * LANE_GAP
  // 时间正序的第 index 行画在倒数第 index 格 → 最新在上
  const yOf = (index) => PAD_TOP + (list.length - 1 - index) * ROW_HEIGHT

  list.forEach((node, index) => {
    const parents = (node.parents || []).filter((sha) => indexBySha.has(sha))
    let lane = -1
    let chained = false

    if (parents.length) {
      const first = parents[0]
      const taken = childTaken.get(first) || 0
      if (taken === 0 && laneOf.has(first)) {
        // 线性延续：继承父所在泳道
        lane = laneOf.get(first)
      } else {
        // 从父处分叉：复用第一条空泳道，没有则新开
        lane = laneTail.findIndex((value) => value === null)
        if (lane === -1) {
          lane = laneTail.length
          laneTail.push(null)
        }
      }
      childTaken.set(first, taken + 1)
      parents.slice(1).forEach((sha) => {
        childTaken.set(sha, (childTaken.get(sha) || 0) + 1)
        const other = laneOf.get(sha)
        if (other !== undefined) laneTail[other] = null
      })
    } else if (rows.length) {
      // 父提交缺失（手工导入的旧数据）：视为接在上一条之后
      lane = rows[rows.length - 1].lane
      chained = true
    } else {
      lane = 0
    }

    if (laneTail[lane] === undefined) laneTail[lane] = null
    laneTail[lane] = node.sha
    laneOf.set(node.sha, lane)

    const title = truncate(node.title, 360)
    const titleW = textWidth(title)

    // 分支 / 迁出点 / 需求单胶囊，依次排在标题后面
    const pills = []
    let pillX = 0
    const pushPill = (text, kind) => {
      const w = textWidth(text) + 18
      pills.push({ text, kind, w, x: pillX })
      pillX += w + 8
    }
    if (props.head && node.sha === props.head) {
      pushPill((node.refs && node.refs[0]) || 'HEAD', 'ref')
    }
    if (props.forkPoint && node.sha === props.forkPoint) {
      pushPill('迁出点', 'fork')
    }
    if (node.story_no) {
      pushPill(node.story_no, 'story')
    }
    if (node.merged) {
      pushPill('已合入', 'merged')
    }

    // 泳道 0 用树主色，其余泳道（merge 进来的分支）按序取不同颜色
    const laneColor = lane === 0 ? laneColor0 : laneOthers[(lane - 1) % laneOthers.length]

    rows.push({
      node,
      lane,
      order: index,
      x: xOf(lane),
      y: yOf(index),
      title,
      titleW,
      pills,
      color: laneColor,
      isFork: props.forkPoint && node.sha === props.forkPoint,
      isHead: props.head && node.sha === props.head,
      isMerge: parents.length > 1,
    })

    if (parents.length) {
      parents.forEach((sha) => {
        const parentIndex = indexBySha.get(sha)
        const parentLane = laneOf.get(sha)
        if (parentIndex === undefined || parentLane === undefined) return
        edges.push({
          x1: xOf(parentLane),
          y1: yOf(parentIndex),
          x2: xOf(lane),
          y2: yOf(index),
          straight: parentLane === lane,
          color: laneColor,
        })
      })
    } else if (chained) {
      // 补连线：接在时间上一条之后，保证每个点都有线相连
      edges.push({
        x1: xOf(lane),
        y1: yOf(index - 1),
        x2: xOf(lane),
        y2: yOf(index),
        straight: true,
        color: laneColor,
      })
    }
  })

  const maxLane = rows.reduce((max, row) => Math.max(max, row.lane), 0)
  const shaX = Math.max(LANE_X0 + (maxLane + 1) * LANE_GAP + 12, 88)
  const titleX = shaX + 76
  const contentW = rows.reduce((max, row) => {
    const last = row.pills[row.pills.length - 1]
    const pillsW = last ? last.x + last.w : 0
    return Math.max(max, titleX + row.titleW + pillsW + 24)
  }, 0)

  return {
    rows,
    edges,
    shaX,
    titleX,
    width: Math.max(contentW, 480),
    height: PAD_TOP + list.length * ROW_HEIGHT,
  }
})

function edgePath(edge) {
  if (edge.straight) {
    // 与折线保持一致：统一从较上的一端起笔，便于水流方向统一向上
    const yTop = Math.min(edge.y1, edge.y2)
    const yBot = Math.max(edge.y1, edge.y2)
    return `M ${edge.x1} ${yTop} L ${edge.x2} ${yBot}`
  }
  // 统一从上端画到下端：git 遍历序里父提交可能显示在子提交下方，
  // 固定“从父画到子”会产生反向尖刺，这里始终取 y 小的一端为起点
  const yTop = Math.min(edge.y1, edge.y2)
  const yBot = Math.max(edge.y1, edge.y2)
  const xTop = edge.y1 < edge.y2 ? edge.x1 : edge.x2
  const xBot = edge.y1 < edge.y2 ? edge.x2 : edge.x1
  // 直角走线：竖直下行，到中点水平换道，再竖直下行（gitk 风格）
  const midY = (yTop + yBot) / 2
  const dir = xBot > xTop ? 1 : -1
  // 圆角只占水平段的 1/3，保证中间留有平直段，拐弯清晰
  const r = Math.min(
    4,
    Math.abs(xBot - xTop) / 3,
    midY - yTop,
    yBot - midY
  )
  return [
    `M ${xTop} ${yTop}`,
    `L ${xTop} ${midY - r}`,
    `Q ${xTop} ${midY} ${xTop + dir * r} ${midY}`,
    `L ${xBot - dir * r} ${midY}`,
    `Q ${xBot} ${midY} ${xBot} ${midY + r}`,
    `L ${xBot} ${yBot}`,
  ].join(' ')
}

// 每条连线用「下淡上亮」的竖直渐变描边：越靠近新提交越亮，方向即时间方向
const gradId = (color) => `gg-${String(color || '').replace(/[^a-zA-Z0-9]/g, '')}`
const edgeColors = computed(() => [...new Set(layout.value.edges.map((edge) => edge.color))])

// 小光点的相位：错开一个周期，保证整棵树随时都有几颗在游走
function flowDelay(index) {
  return `${((index * 0.23) % 1.6).toFixed(2)}s`
}


function select(node) {
  emit('select', node)
}
</script>

<template>
  <div class="git-graph" :class="`git-graph--${variant}`">
    <div v-if="loading" class="git-graph__state">正在读取提交树…</div>
    <div v-else-if="!nodes.length" class="git-graph__state">
      还没有同步到提交记录。
    </div>

    <div v-else class="git-graph__scroll">
      <svg
        class="git-graph__svg"
        :width="layout.width"
        :height="layout.height"
      >
        <defs>
          <linearGradient
            v-for="color in edgeColors"
            :id="gradId(color)"
            :key="color"
            x1="0"
            :y1="layout.height"
            x2="0"
            y2="0"
            gradientUnits="userSpaceOnUse"
          >
            <stop offset="0" :stop-color="color" stop-opacity="0.22" />
            <stop offset="0.55" :stop-color="color" stop-opacity="0.42" />
            <stop offset="1" :stop-color="color" stop-opacity="0.8" />
          </linearGradient>
        </defs>
        <g class="git-graph__edges">
          <path
            v-for="(edge, index) in layout.edges"
            :key="`edge-${index}`"
            class="git-graph__edge"
            :class="{ 'git-graph__edge--bend': !edge.straight }"
            :stroke="`url(#${gradId(edge.color)})`"
            :d="edgePath(edge)"
          />

          <!-- 流光：一颗 4px 的小圆点沿连线向上走，只有点、没有条 -->
          <circle
            v-for="(edge, index) in layout.edges"
            :key="`flow-${index}`"
            class="git-graph__flow-dot"
            r="2.2"
            fill="#ffffff"
            :stroke="edge.color"
            stroke-width="1.1"
            :style="{
              offsetPath: `path(${JSON.stringify(edgePath(edge))})`,
              animationDelay: flowDelay(index),
            }"
          />
        </g>

        <g
          v-for="row in layout.rows"
          :key="row.node.sha"
          class="git-graph__row"
          :class="{ 'is-selected': row.node.sha === selected }"
          :style="{ animationDelay: `${row.order * 16}ms` }"
          @click="select(row.node)"
        >
          <rect
            class="git-graph__rowbg"
            x="0"
            :y="row.y - ROWBG_TOP"
            :width="layout.width"
            :height="ROWBG_HEIGHT"
            rx="6"
          />



          <template v-if="row.isMerge">
            <!-- merge commit：空心环 + 内点，区别于普通提交 -->
            <circle :cx="row.x" :cy="row.y" r="6" class="git-graph__dot-ring" :stroke="row.color" />
            <circle :cx="row.x" :cy="row.y" r="2.5" class="git-graph__dot-core" :fill="row.color" />
          </template>
          <circle v-else :cx="row.x" :cy="row.y" r="4.5" class="git-graph__dot" :fill="row.color" />
          <circle v-if="row.isHead" :cx="row.x" :cy="row.y" r="8" class="git-graph__head-ring" :stroke="row.color" />

          <text
            :x="layout.shaX + 38"
            :y="row.y + 2"
            text-anchor="middle"
            class="git-graph__sha"
            :fill="row.color"
          >
            {{ row.node.short_sha || row.node.sha.slice(0, 8) }}
          </text>
          <text :x="layout.titleX" :y="row.y + 2" class="git-graph__title">
            {{ row.title }}
          </text>
          <g
            v-for="(pill, pi) in row.pills"
            :key="`pill-${pi}`"
            class="git-graph__pill"
            :class="`git-graph__pill--${pill.kind}`"
          >
            <rect :x="layout.titleX + row.titleW + 10 + pill.x" :y="row.y - 11" :width="pill.w" height="18" rx="9" />
            <text :x="layout.titleX + row.titleW + 18 + pill.x" :y="row.y + 2">{{ pill.text }}</text>
          </g>
          <text :x="layout.titleX" :y="row.y + 18" class="git-graph__meta">
            {{ row.node.author || '未知作者' }} · {{ formatTime(row.node.committed_at) }} ·
            <tspan class="git-graph__add">+{{ row.node.additions || 0 }}</tspan>
            /
            <tspan class="git-graph__del">−{{ row.node.deletions || 0 }}</tspan>
            · {{ row.node.files_changed || 0 }} 个文件
          </text>
        </g>
      </svg>
    </div>
  </div>
</template>

<style scoped>
.git-graph--branch {
  --tree-color: var(--accent);
}
.git-graph--base {
  --tree-color: var(--status-developing);
}
.git-graph__scroll {
  overflow: auto;
  max-height: 560px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
}
.git-graph__svg {
  display: block;
}
.git-graph__state {
  padding: var(--space-6);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  color: var(--ink-3);
  font-size: var(--fs-body);
}
.git-graph__edge {
  fill: none;
  stroke-width: 1.5;
}
.git-graph__edge--bend {
  opacity: 0.9;
}
/* 流光：一颗 4px 圆点沿连线向上走（offset-path），两端淡入淡出避免瞬移 */
.git-graph__flow-dot {
  offset-distance: 0%;
  offset-rotate: 0deg;
  opacity: 0;
  pointer-events: none;
}
@supports (offset-path: path("M0 0 L1 1")) {
  .git-graph__flow-dot {
    animation: dot-flow 1.6s linear infinite;
  }
}
@keyframes dot-flow {
  0% {
    offset-distance: 100%;
    opacity: 0;
  }
  12% {
    opacity: 1;
  }
  85% {
    opacity: 1;
  }
  100% {
    offset-distance: 0%;
    opacity: 0;
  }
}
/* 提交行：按时间从旧到新依次浮入 */
.git-graph__row {
  cursor: pointer;
  animation: node-in 420ms var(--ease-out) backwards;
}
@keyframes node-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
}
.git-graph__rowbg {
  fill: transparent;
  transition: fill var(--t-fast) var(--ease-standard);
}
.git-graph__row:hover .git-graph__rowbg {
  fill: color-mix(in srgb, var(--accent) 7%, transparent);
}
.git-graph__row:hover .git-graph__title {
  fill: var(--tree-color);
}
.git-graph__row.is-selected .git-graph__rowbg {
  fill: var(--accent-soft);
}
.git-graph__row.is-selected .git-graph__title {
  fill: var(--tree-color);
  font-weight: 600;
}
/* 圆点 / 连线颜色逐泳道不同，由模板绑定，CSS 不再覆盖 */
.git-graph__dot-ring {
  fill: var(--bg-surface);
  stroke-width: 2;
}
.git-graph__head-ring {
  fill: none;
  stroke-width: 1.5;
  transform-box: fill-box;
  transform-origin: center;
  animation: head-pulse 2.6s var(--ease-standard) infinite;
}
@keyframes head-pulse {
  0%,
  100% {
    transform: scale(1);
    opacity: 0.9;
  }
  50% {
    transform: scale(1.3);
    opacity: 0.3;
  }
}
.git-graph__sha {
  font-family: var(--font-mono);
  font-size: 12px;
}
.git-graph__title {
  fill: var(--ink);
  font-size: 13px;
}
.git-graph__meta {
  fill: var(--ink-3);
  font-size: 11px;
}
.git-graph__add {
  fill: var(--status-released);
}
.git-graph__del {
  fill: var(--signal-error);
}
.git-graph__pill rect {
  fill: var(--bg-sunken);
  stroke: var(--line-base);
}
.git-graph__pill text {
  fill: var(--ink-2);
  font-family: var(--font-mono);
  font-size: 11px;
}
.git-graph__pill--ref rect {
  fill: var(--accent-soft);
  stroke: var(--tree-color);
}
.git-graph__pill--ref text {
  fill: var(--tree-color);
}
.git-graph__pill--fork rect {
  stroke: var(--status-branch);
}
.git-graph__pill--fork text {
  fill: var(--status-branch);
}
.git-graph__pill--merged rect {
  fill: color-mix(in srgb, var(--status-released) 12%, transparent);
  stroke: var(--status-released);
}
.git-graph__pill--merged text {
  fill: var(--status-released);
}
</style>
