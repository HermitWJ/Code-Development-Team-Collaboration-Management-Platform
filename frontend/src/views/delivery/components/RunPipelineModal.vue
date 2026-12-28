<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import DeployLog from './DeployLog.vue'
import { codeApi } from '../../../api/code'
import { deliveryApi } from '../../../api/delivery'
import { useToastStore } from '../../../stores/toast'

const props = defineProps({
  teamId: { type: Number, required: true },
  pipeline: { type: Object, required: true },
})
const emit = defineEmits(['close', 'started', 'finished'])

const router = useRouter()
const toast = useToastStore()

const phase = ref('config')
const branch = ref(props.pipeline.production_branch || props.pipeline.default_branch)
const note = ref('')
const options = ref([])
const loading = ref(false)
const syncing = ref(false)
const submitting = ref(false)
const error = ref('')
const deployment = ref(null)

const stages = computed(() => props.pipeline.stages || [])
const isNonProduction = computed(
  () => branch.value && branch.value !== props.pipeline.production_branch
)
const finishedStatus = computed(() => deployment.value?.status || '')

async function loadBranches() {
  loading.value = true
  try {
    const data = await deliveryApi.branchOptions(props.teamId, props.pipeline.id, { project_id: props.pipeline.project_id || props.pipeline.project })
    options.value = data.results || []
    if (!data.results?.some((row) => row.name === branch.value)) {
      branch.value = data.production_branch || data.default_branch
    }
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function syncBranches() {
  if (!props.pipeline.project_id) {
    await loadBranches()
    return
  }
  syncing.value = true
  error.value = ''
  try {
    await codeApi.syncNow(props.teamId, {
      project_id: props.pipeline.project_id,
    })
    await loadBranches()
  } catch (err) {
    error.value = err.message
  } finally {
    syncing.value = false
  }
}

async function startDeploy() {
  if (!branch.value.trim()) {
    error.value = '请选择要发布的分支'
    return
  }
  submitting.value = true
  error.value = ''
  try {
    const dep = await deliveryApi.runPipeline(props.teamId, props.pipeline.id, {
      branch: branch.value.trim(),
      note: note.value.trim(),
      project_id: props.pipeline.project_id || props.pipeline.project,
    })
    deployment.value = dep
    phase.value = 'running'
    emit('started', dep)
    toast.notify(`部署 #${dep.id} 已开始`)
  } catch (err) {
    error.value = err.message
  } finally {
    submitting.value = false
  }
}

function onUpdated(dep) {
  if (dep) deployment.value = dep
}

function onFinished(dep) {
  deployment.value = dep
  phase.value = 'done'
  emit('finished', dep)
  if (dep.status === 'success') toast.notify(`部署 #${dep.id} 成功`)
  else toast.notify(`部署 #${dep.id} 失败`, { tone: 'error' })
}

function openRecord() {
  router.push({
    name: 'deployments',
    params: { teamId: props.teamId },
    query: { open: deployment.value.id },
  })
  emit('close')
}

onMounted(syncBranches)
</script>

<template>
  <div class="overlay overlay--modal" @click.self="emit('close')">
    <div class="modal run-modal" role="dialog" aria-modal="true">
      <div class="modal__head">
        <div>
          <div class="u-label run-modal__eyebrow">
            {{ pipeline.environment_label }} · {{ pipeline.project_name || '未绑定项目' }}
            · {{ pipeline.server_name || '平台本机执行' }}
          </div>
          <h2 class="modal__title">{{ pipeline.name }}</h2>
        </div>
        <button class="btn btn--sm btn--quiet" aria-label="关闭" @click="emit('close')">
          ✕
        </button>
      </div>

      <template v-if="phase === 'config'">
        <div class="run-modal__grid">
          <label class="field">
            <span class="field__label">发布分支</span>
            <select
              v-model="branch"
              class="field__control u-mono"
              :disabled="loading || syncing"
            >
              <option v-for="option in options" :key="option.name" :value="option.name">
                {{ option.name }}{{ option.is_production ? '（生产）' : '' }}
              </option>
              <option v-if="!options.length" :value="branch">{{ branch }}</option>
            </select>
            <span class="field__hint">
              白名单：{{ (pipeline.allowed_branches || []).join(' / ') || pipeline.default_branch }}
              <template v-if="pipeline.allowed_branch_glob?.length">
                · {{ pipeline.allowed_branch_glob.join(' / ') }}
              </template>
              <button
                type="button"
                class="btn btn--quiet btn--sm run-modal__sync"
                :disabled="syncing || loading"
                @click="syncBranches"
              >
                {{ syncing ? '同步中…' : '同步最新分支' }}
              </button>
            </span>
          </label>
          <label class="field">
            <span class="field__label">备注 <em>可选</em></span>
            <input
              v-model="note"
              class="field__control"
              maxlength="120"
              placeholder="例如：修复导出月报时区问题"
            />
          </label>
        </div>

        <div v-if="isNonProduction" class="run-modal__warn">
          <span class="run-modal__warn-glyph">!</span>
          <div>
            <strong>正在发布非生产分支 {{ branch }}</strong>
            <p>
              发布完成后线上会直接变成该分支的代码，所有访客立刻可见；失败会自动回退
              {{ pipeline.production_branch }}。测试完记得发回生产分支。
            </p>
          </div>
        </div>

        <section class="run-modal__stages">
          <div class="run-modal__section-head">
            <span class="u-label">执行阶段</span>
            <span class="u-mono">{{ stages.length }} 步</span>
          </div>
          <ol class="run-stage-list">
            <li v-for="(stage, index) in stages" :key="stage.key || index">
              <span class="run-stage-list__num u-mono">{{ String(index + 1).padStart(2, '0') }}</span>
              <span class="run-stage-list__name">{{ stage.name }}</span>
              <span class="run-stage-list__type u-mono">{{ stage.type === 'http' ? 'HTTP' : 'SHELL' }}</span>
              <span class="run-stage-list__time u-mono">{{ stage.timeout }}s</span>
            </li>
          </ol>
        </section>

        <div class="run-modal__target">
          <span class="u-label">执行位置</span>
          <span class="u-mono">{{ pipeline.server_name || '平台本机' }}</span>
          <span class="u-label">工作目录</span>
          <span class="u-mono">{{ pipeline.work_dir }}</span>
        </div>

        <p v-if="error" class="run-modal__error">{{ error }}</p>

        <div class="modal__actions">
          <button class="btn" @click="emit('close')">取消</button>
          <button
            class="btn btn--primary"
            :disabled="submitting || loading || syncing"
            @click="startDeploy"
          >
            {{ submitting ? '正在创建任务…' : '开始部署' }}
          </button>
        </div>
      </template>

      <template v-else>
        <DeployLog :project-id="props.pipeline.project_id || props.pipeline.project" 
          :team-id="teamId"
          :deployment-id="deployment.id"
          @update="onUpdated"
          @finished="onFinished"
        />
        <p v-if="phase === 'running'" class="run-modal__hint">
          可以直接关闭本窗口，部署会在服务端继续执行；记录页可以随时回看日志。
        </p>
        <div class="modal__actions">
          <button v-if="phase === 'running'" class="btn" @click="emit('close')">
            后台运行
          </button>
          <template v-else>
            <span class="run-modal__result" :data-status="finishedStatus">
              {{ finishedStatus === 'success' ? '发布成功' : '发布失败' }}
            </span>
            <button class="btn" @click="emit('close')">关闭</button>
            <button class="btn btn--primary" @click="openRecord">查看部署记录</button>
          </template>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.run-modal {
  width: min(760px, 100%);
  max-height: 90vh;
}
.run-modal__eyebrow { margin-bottom: var(--space-2); }
.run-modal__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
}
.run-modal__warn {
  display: flex;
  gap: var(--space-3);
  margin-top: var(--space-4);
  padding: var(--space-4);
  border: 1px solid color-mix(in srgb, var(--signal-warn) 46%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--signal-warn) 10%, transparent);
}
.run-modal__warn strong { color: var(--signal-warn); font-size: var(--fs-body); }
.run-modal__warn p { margin-top: var(--space-1); color: var(--ink-2); font-size: var(--fs-label); line-height: 20px; }
.run-modal__warn-glyph {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  flex: 0 0 22px;
  border-radius: 50%;
  border: 1px solid var(--signal-warn);
  color: var(--signal-warn);
  font-family: var(--font-mono);
  font-weight: 700;
}
.run-modal__stages { margin-top: var(--space-6); }
.run-modal__section-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: var(--space-2);
}
.run-stage-list { display: flex; flex-direction: column; }
.run-stage-list li {
  display: grid;
  grid-template-columns: 34px 1fr auto 54px;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px dashed var(--line-hair);
  font-size: var(--fs-body);
}
.run-stage-list li:last-child { border-bottom: 0; }
.run-stage-list__num { color: var(--ink-3); font-size: 11px; }
.run-stage-list__type { color: var(--accent-blue); font-size: 11px; }
.run-stage-list__time { color: var(--ink-3); font-size: 11px; text-align: right; }
.run-modal__target {
  display: flex;
  gap: var(--space-3);
  align-items: baseline;
  margin-top: var(--space-4);
  padding: var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  overflow-wrap: anywhere;
}
.run-modal__error {
  margin-top: var(--space-4);
  padding: var(--space-2) var(--space-3);
  border-left: 2px solid var(--signal-error);
  color: var(--signal-error);
  font-size: var(--fs-label);
}
.run-modal__hint { margin-top: var(--space-3); font-size: var(--fs-label); color: var(--ink-3); }
.run-modal__sync { margin-left: var(--space-2); }
.run-modal__result { margin-right: auto; font-size: var(--fs-body); font-weight: 600; }
.run-modal__result[data-status="success"] { color: var(--accent); }
.run-modal__result[data-status="failed"],
.run-modal__result[data-status="timeout"] { color: var(--signal-error); }
.modal__actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-6);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
@media (max-width: 720px) {
  .run-modal__grid { grid-template-columns: 1fr; }
}
</style>
