<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { deliveryApi } from '../../../api/delivery'
import {
  DEPLOY_STATUS_LABELS,
  DEPLOY_STATUS_TONES,
  formatDuration,
  formatTime,
} from '../../../config/constants'

const props = defineProps({
  teamId: { type: Number, required: true },
  deploymentId: { type: Number, required: true },
  projectId: { type: Number, default: 0 },
})

const emit = defineEmits(['update', 'finished'])

const lines = ref([])
const offset = ref(0)
const total = ref(0)
const deployment = ref(null)
const running = ref(true)
const error = ref('')
const follow = ref(true)
const bodyRef = ref(null)
const initialized = ref(false)

let timer = null
let stopped = false
let done = false

const statusLabel = computed(
  () => DEPLOY_STATUS_LABELS[deployment.value?.status] || '部署中'
)
const statusTone = computed(
  () => DEPLOY_STATUS_TONES[deployment.value?.status] || 'developing'
)
const stages = computed(() => deployment.value?.stage_states || [])

function lineClass(line) {
  if (/^\[error\]|^!!!|traceback/i.test(line)) return 'is-error'
  if (/^\[ok\]|^\[demo\]|^\[info\]/.test(line)) return 'is-ok'
  if (/^---|^\[warn\]/.test(line)) return 'is-stage'
  if (/^\$ |^GET /.test(line)) return 'is-command'
  if (/^=+$/.test(line)) return 'is-rule'
  return ''
}

function scrollToEnd() {
  nextTick(() => {
    const el = bodyRef.value
    if (el && follow.value) el.scrollTop = el.scrollHeight
  })
}

async function tick(initial) {
  if (stopped) return
  try {
    const data = await deliveryApi.log(
      props.teamId,
      props.deploymentId,
      { ...(initial ? { tail: 1 } : { offset: offset.value }), project_id: props.projectId || 0 }
    )
    if (initial) {
      lines.value = data.lines || []
    } else if (data.lines?.length) {
      lines.value = lines.value.concat(data.lines)
    }
    offset.value = data.next_offset || 0
    total.value = data.total || 0
    deployment.value = data.deployment
    running.value = data.running
    error.value = ''
    initialized.value = true
    emit('update', data.deployment)
    scrollToEnd()
    if (!data.running) {
      stop()
      if (!done) {
        done = true
        emit('finished', data.deployment)
      }
    }
  } catch (err) {
    error.value = err.message
  }
}

function start() {
  stop()
  stopped = false
  done = false
  timer = setInterval(() => tick(false), 900)
  tick(true)
}

function stop() {
  if (timer) clearInterval(timer)
  timer = null
}

watch(follow, (value) => {
  if (value) scrollToEnd()
})

watch(
  () => [props.deploymentId, props.projectId],
  (value) => {
    if (!value) return
    lines.value = []
    offset.value = 0
    total.value = 0
    deployment.value = null
    error.value = ''
    follow.value = true
    initialized.value = false
    start()
  }
)

onMounted(start)
onBeforeUnmount(() => {
  stopped = true
  stop()
})
</script>

<template>
  <div class="deploy-log">
    <header class="deploy-log__bar">
      <div class="deploy-log__status">
        <span class="status-chip" :data-tone="statusTone">
          <span v-if="running" class="pulse-dot"></span>{{ statusLabel }}
        </span>
        <span v-if="deployment" class="u-mono deploy-log__branch">
          {{ deployment.branch }}
        </span>
        <span v-if="deployment?.commit_short" class="u-mono deploy-log__sha">
          @{{ deployment.commit_short }}
        </span>
      </div>
      <div class="deploy-log__tools">
        <span class="u-label">{{ lines.length }} 行</span>
        <button
          class="btn btn--sm btn--quiet"
          :aria-pressed="follow"
          @click="follow = !follow"
        >
          {{ follow ? '跟随最新' : '已暂停' }}
        </button>
      </div>
    </header>

    <div v-if="stages.length" class="deploy-log__stages">
      <div
        v-for="(stage, index) in stages"
        :key="stage.key || index"
        class="deploy-log__stage"
        :data-status="stage.status"
        :title="`${stage.name} · ${stage.status}`"
      >
        <span class="deploy-log__stage-index u-mono">{{ String(index + 1).padStart(2, '0') }}</span>
        <span class="deploy-log__stage-name">{{ stage.name }}</span>
        <span class="deploy-log__stage-time u-mono">
          {{ stage.duration_ms ? formatDuration(stage.duration_ms) : '—' }}
        </span>
      </div>
    </div>

    <div ref="bodyRef" class="deploy-log__body u-mono">
      <div v-if="error" class="deploy-log__error">{{ error }}</div>
      <div
        v-for="(line, index) in lines"
        :key="index"
        class="deploy-log__line"
        :class="lineClass(line)"
      >{{ line || ' ' }}</div>
      <div v-if="!lines.length && !error" class="deploy-log__empty">
        <template v-if="running"><span class="pulse-dot"></span> 等待日志输出…</template>
        <template v-else>没有可显示的日志（文件可能已被清理）。</template>
      </div>
    </div>

    <footer v-if="deployment" class="deploy-log__foot">
      <span>{{ formatTime(deployment.started_at) }} 开始</span>
      <span>耗时 {{ formatDuration(deployment.duration_ms) }}</span>
      <span v-if="deployment.exit_code !== null && deployment.exit_code !== undefined">
        退出码 {{ deployment.exit_code }}
      </span>
      <span v-if="total > lines.length" class="deploy-log__hint">
        仅显示最近 {{ lines.length }} 行（共 {{ total }} 行）
      </span>
    </footer>
  </div>
</template>

<style scoped>
.deploy-log {
  display: flex;
  flex-direction: column;
  min-height: 260px;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-lg);
  background: var(--bg-void);
  overflow: hidden;
  box-shadow: var(--shadow-2);
}
.deploy-log__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  background: var(--surface-glass);
  border-bottom: 1px solid var(--line-hair);
  backdrop-filter: var(--blur-glass);
}
.deploy-log__status { display: flex; align-items: center; gap: var(--space-2); min-width: 0; }
.deploy-log__branch { color: var(--ink-2); }
.deploy-log__sha { color: var(--ink-3); }
.deploy-log__tools { display: flex; align-items: center; gap: var(--space-2); }
.deploy-log__stages {
  display: flex;
  gap: 0;
  overflow-x: auto;
  border-bottom: 1px solid var(--line-hair);
  background: var(--bg-paper);
}
.deploy-log__stage {
  flex: 1 0 132px;
  display: grid;
  grid-template-columns: auto 1fr;
  grid-template-areas: "index name" "index time";
  gap: 2px var(--space-2);
  padding: var(--space-2) var(--space-3);
  border-right: 1px solid var(--line-hair);
  position: relative;
}
.deploy-log__stage:last-child { border-right: 0; }
.deploy-log__stage::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2px;
  background: var(--line-hair);
}
.deploy-log__stage[data-status="running"]::after {
  background: var(--accent-grad);
  box-shadow: 0 0 12px -1px var(--accent);
  animation: stage-sweep 1.4s var(--ease-standard) infinite;
}
.deploy-log__stage[data-status="success"]::after { background: var(--accent); }
.deploy-log__stage[data-status="failed"]::after { background: var(--signal-error); }
.deploy-log__stage[data-status="canceled"]::after,
.deploy-log__stage[data-status="skipped"]::after { background: var(--line-base); }
.deploy-log__stage-index {
  grid-area: index;
  color: var(--ink-3);
  font-size: 11px;
  line-height: 18px;
}
.deploy-log__stage-name {
  grid-area: name;
  font-size: var(--fs-label);
  color: var(--ink-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.deploy-log__stage[data-status="running"] .deploy-log__stage-name,
.deploy-log__stage[data-status="success"] .deploy-log__stage-name {
  color: var(--ink);
}
.deploy-log__stage-time {
  grid-area: time;
  font-size: 11px;
  color: var(--ink-3);
}
.deploy-log__body {
  flex: 1;
  max-height: 380px;
  overflow-y: auto;
  padding: var(--space-4);
  font-size: 12px;
  line-height: 19px;
  color: #b9c7da;
  background:
    linear-gradient(180deg, rgba(70, 211, 174, 0.035), transparent 120px),
    var(--bg-void);
}
.deploy-log__line { white-space: pre-wrap; overflow-wrap: anywhere; }
.deploy-log__line.is-error { color: var(--signal-error); }
.deploy-log__line.is-ok { color: var(--accent-strong); }
.deploy-log__line.is-stage { color: var(--accent-blue); }
.deploy-log__line.is-command { color: var(--accent); background: rgba(70, 211, 174, 0.05); }
.deploy-log__line.is-rule { color: var(--line-base); }
.deploy-log__empty {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  color: var(--ink-3);
}
.deploy-log__error { color: var(--signal-error); margin-bottom: var(--space-2); }
.deploy-log__foot {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-4);
  padding: var(--space-2) var(--space-4);
  border-top: 1px solid var(--line-hair);
  background: var(--bg-paper);
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.deploy-log__hint { margin-left: auto; }
.pulse-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 0 color-mix(in srgb, var(--accent) 60%, transparent);
  animation: pulse-ring 1.4s var(--ease-standard) infinite;
}
@keyframes pulse-ring {
  0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--accent) 55%, transparent); }
  70% { box-shadow: 0 0 0 6px transparent; }
  100% { box-shadow: 0 0 0 0 transparent; }
}
@keyframes stage-sweep {
  0%, 100% { opacity: 0.5; }
  50% { opacity: 1; }
}
</style>
