<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { agentApi } from '../api/agent'
import { useToastStore } from '../stores/toast'

const route = useRoute()
const router = useRouter()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const agentId = computed(() => Number(route.params.agentId) || 0)
const isNew = computed(() => !agentId.value)

const STATUS_LABELS = { draft: '草稿', published: '已发布', archived: '已归档' }
const KIND_OPTIONS = [
  { value: 'code_review', label: '代码评审' },
  { value: 'pr_assistant', label: 'PR 说明生成' },
  { value: 'general', label: '通用问答' },
]
const PROVIDER_OPTIONS = [
  { value: 'deepseek', label: 'DeepSeek' },
  { value: 'openai_compat', label: 'OpenAI 兼容接口' },
  { value: 'hunyuan', label: '腾讯混元' },
  { value: 'fixture', label: '本地桩（仅联调）' },
]

const form = reactive({
  name: '',
  slug: '',
  description: '',
  tagsText: '',
  business: '',
  prompt: '',
  kind: 'code_review',
  provider: 'deepseek',
  model: '',
  base_url: '',
  api_key: '',
  temperature: 0.2,
  timeout: 300,
  authorizable: true,
  is_default: false,
  note: '',
})

const status = ref('draft')
const saved = ref(false)
const busy = ref(false)
const loading = ref(false)
const presets = ref({})
const envKeyAvailable = ref(false)

const modelOptions = computed(() => {
  const list = presets.value[form.provider]?.models || []
  if (form.model && !list.includes(form.model)) return [form.model, ...list]
  return list
})
const presetNote = computed(() => presets.value[form.provider]?.note || '')
const keyPlaceholder = computed(() => {
  if (saved.value) {
    return envKeyAvailable.value
      ? '已保存；留空表示不改动（将使用环境变量 AI_API_KEY）'
      : '已保存，留空表示不改动'
  }
  return envKeyAvailable.value
    ? '可留空，直接使用环境变量 AI_API_KEY'
    : '填写模型的 API Key'
})

function onProviderChange() {
  const preset = presets.value[form.provider]
  if (!preset) return
  form.base_url = preset.base_url || ''
  form.model = (preset.models || [])[0] || ''
}

async function loadMeta() {
  try {
    const data = await agentApi.list(teamId.value)
    presets.value = data.presets || {}
    envKeyAvailable.value = !!data.env_key_available
  } catch (err) {
    presets.value = {}
  }
}

const previewInput = ref('')
const previewBusy = ref(false)
const messages = ref([])

function fillForm(row) {
  form.name = row.name || ''
  form.slug = row.slug || ''
  form.description = row.description || ''
  form.tagsText = (row.tags || []).join('，')
  form.business = row.business || ''
  form.prompt = row.prompt || ''
  form.kind = row.kind || 'code_review'
  form.provider = row.provider || 'deepseek'
  form.model = row.model || ''
  form.base_url = row.base_url || ''
  form.api_key = ''
  form.temperature = row.params?.temperature ?? 0.2
  form.timeout = row.params?.timeout ?? 300
  form.authorizable = row.authorizable !== false
  form.is_default = !!row.is_default
  form.note = row.note || ''
  status.value = row.status || 'draft'
}

async function loadAgent() {
  if (isNew.value) {
    // 新建时用默认厂商的预设值预填，避免手输地址与模型
    const preset = presets.value[form.provider]
    if (preset) {
      form.base_url = preset.base_url || ''
      form.model = (preset.models || [])[0] || ''
    }
    return
  }
  loading.value = true
  try {
    const row = await agentApi.detail(teamId.value, agentId.value)
    fillForm(row)
    saved.value = true
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
    router.push({ name: 'agents', params: { teamId: teamId.value } })
  } finally {
    loading.value = false
  }
}

function payload() {
  const tags = form.tagsText
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .slice(0, 5)
  const data = {
    name: form.name.trim(),
    slug: form.slug.trim().toLowerCase(),
    description: form.description.trim(),
    tags,
    business: form.business.trim(),
    prompt: form.prompt,
    kind: form.kind,
    provider: form.provider,
    model: form.model.trim(),
    base_url: form.base_url.trim(),
    params: { temperature: Number(form.temperature), timeout: Number(form.timeout) },
    authorizable: form.authorizable,
    is_default: form.is_default,
    note: form.note.trim(),
  }
  if (form.api_key) data.api_key = form.api_key
  return data
}

async function save() {
  if (busy.value) return
  if (!form.name.trim() || !form.slug.trim()) {
    toast.notify('名称与英文名必填', { tone: 'error' })
    return
  }
  busy.value = true
  try {
    if (isNew.value) {
      const row = await agentApi.create(teamId.value, payload())
      saved.value = true
      form.api_key = ''
      toast.notify('智能体已创建（草稿）', { tone: 'success' })
      await router.replace({
        name: 'agent-edit',
        params: { teamId: teamId.value, agentId: row.id },
      })
      fillForm(row)
    } else {
      const row = await agentApi.update(teamId.value, agentId.value, payload())
      form.api_key = ''
      fillForm(row)
      toast.notify('已保存', { tone: 'success' })
    }
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function publish() {
  if (isNew.value || busy.value) return
  busy.value = true
  try {
    const row = await agentApi.publish(teamId.value, agentId.value, 'publish')
    status.value = row.status
    toast.notify('已发布，可在使用方选择器中看到', { tone: 'success' })
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function sendPreview() {
  if (isNew.value) {
    toast.notify('先保存一次再预览调试', { tone: 'error' })
    return
  }
  const text = previewInput.value.trim() || '你好'
  previewBusy.value = true
  messages.value.push({ role: 'user', text })
  previewInput.value = ''
  try {
    const data = await agentApi.preview(teamId.value, agentId.value, text)
    messages.value.push({
      role: 'assistant',
      text: data.reply || '（模型没有返回内容）',
      meta: `${data.model} · ${data.latency_ms}ms`,
    })
  } catch (err) {
    messages.value.push({ role: 'assistant', text: `调用失败：${err.message}` })
  } finally {
    previewBusy.value = false
  }
}

function backToList() {
  router.push({ name: 'agents', params: { teamId: teamId.value } })
}

onMounted(async () => {
  await loadMeta()
  await loadAgent()
})
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">
          <router-link :to="{ name: 'agents', params: { teamId } }">智能体平台</router-link>
          / {{ isNew ? '新建智能体' : form.name || '配置智能体' }}
        </nav>
        <h1 class="display">{{ isNew ? '新建智能体' : form.name || '配置智能体' }}</h1>
        <p class="u-muted page__lead">
          左边写 Prompt（角色与要求），中间选模型与场景，右边直接调试。保存后可以发布。
        </p>
      </div>
      <div class="page__head-right">
        <span class="chip" :data-status="status">{{ STATUS_LABELS[status] || status }}</span>
        <button class="btn btn--quiet btn--sm" @click="backToList">返回列表</button>
        <button class="btn btn--sm" :disabled="busy || loading" @click="save">
          {{ busy ? '保存中…' : '保存' }}
        </button>
        <button
          class="btn btn--primary btn--sm"
          :disabled="busy || isNew || status === 'published'"
          @click="publish"
        >
          发布
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="editor">
      <section class="pane">
        <div class="pane__head">
          <h2 class="card__title">指令 Prompt</h2>
          <span class="u-label">{{ form.prompt.length }} 字</span>
        </div>
        <textarea
          v-model="form.prompt"
          class="prompt-input"
          placeholder="例如：你是资深代码评审员，重点检查越权、空数据分支与重复实现；只对改动行提意见，不确定时说明缺什么信息。"
        ></textarea>
        <p class="field__hint">
          这段设定会拼进系统提示词。硬规则（只评改动行、三态结论、禁写清单）在后端强制执行，改了 Prompt 也绕不过去。
        </p>
      </section>

      <section class="pane">
        <div class="pane__head">
          <h2 class="card__title">关联配置</h2>
        </div>

        <div class="block">
          <div class="block__label">基本信息</div>
          <label class="field">
            <span class="field__label">名称</span>
            <input v-model="form.name" class="underline-input" placeholder="如：审计日志评审员" />
          </label>
          <label class="field">
            <span class="field__label">英文名</span>
            <input
              v-model="form.slug"
              class="underline-input"
              placeholder="如 review-bot（小写字母开头，3~16 位）"
            />
          </label>
          <label class="field">
            <span class="field__label">接入场景</span>
            <select v-model="form.kind" class="underline-select">
              <option v-for="item in KIND_OPTIONS" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </label>
          <label class="field">
            <span class="field__label">标签</span>
            <input v-model="form.tagsText" class="underline-input" placeholder="逗号分隔，最多 5 个" />
          </label>
          <label class="field">
            <span class="field__label">描述</span>
            <textarea
              v-model="form.description"
              class="textarea"
              rows="2"
              placeholder="这个智能体负责什么、适合什么场景"
            ></textarea>
          </label>
          <label class="check">
            <input v-model="form.authorizable" type="checkbox" /> 可授权给其他成员使用
          </label>
        </div>

        <div class="block">
          <div class="block__label">模型设置</div>
          <label class="field">
            <span class="field__label">服务商</span>
            <select
              v-model="form.provider"
              class="underline-select"
              @change="onProviderChange"
            >
              <option v-for="item in PROVIDER_OPTIONS" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </label>
          <label class="field">
            <span class="field__label">模型</span>
            <select v-if="modelOptions.length" v-model="form.model" class="underline-select">
              <option v-for="item in modelOptions" :key="item" :value="item">
                {{ item }}
              </option>
            </select>
            <input v-else v-model="form.model" class="underline-input" placeholder="如 deepseek-chat" />
          </label>
          <label class="field">
            <span class="field__label">接口地址</span>
            <input
              v-model="form.base_url"
              class="underline-input"
              placeholder="选择服务商后自动填好，一般不用改"
            />
          </label>
          <label class="field">
            <span class="field__label">API Key</span>
            <input
              v-model="form.api_key"
              class="underline-input"
              type="password"
              autocomplete="new-password"
              :placeholder="keyPlaceholder"
            />
          </label>
          <p v-if="envKeyAvailable || presetNote" class="field__hint">
            <template v-if="envKeyAvailable">环境变量里已配置 AI_API_KEY，智能体可以不填 Key。</template>
            <template v-if="presetNote">{{ presetNote }}</template>
          </p>
          <div class="row">
            <label class="field field--half">
              <span class="field__label">温度</span>
              <input v-model.number="form.temperature" class="underline-input" type="number" step="0.1" min="0" max="1" />
            </label>
            <label class="field field--half">
              <span class="field__label">超时（秒）</span>
              <input v-model.number="form.timeout" class="underline-input" type="number" min="10" max="600" />
            </label>
          </div>
          <label class="check">
            <input v-model="form.is_default" type="checkbox" /> 设为该场景的默认智能体
          </label>
        </div>
      </section>

      <section class="pane pane--preview">
        <div class="pane__head">
          <h2 class="card__title">预览调试</h2>
          <span class="u-label">{{ form.model || '未选模型' }}</span>
        </div>
        <div class="chat">
          <div v-if="!messages.length" class="chat__empty u-muted">
            保存后在这里提问，能看到这个智能体实际怎么回答。
          </div>
          <div v-for="(item, index) in messages" :key="index" class="chat__row" :data-role="item.role">
            <div class="chat__bubble">{{ item.text }}</div>
            <div v-if="item.meta" class="u-label u-mono chat__meta">{{ item.meta }}</div>
          </div>
        </div>
        <div class="chat__input">
          <input
            v-model="previewInput"
            class="underline-input"
            placeholder="输入消息，回车发送"
            @keyup.enter="sendPreview"
          />
          <button class="btn btn--sm" :disabled="previewBusy" @click="sendPreview">
            {{ previewBusy ? '发送中…' : '发送' }}
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-12) var(--margin) var(--space-16);
}
.page__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-8);
}
.page__crumb { margin-bottom: var(--space-4); }
.page__lead { margin-top: var(--space-2); max-width: 760px; }
.page__head-right { display: flex; align-items: center; gap: var(--space-2); }
.page__rule { height: 2px; background: var(--line-base); margin-bottom: var(--space-6); }

.editor {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr) minmax(0, 0.95fr);
  gap: var(--space-4);
  align-items: start;
}
.pane {
  border: 1px solid var(--line-base);
  background: var(--surface);
  padding: var(--space-4);
  min-height: 520px;
}
.pane__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  margin-bottom: var(--space-3);
  padding-bottom: var(--space-2);
  border-bottom: 1px solid var(--line-hair);
}
.prompt-input {
  width: 100%;
  min-height: 380px;
  resize: vertical;
  border: 1px solid var(--line-hair);
  padding: var(--space-3);
  font: inherit;
  font-size: var(--fs-label);
  line-height: 1.8;
  background: transparent;
}
.block { padding: var(--space-3) 0; border-bottom: 1px solid var(--line-hair); }
.block:last-child { border-bottom: 0; }
.block__label {
  font-size: 10px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--ink-3);
  margin-bottom: var(--space-2);
}
.field { display: block; margin-bottom: var(--space-3); }
.field--half { flex: 1; }
.row { display: flex; gap: var(--space-3); }
.check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-label);
  color: var(--ink-2);
  margin-top: var(--space-1);
}
.textarea {
  width: 100%;
  border: 1px solid var(--line-hair);
  padding: var(--space-2);
  font: inherit;
  font-size: var(--fs-label);
  line-height: 1.7;
  background: transparent;
  resize: vertical;
}
.chat {
  height: 380px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-2);
  border: 1px solid var(--line-hair);
}
.chat__empty { margin: auto; text-align: center; font-size: var(--fs-label); }
.chat__row { display: flex; flex-direction: column; gap: 2px; }
.chat__row[data-role='user'] { align-items: flex-end; }
.chat__bubble {
  max-width: 92%;
  padding: var(--space-2) var(--space-3);
  background: var(--surface-2, var(--line-hair));
  font-size: var(--fs-label);
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.chat__row[data-role='user'] .chat__bubble { background: var(--accent-soft, var(--line-hair)); }
.chat__meta { font-size: 10px; color: var(--ink-3); }
.chat__input { display: flex; gap: var(--space-2); margin-top: var(--space-3); }
.chip {
  padding: 1px 6px;
  border: 1px solid var(--line-hair);
  font-size: 10px;
  color: var(--ink-2);
}
.chip[data-status='published'] { border-color: var(--status-released); color: var(--status-released); }
.chip[data-status='draft'] { border-style: dashed; }

@media (max-width: 1200px) {
  .editor { grid-template-columns: 1fr; }
  .pane { min-height: 0; }
}
</style>
