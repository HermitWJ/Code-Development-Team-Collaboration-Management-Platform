<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { agentApi } from '../api/agent'
import ComboBox from '../components/ComboBox.vue'
import { useToastStore } from '../stores/toast'

const route = useRoute()
const router = useRouter()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const agentId = computed(() => Number(route.params.agentId) || 0)
const isNew = computed(() => !agentId.value)

const STATUS_LABELS = { draft: '草稿', published: '已发布', archived: '已归档' }
// 接口不可用时的兜底建议；正常以后端返回的 scenes / providers 为准
const FALLBACK_SCENES = [
  { value: 'code_review', label: '代码评审', summary: '' },
  { value: 'pr_assistant', label: 'PR 说明生成', summary: '' },
  { value: 'general', label: '通用问答', summary: '' },
]
const FALLBACK_PROVIDERS = [
  { value: 'deepseek', label: 'DeepSeek' },
  { value: 'openai_compat', label: 'OpenAI 兼容接口' },
  { value: 'hunyuan', label: '腾讯混元' },
]

const TABS = [
  { key: 'config', label: '角色与模型' },
  { key: 'runtime', label: '工具与运行' },
  { key: 'metrics', label: '效果度量' },
]
const tab = ref('config')
const meta = reactive({
  tools: [],
  toolPacks: [],
  providers: [],
  scenes: [],
  runtimes: [],
  toolModes: [],
  contracts: [],
  mcpEndpoint: '',
})
const activeVersion = ref(null)
const runtimeForm = reactive({
  runtime: 'embedded',
  platformEndpoint: '',
  platformToken: '',
  toolMode: 'auto',
  toolAllow: [],
  maxCalls: 8,
  maxSteps: 12,
  timeout: 600,
  tokenBudget: 60000,
})
const metrics = ref(null)
const metricDays = ref(7)
const metricsBusy = ref(false)
const dailyExpanded = ref(false)
const baseline = ref('')
const remoteDirty = ref(false)
const publishOpen = ref(false)
const publishBusy = ref(false)
const publishForm = reactive({
  bump: 'minor',
  version: '1.0',
  note: '',
})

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
const defaultInstructions = ref('')
// 模块化配置：能力模块与团队提示词模板在保存时按 id 引用
const availableModules = ref([])
const promptTemplates = ref([])
const moduleIds = ref([])
const templatePick = ref('')

const moduleToolNames = computed(() => {
  const names = new Set()
  for (const module of availableModules.value) {
    if (!moduleIds.value.includes(module.id)) continue
    for (const name of module.tools || []) names.add(name)
  }
  return names
})
const selectedModules = computed(() =>
  availableModules.value.filter((module) => moduleIds.value.includes(module.id))
)
const authorizedCount = computed(() => {
  const names = new Set([
    ...(runtimeForm.toolMode === 'none' ? [] : runtimeForm.toolAllow),
    ...moduleToolNames.value,
  ])
  return names.size
})

const modelOptions = computed(() => {
  const list = presets.value[form.provider]?.models || []
  if (form.model && !list.includes(form.model)) return [form.model, ...list]
  return list
})
const presetNote = computed(() => presets.value[form.provider]?.note || '')
const runtimeLabel = computed(
  () =>
    meta.runtimes.find((item) => item.value === runtimeForm.runtime)?.label ||
    runtimeForm.runtime
)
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

// 场景 / 服务商：建议项只负责带出默认，最终以用户输入为准
const sceneOptions = computed(() => {
  const rows = meta.scenes.length ? meta.scenes : FALLBACK_SCENES
  const list = rows.map((item) => ({
    value: item.value,
    label: item.label,
    hint: item.summary || '',
  }))
  if (form.kind && !list.some((item) => item.value === form.kind)) {
    list.unshift({ value: form.kind, label: form.kind, hint: '自定义场景' })
  }
  return list
})
const providerOptions = computed(() => {
  const rows = meta.providers.length ? meta.providers : FALLBACK_PROVIDERS
  const list = rows.map((item) => ({
    value: item.value,
    label: item.label,
    hint: presets.value[item.value]?.base_url || '',
  }))
  if (form.provider && !list.some((item) => item.value === form.provider)) {
    list.unshift({ value: form.provider, label: form.provider, hint: '自定义服务商' })
  }
  return list
})
const sceneHint = computed(() => {
  const hit = meta.scenes.find((item) => item.value === form.kind)
  if (hit?.summary) return hit.summary
  if (form.kind) return '自定义场景：名称会原样保存，供团队内识别。'
  return '可从建议中选择，也可以直接输入团队自己的场景名。'
})
const sceneTemplate = computed(() => {
  const hit = meta.scenes.find((item) => item.value === form.kind)
  if (hit?.prompt_template) return hit.prompt_template
  if (form.kind === 'code_review') return defaultInstructions.value
  return ''
})

function onProviderChange({ value, previous }) {
  const preset = presets.value[value]
  if (!preset) return
  const prev = presets.value[previous]
  const knownUrls = new Set(
    Object.values(presets.value)
      .map((item) => (item.base_url || '').replace(/\/$/, ''))
      .filter(Boolean)
  )
  const url = form.base_url.trim().replace(/\/$/, '')
  if (!url || url === (prev?.base_url || '').replace(/\/$/, '') || knownUrls.has(url)) {
    form.base_url = preset.base_url || ''
  }
  const knownModels = new Set(
    Object.values(presets.value).flatMap((item) => item.models || [])
  )
  const model = form.model.trim()
  if (!model || knownModels.has(model)) {
    form.model = (preset.models || [])[0] || ''
  }
}

function onSceneChange() {
  initPacks()
}

async function loadMeta() {
  try {
    const data = await agentApi.list(teamId.value)
    presets.value = data.presets || {}
    envKeyAvailable.value = !!data.env_key_available
    meta.tools = data.tools || []
    meta.toolPacks = data.tool_packs || []
    meta.providers = data.providers || []
    meta.scenes = data.scenes || []
    meta.runtimes = data.runtimes || []
    meta.toolModes = data.tool_modes || []
    meta.contracts = data.contracts || []
    meta.mcpEndpoint = data.mcp_endpoint || ''
    defaultInstructions.value = data.default_instructions || ''
    initPacks()
  } catch (err) {
    presets.value = {}
    initPacks()
  }
  await loadConfigAssets()
}

// 团队沉淀的配置资产：能力模块与提示词模板；加载失败不阻断智能体编辑
async function loadConfigAssets() {
  const [modules, templates] = await Promise.allSettled([
    agentApi.modules.list(teamId.value, { enabled: '1' }),
    agentApi.promptTemplates.list(teamId.value),
  ])
  availableModules.value =
    modules.status === 'fulfilled' ? modules.value.results || [] : []
  promptTemplates.value =
    templates.status === 'fulfilled' ? templates.value.results || [] : []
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
  // 系统提示词以规格为准；旧数据回落到 prompt（可能是补充要求）
  form.prompt = row.spec?.instructions || row.prompt || ''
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
  activeVersion.value = row.active_version || null
  const spec = row.spec || {}
  runtimeForm.runtime = row.runtime || 'embedded'
  runtimeForm.platformEndpoint = row.platform_endpoint || ''
  runtimeForm.platformToken = ''
  const tools = spec.tools || {}
  runtimeForm.toolMode = tools.mode || 'auto'
  runtimeForm.toolAllow = Array.isArray(tools.allow)
    ? [...tools.allow]
    : meta.tools.map((item) => item.name)
  runtimeForm.maxCalls = tools.max_calls ?? 8
  const limits = spec.limits || {}
  runtimeForm.maxSteps = limits.max_steps ?? 12
  runtimeForm.timeout = limits.timeout_seconds ?? 300
  runtimeForm.tokenBudget = limits.token_budget ?? 60000
  // 能力模块：以 spec.modules 的 id 回显；旧数据没有 modules 时为空
  moduleIds.value = (spec.modules || [])
    .map((item) => Number(item.id) || 0)
    .filter(Boolean)
  templatePick.value = ''
  remoteDirty.value = row.has_unpublished_changes !== false
  initPacks()
  markClean()
}

function insertTemplate() {
  const template = sceneTemplate.value
  if (!template) {
    toast.notify('该场景暂无推荐模板，可直接输入自己的提示词', { tone: 'error' })
    return
  }
  const label = meta.scenes.find((item) => item.value === form.kind)?.label || form.kind
  if (
    form.prompt.trim() &&
    !window.confirm(`将用「${label}」模板覆盖当前系统提示词，继续？`)
  ) {
    return
  }
  form.prompt = template
}

function clearPrompt() {
  if (form.prompt.trim() && !window.confirm('确定清空系统提示词吗？')) return
  form.prompt = ''
}

// 从团队模板库插入：模板是完整的系统提示词，插入即替换
function applyLibraryTemplate() {
  const id = Number(templatePick.value) || 0
  if (!id) return
  const row = promptTemplates.value.find((item) => item.id === id)
  if (!row) return
  if (
    form.prompt.trim() &&
    !window.confirm(`将用「${row.name}」覆盖当前系统提示词，继续？`)
  ) {
    templatePick.value = ''
    return
  }
  form.prompt = row.content || ''
  templatePick.value = ''
  toast.notify(`已套用模板「${row.name}」`, { tone: 'success' })
}

// 能力模块：只记引用 id，保存时由后端把工具与模块提示词并入规格
function isModuleSelected(id) {
  return moduleIds.value.includes(id)
}

function toggleModule(module) {
  if (isModuleSelected(module.id)) {
    moduleIds.value = moduleIds.value.filter((item) => item !== module.id)
  } else {
    moduleIds.value = [...moduleIds.value, module.id]
  }
}


function snapshot() {
  return JSON.stringify(payload())
}

function markClean() {
  baseline.value = snapshot()
}

const localDirty = computed(
  () => !isNew.value && !!baseline.value && snapshot() !== baseline.value
)
// 已保存但尚未发布的草稿也算「有变更」，保存后仍能继续发布新版本
const isDirty = computed(() => localDirty.value || remoteDirty.value)

async function loadAgent() {
  if (isNew.value) {
    // 新建只带出服务商建议值；系统提示词保持为空，由使用者自己写，
    // 避免把某个智能体的提示词当成所有新智能体的默认值。
    const preset = presets.value[form.provider]
    if (preset) {
      form.base_url = preset.base_url || ''
      form.model = (preset.models || [])[0] || ''
    }
    initPacks()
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
    runtime: runtimeForm.runtime,
    platform_endpoint: runtimeForm.platformEndpoint.trim(),
    module_ids: [...moduleIds.value],
    spec: {
      scene: form.kind,
      instructions: form.prompt,
      model: {
        provider: form.provider,
        base_url: form.base_url.trim(),
        model: form.model.trim(),
        temperature: Number(form.temperature),
      },
      tools: {
        mode: runtimeForm.toolMode,
        allow: runtimeForm.toolMode === 'none' ? [] : [...runtimeForm.toolAllow],
        max_calls: Number(runtimeForm.maxCalls),
      },
      limits: {
        max_steps: Number(runtimeForm.maxSteps),
        timeout_seconds: Number(runtimeForm.timeout),
        token_budget: Number(runtimeForm.tokenBudget),
      },
      output: { contract: 'review_v1', strict_json: true },
    },
  }
  if (form.api_key) data.api_key = form.api_key
  if (runtimeForm.platformToken) {
    data.platform_token = runtimeForm.platformToken
  }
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
      runtimeForm.platformToken = ''
      toast.notify('智能体已创建（草稿）', { tone: 'success' })
      await router.replace({
        name: 'agent-edit',
        params: { teamId: teamId.value, agentId: row.id },
      })
      fillForm(row)
    } else {
      const row = await agentApi.update(teamId.value, agentId.value, payload())
      form.api_key = ''
      runtimeForm.platformToken = ''
      fillForm(row)
      toast.notify('已保存', { tone: 'success' })
    }
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

function versionLabel(version) {
  if (!version) return ''
  if (version.label) return version.label
  // 兼容旧接口：只有内部序号时按 1.0 / 1.1 / 1.2 展示
  const seq = Number(version.version)
  if (Number.isInteger(seq) && seq >= 1) return `1.${seq - 1}`
  return '1.0'
}

function currentVersionParts() {
  const current = activeVersion.value
  if (!current) return null
  let major = Number(current.major)
  let minor = Number(current.minor)
  if (!Number.isInteger(major) || !Number.isInteger(minor)) {
    const match = /^(\d+)\.(\d+)$/.exec(String(current.label || ''))
    if (match) {
      major = Number(match[1])
      minor = Number(match[2])
    }
  }
  if (!Number.isInteger(major) || !Number.isInteger(minor)) {
    const seq = Number(current.version)
    if (Number.isInteger(seq) && seq >= 1) {
      major = 1
      minor = seq - 1
    }
  }
  if (!Number.isInteger(major) || !Number.isInteger(minor)) return null
  return { major, minor }
}

function suggestVersion(kind) {
  const parts = currentVersionParts()
  // 没有历史版本、或历史版本是 0.x：以 1.0 为基线递增
  const base = parts && parts.major >= 1 ? parts : { major: 1, minor: 0 }
  if (kind === 'major') return `${base.major + 1}.0`
  return `${base.major}.${base.minor + 1}`
}

const hasVersionBase = computed(() => {
  if (!activeVersion.value) return false
  const parts = currentVersionParts()
  return !!parts && parts.major >= 1
})

function openPublish() {
  if (isNew.value || busy.value) return
  if (hasVersionBase.value) {
    publishForm.bump = 'minor'
    publishForm.version = suggestVersion('minor')
  } else {
    // 首次发布默认 1.0；点大/小版本再按 1.0 为基线递增
    publishForm.bump = ''
    publishForm.version = '1.0'
  }
  publishForm.note = ''
  publishOpen.value = true
}

function applyBump(kind) {
  publishForm.bump = kind
  publishForm.version = suggestVersion(kind)
}

function closePublish() {
  if (!publishBusy.value) publishOpen.value = false
}

async function confirmPublish() {
  if (publishBusy.value) return
  const match = /^(\d+)\.(\d+)$/.exec(String(publishForm.version).trim())
  if (!match) {
    toast.notify('版本号格式应为 1.0 / 1.1 / 2.0', { tone: 'error' })
    return
  }
  publishBusy.value = true
  try {
    // 先把当前编辑保存成草稿，再按这份内容发布，避免发布的是旧内容
    await agentApi.update(teamId.value, agentId.value, payload())
    await agentApi.publish(teamId.value, agentId.value, 'publish', {
      bump: publishForm.bump,
      major: Number(match[1]),
      minor: Number(match[2]),
      note: publishForm.note.trim(),
    })
    const fresh = await agentApi.detail(teamId.value, agentId.value)
    fillForm(fresh)
    status.value = fresh.status
    publishOpen.value = false
    toast.notify(
      `已发布 v${fresh.active_version?.label || publishForm.version}`,
      { tone: 'success' }
    )
    if (tab.value === 'metrics') await loadMetrics()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    publishBusy.value = false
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

function switchTab(key) {
  tab.value = key
  if (key === 'metrics' && !isNew.value) loadMetrics()
}

function toggleTool(name) {
  const index = runtimeForm.toolAllow.indexOf(name)
  if (index >= 0) runtimeForm.toolAllow.splice(index, 1)
  else runtimeForm.toolAllow.push(name)
}

// 工具按能力包分组：默认全部收起为未勾选，包内支持一键全选 / 取消全选
const toolPacks = computed(() => {
  if (meta.toolPacks.length) return meta.toolPacks
  if (!meta.tools.length) return []
  return [
    {
      key: 'all',
      label: '可用工具',
      summary: '',
      scenes: [],
      tools: meta.tools,
      tool_count: meta.tools.length,
    },
  ]
})
const openPacks = ref({})

function initPacks() {
  const next = {}
  let opened = false
  for (const pack of toolPacks.value) {
    next[pack.key] = packAdapted(pack) && !opened
    if (next[pack.key]) opened = true
  }
  openPacks.value = next
}

function isPackOpen(key) {
  return !!openPacks.value[key]
}

function togglePackOpen(key) {
  openPacks.value = { ...openPacks.value, [key]: !openPacks.value[key] }
}

function setAllPacks(open) {
  const next = {}
  for (const pack of toolPacks.value) next[pack.key] = open
  openPacks.value = next
}

function packNames(pack) {
  return (pack.tools || []).map((item) => item.name)
}

function toolEnabled(name) {
  return runtimeForm.toolAllow.includes(name) || moduleToolNames.value.has(name)
}

function packSelectedCount(pack) {
  return packNames(pack).filter((name) => toolEnabled(name)).length
}

function packAllSelected(pack) {
  const names = packNames(pack)
  return names.length > 0 && names.every((name) => toolEnabled(name))
}

function packPartial(pack) {
  const count = packSelectedCount(pack)
  return count > 0 && count < packNames(pack).length
}

function togglePack(pack) {
  if (runtimeForm.toolMode === 'none') return
  const names = packNames(pack)
  const selected = new Set(runtimeForm.toolAllow)
  if (names.every((name) => selected.has(name))) {
    names.forEach((name) => selected.delete(name))
  } else {
    names.forEach((name) => selected.add(name))
  }
  runtimeForm.toolAllow = [...selected]
}

function packSceneLabel(pack) {
  if (!pack.scenes?.length) return '全部场景'
  return pack.scenes
    .map((value) => meta.scenes.find((item) => item.value === value)?.label || value)
    .join(' / ')
}

function packAdapted(pack) {
  if (!pack.scenes?.length && !pack.keywords?.length) return true
  if (pack.scenes?.includes(form.kind)) return true
  const scene = (form.kind || '').toLowerCase()
  return (pack.keywords || []).some((word) =>
    scene.includes(String(word).toLowerCase())
  )
}

async function loadMetrics() {
  if (isNew.value) return
  metricsBusy.value = true
  try {
    metrics.value = await agentApi.metrics(teamId.value, agentId.value, metricDays.value)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    metricsBusy.value = false
  }
}

async function changeMetricDays(days) {
  metricDays.value = days
  dailyExpanded.value = false
  await loadMetrics()
}

const totals = computed(() => metrics.value?.totals || {})
const human = computed(() => metrics.value?.human || {})
const dailyMax = computed(() => {
  const rows = metrics.value?.daily || []
  return Math.max(1, ...rows.map((row) => row.runs || 0))
})
const visibleDaily = computed(() => {
  const rows = metrics.value?.daily || []
  if (dailyExpanded.value || rows.length <= 7) return rows
  return rows.slice(-7)
})
const dailyFoldable = computed(
  () => (metrics.value?.daily || []).length > 7
)

function fmtNum(value) {
  const num = Number(value || 0)
  if (num >= 1000000) return `${(num / 1000000).toFixed(1)}M`
  if (num >= 1000) return `${(num / 1000).toFixed(1)}k`
  return String(num)
}

function fmtMs(value) {
  const num = Number(value || 0)
  if (!num) return '—'
  return num >= 1000 ? `${(num / 1000).toFixed(1)}s` : `${num}ms`
}

const VERDICT_LABELS = {
  issues_found: '发现问题',
  clean: '未发现问题',
  insufficient_info: '无法判断',
}

function fmtTime(value) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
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
          :disabled="busy || isNew || (status === 'published' && !isDirty)"
          :title="
            status === 'published' && !isDirty
              ? '内容没有变化，修改后才可发布新版本'
              : '发布前可指定大版本或小版本号'
          "
          @click="openPublish"
        >
          {{ status === 'published' ? '发布新版本' : '发布' }}
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="tabs">
      <button
        v-for="item in TABS"
        :key="item.key"
        class="tab"
        :class="{ 'is-active': tab === item.key }"
        @click="switchTab(item.key)"
      >
        {{ item.label }}
      </button>
      <div class="tabs__gap"></div>
      <span v-if="activeVersion" class="u-label u-mono">
        运行版本 v{{ versionLabel(activeVersion) }}
      </span>
      <span v-else class="u-label">尚未发布</span>
    </div>

    <div v-if="tab === 'config'" class="editor">
      <section class="pane pane--prompt">
        <div class="pane__head">
          <h2 class="card__title">系统提示词</h2>
          <div class="pane__head-ops">
            <span class="u-label">{{ form.prompt.length }} 字</span>
            <button
              class="btn btn--sm"
              :disabled="!sceneTemplate"
              :title="
                sceneTemplate
                  ? '把当前场景的推荐模板写入系统提示词，可再修改'
                  : '当前场景暂无推荐模板，可直接输入'
              "
              @click="insertTemplate"
            >
              套用模板
            </button>
            <button
              v-if="form.prompt"
              class="btn btn--quiet btn--sm"
              @click="clearPrompt"
            >
              清空
            </button>
          </div>
        </div>
        <p class="field__hint pane__hint">
          这是当前智能体自己的角色设定，新建时留空；不会套用其他智能体的提示词。
          预置场景可点「套用模板」起手，再按团队要求修改。
        </p>
        <div v-if="promptTemplates.length" class="template-bar">
          <span class="u-label">团队模板</span>
          <select v-model="templatePick" class="underline-select template-bar__pick">
            <option value="">选择模板库里的提示词…</option>
            <option v-for="item in promptTemplates" :key="item.id" :value="item.id">
              {{ item.name }}（{{ item.scene_label || '通用' }}）
            </option>
          </select>
          <button
            class="btn btn--sm"
            :disabled="!templatePick"
            @click="applyLibraryTemplate"
          >
            插入
          </button>
        </div>
        <textarea
          v-model="form.prompt"
          class="prompt-input"
          placeholder="写下这个智能体的角色、关注点与表达要求。例如：你是审计日志评审员，重点检查越权、空数据分支与重复实现……"
        ></textarea>
        <p class="field__hint">
          完整提示词随版本发布，不再写死后端代码。硬规则（只评改动行、三态结论、行号校验）仍由运行时强制执行，提示词改不掉。
        </p>
      </section>

      <section class="pane">
        <div class="pane__head">
          <h2 class="card__title">关联配置</h2>
          <span class="u-label">场景与模型</span>
        </div>

        <div class="block">
          <div class="block__label">基本信息</div>
          <div class="row">
            <label class="field field--half">
              <span class="field__label">名称</span>
              <input v-model="form.name" class="underline-input" placeholder="如：审计日志评审员" />
            </label>
            <label class="field field--half">
              <span class="field__label">英文名</span>
              <input
                v-model="form.slug"
                class="underline-input"
                placeholder="如 review-bot（3~16 位）"
              />
            </label>
          </div>
          <label class="field">
            <span class="field__label">接入场景</span>
            <ComboBox
              v-model="form.kind"
              :options="sceneOptions"
              placeholder="选择或输入场景，如 AICR 评审"
              empty-hint="没有匹配的场景，直接输入团队自己的场景名即可"
              @change="onSceneChange"
            />
            <span class="field__hint">{{ sceneHint }}</span>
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
          <div class="row">
            <label class="field field--half">
              <span class="field__label">服务商</span>
              <ComboBox
                v-model="form.provider"
                :options="providerOptions"
                placeholder="选择或输入服务商"
                empty-hint="没有匹配的服务商，可直接输入名称并填写接口地址"
                @change="onProviderChange"
              />
            </label>
            <label class="field field--wide">
              <span class="field__label">模型</span>
              <ComboBox
                v-model="form.model"
                :options="modelOptions"
                placeholder="如 deepseek-chat"
                empty-hint="没有匹配的模型，可直接输入模型名"
                mono
              />
            </label>
          </div>
          <label class="field">
            <span class="field__label">接口地址</span>
            <input
              v-model="form.base_url"
              class="underline-input"
              placeholder="选择服务商后自动带出，可改为自己的网关地址"
            />
          </label>
          <div class="row">
            <label class="field field--wide">
              <span class="field__label">API Key</span>
              <input
                v-model="form.api_key"
                class="underline-input"
                type="password"
                autocomplete="new-password"
                :placeholder="keyPlaceholder"
              />
            </label>
            <label class="field field--narrow">
              <span class="field__label">温度</span>
              <input
                v-model.number="form.temperature"
                class="underline-input"
                type="number"
                step="0.1"
                min="0"
                max="1"
              />
            </label>
          </div>
          <p class="field__hint">
            服务商与模型只是建议项：兼容 OpenAI /chat/completions 的端点都能接，
            最终以你填写的名称、地址与模型为准。
            <template v-if="envKeyAvailable">
              环境变量里已配置 AI_API_KEY，智能体可以不填 Key。
            </template>
            <template v-if="presetNote">{{ presetNote }}</template>
          </p>
        </div>
      </section>

      <section class="pane pane--preview">
        <div class="pane__head">
          <h2 class="card__title">预览调试</h2>
          <span class="u-label pane__model" :title="form.model">
            {{ form.model || '未选模型' }}
          </span>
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

    <div v-else-if="tab === 'runtime'" class="panel-grid">
      <section class="pane pane--modules">
        <div class="pane__head">
          <h2 class="card__title">能力模块</h2>
          <span class="u-label">
            {{ selectedModules.length }} / {{ availableModules.length }} 已启用
          </span>
        </div>
        <p class="field__hint">
          模块把「一组 MCP 接口 + 一段使用说明」打包；勾选后工具与说明随保存并入规格，
          不必再逐个勾工具、逐段写提示词。
        </p>
        <div v-if="availableModules.length" class="module-grid">
          <label
            v-for="mod in availableModules"
            :key="mod.id"
            class="module-card"
            :class="{ 'is-on': isModuleSelected(mod.id) }"
          >
            <input
              type="checkbox"
              :checked="isModuleSelected(mod.id)"
              @change="toggleModule(mod)"
            />
            <span class="module-card__body">
              <span class="module-card__name">
                {{ mod.name }}
                <span class="u-label">{{ mod.kind_label || 'MCP 模块' }}</span>
              </span>
              <span class="module-card__desc">{{ mod.summary || '没有说明' }}</span>
              <span class="module-card__tools">
                <span
                  v-for="item in mod.tool_items"
                  :key="item.name"
                  class="module-chip"
                >
                  {{ item.title }}
                </span>
                <span v-if="mod.skill_ref" class="module-chip module-chip--skill">
                  {{ mod.skill_ref }}
                </span>
              </span>
            </span>
          </label>
        </div>
        <div v-else class="field__hint">
          还没有能力模块。<router-link
            :to="{ name: 'capability-modules', params: { teamId } }"
          >
            去「能力模块」按 MCP 接口 / Skill 组装一个 →
          </router-link>
        </div>
      </section>

      <section class="pane">
        <div class="pane__head">
          <h2 class="card__title">执行位置</h2>
          <span class="u-label">{{ runtimeLabel }}</span>
        </div>
        <label class="field">
          <span class="field__label">运行时</span>
          <select v-model="runtimeForm.runtime" class="underline-select">
            <option v-for="item in meta.runtimes" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </label>
        <template v-if="runtimeForm.runtime === 'remote'">
          <label class="field">
            <span class="field__label">平台地址</span>
            <input
              v-model="runtimeForm.platformEndpoint"
              class="underline-input"
              placeholder="https://agent-platform.example.com/invoke"
            />
          </label>
          <label class="field">
            <span class="field__label">平台令牌</span>
            <input
              v-model="runtimeForm.platformToken"
              class="underline-input"
              type="password"
              autocomplete="new-password"
              placeholder="已保存，留空表示不改动"
            />
          </label>
        </template>
        <div class="mcp-note">
          <div class="block__label">MCP 能力端点</div>
          <code class="u-mono">{{ meta.mcpEndpoint }}</code>
          <p class="field__hint">
            外部平台用运行时签发的短时令牌调用这个端点；令牌只绑定当前团队与变更集，
            工具白名单与路径黑名单在服务端二次校验。
          </p>
        </div>
        <div class="runtime-tips">
          <div class="runtime-tips__item">
            <span class="runtime-tips__dot" aria-hidden="true"></span>
            内嵌运行：由本系统直接调用模型，工具通过 MCP 会话按白名单执行。
          </div>
          <div class="runtime-tips__item">
            <span class="runtime-tips__dot" aria-hidden="true"></span>
            外部平台：执行在外部智能体平台，平台地址与令牌必填。
          </div>
          <div class="runtime-tips__item">
            <span class="runtime-tips__dot" aria-hidden="true"></span>
            设为默认：同一场景下调用方未指定智能体时，默认用它。
          </div>
        </div>
        <label class="check check--footer">
          <input v-model="form.is_default" type="checkbox" /> 设为该场景的默认智能体
        </label>
      </section>

      <section class="pane pane--tools">
        <div class="pane__head">
          <h2 class="card__title">工具授权</h2>
          <div class="pane__head-ops">
            <span class="u-label">
              {{ runtimeForm.toolMode === 'none' ? 0 : authorizedCount }}
              / {{ meta.tools.length }}
            </span>
            <template v-if="toolPacks.length > 1">
              <button class="btn btn--quiet btn--sm" @click="setAllPacks(true)">
                展开全部
              </button>
              <button class="btn btn--quiet btn--sm" @click="setAllPacks(false)">
                收起
              </button>
            </template>
          </div>
        </div>
        <label class="field">
          <span class="field__label">授权模式</span>
          <select v-model="runtimeForm.toolMode" class="underline-select">
            <option v-for="item in meta.toolModes" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </label>
        <p class="field__hint">
          工具按功能类型分包注册，默认全部不勾选。只有勾选的工具才会出现在
          tools/list，未授权的工具即使被模型点名也会被拒绝。
        </p>
        <div class="tool-packs">
          <article
            v-for="pack in toolPacks"
            :key="pack.key"
            class="tool-pack"
            :class="{
              'is-open': isPackOpen(pack.key),
              'is-adapted': packAdapted(pack),
              'is-off': runtimeForm.toolMode === 'none',
            }"
          >
            <div class="tool-pack__head" @click="togglePackOpen(pack.key)">
              <label class="tool-pack__check" @click.stop>
                <input
                  type="checkbox"
                  :checked="packAllSelected(pack)"
                  :indeterminate="packPartial(pack)"
                  :disabled="runtimeForm.toolMode === 'none'"
                  @change="togglePack(pack)"
                />
              </label>
              <div class="tool-pack__title">
                <span class="tool-pack__name">
                  {{ pack.label }}
                  <span class="u-label">{{ pack.tool_count }} 项</span>
                </span>
                <span class="tool-pack__meta">
                  <span class="tool-pack__badge" :data-adapted="packAdapted(pack)">
                    {{ packAdapted(pack) ? '适配当前场景' : '其他场景' }}
                  </span>
                  <span class="tool-pack__scene">{{ packSceneLabel(pack) }}</span>
                </span>
                <span v-if="pack.summary" class="tool-pack__summary" :title="pack.summary">
                  {{ pack.summary }}
                </span>
              </div>
              <span class="tool-pack__fold" :class="{ 'is-open': isPackOpen(pack.key) }"></span>
            </div>
            <div v-if="isPackOpen(pack.key)" class="tool-pack__body">
              <label
                v-for="tool in pack.tools"
                :key="tool.name"
                class="tool-row"
                :class="{ 'is-off': runtimeForm.toolMode === 'none' }"
              >
                <input
                  type="checkbox"
                  :checked="
                    runtimeForm.toolAllow.includes(tool.name) ||
                    moduleToolNames.has(tool.name)
                  "
                  :disabled="
                    runtimeForm.toolMode === 'none' ||
                    moduleToolNames.has(tool.name)
                  "
                  @change="toggleTool(tool.name)"
                />
                <span class="tool-row__body">
                  <span class="tool-row__name">
                    {{ tool.title }}
                    <span class="u-label u-mono">{{ tool.name }}</span>
                    <span v-if="moduleToolNames.has(tool.name)" class="u-label module-tag">
                      模块提供
                    </span>
                  </span>
                  <span class="tool-row__desc" :title="tool.description">
                    {{ tool.description }}
                  </span>
                </span>
              </label>
            </div>
          </article>
          <div v-if="!toolPacks.length" class="tool-empty">
            当前还没有注册工具能力；该场景可以先不授权工具直接运行。
          </div>
        </div>
      </section>

      <section class="pane">
        <div class="pane__head">
          <h2 class="card__title">运行限额</h2>
          <span class="u-label">硬约束</span>
        </div>
        <div class="row">
          <label class="field field--half">
            <span class="field__label">最大步数</span>
            <input
              v-model.number="runtimeForm.maxSteps"
              class="underline-input"
              type="number"
              min="1"
              max="30"
            />
          </label>
          <label class="field field--half">
            <span class="field__label">工具调用上限</span>
            <input
              v-model.number="runtimeForm.maxCalls"
              class="underline-input"
              type="number"
              min="0"
              max="30"
            />
          </label>
        </div>
        <div class="row">
          <label class="field field--half">
            <span class="field__label">整轮超时（秒）</span>
            <input
              v-model.number="runtimeForm.timeout"
              class="underline-input"
              type="number"
              min="10"
              max="1800"
            />
          </label>
          <label class="field field--half">
            <span class="field__label">Token 预算</span>
            <input
              v-model.number="runtimeForm.tokenBudget"
              class="underline-input"
              type="number"
              min="2000"
              max="500000"
              step="1000"
            />
          </label>
        </div>
        <div class="block">
          <div class="block__label">输出契约</div>
          <div class="contract-row">
            <select class="underline-select" disabled>
              <option v-for="item in meta.contracts" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <span class="u-label">严格 JSON · 行号越界丢弃 · 安全六类补齐</span>
          </div>
        </div>
        <p class="field__hint">
          限额与契约由运行时强制执行，Prompt 只能补充关注点，改不掉“只评改动行”
          与“不确定就 unknown”。
        </p>
      </section>
    </div>

    <div v-else class="metrics">
      <div class="metrics__head">
        <div>
          <h2 class="card__title">效果度量</h2>
          <p class="u-muted">
            调用量、成功率、耗时、Token、工具使用与人工采纳率；按发布版本归属。
          </p>
        </div>
        <div class="metrics__ops">
          <button
            class="btn btn--quiet btn--sm"
            :class="{ 'is-active': metricDays === 7 }"
            @click="changeMetricDays(7)"
          >
            近 7 天
          </button>
          <button
            class="btn btn--quiet btn--sm"
            :class="{ 'is-active': metricDays === 30 }"
            @click="changeMetricDays(30)"
          >
            近 30 天
          </button>
          <button class="btn btn--sm" :disabled="metricsBusy" @click="loadMetrics">
            {{ metricsBusy ? '加载中…' : '刷新' }}
          </button>
        </div>
      </div>

      <div v-if="metrics" class="stat-grid">
        <div class="stat">
          <span class="stat__label">调用次数</span>
          <strong class="stat__value">{{ fmtNum(totals.runs) }}</strong>
          <span class="stat__hint">成功 {{ totals.done }} · 失败 {{ totals.failed }}</span>
        </div>
        <div class="stat">
          <span class="stat__label">成功率</span>
          <strong class="stat__value">{{ totals.success_rate ?? 0 }}%</strong>
          <span class="stat__hint">按已完成调用计算</span>
        </div>
        <div class="stat">
          <span class="stat__label">平均耗时</span>
          <strong class="stat__value">{{ fmtMs(totals.avg_duration_ms) }}</strong>
          <span class="stat__hint">P95 {{ fmtMs(totals.p95_duration_ms) }}</span>
        </div>
        <div class="stat">
          <span class="stat__label">Token</span>
          <strong class="stat__value">{{ fmtNum(totals.tokens) }}</strong>
          <span class="stat__hint">平均 {{ fmtNum(totals.avg_tokens) }}/次</span>
        </div>
        <div class="stat">
          <span class="stat__label">工具调用</span>
          <strong class="stat__value">{{ fmtNum(totals.tool_calls) }}</strong>
          <span class="stat__hint">平均 {{ totals.avg_steps ?? 0 }} 步/次</span>
        </div>
        <div class="stat">
          <span class="stat__label">人工采纳率</span>
          <strong class="stat__value">{{ human.acceptance_rate ?? 0 }}%</strong>
          <span class="stat__hint">
            已解决/已修复 {{ human.accepted }} / {{ human.comments }}
          </span>
        </div>
        <div class="stat">
          <span class="stat__label">预估成本</span>
          <strong class="stat__value">{{ Number(totals.cost_estimate || 0).toFixed(4) }}</strong>
          <span class="stat__hint">按 Spec 单价估算</span>
        </div>
        <div class="stat">
          <span class="stat__label">当前版本</span>
          <strong class="stat__value">
            {{ metrics.version ? `v${metrics.version.label}` : '—' }}
          </strong>
          <span class="stat__hint">
            {{ metrics.spec_digest?.runtime === 'remote' ? '外部平台' : '内嵌运行' }}
          </span>
        </div>
      </div>

      <div v-if="metrics" class="panel-grid">
        <section class="pane">
          <div class="pane__head">
            <h2 class="card__title">每日调用</h2>
            <div class="pane__head-ops">
              <span class="u-label">
                显示 {{ visibleDaily.length }} / {{ metrics.daily.length }} 天
              </span>
              <button
                v-if="dailyFoldable"
                class="btn btn--quiet btn--sm"
                @click="dailyExpanded = !dailyExpanded"
              >
                {{ dailyExpanded ? '收起' : `展开 ${metrics.daily.length} 天` }}
              </button>
            </div>
          </div>
          <div class="bars">
            <div v-for="row in visibleDaily" :key="row.date" class="bar-row">
              <span class="bar-row__date u-mono">{{ row.date.slice(5) }}</span>
              <span class="bar-row__track">
                <span
                  class="bar-row__fill"
                  :class="{ 'is-failed': row.failed }"
                  :style="{ width: `${Math.round((row.runs / dailyMax) * 100)}%` }"
                ></span>
              </span>
              <span class="bar-row__n u-mono">{{ row.runs }}</span>
            </div>
          </div>
        </section>

        <section class="pane">
          <div class="pane__head">
            <h2 class="card__title">工具使用</h2>
            <span class="u-label">Top {{ metrics.tools.length }}</span>
          </div>
          <table class="mini-table">
            <thead>
              <tr><th>工具</th><th>次数</th><th>失败</th><th>拒绝</th><th>平均</th></tr>
            </thead>
            <tbody>
              <tr v-for="row in metrics.tools" :key="row.tool">
                <td class="u-mono">{{ row.tool }}</td>
                <td>{{ row.calls }}</td>
                <td>{{ row.errors }}</td>
                <td>{{ row.denied }}</td>
                <td>{{ fmtMs(row.avg_ms) }}</td>
              </tr>
              <tr v-if="!metrics.tools.length">
                <td colspan="5" class="u-muted">还没有工具调用</td>
              </tr>
            </tbody>
          </table>
        </section>
      </div>

      <section v-if="metrics" class="pane">
        <div class="pane__head">
          <h2 class="card__title">最近调用</h2>
          <span class="u-label">最多 10 条</span>
        </div>
        <table class="mini-table">
          <thead>
            <tr>
              <th>时间</th><th>场景</th><th>版本</th><th>状态</th>
              <th>结论</th><th>Token</th><th>耗时</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in metrics.recent" :key="row.id">
              <td class="u-mono">{{ fmtTime(row.created_at) }}</td>
              <td>{{ row.scene }} · {{ row.mode || '—' }}</td>
              <td class="u-mono">v{{ row.version_label || row.version || '—' }}</td>
              <td>{{ row.status }}</td>
              <td>{{ VERDICT_LABELS[row.verdict] || row.verdict || '—' }}</td>
              <td>{{ fmtNum(row.tokens) }}</td>
              <td>{{ fmtMs(row.duration_ms) }}</td>
            </tr>
            <tr v-if="!metrics.recent.length">
              <td colspan="7" class="u-muted">还没有调用记录</td>
            </tr>
          </tbody>
        </table>
      </section>

      <div v-else class="empty">
        <p class="u-muted">保存并发布后，这里会显示真实调用数据。</p>
      </div>
    </div>

    <Transition name="panel">
      <div
        v-if="publishOpen"
        class="overlay overlay--modal"
        @click.self="closePublish"
      >
        <div class="modal version-modal">
          <div class="modal__head">
            <div>
              <div class="u-label">发布新版本</div>
              <div class="modal__title">{{ form.name || '智能体' }}</div>
            </div>
            <button class="btn btn--quiet btn--sm" @click="closePublish">
              关闭 ×
            </button>
          </div>

          <p class="u-muted modal__lead">
            当前版本
            {{ activeVersion ? `v${versionLabel(activeVersion)}` : '未发布' }}，
            本次将发布 v{{ publishForm.version }}。版本快照发布后不可变，运行侧按版本钉住。
          </p>

          <div class="bump-toggle">
            <button
              class="bump-toggle__item"
              :class="{ 'is-active': publishForm.bump === 'minor' }"
              @click="applyBump('minor')"
            >
              <strong>小版本</strong>
              <span>提示词、工具或限额微调</span>
            </button>
            <button
              class="bump-toggle__item"
              :class="{ 'is-active': publishForm.bump === 'major' }"
              @click="applyBump('major')"
            >
              <strong>大版本</strong>
              <span>流程、契约或模型发生不兼容变化</span>
            </button>
          </div>
          <p v-if="!hasVersionBase" class="first-release-note">
            首次发布默认 v1.0；点击大版本 / 小版本会以 1.0 为基线递增。
          </p>

          <div class="field publish-field">
            <label class="field__label" for="publish-version">版本号</label>
            <input
              id="publish-version"
              v-model="publishForm.version"
              class="underline-input u-mono"
              placeholder="1.0"
              inputmode="numeric"
            />
            <span class="field__hint">
              第一位是大版本，第二位是小版本；默认按当前版本递增，也可直接输入更大的版本号。
            </span>
          </div>
          <div class="field publish-field">
            <label class="field__label" for="publish-note">发布说明（可选）</label>
            <input
              id="publish-note"
              v-model="publishForm.note"
              class="underline-input"
              placeholder="例如：补充越权检查要求"
            />
          </div>

          <div class="modal__actions">
            <button class="btn btn--quiet btn--sm" @click="closePublish">
              取消
            </button>
            <button
              class="btn btn--primary btn--sm"
              :disabled="publishBusy"
              @click="confirmPublish"
            >
              {{ publishBusy ? '发布中…' : `确认发布 v${publishForm.version}` }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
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
.page__rule { height: 1px; background: linear-gradient(90deg, color-mix(in srgb, var(--accent) 52%, transparent), color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%, var(--line-hair) 82%); margin-bottom: var(--space-6); }

.editor {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr) minmax(0, 0.95fr);
  gap: var(--space-4);
  /* 三列等高：卡片底边对齐，不再出现一长两短 */
  align-items: stretch;
}
.pane {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 520px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-4);
  transition: border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.pane:hover {
  border-color: color-mix(in srgb, var(--line-lit) 72%, var(--line-hair));
}
.pane:focus-within {
  border-color: color-mix(in srgb, var(--accent) 42%, var(--line-hair));
  box-shadow: var(--shadow-1), 0 0 0 1px color-mix(in srgb, var(--accent) 18%, transparent);
}
.pane__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  margin-bottom: var(--space-3);
  padding-bottom: var(--space-2);
  border-bottom: 1px solid var(--line-hair);
  flex-shrink: 0;
}
.pane__head-ops {
  display: flex;
  align-items: center;
  gap: var(--space-1);
  flex-wrap: wrap;
  justify-content: flex-end;
}
.pane__hint {
  margin-bottom: var(--space-3);
  line-height: 1.7;
  color: var(--ink-3);
}
.pane__model {
  max-width: 52%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.prompt-input {
  width: 100%;
  flex: 1 1 auto;
  min-height: 320px;
  resize: vertical;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  padding: var(--space-3);
  font: inherit;
  font-size: var(--fs-label);
  line-height: 1.8;
  background: var(--bg-sunken);
  transition: border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-control) var(--ease-standard);
}
.prompt-input:hover {
  border-color: var(--line-lit);
}
.prompt-input:focus {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 14%, transparent);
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
.field--half { flex: 1 1 120px; min-width: 0; }
.field--wide { flex: 1.45 1 150px; min-width: 0; }
.field--narrow { flex: 0 1 82px; min-width: 74px; }
.row { display: flex; gap: var(--space-3); flex-wrap: wrap; }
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
  flex: 1 1 auto;
  height: auto;
  min-height: 300px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-2);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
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

.tabs {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  margin-bottom: var(--space-6);
  border-bottom: 1px solid var(--line-base);
}
.tab {
  padding: var(--space-2) 0;
  border: 0;
  border-bottom: 2px solid transparent;
  background: none;
  font: inherit;
  font-size: var(--fs-label);
  color: var(--ink-2);
  cursor: pointer;
}
.tab.is-active {
  color: var(--ink);
  border-bottom-color: var(--accent);
  font-weight: 600;
}
.tabs__gap { flex: 1; }

.panel-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: var(--space-4);
  /* 运行页三张卡片同样等高 */
  align-items: stretch;
}
.panel-grid .pane { min-height: 0; }

.mcp-note {
  margin: var(--space-3) 0;
  padding: var(--space-3);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
}
.mcp-note code { font-size: 11px; overflow-wrap: anywhere; }
.runtime-tips {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: var(--space-3) 0;
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
}
.runtime-tips__item {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2);
  font-size: 11px;
  line-height: 1.65;
  color: var(--ink-3);
}
.runtime-tips__dot {
  flex-shrink: 0;
  width: 5px;
  height: 5px;
  margin-top: 6px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 8px color-mix(in srgb, var(--accent) 55%, transparent);
}
.check--footer { margin-top: auto; }

.tool-packs {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin-top: var(--space-2);
}
.tool-pack {
  overflow: hidden;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-sunken) 46%, transparent);
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.tool-pack:hover {
  border-color: var(--line-lit);
}
.tool-pack.is-adapted {
  border-color: color-mix(in srgb, var(--accent) 30%, var(--line-hair));
}
.tool-pack.is-open {
  background: var(--bg-sunken);
}
.tool-pack.is-off {
  opacity: 0.6;
}
.tool-pack__head {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 2px var(--space-2);
  padding: 10px var(--space-3);
  cursor: pointer;
  user-select: none;
}
.tool-pack__check {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 2px;
  cursor: pointer;
}
.tool-pack__title {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.tool-pack__name {
  display: flex;
  align-items: baseline;
  gap: var(--space-2);
  color: var(--ink);
  font-size: var(--fs-label);
  font-weight: 600;
}
.tool-pack__meta {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
  min-width: 0;
}
.tool-pack__badge {
  padding: 0 6px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  font-size: 10px;
  line-height: 16px;
  color: var(--ink-3);
}
.tool-pack__badge[data-adapted='true'] {
  border-color: color-mix(in srgb, var(--accent) 38%, transparent);
  background: var(--accent-soft);
  color: var(--accent);
}
.tool-pack__scene {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10px;
  color: var(--ink-3);
}
.tool-pack__summary {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-3);
}
.tool-pack__fold {
  width: 7px;
  height: 7px;
  margin-right: 2px;
  border-right: 1px solid var(--ink-3);
  border-bottom: 1px solid var(--ink-3);
  transform: rotate(45deg);
  transition: transform var(--t-hover) var(--ease-standard);
}
.tool-pack__fold.is-open {
  transform: translateY(-2px) rotate(-135deg);
}
.tool-pack__body {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--space-2) var(--space-3) var(--space-3);
  border-top: 1px solid var(--line-hair);
}
.tool-empty {
  padding: var(--space-4);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-sm);
  color: var(--ink-3);
  font-size: var(--fs-label);
  line-height: 1.7;
  text-align: center;
}
.tool-row {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2);
  padding: var(--space-2);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-surface) 62%, transparent);
  cursor: pointer;
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.tool-row:hover {
  border-color: var(--line-lit);
}
.tool-row.is-off { opacity: 0.5; }
.tool-row__body { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.tool-row__name { display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-label); }
.tool-row__desc {
  display: -webkit-box;
  overflow: hidden;
  font-size: 11px;
  line-height: 1.6;
  color: var(--ink-3);
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.contract-row { display: flex; flex-direction: column; gap: var(--space-2); }

.metrics { display: flex; flex-direction: column; gap: var(--space-4); }
.metrics__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--space-4);
}
.metrics__ops { display: flex; align-items: center; gap: var(--space-2); }
.metrics__ops .btn.is-active { border-color: var(--accent); color: var(--accent); }

.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: var(--space-3);
}
.stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--card-fill);
}
.stat__label { font-size: 10px; letter-spacing: 0.08em; color: var(--ink-3); }
.stat__value { font-size: 22px; line-height: 1.3; }
.stat__hint { font-size: 10px; color: var(--ink-3); }

.bars { display: flex; flex-direction: column; gap: 4px; }
.bar-row { display: flex; align-items: center; gap: var(--space-2); }
.bar-row__date { width: 42px; font-size: 10px; color: var(--ink-3); }
.bar-row__track {
  flex: 1;
  height: 10px;
  background: var(--bg-sunken);
  border: 1px solid var(--line-hair);
}
.bar-row__fill {
  display: block;
  height: 100%;
  min-width: 0;
  background: color-mix(in srgb, var(--accent) 68%, transparent);
}
.bar-row__fill.is-failed { background: color-mix(in srgb, var(--status-danger, #d9534f) 62%, transparent); }
.bar-row__n { width: 28px; text-align: right; font-size: 10px; color: var(--ink-2); }

.mini-table { width: 100%; border-collapse: collapse; font-size: var(--fs-label); }
.mini-table th {
  text-align: left;
  padding: var(--space-2) 6px;
  border-bottom: 1px solid var(--line-base);
  font-size: 10px;
  letter-spacing: 0.06em;
  color: var(--ink-3);
  font-weight: 500;
}
.mini-table td {
  padding: 6px;
  border-bottom: 1px solid var(--line-hair);
  color: var(--ink-2);
  vertical-align: top;
}
.empty { padding: var(--space-8) 0; }

.version-modal { width: min(560px, 100%); }
.modal__lead { margin-bottom: var(--space-5); }
.publish-field {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin-bottom: var(--space-5);
}
.publish-field .field__label {
  display: block;
  position: static;
}
.publish-field .underline-input {
  display: block;
  width: 100%;
}
.publish-field .field__hint {
  margin-top: var(--space-1);
  line-height: 1.6;
}
.modal__actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: var(--space-3);
  margin-top: var(--space-6);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.bump-toggle {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-2);
  margin-bottom: var(--space-5);
}
.bump-toggle__item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: transparent;
  text-align: left;
  font: inherit;
  color: var(--ink-2);
  cursor: pointer;
}
.bump-toggle__item strong { color: var(--ink); font-size: var(--fs-label); }
.bump-toggle__item span { font-size: 11px; color: var(--ink-3); }
.bump-toggle__item.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.first-release-note {
  margin-bottom: var(--space-5);
  padding: var(--space-3);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.7;
}

.template-bar {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  margin-bottom: var(--space-3);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
}
.template-bar__pick { flex: 1; min-width: 0; font-size: var(--fs-label); }
.pane--modules { grid-column: 1 / -1; }
.module-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: var(--space-3);
  margin-top: var(--space-2);
}
.module-card {
  display: flex;
  align-items: flex-start;
  gap: var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--bg-sunken) 50%, transparent);
  cursor: pointer;
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.module-card:hover { border-color: var(--line-lit); }
.module-card.is-on {
  border-color: color-mix(in srgb, var(--accent) 45%, transparent);
  background: var(--accent-grad-soft);
  box-shadow: inset 3px 0 0 var(--accent);
}
.module-card > input { margin-top: 3px; flex: 0 0 auto; }
.module-card__body { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.module-card__name {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--fs-label);
  font-weight: 600;
}
.module-card__desc {
  color: var(--ink-3);
  font-size: 10px;
  line-height: 1.5;
}
.module-card__tools { display: flex; flex-wrap: wrap; gap: 4px; }
.module-chip {
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  color: var(--ink-2);
  font-size: 10px;
}
.module-chip--skill {
  border-color: color-mix(in srgb, var(--accent) 40%, transparent);
  color: var(--accent);
}
.module-tag { color: var(--accent); }

@media (max-width: 1200px) {
  .editor { grid-template-columns: 1fr; }
  .pane { min-height: 0; }
}
</style>
