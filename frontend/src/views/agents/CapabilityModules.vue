<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { agentApi } from '../../api/agent'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'

// 能力模块：从现有 MCP 接口里挑一组，配一段说明，打包成智能体可引用的功能块。
// 目标是把「新建智能体」从逐项勾工具、逐段写提示词，变成勾模块。
const route = useRoute()
const team = useTeamStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)

const rows = ref([])
const packs = ref([])
const tools = ref([])
const mcpEndpoint = ref('')
const canManage = ref(false)
const loading = ref(false)
const busy = ref(false)
const keyword = ref('')
const openPacks = ref({})

const form = reactive({
  id: 0,
  name: '',
  summary: '',
  prompt: '',
  tools: [],
  maxCalls: 8,
})

const editing = computed(() => Boolean(form.id))
const selectedCount = computed(() => form.tools.length)
const formToolItems = computed(() => {
  const byName = new Map(tools.value.map((item) => [item.name, item]))
  return form.tools.map((name) => ({
    name,
    title: byName.get(name)?.title || name,
  }))
})
const toolPacks = computed(() => {
  if (packs.value.length) return packs.value
  if (!tools.value.length) return []
  return [
    {
      key: 'all',
      label: '可用接口',
      summary: '',
      tools: tools.value,
      tool_count: tools.value.length,
    },
  ]
})

async function load() {
  if (!teamId.value) return
  loading.value = true
  try {
    const data = await agentApi.modules.list(teamId.value, {
      q: keyword.value.trim(),
    })
    rows.value = data.results || []
    packs.value = data.tool_packs || []
    tools.value = data.tools || []
    mcpEndpoint.value = data.mcp_endpoint || ''
    canManage.value = !!data.can_manage
    initPacks()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    loading.value = false
  }
}

function initPacks() {
  const next = {}
  let opened = false
  for (const pack of toolPacks.value) {
    next[pack.key] = !opened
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

function packNames(pack) {
  return (pack.tools || []).map((item) => item.name)
}

function packSelectedCount(pack) {
  return packNames(pack).filter((name) => form.tools.includes(name)).length
}

function packAllSelected(pack) {
  const names = packNames(pack)
  return names.length > 0 && names.every((name) => form.tools.includes(name))
}

function packPartial(pack) {
  const count = packSelectedCount(pack)
  return count > 0 && count < packNames(pack).length
}

function togglePack(pack) {
  const names = packNames(pack)
  const selected = new Set(form.tools)
  if (names.every((name) => selected.has(name))) {
    names.forEach((name) => selected.delete(name))
  } else {
    names.forEach((name) => selected.add(name))
  }
  form.tools = [...selected]
}

function toggleTool(name) {
  const index = form.tools.indexOf(name)
  if (index >= 0) form.tools.splice(index, 1)
  else form.tools.push(name)
}

function resetForm() {
  form.id = 0
  form.name = ''
  form.summary = ''
  form.prompt = ''
  form.tools = []
  form.maxCalls = 8
}

function pick(row) {
  form.id = row.id
  form.name = row.name || ''
  form.summary = row.summary || ''
  form.prompt = row.prompt || ''
  form.tools = [...(row.tools || [])]
  form.maxCalls = row.max_calls ?? 8
}

function payload() {
  return {
    name: form.name.trim(),
    summary: form.summary.trim(),
    prompt: form.prompt,
    tools: [...form.tools],
    max_calls: Number(form.maxCalls) || 0,
    enabled: true,
  }
}

async function save() {
  if (!canManage.value) return
  if (!form.name.trim()) {
    toast.notify('模块名称必填', { tone: 'error' })
    return
  }
  if (!form.tools.length) {
    toast.notify('至少选择一个 MCP 接口', { tone: 'error' })
    return
  }
  busy.value = true
  try {
    if (editing.value) {
      const row = await agentApi.modules.update(teamId.value, form.id, payload())
      pick(row)
      toast.notify('能力模块已保存', { tone: 'success' })
    } else {
      const row = await agentApi.modules.create(teamId.value, payload())
      pick(row)
      toast.notify('能力模块已创建', { tone: 'success' })
    }
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function remove(row, event) {
  if (!canManage.value) return
  if (
    !window.confirm(
      `确定删除模块「${row.name}」吗？已引用它的智能体仍保留发布快照，但下次保存会去掉该模块。`
    )
  ) {
    return
  }
  event?.stopPropagation()
  try {
    await agentApi.modules.remove(teamId.value, row.id)
    if (form.id === row.id) resetForm()
    await load()
    toast.notify('模块已删除', { tone: 'success' })
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

watch(teamId, load)
onMounted(async () => {
  await team.loadTeams().catch(() => {})
  await load()
})
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 智能能力 / 能力模块</nav>
        <h1 class="display">能力模块</h1>
        <p class="u-muted page__lead">
          从平台现有 MCP 接口里挑一组，配一段使用说明，打包成可复用的功能模块；
          新建智能体时直接勾选模块，工具授权与提示词一起带过去。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">共 {{ rows.length }} 个模块</span>
        <button v-if="canManage" class="btn btn--primary btn--sm" @click="resetForm">
          新建模块
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="toolbar">
      <div class="toolbar__hint u-label">
        MCP 端点 <code class="u-mono">{{ mcpEndpoint || '—' }}</code>
      </div>
      <div class="toolbar__search">
        <input
          v-model="keyword"
          class="underline-input"
          placeholder="搜索模块名称或说明"
          @keyup.enter="load"
        />
        <button class="btn btn--quiet btn--sm" @click="load">搜索</button>
      </div>
    </div>

    <div class="layout">
      <section class="card card--list">
        <div class="card__head">
          <h2 class="card__title">模块库</h2>
          <span class="u-label">{{ loading ? '加载中…' : '供智能体引用' }}</span>
        </div>

        <div v-if="rows.length" class="mod-list">
          <article
            v-for="row in rows"
            :key="row.id"
            class="mod"
            :class="{ 'is-active': form.id === row.id }"
            @click="pick(row)"
          >
            <div class="mod__head">
              <span class="mod__name">{{ row.name }}</span>
              <span class="chip u-mono">{{ row.tool_count }} 个接口</span>
            </div>
            <p class="mod__desc">{{ row.summary || '没有说明。' }}</p>
            <div class="mod__tools">
              <span v-for="item in row.tool_items" :key="item.name" class="tool-chip">
                {{ item.title }}
              </span>
            </div>
            <div class="mod__meta u-label u-mono">
              {{ row.slug }} · 上限 {{ row.max_calls }} 次 · 更新
              {{ new Date(row.updated_at).toLocaleDateString('zh-CN') }}
            </div>
            <div class="mod__ops">
              <button
                v-if="canManage"
                class="btn btn--quiet btn--sm btn--danger"
                @click="remove(row, $event)"
              >
                删除
              </button>
            </div>
          </article>
        </div>
        <div v-else class="empty">
          <p class="u-muted">
            {{
              keyword
                ? '没有匹配的模块。'
                : '还没有能力模块。新建一个：选几个 MCP 接口，写清楚什么时候用它们。'
            }}
          </p>
        </div>
      </section>

      <section class="card card--editor">
        <div class="card__head">
          <h2 class="card__title">{{ editing ? '编辑模块' : '新建模块' }}</h2>
          <span class="u-label u-mono">{{ editing ? `#${form.id}` : '未保存' }}</span>
        </div>

        <div class="field">
          <span class="field__label">模块名称</span>
          <input v-model="form.name" class="underline-input" placeholder="如：变更集只读上下文" />
        </div>
        <div class="field">
          <span class="field__label">一句话说明</span>
          <input
            v-model="form.summary"
            class="underline-input"
            placeholder="这个模块让智能体能做什么"
          />
        </div>
        <div class="field">
          <span class="field__label">模块提示词</span>
          <textarea
            v-model="form.prompt"
            class="textarea mod__prompt"
            placeholder="例如：读取变更上下文时，先看需求单验收标准，再读 diff；不要泛读整个仓库。"
          ></textarea>
          <span class="field__hint">
            引用该模块的智能体会把这段说明追加到系统提示词末尾，不改动角色主提示词。
          </span>
        </div>

        <div class="field">
          <div class="field__row">
            <span class="field__label">选择 MCP 接口</span>
            <span class="u-label">{{ selectedCount }} 个已选</span>
          </div>
          <div v-if="formToolItems.length" class="picked">
            <button
              v-for="item in formToolItems"
              :key="item.name"
              class="picked__chip"
              :title="`移除 ${item.name}`"
              @click="toggleTool(item.name)"
            >
              {{ item.title }} ×
            </button>
          </div>
          <div v-else class="field__hint">还没有选择接口。</div>
        </div>

        <div class="tool-packs">
          <article
            v-for="pack in toolPacks"
            :key="pack.key"
            class="tool-pack"
            :class="{ 'is-open': isPackOpen(pack.key) }"
          >
            <div class="tool-pack__head" @click="togglePackOpen(pack.key)">
              <label class="tool-pack__check" @click.stop>
                <input
                  type="checkbox"
                  :checked="packAllSelected(pack)"
                  :indeterminate="packPartial(pack)"
                  @change="togglePack(pack)"
                />
              </label>
              <div class="tool-pack__title">
                <span class="tool-pack__name">
                  {{ pack.label }}
                  <span class="u-label">{{ pack.tool_count }} 项</span>
                </span>
                <span v-if="pack.summary" class="tool-pack__summary">{{ pack.summary }}</span>
              </div>
              <span class="tool-pack__fold" :class="{ 'is-open': isPackOpen(pack.key) }"></span>
            </div>
            <div v-if="isPackOpen(pack.key)" class="tool-pack__body">
              <label v-for="tool in pack.tools" :key="tool.name" class="tool-row">
                <input
                  type="checkbox"
                  :checked="form.tools.includes(tool.name)"
                  @change="toggleTool(tool.name)"
                />
                <span class="tool-row__body">
                  <span class="tool-row__name">
                    {{ tool.title }}
                    <span class="u-label u-mono">{{ tool.name }}</span>
                  </span>
                  <span class="tool-row__desc">{{ tool.description }}</span>
                </span>
              </label>
            </div>
          </article>
          <div v-if="!toolPacks.length" class="field__hint">
            平台还没有登记 MCP 接口，暂时无法组装模块。
          </div>
        </div>

        <div class="field">
          <span class="field__label">工具调用上限</span>
          <input
            v-model.number="form.maxCalls"
            class="underline-input"
            type="number"
            min="0"
            max="30"
          />
          <span class="field__hint">引用该模块时，单轮工具调用次数的参考上限。</span>
        </div>

        <div class="editor__ops">
          <button v-if="editing" class="btn btn--quiet btn--sm" @click="resetForm">
            新建而不是修改
          </button>
          <button
            class="btn btn--primary btn--sm"
            :disabled="busy || !canManage"
            :title="canManage ? '' : '只有团队负责人可以维护能力模块'"
            @click="save"
          >
            {{ busy ? '保存中…' : '保存模块' }}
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
.page__lead { margin-top: var(--space-2); max-width: 780px; }
.page__head-right {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  white-space: nowrap;
}
.page__rule {
  height: 1px;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--accent) 52%, transparent),
    color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%,
    var(--line-hair) 82%
  );
  margin-bottom: var(--space-6);
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
  margin-bottom: var(--space-6);
}
.toolbar__hint code { font-size: 11px; overflow-wrap: anywhere; }
.toolbar__search { display: flex; align-items: center; gap: var(--space-3); }
.toolbar__search .underline-input { width: 240px; }
.layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
  gap: var(--space-4);
  align-items: start;
}
.card {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-5);
}
.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-4);
}
.card__title { font-size: var(--fs-h2); line-height: var(--lh-h2); font-weight: 600; }
.mod-list { display: flex; flex-direction: column; gap: var(--space-2); }
.mod {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--bg-sunken) 55%, transparent);
  cursor: pointer;
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.mod:hover { border-color: var(--line-lit); }
.mod.is-active {
  border-color: color-mix(in srgb, var(--accent) 45%, transparent);
  background: var(--accent-grad-soft);
  box-shadow: inset 3px 0 0 var(--accent);
}
.mod__head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.mod__name { font-weight: 600; }
.mod__desc {
  margin: 0;
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.6;
}
.mod__tools { display: flex; flex-wrap: wrap; gap: 4px; }
.tool-chip {
  padding: 0 6px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--accent-blue) 7%, transparent);
  color: var(--ink-2);
  font-size: 10px;
}
.mod__meta { color: var(--ink-3); font-size: 10px; }
.mod__ops { display: flex; justify-content: flex-end; }
.chip {
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  font-size: 10px;
  color: var(--ink-2);
}
.card--editor {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  position: sticky;
  top: var(--space-4);
}
.field { display: flex; flex-direction: column; gap: var(--space-2); }
.field__label { font-size: var(--fs-label); color: var(--ink-2); }
.field__row { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.field__hint { font-size: var(--fs-label); color: var(--ink-3); line-height: 1.6; }
.mod__prompt { min-height: 96px; resize: vertical; }
.picked { display: flex; flex-wrap: wrap; gap: 4px; }
.picked__chip {
  padding: 2px 8px;
  border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent);
  border-radius: var(--radius-pill);
  background: var(--accent-grad-soft);
  color: var(--ink);
  font: inherit;
  font-size: 10px;
  cursor: pointer;
}
.picked__chip:hover { border-color: var(--accent); }
.tool-packs { display: flex; flex-direction: column; gap: var(--space-2); }
.tool-pack {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--bg-sunken) 42%, transparent);
  overflow: hidden;
}
.tool-pack.is-open { border-color: var(--line-lit); }
.tool-pack__head {
  display: flex;
  align-items: flex-start;
  gap: var(--space-3);
  padding: var(--space-3);
  cursor: pointer;
}
.tool-pack__check { flex: 0 0 auto; padding-top: 2px; }
.tool-pack__title { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.tool-pack__name { font-size: var(--fs-label); font-weight: 600; }
.tool-pack__summary {
  color: var(--ink-3);
  font-size: 10px;
  line-height: 1.5;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tool-pack__fold {
  width: 8px;
  height: 8px;
  flex: 0 0 8px;
  margin-top: 5px;
  border-right: 1px solid var(--ink-3);
  border-bottom: 1px solid var(--ink-3);
  transform: rotate(45deg);
  transition: transform var(--t-hover) var(--ease-standard);
}
.tool-pack__fold.is-open { transform: rotate(-135deg); }
.tool-pack__body { border-top: 1px solid var(--line-hair); }
.tool-row {
  display: flex;
  align-items: flex-start;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--line-hair);
  cursor: pointer;
}
.tool-row:last-child { border-bottom: 0; }
.tool-row:hover { background: color-mix(in srgb, var(--accent) 4%, transparent); }
.tool-row > input { margin-top: 3px; flex: 0 0 auto; }
.tool-row__body { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.tool-row__name { display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-label); }
.tool-row__desc {
  color: var(--ink-3);
  font-size: 10px;
  line-height: 1.5;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.editor__ops {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  padding-top: var(--space-3);
  border-top: 1px solid var(--line-hair);
}
.empty { padding: var(--space-8) 0; }
@media (max-width: 992px) {
  .layout { grid-template-columns: 1fr; }
  .card--editor { position: static; }
  .page__head { flex-direction: column; align-items: flex-start; }
}
</style>
