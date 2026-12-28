<script setup>
import { computed, onMounted, ref } from 'vue'

import { deliveryApi } from '../../../api/delivery'
import { useToastStore } from '../../../stores/toast'
import { copyText } from '../../../utils/clipboard'

const props = defineProps({
  teamId: { type: Number, required: true },
  server: { type: Object, required: true },
  projectId: { type: Number, default: 0 },
})
const emit = defineEmits(['close', 'updated'])

const toast = useToastStore()
const loadingPreflight = ref(false)
const busy = ref(false)
const error = ref('')
const preflight = ref(null)
const result = ref(null)

const form = ref({
  mode: 'builtin',
  custom_engine: '',
  existing_script: '',
  conflict_policy: 'keep',
  apply_suggestions: true,
  targets: [],
})
const selectedRoot = ref('')

const suggestion = computed(() => preflight.value?.suggestion || {})
const candidates = computed(() => preflight.value?.candidates || [])
const conflicts = computed(() => preflight.value?.conflicts || [])
const dirtyWarnings = computed(() => preflight.value?.dirty_warnings || [])
const selectedCandidate = computed(
  () => candidates.value.find((row) => row.root === selectedRoot.value) || candidates.value[0] || null
)
const serverUpdates = computed(() => {
  const base = suggestion.value || {}
  const cand = selectedCandidate.value
  return {
    work_root: selectedRoot.value || base.work_root || props.server.work_root,
    repo_branch: cand?.branch || base.repo_branch || props.server.repo_branch,
    repo_url: cand?.remote || base.repo_url || props.server.repo_url,
    service_name: base.service_name || props.server.service_name,
    python_bin: cand?.python_bin || base.python_bin || props.server.python_bin,
  }
})
const canSubmit = computed(() => {
  if (busy.value || loadingPreflight.value) return false
  if (form.value.mode === 'custom' && !form.value.custom_engine.trim()) return false
  if (form.value.mode === 'existing' && !form.value.existing_script.trim()) return false
  if (form.value.mode !== 'existing' && !form.value.targets.length) return false
  return true
})

function applySuggestionToForm() {
  const s = suggestion.value
  form.value.mode = s.mode || 'builtin'
  form.value.custom_engine = s.custom_engine || ''
  form.value.existing_script = s.existing_script || ''
  form.value.targets = (s.targets || []).map((row) => ({ ...row }))
  selectedRoot.value = s.work_root || props.server.work_root
}

function onModeChange() {
  if (form.value.mode === 'custom' && !form.value.custom_engine) {
    form.value.custom_engine = suggestion.value.custom_engine || ''
  }
  if (form.value.mode === 'existing' && !form.value.existing_script) {
    form.value.existing_script =
      suggestion.value.existing_script || suggestion.value.engine_script || ''
  }
}

function onRootChange(root) {
  selectedRoot.value = root
  const cand = candidates.value.find((row) => row.root === root)
  if (!cand) return
  const first = form.value.targets[0]
  if (first) {
    first.root_dir = cand.root
    first.backend_dir = cand.backend_dir
    first.frontend_dir = cand.frontend_dir
    if (cand.python_bin) first.python_bin = cand.python_bin
    if (cand.services?.length) first.service = cand.services[0]
  }
}

function addTarget() {
  form.value.targets.push({
    name: `target-${form.value.targets.length + 1}`,
    root_dir: selectedRoot.value || props.server.work_root,
    backend_dir: '',
    frontend_dir: '',
    web_root: '',
    service: props.server.service_name || '',
    health_url: '',
    python_bin: '',
    skip_migrate: false,
    target_args: '',
  })
}

function removeTarget(index) {
  form.value.targets.splice(index, 1)
}

async function loadPreflight() {
  loadingPreflight.value = true
  error.value = ''
  result.value = null
  try {
    const data = await deliveryApi.preflightDeployScript(props.teamId, props.server.id, {
      work_root: props.server.work_root,
      project_id: props.projectId || undefined,
    })
    preflight.value = data
    applySuggestionToForm()
  } catch (err) {
    error.value = err.message
  } finally {
    loadingPreflight.value = false
  }
}

async function submit() {
  busy.value = true
  error.value = ''
  try {
    const payload = {
      mode: form.value.mode,
      conflict_policy: form.value.conflict_policy,
      apply_suggestions: form.value.apply_suggestions,
      server_updates: serverUpdates.value,
      project_id: props.projectId || undefined,
      targets: form.value.mode === 'existing' ? [] : form.value.targets,
      custom_engine: form.value.mode === 'custom' ? form.value.custom_engine.trim() : '',
      existing_script: form.value.mode === 'existing' ? form.value.existing_script.trim() : '',
    }
    const data = await deliveryApi.uploadSkill(props.teamId, props.server.id, payload)
    result.value = data
    emit('updated', data)
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function rollbackLast() {
  if (!window.confirm('确定回滚到本次下发前的文件版本吗？平台会在服务器上恢复备份。')) return
  busy.value = true
  try {
    const data = await deliveryApi.uploadSkill(props.teamId, props.server.id, {
      action: 'rollback',
    })
    result.value = data
    emit('updated', data)
    toast.notify('已回滚到上一版下发文件')
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function copyCommand(text) {
  const ok = await copyText(text)
  toast.notify(ok ? '命令已复制' : '复制失败，请手动复制', { tone: ok ? 'success' : 'error' })
}

onMounted(loadPreflight)
</script>

<template>
  <div class="overlay overlay--modal" @click.self="emit('close')">
    <div class="modal deploy-modal" role="dialog" aria-modal="true">
      <div class="modal__head">
        <div>
          <div class="u-label">{{ server.name }} · 通用部署接入</div>
          <h2 class="modal__title">下发部署脚本</h2>
        </div>
        <button class="btn btn--sm btn--quiet" aria-label="关闭" @click="emit('close')">✕</button>
      </div>

      <p class="deploy-modal__lead">
        先只读探测服务器上的项目目录、虚拟环境解释器、服务名与已有脚本，再确认下发。平台引擎写入独立的
        <code class="u-mono">.collab/engine</code> 托管目录，绝不默认覆盖你已有的自定义入口。
      </p>

      <div v-if="loadingPreflight" class="deploy-modal__loading">正在执行只读预检（不改服务器文件）…</div>
      <p v-if="error" class="deploy-modal__error">{{ error }}</p>

      <!-- 下发结果与自校验 -->
      <template v-if="result">
        <div class="result-banner" :data-ok="result.ok !== false">
          <strong>{{ result.ok !== false ? '操作成功' : '已写入，但自校验未通过' }}</strong>
          <span v-if="result.rolled_back">已回滚自 {{ result.restored_from }}</span>
          <span v-else-if="result.preserved_entry">已按策略保留原有自定义入口，未覆盖其内容</span>
          <span v-else>入口脚本：<code class="u-mono">{{ result.script }}</code></span>
        </div>

        <div v-if="result.verification?.length" class="verify-list">
          <div
            v-for="item in result.verification"
            :key="item.name"
            class="verify-item"
            :data-ok="item.ok"
          >
            <div class="verify-item__head">
              <span class="u-mono">{{ item.name }}</span>
              <span :data-ok="item.ok">{{ item.ok ? '通过' : `未通过 (exit=${item.exit_code})` }}</span>
            </div>
            <pre v-if="item.tail && !item.ok" class="verify-item__log u-mono">{{ item.tail }}</pre>
          </div>
        </div>

        <div class="result-meta">
          <div>
            <span class="u-label">流水线脚本参数（engine_script）</span>
            <span class="u-mono">{{ result.script }}</span>
          </div>
          <div>
            <span class="u-label">建议阶段命令</span>
            <div class="cmd-line">
              <code class="u-mono">{{ result.command_template }}</code>
              <button class="btn btn--sm btn--quiet" @click="copyCommand(result.command_template)">复制</button>
            </div>
          </div>
          <div v-if="result.files?.length">
            <span class="u-label">本次写入文件（{{ result.files.length }} 个）</span>
            <ul class="file-lines">
              <li v-for="file in result.files" :key="file" class="u-mono">{{ file }}</li>
            </ul>
          </div>
          <div v-if="result.untouched?.length" class="safe-note">
            已保护未改动：{{ result.untouched.join('、') }}
          </div>
          <div v-if="result.skipped?.length" class="safe-note">
            按保留策略跳过：{{ result.skipped.join('、') }}
          </div>
        </div>

        <div class="modal__actions">
          <button
            v-if="result.backup_dir"
            class="btn btn--sm btn--danger"
            :disabled="busy"
            @click="rollbackLast"
          >
            回滚上一版
          </button>
          <span class="actions-spacer"></span>
          <button v-if="!result.rolled_back" class="btn" :disabled="busy" @click="loadPreflight">重新预检调整</button>
          <button class="btn btn--primary" @click="emit('close')">完成</button>
        </div>
      </template>

      <!-- 预检结果与配置 -->
      <template v-else-if="preflight">
        <section class="deploy-section">
          <div class="deploy-section__head">
            <h3>1. 只读探测结果</h3>
            <button class="btn btn--sm btn--quiet" :disabled="busy" @click="loadPreflight">重新探测</button>
          </div>
          <div class="fact-line u-mono">
            {{ preflight.facts.OS_NAME }} · Node {{ preflight.facts.NODE || 'none' }} · 登录 {{ preflight.facts.WHOAMI }}
          </div>
          <div v-if="!candidates.length" class="safe-note">
            未在 {{ preflight.work_root }} 同级目录发现 git 检出；可在下方手工填写目标目录。
          </div>
          <label
            v-for="cand in candidates"
            :key="cand.root"
            class="cand-card"
            :class="{ 'is-active': selectedRoot === cand.root }"
          >
            <input
              type="radio"
              :value="cand.root"
              :checked="selectedRoot === cand.root"
              @change="onRootChange(cand.root)"
            />
            <div class="cand-card__body">
              <div class="cand-card__top">
                <strong class="u-mono">{{ cand.root }}</strong>
                <span class="u-mono cand-branch">@{{ cand.branch }}</span>
                <span class="u-label">目标 {{ cand.target_name }}</span>
              </div>
              <div class="u-mono cand-detail">
                后端 {{ cand.backend_dir || '—' }} · 前端 {{ cand.frontend_dir || '—' }}
              </div>
              <div class="u-mono cand-detail">
                解释器 {{ cand.python_bin || '—' }}（{{ cand.python_version || '未知' }}）
              </div>
              <div class="cand-services">
                服务：{{ cand.services?.join('、') || '未从 systemd 单元匹配到' }}
                <span v-if="cand.dirty" class="dirty-tag">{{ cand.dirty }} 个未提交改动</span>
              </div>
            </div>
          </label>

          <div v-for="warning in dirtyWarnings" :key="warning" class="warn-line">⚠ {{ warning }}</div>
          <div v-for="item in conflicts" :key="item.path" class="warn-line">
            ⚠ {{ item.message }}（sha256 {{ item.sha256 }}）
          </div>
        </section>

        <section class="deploy-section">
          <div class="deploy-section__head">
            <h3>2. 选择下发方式与冲突策略</h3>
          </div>
          <div class="mode-grid">
            <label class="mode-card" :class="{ 'is-active': form.mode === 'builtin' }">
              <input v-model="form.mode" type="radio" value="builtin" @change="onModeChange" />
              <strong>平台内置引擎 + 目标配置</strong>
              <span>支持 --target 多站点、拓扑配置与能力标签；只传必需的 deploy.sh。</span>
            </label>
            <label class="mode-card" :class="{ 'is-active': form.mode === 'custom' }">
              <input v-model="form.mode" type="radio" value="custom" @change="onModeChange" />
              <strong>薄分发器转发到项目自带引擎</strong>
              <span>如 nky-deploy：标准 --target 自动翻译成目标配置里的引擎参数。</span>
            </label>
            <label class="mode-card" :class="{ 'is-active': form.mode === 'existing' }">
              <input v-model="form.mode" type="radio" value="existing" @change="onModeChange" />
              <strong>直接绑定服务器已有脚本</strong>
              <span>不写任何部署文件，直接把已有入口纳入检查报告与流水线引用。</span>
            </label>
          </div>

          <label v-if="form.mode === 'custom'" class="field deploy-field">
            <span class="field__label">项目自带引擎路径（绝对路径）</span>
            <input v-model="form.custom_engine" class="field__control u-mono" placeholder="/www/wwwroot/.codebuddy/skills/nky-deploy/scripts/deploy.sh" />
          </label>
          <label v-if="form.mode === 'existing'" class="field deploy-field">
            <span class="field__label">服务器上已有的入口脚本</span>
            <input v-model="form.existing_script" class="field__control u-mono" placeholder="/www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh" />
          </label>

          <div class="field deploy-field">
            <span class="field__label">遇到非平台托管的同名入口/目标配置时</span>
            <div class="policy-row">
              <label><input v-model="form.conflict_policy" type="radio" value="keep" /> 保留自定义入口（推荐，不覆盖）</label>
              <label v-if="form.mode !== 'existing'"><input v-model="form.conflict_policy" type="radio" value="backup" /> 备份后覆盖（可回滚）</label>
              <label v-if="form.mode !== 'existing'"><input v-model="form.conflict_policy" type="radio" value="overwrite" /> 确认覆盖（仍自动备份）</label>
            </div>
          </div>

          <label class="switch deploy-switch">
            <input v-model="form.apply_suggestions" type="checkbox" />
            <span>
              回填服务器配置：工作目录 {{ serverUpdates.work_root }}、默认分支
              {{ serverUpdates.repo_branch }}、服务 {{ serverUpdates.service_name || '—' }}
            </span>
          </label>
        </section>

        <section v-if="form.mode !== 'existing'" class="deploy-section">
          <div class="deploy-section__head">
            <h3>3. 部署目标清单（--target）</h3>
            <button class="btn btn--sm" @click="addTarget">＋ 添加目标</button>
          </div>
          <p class="deploy-section__hint">
            每个目标独立保存为 <code class="u-mono">targets/&lt;名称&gt;.conf</code>，老站跳过迁移、子路径前端基址、自定义引擎参数都在这里声明。
          </p>
          <div v-for="(target, index) in form.targets" :key="index" class="target-editor">
            <div class="target-editor__grid">
              <label class="field">
                <span class="field__label">目标名</span>
                <input v-model="target.name" class="field__control u-mono" placeholder="new / old" />
              </label>
              <label class="field">
                <span class="field__label">systemd 服务名</span>
                <input v-model="target.service" class="field__control u-mono" />
              </label>
              <label class="field target-editor__full">
                <span class="field__label">代码仓库根目录</span>
                <input v-model="target.root_dir" class="field__control u-mono" />
              </label>
              <label class="field">
                <span class="field__label">后端目录</span>
                <input v-model="target.backend_dir" class="field__control u-mono" />
              </label>
              <label class="field">
                <span class="field__label">前端目录</span>
                <input v-model="target.frontend_dir" class="field__control u-mono" />
              </label>
              <label class="field">
                <span class="field__label">Web 产物目录 <em>可留空</em></span>
                <input v-model="target.web_root" class="field__control u-mono" placeholder="默认同配置或全局值" />
              </label>
              <label class="field">
                <span class="field__label">Python 解释器</span>
                <input v-model="target.python_bin" class="field__control u-mono" placeholder="优先 .venv/bin/python" />
              </label>
              <label class="field">
                <span class="field__label">健康检查地址</span>
                <input v-model="target.health_url" class="field__control u-mono" placeholder="http://127.0.0.1:8000/api/" />
              </label>
              <label class="field">
                <span class="field__label">自定义引擎附加参数</span>
                <input v-model="target.target_args" class="field__control u-mono" placeholder="如 new（转发给 custom 引擎的位置参数）" />
              </label>
            </div>
            <div class="target-editor__foot">
              <label class="switch switch--sm">
                <input v-model="target.skip_migrate" type="checkbox" />
                <span>跳过数据库迁移（老站 --no-migrate）</span>
              </label>
              <button class="btn btn--sm btn--quiet btn--danger" @click="removeTarget(index)">移除目标</button>
            </div>
          </div>
        </section>

        <div class="modal__actions">
          <span class="actions-spacer"></span>
          <button class="btn" :disabled="busy" @click="emit('close')">取消</button>
          <button class="btn btn--primary" :disabled="!canSubmit" @click="submit">
            {{ busy ? '下发与自校验中…' : form.mode === 'existing' ? '绑定已有入口' : '确认下发并自校验' }}
          </button>
        </div>
      </template>

      <div v-else-if="!loadingPreflight" class="modal__actions">
        <span class="actions-spacer"></span>
        <button class="btn" @click="emit('close')">关闭</button>
        <button class="btn btn--primary" @click="loadPreflight">重试预检</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.deploy-modal { width: min(920px, 100%); max-height: 92vh; }
.deploy-modal__lead {
  margin: 0 0 var(--space-4);
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 21px;
}
.deploy-modal__lead code,
.deploy-section__hint code {
  padding: 0 4px;
  border-radius: var(--radius-xs);
  background: var(--bg-sunken);
  color: var(--accent-blue);
}
.deploy-modal__loading { padding: var(--space-6); text-align: center; color: var(--ink-3); }
.deploy-modal__error {
  padding: var(--space-3);
  border-left: 2px solid var(--signal-error);
  background: color-mix(in srgb, var(--signal-error) 8%, transparent);
  color: var(--signal-error);
  font-size: var(--fs-label);
}
.deploy-section { margin-bottom: var(--space-6); }
.deploy-section__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--space-3);
}
.deploy-section__head h3 { font-size: var(--fs-body); font-weight: 600; }
.deploy-section__hint { margin-bottom: var(--space-3); font-size: var(--fs-label); color: var(--ink-3); }
.fact-line { margin-bottom: var(--space-3); font-size: 11px; color: var(--ink-3); }
.cand-card {
  display: flex;
  gap: var(--space-3);
  padding: var(--space-3);
  margin-bottom: var(--space-2);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  cursor: pointer;
}
.cand-card.is-active {
  border-color: color-mix(in srgb, var(--accent) 50%, transparent);
  background: color-mix(in srgb, var(--accent) 6%, transparent);
}
.cand-card__body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.cand-card__top { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); font-size: var(--fs-label); }
.cand-branch { color: var(--accent-blue); }
.cand-detail { font-size: 11px; color: var(--ink-3); overflow-wrap: anywhere; }
.cand-services { font-size: 11px; color: var(--ink-2); }
.dirty-tag { margin-left: var(--space-2); color: var(--signal-warn); }
.warn-line {
  padding: var(--space-2) var(--space-3);
  margin-top: var(--space-2);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--signal-warn) 10%, transparent);
  color: var(--signal-warn);
  font-size: 11px;
  line-height: 18px;
}
.mode-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-3); }
.mode-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  cursor: pointer;
}
.mode-card input { align-self: flex-start; }
.mode-card strong { font-size: var(--fs-label); color: var(--ink); }
.mode-card span { font-size: 11px; line-height: 17px; color: var(--ink-3); }
.mode-card.is-active {
  border-color: color-mix(in srgb, var(--accent) 52%, transparent);
  background: color-mix(in srgb, var(--accent) 7%, transparent);
}
.deploy-field { margin-top: var(--space-3); }
.policy-row { display: flex; flex-wrap: wrap; gap: var(--space-4); font-size: var(--fs-label); color: var(--ink-2); }
.policy-row label { display: inline-flex; align-items: center; gap: 6px; }
.deploy-switch { margin-top: var(--space-3); font-size: var(--fs-label); color: var(--ink-2); }
.target-editor {
  padding: var(--space-3);
  margin-bottom: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
}
.target-editor__grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-3); }
.target-editor__full { grid-column: span 1; }
.target-editor__foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: var(--space-3);
}
.result-banner {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--space-3) var(--space-4);
  margin-bottom: var(--space-4);
  border: 1px solid color-mix(in srgb, var(--accent) 44%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--accent) 7%, transparent);
  font-size: var(--fs-label);
}
.result-banner[data-ok="false"] { border-color: var(--signal-warn); color: var(--signal-warn); }
.verify-list { display: flex; flex-direction: column; gap: var(--space-2); margin-bottom: var(--space-4); }
.verify-item { padding: var(--space-2) var(--space-3); border: 1px solid var(--line-hair); border-radius: var(--radius-sm); }
.verify-item__head { display: flex; justify-content: space-between; font-size: var(--fs-label); }
.verify-item__head span:last-child { color: var(--signal-error); }
.verify-item[data-ok="true"] .verify-item__head span:last-child { color: var(--accent); }
.verify-item__log { margin-top: var(--space-2); font-size: 11px; white-space: pre-wrap; color: var(--ink-2); }
.result-meta { display: flex; flex-direction: column; gap: var(--space-3); }
.result-meta > div { display: flex; flex-direction: column; gap: 4px; }
.cmd-line {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--bg-void);
  color: var(--accent);
  font-size: 12px;
}
.file-lines { font-size: 11px; color: var(--accent-blue); padding-left: 18px; }
.safe-note { font-size: 11px; color: var(--ink-3); }
.modal__actions { display: flex; align-items: center; gap: var(--space-2); }
.actions-spacer { flex: 1; }
@media (max-width: 800px) {
  .mode-grid, .target-editor__grid { grid-template-columns: 1fr; }
}
</style>
