<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { iterationApi } from '../../api/iteration'
import {
  PRIORITY_LABELS,
  STATUS_GLYPHS,
  STATUS_LABELS,
  STATUS_TONES,
} from '../../config/constants'
import { useStoryStore } from '../../stores/story'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'
import StoryDrawer from '../story/components/StoryDrawer.vue'

const route = useRoute()
const team = useTeamStore()
const story = useStoryStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const iterations = ref([])
const selectedId = ref(0)
const detail = ref(null)
const loading = ref(false)
const detailLoading = ref(false)
const error = ref('')
const openGroups = ref({})

const createOpen = ref(false)
const createForm = ref({ start_date: '', end_date: '', goal: '' })
const creating = ref(false)
const createError = ref('')

const groups = computed(() => detail.value?.groups || [])
const currentCounts = computed(() => detail.value?.counts || null)
const activeIteration = computed(
  () => iterations.value.find((row) => row.id === selectedId.value) || null
)

function groupKey(group) {
  return group.assignee?.id || 0
}

function isOpen(group) {
  return openGroups.value[groupKey(group)] !== false
}

function toggleGroup(group) {
  openGroups.value = {
    ...openGroups.value,
    [groupKey(group)]: !isOpen(group),
  }
}

function statusGlyph(status) {
  return STATUS_GLYPHS[status] || '○'
}

function statusLabel(status) {
  return STATUS_LABELS[status] || status
}

function priorityLabel(value) {
  return PRIORITY_LABELS[value] || value
}

function formatDate(value) {
  if (!value) return '—'
  return String(value).replaceAll('-', '.')
}

async function loadDetail() {
  if (!teamId.value || !selectedId.value) {
    detail.value = null
    return
  }
  detailLoading.value = true
  try {
    detail.value = await iterationApi.detail(teamId.value, selectedId.value)
    const next = {}
    for (const group of detail.value.groups || []) {
      next[groupKey(group)] = true
    }
    openGroups.value = next
  } catch (err) {
    detail.value = null
    toast.notify(err.message, { tone: 'error' })
  } finally {
    detailLoading.value = false
  }
}

async function reload() {
  if (!teamId.value) return
  loading.value = true
  error.value = ''
  try {
    iterations.value = await iterationApi.list(teamId.value)
    if (!iterations.value.length) {
      selectedId.value = 0
      detail.value = null
      return
    }
    const stillThere = iterations.value.some((row) => row.id === selectedId.value)
    if (!stillThere) {
      const active = iterations.value.find((row) => row.status === 'active')
      selectedId.value = active?.id || iterations.value[0].id
    }
    await loadDetail()
  } catch (err) {
    error.value = err.message
    toast.notify(err.message, { tone: 'error' })
  } finally {
    loading.value = false
  }
}

function selectIteration(row) {
  if (row.id === selectedId.value) return
  selectedId.value = row.id
  loadDetail()
}

async function openStory(row) {
  try {
    await story.openDetail(teamId.value, row.id)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

function isoDate(value) {
  const date = new Date(value)
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function openCreate() {
  const today = new Date()
  const weekday = today.getDay() || 7
  const monday = new Date(today)
  monday.setDate(today.getDate() - weekday + 1)
  const friday = new Date(monday)
  friday.setDate(monday.getDate() + 4)
  createForm.value = {
    start_date: isoDate(monday),
    end_date: isoDate(friday),
    goal: '',
  }
  createError.value = ''
  createOpen.value = true
}

async function submitCreate() {
  if (!createForm.value.start_date || !createForm.value.end_date) {
    createError.value = '请选择开始与结束日期'
    return
  }
  if (createForm.value.end_date < createForm.value.start_date) {
    createError.value = '结束日期不能早于开始日期'
    return
  }
  creating.value = true
  createError.value = ''
  try {
    const created = await iterationApi.create(teamId.value, {
      start_date: createForm.value.start_date,
      end_date: createForm.value.end_date,
      goal: createForm.value.goal.trim(),
    })
    createOpen.value = false
    selectedId.value = created.id
    await reload()
    toast.notify(`已创建迭代 ${created.name}`)
  } catch (err) {
    createError.value = err.message
  } finally {
    creating.value = false
  }
}

onMounted(reload)
watch(() => team.epoch, reload)
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div class="page__title-block">
        <nav class="page__crumb u-label" aria-label="面包屑">协作平台 / 项目管理 / 迭代</nav>
        <h1 class="display">迭代</h1>
        <p class="page__lead u-muted">
          左侧是迭代时间盒，中间按负责人展开需求单与缺陷单；验收标准放在卡片底部。
        </p>
      </div>
      <div class="page__meta">
        <div class="page__meta-cell">
          <span class="u-label">迭代总数</span>
          <span class="u-num page__meta-num">{{ iterations.length }}</span>
        </div>
        <div class="page__meta-cell">
          <span class="u-label">当前迭代</span>
          <span class="u-mono">{{ activeIteration?.name || '—' }}</span>
        </div>
        <div class="page__meta-cell">
          <span class="u-label">完成率</span>
          <span class="u-num page__meta-num">
            {{ currentCounts ? `${currentCounts.percent}%` : '—' }}
          </span>
        </div>
      </div>
    </div>
    <div class="page__rule"></div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">迭代看板没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="reload">重试加载</button>
    </div>

    <div v-else class="iteration-layout">
      <aside class="iteration-rail" data-tour="iteration-rail">
        <div class="iteration-rail__head">
          <span class="u-label">迭代列表</span>
          <button
            v-if="team.canManage"
            class="btn btn--quiet btn--sm"
            data-tour="iteration-create"
            @click="openCreate"
          >
            ＋ 新建
          </button>
        </div>

        <div v-if="loading && !iterations.length" class="iteration-rail__hint u-label">
          正在读取迭代…
        </div>
        <div v-else-if="!iterations.length" class="iteration-rail__hint">
          <div class="u-label">还没有迭代</div>
          <div class="iteration-rail__hint-text">
            由团队管理员新建一个时间盒，再把需求单与缺陷单归入其中。
          </div>
        </div>

        <button
          v-for="row in iterations"
          :key="row.id"
          class="iteration-box"
          :class="{ 'is-active': row.id === selectedId }"
          @click="selectIteration(row)"
        >
          <div class="iteration-box__top">
            <span class="iteration-box__name u-mono">{{ row.name }}</span>
          </div>
          <div class="iteration-box__bar">
            <span :style="{ width: `${row.counts?.percent || 0}%` }"></span>
          </div>
          <div class="iteration-box__meta">
            <span class="iteration-box__percent u-num">{{ row.counts?.percent || 0 }}%</span>
            <span class="iteration-box__status" :data-status="row.status">
              {{ row.status_label }}
            </span>
            <span class="iteration-box__count u-mono">
              {{ row.counts?.done || 0 }}/{{ row.counts?.total || 0 }}
            </span>
          </div>
          <div class="iteration-box__cats u-label">
            需求 {{ row.counts?.story?.done || 0 }}/{{ row.counts?.story?.total || 0 }}
            · 缺陷 {{ row.counts?.bug?.done || 0 }}/{{ row.counts?.bug?.total || 0 }}
          </div>
        </button>
      </aside>

      <section class="iteration-main" data-tour="iteration-main">
        <div v-if="!detail" class="state-block">
          <div class="state-block__title">选择一个迭代</div>
          <div class="state-block__desc">
            左侧点选迭代后，这里会按负责人列出该迭代下的需求单与缺陷单。
          </div>
        </div>

        <template v-else>
          <header class="iteration-main__head">
            <div>
              <div class="u-label">迭代 {{ detail.name }}</div>
              <h2 class="iteration-main__title">
                {{ detail.goal || '未填写迭代目标' }}
              </h2>
              <div class="iteration-main__range u-mono">
                {{ formatDate(detail.start_date) }} → {{ formatDate(detail.end_date) }}
                <span class="iteration-box__status" :data-status="detail.status">
                  {{ detail.status_label }}
                </span>
              </div>
            </div>
            <div class="iteration-main__stats">
              <div>
                <span class="u-label">进度</span>
                <span class="u-num">{{ detail.counts?.percent || 0 }}%</span>
              </div>
              <div>
                <span class="u-label">完成 / 总数</span>
                <span class="u-mono">
                  {{ detail.counts?.done || 0 }}/{{ detail.counts?.total || 0 }}
                </span>
              </div>
              <div>
                <span class="u-label">需求 / 缺陷</span>
                <span class="u-mono">
                  {{ detail.counts?.story?.total || 0 }} / {{ detail.counts?.bug?.total || 0 }}
                </span>
              </div>
            </div>
          </header>

          <div v-if="detailLoading" class="iteration-main__hint u-label">正在读取负责人分组…</div>

          <div v-else-if="!groups.length" class="state-block">
            <div class="state-block__title">这个迭代还没有单据</div>
            <div class="state-block__desc">
              新建需求单或缺陷单时选择该迭代，单据就会出现在对应负责人的分组里。
            </div>
          </div>

          <div v-else class="assignee-list" data-tour="iteration-groups">
            <section
              v-for="(group, groupIndex) in groups"
              :key="groupKey(group)"
              class="assignee-group"
              :class="{ 'is-collapsed': !isOpen(group) }"
            >
              <button
                class="assignee-group__head"
                type="button"
                :aria-expanded="isOpen(group)"
                @click="toggleGroup(group)"
              >
                <span class="assignee-group__avatar">
                  {{ (group.assignee?.display_name || group.assignee?.username || '未').slice(0, 1) }}
                </span>
                <span class="assignee-group__who">
                  <span class="assignee-group__name">
                    {{ group.assignee?.username || '未分配' }}
                    <template v-if="group.assignee">（{{ group.assignee.display_name }}）</template>
                  </span>
                  <span class="assignee-group__stats u-label">
                    需求 {{ group.story.done }}/{{ group.story.total }}
                    · 缺陷 {{ group.bug.done }}/{{ group.bug.total }}
                    · 共 {{ group.total }} 条
                  </span>
                </span>
                <span class="assignee-group__progress u-mono">
                  {{ group.total ? Math.round((group.done * 100) / group.total) : 0 }}%
                </span>
                <span class="assignee-group__chevron" aria-hidden="true">
                  {{ isOpen(group) ? '▾' : '▸' }}
                </span>
              </button>

              <div v-show="isOpen(group)" class="ticket-list">
                <article
                  v-for="(item, itemIndex) in group.items"
                  :key="item.id"
                  class="ticket-card"
                  role="button"
                  tabindex="0"
                  @click="openStory(item)"
                  @keydown.enter="openStory(item)"
                  @keydown.space.prevent="openStory(item)"
                >
                  <div class="ticket-card__title-row">
                    <span
                      class="kind-box"
                      :data-kind="item.category === 'bug' ? 'bug' : 'story'"
                    >
                      {{ item.category === 'bug' ? 'bug' : 'story' }}
                    </span>
                    <span class="ticket-card__title">{{ item.title }}</span>
                  </div>

                  <div class="ticket-card__meta">
                    <span class="u-mono ticket-card__no">{{ item.story_no }}</span>
                    <span
                      class="status-chip"
                      :data-tone="STATUS_TONES[item.status] || 'planning'"
                    >
                      <span class="status-chip__glyph">{{ statusGlyph(item.status) }}</span>
                      {{ statusLabel(item.status) }}
                    </span>
                    <span class="ticket-card__priority">
                      {{ priorityLabel(item.priority) }}优先级
                    </span>
                    <span class="ticket-card__type u-mono">{{ item.type }}</span>
                  </div>

                  <div
                    class="ticket-card__acceptance"
                    :data-tour="groupIndex === 0 && itemIndex === 0 ? 'ticket-acceptance' : null"
                  >
                    <div class="ticket-card__acceptance-label">
                      验收标准
                      <span class="u-label">
                        {{ (item.acceptance_criteria || []).length }} 条
                      </span>
                    </div>
                    <ol v-if="(item.acceptance_criteria || []).length">
                      <li
                        v-for="(criterion, index) in item.acceptance_criteria"
                        :key="index"
                      >
                        {{ criterion.text || criterion }}
                      </li>
                    </ol>
                    <div v-else class="ticket-card__acceptance-empty">
                      未填写验收标准
                    </div>
                  </div>
                </article>
              </div>
            </section>
          </div>
        </template>
      </section>
    </div>

    <StoryDrawer :team-id="teamId" @reload="reload" />

    <Transition name="panel" appear>
      <div v-if="createOpen" class="overlay overlay--modal" @click.self="createOpen = false">
        <div class="modal">
          <div class="modal__head">
            <div>
              <div class="u-label">新建迭代</div>
              <div class="modal__title">圈定一个时间盒</div>
            </div>
            <button class="btn btn--quiet btn--sm" @click="createOpen = false">
              关闭 ×
            </button>
          </div>

          <form @submit.prevent="submitCreate">
            <div class="meta-grid">
              <div class="field">
                <label class="field__label" for="iteration-start">开始日期</label>
                <input
                  id="iteration-start"
                  v-model="createForm.start_date"
                  type="date"
                  class="underline-input"
                />
              </div>
              <div class="field">
                <label class="field__label" for="iteration-end">结束日期</label>
                <input
                  id="iteration-end"
                  v-model="createForm.end_date"
                  type="date"
                  class="underline-input"
                />
              </div>
            </div>

            <div class="field">
              <label class="field__label" for="iteration-goal">迭代目标</label>
              <input
                id="iteration-goal"
                v-model="createForm.goal"
                class="underline-input"
                maxlength="200"
                placeholder="例如：冲刺交付迭代看板与缺陷模块"
              />
              <div class="field__hint">名称自动取日期区间，如 20261207-20261211</div>
            </div>

            <div v-if="createError" class="field__error" style="margin-bottom: var(--space-4)">
              {{ createError }}
            </div>

            <div class="create-actions">
              <button type="button" class="btn btn--quiet" @click="createOpen = false">
                取消
              </button>
              <button type="submit" class="btn btn--primary" :disabled="creating">
                {{ creating ? '保存中…' : '创建迭代' }}
              </button>
            </div>
          </form>
        </div>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-8) var(--margin) var(--space-12);
}
.page__head {
  display: grid;
  grid-template-columns: 8fr 4fr;
  gap: var(--gutter);
  align-items: end;
  padding-bottom: var(--space-6);
}
.page__crumb {
  margin-bottom: var(--space-4);
}
.page__lead {
  margin-top: var(--space-2);
}
.page__meta {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-4);
  text-align: right;
}
.page__meta-cell {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  text-align: right;
  white-space: nowrap;
}
.page__meta-num {
  font-size: var(--fs-h2);
  line-height: var(--lh-h2);
}
.page__rule {
  height: 1px;
  background: var(--line-hair);
  margin-bottom: var(--space-4);
}

.iteration-layout {
  display: grid;
  grid-template-columns: 272px minmax(0, 1fr);
  gap: var(--space-6);
  align-items: start;
}
.iteration-rail {
  position: sticky;
  top: calc(var(--topbar-h) + var(--space-4));
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.iteration-rail__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding-bottom: var(--space-2);
}
.iteration-rail__hint {
  padding: var(--space-4);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-lg);
  color: var(--ink-2);
}
.iteration-rail__hint-text {
  margin-top: var(--space-2);
  font-size: var(--fs-label);
  line-height: 1.7;
  color: var(--ink-2);
}

.iteration-box {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-4);
  border: 1px solid var(--line-base);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  color: var(--ink);
  text-align: left;
  transition: border-color var(--t-hover) var(--ease-standard),
    transform var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.iteration-box:hover {
  border-color: color-mix(in srgb, var(--accent) 46%, var(--line-base));
  transform: translateY(-1px);
}
.iteration-box.is-active {
  border-color: color-mix(in srgb, var(--accent) 72%, transparent);
  box-shadow: var(--shadow-glow);
}
.iteration-box__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}
.iteration-box__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-body);
  font-weight: 600;
  letter-spacing: 0.02em;
}
.iteration-box__status {
  padding: 1px 8px;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-pill);
  color: var(--ink-2);
  font-size: 11px;
  line-height: 18px;
  white-space: nowrap;
}
.iteration-box__status[data-status="active"] {
  border-color: color-mix(in srgb, var(--accent) 52%, transparent);
  background: color-mix(in srgb, var(--accent) 12%, transparent);
  color: var(--accent-strong);
}
.iteration-box__status[data-status="closed"] {
  color: var(--ink-3);
}
.iteration-box__bar {
  height: 4px;
  border-radius: var(--radius-pill);
  background: var(--line-hair);
  overflow: hidden;
}
.iteration-box__bar > span {
  display: block;
  height: 100%;
  border-radius: var(--radius-pill);
  background: var(--accent-grad);
  transition: width var(--t-panel) var(--ease-out);
}
.iteration-box__meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--space-2);
}
.iteration-box__percent {
  font-size: 22px;
  font-weight: 650;
  line-height: 1;
}
.iteration-box__count {
  color: var(--ink-2);
}
.iteration-box__cats {
  color: var(--ink-2);
  letter-spacing: 0.02em;
}

.iteration-main {
  min-width: 0;
}
.iteration-main__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-6);
  padding: var(--space-4) var(--space-5);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
}
.iteration-main__title {
  margin-top: var(--space-1);
  font-size: var(--fs-h2);
  line-height: var(--lh-h2);
}
.iteration-main__range {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-top: var(--space-2);
  color: var(--ink-2);
}
.iteration-main__stats {
  display: flex;
  gap: var(--space-6);
  text-align: right;
  white-space: nowrap;
}
.iteration-main__stats > div {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}
.iteration-main__stats .u-num {
  font-size: 20px;
  font-weight: 650;
}
.iteration-main__hint {
  padding: var(--space-6) 0;
}

.assignee-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  margin-top: var(--space-4);
}
.assignee-group {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  overflow: hidden;
}
.assignee-group__head {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto auto;
  align-items: center;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-3) var(--space-4);
  border: 0;
  background: transparent;
  color: var(--ink);
  text-align: left;
}
.assignee-group__head:hover {
  background: color-mix(in srgb, var(--ink) 4%, transparent);
}
.assignee-group__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: var(--radius-pill);
  border: 1px solid color-mix(in srgb, var(--accent) 44%, transparent);
  background: color-mix(in srgb, var(--accent) 14%, transparent);
  color: var(--accent-strong);
  font-weight: 650;
}
.assignee-group__who {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.assignee-group__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}
.assignee-group__stats {
  color: var(--ink-2);
  letter-spacing: 0.02em;
}
.assignee-group__progress {
  color: var(--ink-2);
}
.assignee-group__chevron {
  color: var(--ink-2);
  font-size: 12px;
}

.ticket-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: 0 var(--space-4) var(--space-4);
}
.ticket-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-3) var(--space-4) 0;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  cursor: pointer;
  transition: border-color var(--t-hover) var(--ease-standard),
    transform var(--t-hover) var(--ease-standard);
}
.ticket-card:hover,
.ticket-card:focus-visible {
  border-color: color-mix(in srgb, var(--accent) 56%, var(--line-base));
  transform: translateX(2px);
}
.ticket-card__title-row {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2);
  min-width: 0;
}
.ticket-card__title {
  font-weight: 600;
  line-height: 1.55;
}
.ticket-card__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-3);
  color: var(--ink-2);
  font-size: var(--fs-label);
}
.ticket-card__no {
  color: var(--accent);
}
.ticket-card__priority,
.ticket-card__type {
  color: var(--ink-2);
}

/* 验收标准固定在卡片底部：压在背景上，正文用黑白高对比，不用灰 */
.ticket-card__acceptance {
  margin: 0 calc(var(--space-4) * -1);
  padding: var(--space-3) var(--space-4);
  border-top: 1px dashed var(--line-base);
  border-radius: 0 0 var(--radius-md) var(--radius-md);
  background: var(--bg-sunken);
  color: var(--ink);
}
.ticket-card__acceptance-label {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-1);
  font-size: var(--fs-label);
  font-weight: 600;
  color: var(--ink);
}
.ticket-card__acceptance-label .u-label {
  color: var(--ink-2);
}
.ticket-card__acceptance ol {
  margin: 0;
  padding-left: 18px;
  color: var(--ink);
  font-size: var(--fs-label);
  line-height: 1.75;
}
.ticket-card__acceptance li::marker {
  color: var(--accent);
  font-family: var(--font-mono);
}
.ticket-card__acceptance-empty {
  color: var(--ink-2);
  font-size: var(--fs-label);
}
.create-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-3);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}

@media (max-width: 1100px) {
  .iteration-layout {
    grid-template-columns: 1fr;
  }
  .iteration-rail {
    position: static;
  }
  .iteration-box {
    width: 100%;
  }
}
@media (max-width: 992px) {
  .page__head {
    grid-template-columns: 1fr;
  }
  .page__meta,
  .page__meta-cell {
    text-align: left;
  }
  .iteration-main__head {
    flex-direction: column;
  }
  .iteration-main__stats {
    text-align: left;
  }
}
</style>
