<script setup>
/**
 * 分支提交树：手写 SVG 的泳道图，不引任何组件库。
 *
 * 数据来自 /code/graph/ 接口，节点带 parents（父提交列表），
 * merge commit 有两个父，图上会画出分叉与合流两条线。
 */
import { computed } from 'vue'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  forkPoint: { type: String, default: '' },
  head: { type: String, default: '' },
  selected: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})

const emit = defineEmits(['select'])

const LANE_GAP = 268
const ROW_HEIGHT = 58
const DOT = 7

const layout = computed(() => {
  const list = props.nodes || []
  const indexBySha = new Map()
  list.forEach((node, index) => indexBySha.set(node.sha, index))

  const laneOf = new Map()
  const laneTail = []
  const childTaken = new Map()
  const rows = []
  const edges = []

  const xOf = (lane) => 24 + lane * LANE_GAP
  const yOf = (index) => 24 + index * ROW_HEIGHT

  list.forEach((node, index) => {
    const parents = (node.parents || []).filter((sha) => indexBySha.has(sha))
    let lane = -1

    if (parents.length) {
      const first = parents[0]
      const taken = childTaken.get(first) || 0
      if (taken === 0 && laneOf.has(first)) {
        // 线性延续：继承父所在列
        lane = laneOf.get(first)
      } else {
        // 从父处分叉：新开一列
        lane = laneTail.length
        laneTail.push(null)
      }
      childTaken.set(first, taken + 1)
      parents.slice(1).forEach((sha) => {
        childTaken.set(sha, (childTaken.get(sha) || 0) + 1)
        const otherLane = laneOf.get(sha)
        if (otherLane !== undefined && otherLane !== lane) {
          // 合并进来的那条支线到此结束，列可以复用
          laneTail[otherLane] = null
        }
      })
    }

    if (lane === -1) {
      lane = laneTail.findIndex((value) => value === null)
      if (lane === -1) {
        lane = laneTail.length
        laneTail.push(null)
      }
    }

    laneOf.set(node.sha, lane)
    laneTail[lane] = node.sha
    rows.push({
      node,
      lane,
      x: xOf(lane),
      y: yOf(index),
      isFork: props.forkPoint && node.sha === props.forkPoint,
      isHead: props.head && node.sha === props.head,
    })

    parents.forEach((sha) => {
      const parentIndex = indexBySha.get(sha)
      const parentLane = laneOf.get(sha)
      if (parentIndex === undefined || parentLane === undefined) return
      edges.push({
        x1: xOf(parentLane),
        y1: yOf(parentIndex) + DOT,
        x2: xOf(lane),
        y2: yOf(index) + DOT,
        straight: parentLane === lane,
      })
    })
  })

  const maxLane = rows.reduce((max, row) => Math.max(max, row.lane), 0)
  return {
    rows,
    edges,
    width: 24 + (maxLane + 1) * LANE_GAP,
    height: 24 + list.length * ROW_HEIGHT,
  }
})

// 选中节点的祖先链：高亮它到迁出点之间的路径
const ancestors = computed(() => {
  const marks = new Set()
  if (!props.selected) return marks
  const bySha = new Map((props.nodes || []).map((node) => [node.sha, node]))
  let current = bySha.get(props.selected)
  while (current) {
    marks.add(current.sha)
    const parent = (current.parents || []).find((sha) => bySha.has(sha))
    if (!parent) break
    current = bySha.get(parent)
  }
  return marks
})

function isHighlighted(sha) {
  if (!props.selected) return false
  return ancestors.value.has(sha) || sha === props.selected
}

function edgeClass(edge) {
  return edge.straight ? 'git-graph__edge' : 'git-graph__edge git-graph__edge--bend'
}

function select(node) {
  emit('select', node)
}
</script>

<template>
  <div class="git-graph">
    <div v-if="loading" class="git-graph__state">正在读取提交树…</div>
    <div v-else-if="!nodes.length" class="git-graph__state">
      这个分支还没有同步到提交记录。
    </div>

    <div v-else class="git-graph__scroll">
      <svg
        class="git-graph__svg"
        :width="layout.width"
        :height="layout.height"
        :viewBox="`0 0 ${layout.width} ${layout.height}`"
      >
        <path
          v-for="(edge, index) in layout.edges"
          :key="`edge-${index}`"
          :class="edgeClass(edge)"
          :d="
            edge.straight
              ? `M ${edge.x1} ${edge.y1} L ${edge.x2} ${edge.y2}`
              : `M ${edge.x1} ${edge.y1} C ${edge.x1} ${(edge.y1 + edge.y2) / 2}, ${edge.x2} ${(edge.y1 + edge.y2) / 2}, ${edge.x2} ${edge.y2}`
          "
        />

        <g
          v-for="row in layout.rows"
          :key="row.node.sha"
          class="git-graph__row"
          :class="{
            'is-selected': row.node.sha === selected,
            'is-dimmed': selected && !isHighlighted(row.node.sha),
          }"
          @click="select(row.node)"
        >
          <circle
            :cx="row.x"
            :cy="row.y"
            :r="DOT"
            class="git-graph__dot"
            :class="{ 'is-fork': row.isFork, 'is-head': row.isHead }"
          />
          <text :x="row.x + 18" :y="row.y + 4" class="git-graph__sha">
            {{ row.node.short_sha || row.node.sha.slice(0, 8) }}
          </text>
          <text :x="row.x + 92" :y="row.y + 4" class="git-graph__title">
            {{ row.node.title }}
          </text>
          <text :x="row.x + 18" :y="row.y + 22" class="git-graph__meta">
            {{ row.node.author || '未知作者' }} ·
            <tspan class="git-graph__add">+{{ row.node.additions || 0 }}</tspan>
            /
            <tspan class="git-graph__del">−{{ row.node.deletions || 0 }}</tspan>
            · {{ row.node.files_changed || 0 }} 个文件
          </text>
          <g v-if="row.node.story_no" class="git-graph__badge" :transform="`translate(${row.x + 300}, ${row.y - 9})`">
            <rect width="86" height="18" rx="3" />
            <text x="8" y="13">{{ row.node.story_no }}</text>
          </g>
          <text v-if="row.isFork" :x="row.x + 18" :y="row.y + 38" class="git-graph__fork">
            ↑ 迁出点（从基线切出的提交）
          </text>
        </g>
      </svg>
    </div>
  </div>
</template>

<style scoped>
.git-graph__scroll {
  overflow-x: auto;
  border: 1px solid var(--line-base);
  background: var(--bg-surface);
}
.git-graph__svg {
  display: block;
  min-width: 100%;
}
.git-graph__state {
  padding: var(--space-6);
  border: 1px solid var(--line-base);
  color: var(--ink-3);
  font-size: var(--fs-body);
}
.git-graph__edge {
  fill: none;
  stroke: var(--line-base);
  stroke-width: 1.5;
}
.git-graph__edge--bend {
  stroke: var(--ink-3);
}
.git-graph__row {
  cursor: pointer;
}
.git-graph__row:hover .git-graph__title {
  color: var(--accent);
}
.git-graph__row.is-selected .git-graph__title {
  color: var(--accent);
  font-weight: 600;
}
.git-graph__row.is-dimmed {
  opacity: 0.45;
}
.git-graph__dot {
  fill: var(--bg-surface);
  stroke: var(--ink-3);
  stroke-width: 2;
}
.git-graph__dot.is-fork {
  fill: var(--status-branch);
  stroke: var(--status-branch);
}
.git-graph__dot.is-head {
  fill: var(--accent);
  stroke: var(--accent);
}
.git-graph__sha {
  fill: var(--accent);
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
.git-graph__badge rect {
  fill: none;
  stroke: var(--accent);
}
.git-graph__badge text {
  fill: var(--accent);
  font-family: var(--font-mono);
  font-size: 11px;
}
.git-graph__fork {
  fill: var(--status-branch);
  font-size: 11px;
}
</style>
