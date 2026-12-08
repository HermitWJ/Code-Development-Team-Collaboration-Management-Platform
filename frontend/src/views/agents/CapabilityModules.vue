<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { agentApi } from '../../api/agent'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'

// 能力模块：按类型把 MCP 接口 / Skill 技能 / 提示词打包成智能体可引用的功能块。
const route = useRoute()
const team = useTeamStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)

const KIND_FALLBACK = [
  { value: 'mcp', label: 'MCP 模块' },
  { value: 'skill', label: 'Skill 模块' },
  { value: 'other', label: '其他模块' },
]

const rows = ref([])
const tools = ref([])
const kinds = ref([])
const mcpEndpoint = ref('')
const canManage = ref(false)
const loading = ref(false)
const busy = ref(false)
const keyword = ref('')
const kindFilter = ref('')

const modalOpen = ref(false)
const toolKeyword = ref('')
const form = reactive({
  id: 0,
  name: '',
  kind: 'mcp',
  summary: '',
  prompt: '',
  tools: [],
  skillRef: '',
  maxCalls: 8,
})

const editing = computed(() => Boolean(form.id))
const isMcp = computed(() => form.kind === 'mcp')
const isSkill = computed(() => form.kind === 'skill')
const kindLabel = computed(
  () => kinds.value.find((item) => item.value === form.kind)?.label || form.kind
)
const filteredTools = computed(() => {
  const text = toolKeyword.value.trim().toLowerCase()
  if (!text) return tools.value
  return tools.value.filter(
    (item) =>
      item.name.toLowerCase().includes(text) ||
      (item.title || '').toLowerCase().includes(text) ||
      (item.description || '').toLowerCase().includes(text)
  )
})
const selectedTools = computed(() => {
  const byName = new Map(tools.value.map((item) => [item.name, item]))
  return form.tools.map((name) => ({
    name,
    title: byName.get(name)?.title || name,
  }))
})

async function load() {
  if (!teamId.value) return
  loading.value = true
  try {
    const data = await agentApi.modules.list(teamId.value, {
      q: keyword.value.trim(),
      kind: kindFilter.value,
    })
    rows.value = data.results || []
    tools.value = data.tools || []
    kinds.value = data.kinds?.length ? data.kinds : KIND_FALLBACK
    mcpEndpoint.value = data.mcp_endpoint || ''
    canManage.value = !!data.can_manage
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    loading.value = false
  }
}

function resetForm() {
  form.id = 0
  form.name = ''
  form.kind = 'mcp'
  form.summary = ''
  form.prompt = ''
  form.tools = []
  form.skillRef = ''
  form.maxCalls = 8
  toolKeyword.value = ''
}

function openCreate() {
  resetForm()
  modalOpen.value = true
}

function openEdit(row) {
  form.id = row.id
  form.name = row.name || ''
  form.kind = row.kind || 'mcp'
  form.summary = row.summary || ''
  form.prompt = row.prompt || ''
  form.tools = [...(row.tools || [])]
  form.skillRef = row.skill_ref || ''
  form.maxCalls = row.max_calls ?? 8
  toolKeyword.value = ''
  modalOpen.value = true
}

function closeModal() {
  if (busy.value) return
  modalOpen.value = false
}

function toggleTool(name) {
  const index = form.tools.indexOf(name)
  if (index >= 0) form.tools.splice(index, 1)
  else form.tools.push(name)
}

function payload() {
  return {
    name: form.name.trim(),
    kind: form.kind,
    summary: form.summary.trim(),
    prompt: form.prompt,
    tools: isMcp.value ? [...form.tools] : [],
    skill_ref: isSkill.value ? form.skillRef.trim() : '',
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
  if (isMcp.value && !form.tools.length) {
    toast.notify('MCP 模块至少选择一个接口', { tone: 'error' })
    return
  }
  busy.value = true
  try {
    if (editing.value) {
      await agentApi.modules.update(teamId.value, form.id, payload())
      toast.notify('能力模块已保存', { tone: 'success' })
    } else {
      await agentApi.modules.create(teamId.value, payload())
      toast.notify('能力模块已创建', { tone: 'success' })
    }
    modalOpen.value = false
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function remove(row, event) {
  if (!canManage.value) return
  event?.stopPropagation()
  if (
    !window.confirm(
      `确定删除模块「${row.name}」吗？已引用它的智能体仍保留发布快照，但下次保存会去掉该模块。`
    )
  ) {
    return
  }
  try {
    await agentApi.modules.remove(teamId.value, row.id)
    await load()
    toast.notify('模块已删除', { tone: 'success' })
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

function setKindFilter(value) {
  kindFilter.value = value
  load()
}

function kindBadge(row) {
  return row.kind_label || 'MCP 模块'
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
          按类型把能力打包：MCP 模块选一组公共接口，Skill 模块引用技能包，
          其他模块先只挂提示词。智能体新建时直接勾选模块即可复用。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">共 {{ rows.length }} 个模块</span>
        <button v-if="canManage" class="btn btn--primary btn--sm" @click="openCreate">
          新建模块
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="toolbar">
      <div class="toolbar__filters">
        <button
          class="filter"
          :class="{ 'is-active': kindFilter === '' }"
          @click="setKindFilter('')"
        >
          全部
        </button>
        <button
          v-for="item in kinds"
          :key="item.value"
          class="filter"
          :class="{ 'is-active': kindFilter === item.value }"
          @click="setKindFilter(item.value)"
        >
          {{ item.label }}
        </button>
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

    <div v-if="rows.length" class="mod-grid">
      <article
        v-for="row in rows"
        :key="row.id"
        class="mod"
        :class="{ 'is-editable': canManage }"
        @click="canManage && openEdit(row)"
      >
        <div class="mod__head">
          <span class="mod__name">{{ row.name }}</span>
          <span class="chip" :data-kind="row.kind">{{ kindBadge(row) }}</span>
        </div>
        <p class="mod__desc">{{ row.summary || '没有说明。' }}</p>
        <div v-if="row.tool_items?.length" class="mod__tools">
          <span v-for="item in row.tool_items" :key="item.name" class="tool-chip">
            {{ item.title }}
          </span>
        </div>
        <div v-else-if="row.skill_ref" class="mod__tools">
          <span class="tool-chip tool-chip--skill">{{ row.skill_ref }}</span>
        </div>
        <p v-else class="mod__empty">只承载提示词，不绑定接口。</p>
        <div class="mod__foot">
          <span class="u-label u-mono">
            {{ row.slug }} ·
            {{ row.kind === 'mcp' ? `上限 ${row.max_calls} 次` : '按提示词生效' }}
          </span>
          <div class="mod__ops" @click.stop>
            <button v-if="canManage" class="btn btn--quiet btn--sm" @click="openEdit(row)">
              编辑
            </button>
            <button
              v-if="canManage"
              class="btn btn--quiet btn--sm btn--danger"
              @click="remove(row, $event)"
            >
              删除
            </button>
          </div>
        </div>
      </article>
    </div>

    <div v-else-if="!loading" class="empty">
      <p class="u-muted">
        {{
          keyword || kindFilter
            ? '没有匹配的模块。'
            : '还没有能力模块。新建一个：MCP 选接口、Skill 填技能标识，再写清楚什么时候用它们。'
        }}
      </p>
      <button v-if="canManage && !keyword && !kindFilter" class="btn btn--primary btn--sm" @click="openCreate">
        新建模块
      </button>
    </div>

    <Transition name="panel" appear>
      <div v-if="modalOpen" class="overlay overlay--modal" @click.self="closeModal">
        <div class="modal mod-modal">
          <div class="modal__head">
            <div>
              <div class="u-label">{{ editing ? '编辑模块' : '新建模块' }}</div>
              <div class="modal__title">{{ form.name || '能力模块' }}</div>
            </div>
            <button class="btn btn--quiet btn--sm" @click="closeModal">关闭 ×</button>
          </div>

          <div class="field__row">
            <label class="field field--half">
              <span class="field__label">模块类型</span>
              <select v-model="form.kind" class="underline-select">
                <option v-for="item in kinds" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </label>
            <label class="field field--half">
              <span class="field__label">模块名称</span>
              <input v-model="form.name" class="underline-input" placeholder="如：变更集只读上下文" />
            </label>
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

          <template v-if="isMcp">
            <div class="field">
              <div class="field__row">
                <span class="field__label">MCP 接口（公共目录，全部可选）</span>
                <span class="u-label">{{ form.tools.length }} / {{ tools.length }}</span>
              </div>
              <div v-if="selectedTools.length" class="picked">
                <button
                  v-for="item in selectedTools"
                  :key="item.name"
                  class="picked__chip"
                  :title="`移除 ${item.name}`"
                  @click="toggleTool(item.name)"
                >
                  {{ item.title }} ×
                </button>
              </div>
              <input
                v-model="toolKeyword"
                class="underline-input mod__search"
                placeholder="筛选接口名、标题或说明"
              />
              <div class="tool-list">
                <label
                  v-for="tool in filteredTools"
                  :key="tool.name"
                  class="tool-row"
                  :class="{ 'is-on': form.tools.includes(tool.name) }"
                >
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
                <div v-if="!filteredTools.length" class="tool-empty">
                  没有匹配的 MCP 接口。
                </div>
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
          </template>

          <template v-else-if="isSkill">
            <div class="field">
              <span class="field__label">Skill 标识</span>
              <input
                v-model="form.skillRef"
                class="underline-input u-mono"
                placeholder="如：collab-deploy"
              />
              <span class="field__hint">
                技能包或脚本标识，供运行时与外部智能体平台识别；模块提示词说明何时调用它。
              </span>
            </div>
          </template>

          <div class="modal__actions">
            <button class="btn btn--quiet btn--sm" @click="closeModal">取消</button>
            <button
              class="btn btn--primary btn--sm"
              :disabled="busy || !canManage"
              @click="save"
            >
              {{ busy ? '保存中…' : editing ? '保存修改' : `创建${kindLabel}` }}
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
.toolbar__filters { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.filter {
  padding: 3px 10px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: transparent;
  color: var(--ink-2);
  font: inherit;
  font-size: var(--fs-label);
  cursor: pointer;
}
.filter.is-active {
  border-color: color-mix(in srgb, var(--accent) 55%, transparent);
  background: var(--accent-grad-soft);
  color: var(--ink);
}
.toolbar__search { display: flex; align-items: center; gap: var(--space-3); }
.toolbar__search .underline-input { width: 240px; }
/* 列表自身滚动：数量多时不把页面撑高 */
.mod-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: var(--space-3);
  max-height: calc(100vh - 320px);
  overflow-y: auto;
  padding-right: 2px;
}
.mod {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  transition: border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.mod.is-editable { cursor: pointer; }
.mod:hover {
  border-color: var(--line-lit);
  box-shadow: var(--shadow-2);
}
.mod__head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.mod__name { font-weight: 600; }
.mod__desc {
  margin: 0;
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.mod__tools { display: flex; flex-wrap: wrap; gap: 4px; }
.mod__empty { margin: 0; color: var(--ink-3); font-size: 11px; }
.tool-chip {
  padding: 0 6px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--accent-blue) 7%, transparent);
  color: var(--ink-2);
  font-size: 10px;
}
.tool-chip--skill {
  border-color: color-mix(in srgb, var(--accent) 40%, transparent);
  background: var(--accent-grad-soft);
  color: var(--accent);
}
.mod__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  margin-top: auto;
  padding-top: var(--space-2);
  border-top: 1px solid var(--line-hair);
}
.mod__foot .u-label { color: var(--ink-3); font-size: 10px; }
.mod__ops { display: flex; gap: var(--space-1); }
.chip {
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  font-size: 10px;
  color: var(--ink-2);
  white-space: nowrap;
}
.chip[data-kind='skill'] {
  border-color: color-mix(in srgb, var(--accent) 45%, transparent);
  color: var(--accent);
}
.empty {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-3);
  padding: var(--space-12) 0;
}
.mod-modal { width: min(760px, 100%); }
.field { display: flex; flex-direction: column; gap: var(--space-2); margin-bottom: var(--space-4); }
.field--half { flex: 1; min-width: 200px; }
.field__label { font-size: var(--fs-label); color: var(--ink-2); }
.field__row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.field__hint { font-size: var(--fs-label); color: var(--ink-3); line-height: 1.6; }
.mod__prompt { min-height: 96px; max-height: 22vh; resize: vertical; }
.mod__search { margin: var(--space-2) 0; }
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
/* 接口清单公共可选：固定高度内部滚动，弹窗整体不超视口 */
.tool-list {
  max-height: 240px;
  overflow-y: auto;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--bg-sunken) 42%, transparent);
}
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
.tool-row.is-on { background: color-mix(in srgb, var(--accent) 7%, transparent); }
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
.tool-empty { padding: var(--space-3); color: var(--ink-3); font-size: var(--fs-label); }
@media (max-width: 992px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .mod-grid { max-height: none; grid-template-columns: 1fr; }
}
</style>
