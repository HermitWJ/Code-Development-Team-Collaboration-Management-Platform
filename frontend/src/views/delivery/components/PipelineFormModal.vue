<script setup>
import { computed, onMounted, ref } from 'vue'

import { codeApi } from '../../../api/code'
import { deliveryApi } from '../../../api/delivery'
import { useToastStore } from '../../../stores/toast'

const props = defineProps({
  teamId: { type: Number, required: true },
  pipeline: { type: Object, default: null },
  presets: { type: Array, default: () => [] },
  servers: { type: Array, default: () => [] },
})
const emit = defineEmits(['close', 'saved'])

const toast = useToastStore()

const editing = computed(() => !!props.pipeline?.id)
const busy = ref(false)
const error = ref('')
const projects = ref([])
const presetKey = ref('')

const form = ref({
  name: props.pipeline?.name || '',
  project: props.pipeline?.project || '',
  server: props.pipeline?.server || '',
  environment: props.pipeline?.environment || 'staging',
  description: props.pipeline?.description || '',
  work_dir: props.pipeline?.work_dir || '',
  repo_url: props.pipeline?.repo_url || '',
  default_branch: props.pipeline?.default_branch || 'main',
  production_branch: props.pipeline?.production_branch || 'main',
  engine_script: props.pipeline?.engine_script || '',
  health_check_url: props.pipeline?.health_check_url || '',
  auto_rollback: props.pipeline?.auto_rollback ?? true,
  enabled: props.pipeline?.enabled ?? true,
})
const allowedText = ref((props.pipeline?.allowed_branches || []).join(', '))
const globsText = ref((props.pipeline?.allowed_branch_glob || []).join(', '))

const stages = ref(
  (props.pipeline?.stages || []).map((stage) => ({ ...stage }))
)

const selectedServer = computed(
  () => props.servers.find((row) => row.id === form.value.server) || null
)

function onServerChange() {
  const server = selectedServer.value
  if (server && !form.value.repo_url && server.repo_url) {
    form.value.repo_url = server.repo_url
  }
  if (server && (!form.value.default_branch || form.value.default_branch === 'main')) {
    form.value.default_branch = server.repo_branch || form.value.default_branch
  }
}

function splitList(text) {
  return text
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

function addPreset() {
  const preset = props.presets.find((row) => row.key === presetKey.value)
  if (!preset) return
  const stage = { ...preset.stage }
  const used = new Set(stages.value.map((row) => row.key))
  let key = stage.key
  let index = 2
  while (used.has(key)) {
    key = `${stage.key}-${index}`
    index += 1
  }
  stage.key = key
  stages.value.push(stage)
  presetKey.value = ''
}

function moveStage(index, delta) {
  const target = index + delta
  if (target < 0 || target >= stages.value.length) return
  const rows = stages.value.slice()
  const [row] = rows.splice(index, 1)
  rows.splice(target, 0, row)
  stages.value = rows
}

function removeStage(index) {
  stages.value.splice(index, 1)
}

function addBlankStage() {
  stages.value.push({
    key: `s${stages.value.length + 1}`,
    name: '',
    type: 'shell',
    command: '',
    timeout: 600,
    optional: false,
  })
}

async function loadProjects() {
  try {
    projects.value = await codeApi.projects(props.teamId)
  } catch {
    projects.value = []
  }
}

async function submit() {
  if (!form.value.name.trim() || !form.value.work_dir.trim()) {
    error.value = '请填写流水线名称与服务器工作目录'
    return
  }
  if (!stages.value.length) {
    error.value = '至少需要一个阶段'
    return
  }
  const missing = stages.value.find(
    (stage) => !stage.name?.trim() || (stage.type !== 'http' && !stage.command?.trim())
  )
  if (missing) {
    error.value = '每个阶段都要有名称与命令（HTTP 阶段可用健康检查地址）'
    return
  }
  busy.value = true
  error.value = ''
  const payload = {
    name: form.value.name.trim(),
    project: form.value.project || null,
    server: form.value.server || null,
    environment: form.value.environment,
    description: form.value.description.trim(),
    work_dir: form.value.work_dir.trim(),
    repo_url: form.value.repo_url.trim(),
    default_branch: form.value.default_branch.trim() || 'main',
    production_branch: form.value.production_branch.trim() || 'main',
    allowed_branches: splitList(allowedText.value),
    allowed_branch_glob: splitList(globsText.value),
    engine_script: form.value.engine_script.trim(),
    health_check_url: form.value.health_check_url.trim(),
    auto_rollback: form.value.auto_rollback,
    enabled: form.value.enabled,
    stages: stages.value.map((stage, index) => ({
      key: stage.key || `s${index + 1}`,
      name: stage.name.trim(),
      type: stage.type || 'shell',
      command: (stage.command || '').trim(),
      timeout: Number(stage.timeout) || 600,
      optional: !!stage.optional,
      ...(stage.type === 'http'
        ? { expect: Number(stage.expect) || 200 }
        : {}),
    })),
  }
  try {
    const saved = editing.value
      ? await deliveryApi.updatePipeline(props.teamId, props.pipeline.id, payload)
      : await deliveryApi.createPipeline(props.teamId, payload)
    toast.notify(editing.value ? '流水线已更新' : '流水线已创建')
    emit('saved', saved)
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

onMounted(loadProjects)
</script>

<template>
  <div class="overlay overlay--modal" @click.self="emit('close')">
    <div class="modal form-modal" role="dialog" aria-modal="true">
      <div class="modal__head">
        <div>
          <div class="u-label">{{ editing ? '编辑流水线' : '新建流水线' }}</div>
          <h2 class="modal__title">{{ form.name || '未命名流水线' }}</h2>
        </div>
        <button class="btn btn--sm btn--quiet" aria-label="关闭" @click="emit('close')">✕</button>
      </div>

      <section class="form-section">
        <div class="form-section__head">
          <span class="form-section__num u-mono">01</span>
          <span class="form-section__title">基本信息</span>
        </div>
        <div class="form-grid">
          <label class="field">
            <span class="field__label">名称</span>
            <input v-model="form.name" class="field__control" maxlength="64" placeholder="如：星河服务端 · 生产" />
          </label>
          <label class="field">
            <span class="field__label">环境</span>
            <select v-model="form.environment" class="field__control">
              <option value="production">生产环境</option>
              <option value="staging">预发环境</option>
              <option value="test">测试环境</option>
            </select>
          </label>
          <label class="field">
            <span class="field__label">所属项目 <em>可选</em></span>
            <select v-model="form.project" class="field__control">
              <option value="">不绑定项目</option>
              <option v-for="row in projects" :key="row.id" :value="row.id">
                {{ row.name }}（{{ row.slug }}）
              </option>
            </select>
          </label>
          <label class="field">
            <span class="field__label">说明 <em>可选</em></span>
            <input v-model="form.description" class="field__control" maxlength="120" placeholder="这条流水线发布什么" />
          </label>
        </div>
      </section>

      <section class="form-section">
        <div class="form-section__head">
          <span class="form-section__num u-mono">02</span>
          <span class="form-section__title">服务器坐标与分支</span>
        </div>
        <div class="form-grid">
          <label class="field form-grid__full">
            <span class="field__label">执行服务器</span>
            <select v-model="form.server" class="field__control" @change="onServerChange">
              <option value="">平台本机执行（服务器与平台同机时）</option>
              <option v-for="row in servers" :key="row.id" :value="row.id">
                {{ row.name }} · {{ row.ssh_user }}@{{ row.host }}
              </option>
            </select>
            <span class="field__hint">
              <template v-if="selectedServer">
                阶段会通过 SSH 在 {{ selectedServer.name }} 上执行；该机工作根目录
                {{ selectedServer.work_root }}
              </template>
              <template v-else>
                选一台已接入的服务器，阶段就通过 SSH 远程执行；留空则在平台所在机器执行
              </template>
            </span>
          </label>
          <label class="field form-grid__full">
            <span class="field__label">工作目录（服务器绝对路径）</span>
            <input
              v-model="form.work_dir"
              class="field__control u-mono"
              placeholder="/www/wwwroot/collab/backend"
            />
          </label>
          <label class="field form-grid__full">
            <span class="field__label">仓库地址 <em>可选</em></span>
            <input
              v-model="form.repo_url"
              class="field__control u-mono"
              placeholder="https://github.com/org/repo.git"
            />
            <span class="field__hint">
              平台不 clone 仓库：工作目录必须已经是这台服务器上的 git 检出（初始化脚本的 --repo 会完成），
              流水线的「拉取代码」阶段只在该目录里 fetch/checkout。
            </span>
          </label>
          <label class="field">
            <span class="field__label">默认分支</span>
            <input v-model="form.default_branch" class="field__control u-mono" />
          </label>
          <label class="field">
            <span class="field__label">生产分支</span>
            <input v-model="form.production_branch" class="field__control u-mono" />
            <span class="field__hint">发布其它分支时前端会明确警告，失败会回退到这里</span>
          </label>
          <label class="field">
            <span class="field__label">允许分支（逗号分隔）</span>
            <input v-model="allowedText" class="field__control u-mono" placeholder="main, feature" />
          </label>
          <label class="field">
            <span class="field__label">分支通配符（逗号分隔）</span>
            <input v-model="globsText" class="field__control u-mono" placeholder="feature/*" />
          </label>
          <label class="field">
            <span class="field__label">部署脚本 <em>可选</em></span>
            <input
              v-model="form.engine_script"
              class="field__control u-mono"
              placeholder="/www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh"
            />
            <span class="field__hint">命令模板里用 <code>{script}</code> 引用</span>
          </label>
          <label class="field">
            <span class="field__label">健康检查地址 <em>可选</em></span>
            <input
              v-model="form.health_check_url"
              class="field__control u-mono"
              placeholder="https://collab.example.com/api/v1/auth/me/"
            />
          </label>
        </div>
        <div class="form-switches">
          <label class="switch">
            <input v-model="form.auto_rollback" type="checkbox" />
            <span>失败自动回退生产分支</span>
          </label>
          <label class="switch">
            <input v-model="form.enabled" type="checkbox" />
            <span>启用（允许成员触发）</span>
          </label>
        </div>
      </section>

      <section class="form-section">
        <div class="form-section__head">
          <span class="form-section__num u-mono">03</span>
          <span class="form-section__title">阶段编排</span>
          <span class="u-label">{{ stages.length }} 步</span>
        </div>
        <p class="form-section__hint">
          占位符：<code>{branch}</code> <code>{stable_branch}</code> <code>{work_dir}</code>
          <code>{script}</code> <code>{health_check_url}</code>。命令在服务器工作目录下执行。
        </p>

        <div class="stage-editor">
          <div v-for="(stage, index) in stages" :key="index" class="stage-row">
            <div class="stage-row__head">
              <span class="stage-row__num u-mono">{{ String(index + 1).padStart(2, '0') }}</span>
              <input v-model="stage.name" class="stage-row__name" placeholder="阶段名称" maxlength="64" />
              <select v-model="stage.type" class="stage-row__type">
                <option value="shell">SHELL</option>
                <option value="http">HTTP</option>
              </select>
              <label class="stage-row__time">
                <input v-model.number="stage.timeout" type="number" min="1" max="3600" />
                <span>s</span>
              </label>
              <div class="stage-row__ops">
                <button class="btn btn--sm btn--quiet" :disabled="index === 0" @click="moveStage(index, -1)">↑</button>
                <button
                  class="btn btn--sm btn--quiet"
                  :disabled="index === stages.length - 1"
                  @click="moveStage(index, 1)"
                >↓</button>
                <button class="btn btn--sm btn--quiet" @click="removeStage(index)">✕</button>
              </div>
            </div>
            <textarea
              v-model="stage.command"
              class="stage-row__command u-mono"
              rows="2"
              :placeholder="stage.type === 'http' ? '{health_check_url}' : '要执行的命令'"
            ></textarea>
            <div class="stage-row__foot">
              <label class="switch switch--sm">
                <input v-model="stage.optional" type="checkbox" />
                <span>失败不阻断后续阶段</span>
              </label>
              <label v-if="stage.type === 'http'" class="stage-row__expect">
                期望状态码
                <input v-model.number="stage.expect" type="number" min="100" max="599" />
              </label>
            </div>
          </div>
          <div v-if="!stages.length" class="stage-editor__empty">还没有阶段，从模板插入或手动添加。</div>
        </div>

        <div class="stage-editor__actions">
          <select v-model="presetKey" class="field__control stage-editor__preset" @change="addPreset">
            <option value="">＋ 插入常用阶段…</option>
            <option v-for="preset in presets" :key="preset.key" :value="preset.key">
              {{ preset.label }} · {{ preset.description }}
            </option>
          </select>
          <button class="btn btn--sm" @click="addBlankStage">空白阶段</button>
        </div>
      </section>

      <p v-if="error" class="form-modal__error">{{ error }}</p>

      <div class="modal__actions">
        <button class="btn" @click="emit('close')">取消</button>
        <button class="btn btn--primary" :disabled="busy" @click="submit">
          {{ busy ? '保存中…' : editing ? '保存修改' : '创建流水线' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.form-modal { width: min(860px, 100%); max-height: 90vh; }
.form-section { margin-bottom: var(--space-6); }
.form-section__head {
  display: flex;
  align-items: baseline;
  gap: var(--space-3);
  margin-bottom: var(--space-3);
}
.form-section__num { color: var(--ink-3); font-size: 11px; }
.form-section__title { font-size: var(--fs-h2); font-weight: 600; }
.form-section__head .u-label { margin-left: auto; }
.form-section__hint {
  margin-bottom: var(--space-3);
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.form-section__hint code {
  padding: 0 4px;
  border-radius: var(--radius-xs);
  background: var(--bg-sunken);
  color: var(--accent-blue);
  font-family: var(--font-mono);
}
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
.form-grid__full { grid-column: 1 / -1; }
.form-switches { display: flex; flex-wrap: wrap; gap: var(--space-6); margin-top: var(--space-3); }
.switch { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-label); color: var(--ink-2); cursor: pointer; }
.switch input { accent-color: var(--accent); }
.switch--sm { font-size: 11px; }
.stage-editor { display: flex; flex-direction: column; gap: var(--space-2); }
.stage-row {
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
}
.stage-row__head {
  display: grid;
  grid-template-columns: 28px 1fr 88px 72px auto;
  gap: var(--space-2);
  align-items: center;
}
.stage-row__num { color: var(--ink-3); font-size: 11px; }
.stage-row__name,
.stage-row__type,
.stage-row__time input,
.stage-row__command,
.stage-row__expect input {
  border: 1px solid var(--line-base);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  color: var(--ink);
  font-size: var(--fs-label);
  padding: 5px 8px;
}
.stage-row__name { font-size: var(--fs-body); }
.stage-row__type { font-family: var(--font-mono); }
.stage-row__time { display: flex; align-items: center; gap: 4px; color: var(--ink-3); font-size: 11px; }
.stage-row__time input { width: 100%; }
.stage-row__ops { display: flex; gap: 2px; }
.stage-row__command {
  width: 100%;
  margin-top: var(--space-2);
  font-size: 12px;
  line-height: 18px;
  resize: vertical;
}
.stage-row__foot {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  margin-top: var(--space-2);
}
.stage-row__expect { display: inline-flex; align-items: center; gap: 6px; font-size: 11px; color: var(--ink-3); }
.stage-row__expect input { width: 64px; }
.stage-editor__empty {
  padding: var(--space-6);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-md);
  text-align: center;
  color: var(--ink-3);
  font-size: var(--fs-label);
}
.stage-editor__actions { display: flex; gap: var(--space-2); margin-top: var(--space-3); }
.stage-editor__preset { max-width: 320px; }
.form-modal__error {
  padding: var(--space-2) var(--space-3);
  border-left: 2px solid var(--signal-error);
  color: var(--signal-error);
  font-size: var(--fs-label);
}
.modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  margin-top: var(--space-4);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
@media (max-width: 760px) {
  .form-grid { grid-template-columns: 1fr; }
  .stage-row__head { grid-template-columns: 24px 1fr 76px; }
  .stage-row__time,
  .stage-row__ops { grid-column: 1 / -1; }
}
</style>
