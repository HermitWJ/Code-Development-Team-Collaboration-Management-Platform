<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { codeApi } from '../../api/code'
import { reviewApi } from '../../api/review'
import {
  REVIEW_STATUS_LABELS,
  REVIEW_STATUS_OPTIONS,
  REVIEW_STATUS_TONES,
  formatTime,
} from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { useReviewInboxStore } from '../../stores/review'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()
const reviewInbox = useReviewInboxStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const rows = ref([])
const summary = ref({ total: 0, in_review: 0, changes_requested: 0, approved: 0, open_comments: 0 })
const loading = ref(false)
const error = ref('')
const statusFilter = ref('')
const keyword = ref('')

const creating = ref(false)
const createBusy = ref(false)
const createError = ref('')
const branchOptions = ref([])
const storyOptions = ref([])
const createForm = ref({ branch_name: '', story_id: '', assignee_id: '' })

// 评审对接人只能是评审角色；普通成员不能下结论
const reviewers = computed(() =>
  team.members
    .filter((row) => ['owner', 'acceptor'].includes(row.role))
    .map((row) => row.user)
)

async function load() {
  if (!teamId.value) return
  loading.value = true
  try {
    const data = await reviewApi.list(teamId.value, {
      project_id: project.currentProjectId || undefined,
      status: statusFilter.value || undefined,
    })
    rows.value = data.results || []
    summary.value = data.summary || summary.value
    error.value = ''
    await reviewInbox.refresh(teamId.value)
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => team.epoch, load)
watch(() => project.epoch, load)
watch(statusFilter, load)

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return rows.value
  return rows.value.filter(
    (row) =>
      row.branch_name.toLowerCase().includes(text) ||
      (row.title || '').toLowerCase().includes(text) ||
      (row.story_brief?.story_no || '').toLowerCase().includes(text) ||
      (row.story_brief?.title || '').toLowerCase().includes(text)
  )
})

function readiness(row) {
  if (row.ready) return { label: '可合并', tone: 'ok' }
  if (row.open_comments) return { label: `${row.open_comments} 条未解决`, tone: 'bad' }
  if (row.status === 'changes_requested') return { label: '待修改', tone: 'warn' }
  return { label: '待评审', tone: 'idle' }
}

function openDetail(row) {
  router.push({
    name: 'code-review-detail',
    params: { teamId: teamId.value, changeSetId: row.id },
  })
}

function openStory(row) {
  if (!row.story_brief?.id) return
  router.push({
    name: 'stories',
    params: { teamId: teamId.value },
    query: { story: row.story_brief.id },
  })
}

function openInboxItem(item) {
  router.push({
    name: 'code-review-detail',
    params: { teamId: teamId.value, changeSetId: item.change_set_id },
  })
}

async function openCreate() {
  createError.value = ''
  createForm.value = { branch_name: '', story_id: '', assignee_id: '' }
  creating.value = true
  if (!project.currentProjectId) {
    createError.value = '请先在顶部选择一个项目'
    return
  }
  try {
    const data = await codeApi.storyBranches(teamId.value, {
      project_id: project.currentProjectId,
    })
    branchOptions.value = (data.branches || []).map((row) => row.name)
    storyOptions.value = data.stories || []
    if (branchOptions.value.length === 1) {
      createForm.value.branch_name = branchOptions.value[0]
      onBranchChange()
    }
  } catch (err) {
    createError.value = err.message
  }
}

function onBranchChange() {
  const matched = storyOptions.value.find(
    (row) => row.branch_name === createForm.value.branch_name
  )
  createForm.value.story_id = matched ? matched.id : ''
}

async function submitCreate() {
  if (!createForm.value.branch_name.trim()) {
    createError.value = '请选择或填写开发分支'
    return
  }
  createBusy.value = true
  createError.value = ''
  try {
    const created = await reviewApi.create(teamId.value, {
      project_id: project.currentProjectId,
      branch_name: createForm.value.branch_name.trim(),
      story_id: createForm.value.story_id || null,
      assignee_id: createForm.value.assignee_id || null,
    })
    creating.value = false
    toast.notify(`变更集已就绪：${created.branch_name} · ${created.files_changed} 个文件`)
    router.push({
      name: 'code-review-detail',
      params: { teamId: teamId.value, changeSetId: created.id },
    })
  } catch (err) {
    createError.value = err.message
  } finally {
    createBusy.value = false
  }
}
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 代码工程 / 代码评审</nav>
        <h1 class="display">代码评审</h1>
        <p class="u-muted page__lead">
          以「分支相对基线的一次变更」为评审对象：人工结论 + 行级意见 + 发布门禁，全部挂在需求单上。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">{{ project.currentProject?.name || '全部项目' }}</span>
        <button class="btn btn--primary btn--sm" @click="openCreate">创建变更集</button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="kpis">
      <div><span class="u-label">变更集</span><span class="u-num">{{ summary.total }}</span></div>
      <div><span class="u-label">评审中</span><span class="u-num">{{ summary.in_review }}</span></div>
      <div><span class="u-label">待修改</span><span class="u-num warn">{{ summary.changes_requested }}</span></div>
      <div><span class="u-label">已通过</span><span class="u-num ok">{{ summary.approved }}</span></div>
      <div><span class="u-label">未解决意见</span><span class="u-num bad">{{ summary.open_comments }}</span></div>
    </div>

    <section class="workbench" data-tour="review-inbox">
      <div class="wb">
        <div class="wb__head">
          <div>
            <span class="u-label">评审方视角</span>
            <h2 class="wb__title">待我评审</h2>
          </div>
          <span class="wb__count">{{ reviewInbox.pendingCount }}</span>
        </div>
        <div v-if="!reviewInbox.reviewItems.length" class="wb__empty">
          当前没有需要你下结论的变更集。
        </div>
        <button
          v-for="item in reviewInbox.reviewItems"
          :key="item.change_set_id"
          class="wb__item"
          @click="openInboxItem(item)"
        >
          <span class="wb__item-main">
            <span class="u-mono wb__story">{{ item.story_no || '未关联单' }}</span>
            <span class="wb__name">{{ item.title }}</span>
          </span>
          <span class="u-mono wb__branch">{{ item.branch_name }}</span>
          <span class="wb__reason">{{ item.reason }}</span>
          <span class="wb__go">评审 →</span>
        </button>
        <div class="wb__foot">评审通过后进入需求单验收环节</div>
      </div>

      <div class="wb wb--action">
        <div class="wb__head">
          <div>
            <span class="u-label">被评审方视角</span>
            <h2 class="wb__title">待我处理</h2>
          </div>
          <span class="wb__count is-action">{{ reviewInbox.actionCount }}</span>
        </div>
        <div v-if="!reviewInbox.actionItems.length" class="wb__empty">
          没有待你修改或回应的评审意见。
        </div>
        <button
          v-for="item in reviewInbox.actionItems"
          :key="item.change_set_id"
          class="wb__item"
          @click="openInboxItem(item)"
        >
          <span class="wb__item-main">
            <span class="u-mono wb__story">{{ item.story_no || '未关联单' }}</span>
            <span class="wb__name">{{ item.title }}</span>
          </span>
          <span class="u-mono wb__branch">{{ item.branch_name }}</span>
          <span class="wb__reason">{{ item.reason }}</span>
          <span class="wb__go">处理 →</span>
        </button>
        <div class="wb__foot">处理后回到评审方「待我评审」</div>
      </div>
    </section>

    <section class="card" data-tour="review-list">
      <div class="card__head">
        <h2 class="card__title">评审队列</h2>
        <div class="filters">
          <input
            v-model="keyword"
            class="underline-input search"
            placeholder="搜分支 / 需求单 / 标题"
          />
          <select v-model="statusFilter" class="underline-select status-select">
            <option v-for="item in REVIEW_STATUS_OPTIONS" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
          <button class="btn btn--sm" @click="load">刷新</button>
        </div>
      </div>

      <div v-if="loading" class="u-muted empty-tip">正在读取变更集…</div>
      <div v-else-if="error" class="state-block">
        <div class="state-block__title">评审队列没能加载</div>
        <div class="state-block__desc">{{ error }}</div>
        <button class="btn" @click="load">重试</button>
      </div>
      <div v-else-if="!filtered.length" class="state-block">
        <div class="state-block__title">还没有变更集</div>
        <div class="state-block__desc">
          点右上角「创建变更集」，选一个开发分支即可基于镜像仓库算出相对基线的改动。
        </div>
      </div>

      <div v-else class="table-wrap">
        <table class="data-table review-table">
          <thead>
            <tr>
              <th scope="col">状态</th>
              <th scope="col">变更</th>
              <th scope="col">需求单</th>
              <th scope="col">HEAD</th>
              <th class="num" scope="col">规模</th>
              <th scope="col">就绪度</th>
              <th scope="col">更新</th>
              <th class="num" scope="col">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in filtered" :key="row.id">
              <td>
                <span class="status-chip" :data-tone="REVIEW_STATUS_TONES[row.status] || 'planning'">
                  {{ REVIEW_STATUS_LABELS[row.status] || row.status }}
                </span>
              </td>
              <td>
                <button class="link-btn u-mono" @click="openDetail(row)">
                  {{ row.branch_name }} →
                </button>
                <span class="u-mono row-sub">{{ row.story_brief?.title || row.title || row.project_name }}</span>
              </td>
              <td>
                <button
                  v-if="row.story_brief"
                  class="link-btn u-mono"
                  @click="openStory(row)"
                >
                  {{ row.story_brief.story_no }} ↗
                </button>
                <span v-else class="u-muted">—</span>
              </td>
              <td class="u-mono">{{ row.short_head_sha || '—' }}</td>
              <td class="num u-mono">
                <span class="ok">+{{ row.additions }}</span> /
                <span class="bad">−{{ row.deletions }}</span>
                <div class="row-sub">{{ row.files_changed }} 个文件</div>
              </td>
              <td>
                <span class="ready" :data-tone="readiness(row).tone">{{ readiness(row).label }}</span>
              </td>
              <td class="u-mono row-sub">{{ formatTime(row.updated_at) }}</td>
              <td class="num">
                <button class="btn btn--quiet btn--sm" @click="openDetail(row)">进入评审</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <Transition name="panel" appear>
      <div v-if="creating" class="overlay overlay--modal" @click.self="creating = false">
        <div class="modal">
          <div class="modal__head">
            <div>
              <div class="u-label">创建变更集</div>
              <div class="modal__title">选一条开发分支发起评审</div>
            </div>
            <button class="btn btn--quiet btn--sm" @click="creating = false">关闭 ×</button>
          </div>

          <p class="u-muted" style="margin-bottom: var(--space-8)">
            平台会从镜像仓库实时计算该分支相对基线（{{ project.currentProject?.main_branch || 'main' }}）的改动；
            同一分支已有未结束的变更集时会原地刷新，不重复建单。
          </p>

          <form @submit.prevent="submitCreate">
            <div class="field">
              <label class="field__label" for="review-branch">开发分支 <em>*</em></label>
              <select
                v-if="branchOptions.length"
                id="review-branch"
                v-model="createForm.branch_name"
                class="underline-select u-mono"
                @change="onBranchChange"
              >
                <option value="">请选择</option>
                <option v-for="name in branchOptions" :key="name" :value="name">{{ name }}</option>
              </select>
              <input
                v-else
                id="review-branch"
                v-model="createForm.branch_name"
                class="underline-input u-mono"
                placeholder="feature/STAR-1024"
              />
              <div class="field__hint">
                分支需已在镜像仓库里；找不到分支时先到「需求单分支」页同步一次。
              </div>
            </div>
            <div class="field">
              <label class="field__label" for="review-story">关联需求单</label>
              <select id="review-story" v-model="createForm.story_id" class="underline-select">
                <option value="">不关联</option>
                <option v-for="story in storyOptions" :key="story.id" :value="story.id">
                  {{ story.story_no }} · {{ story.title }}
                </option>
              </select>
            </div>
            <div class="field">
              <label class="field__label" for="review-assignee">评审对接人</label>
              <select id="review-assignee" v-model="createForm.assignee_id" class="underline-select">
                <option value="">不指定</option>
                <option v-for="user in reviewers" :key="user.id" :value="user.id">
                  {{ user.display_name }}
                </option>
              </select>
            </div>
            <div v-if="createError" class="field__error">{{ createError }}</div>
            <div class="modal__actions">
              <button type="button" class="btn btn--quiet" @click="creating = false">取消</button>
              <button type="submit" class="btn btn--primary" :disabled="createBusy">
                {{ createBusy ? '计算变更中…' : '创建并进入评审' }}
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
.page__lead { margin-top: var(--space-2); }
.page__head-right { display: flex; align-items: center; gap: var(--space-3); }
.page__rule { height: 1px; background: linear-gradient(90deg, color-mix(in srgb, var(--accent) 52%, transparent), color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%, var(--line-hair) 82%); margin-bottom: var(--space-8); }
.kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(138px, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-6);
}
.kpis > div {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  transition: border-color var(--t-hover) var(--ease-standard);
}
.kpis > div:hover {
  border-color: var(--line-lit);
}
.workbench {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
  margin-bottom: var(--space-6);
}
.wb {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-4);
  display: flex;
  flex-direction: column;
}
.wb--action { border-left: 3px solid var(--status-pending-accept); }
.wb__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-2);
}
.wb__title { font-size: var(--fs-h2); line-height: var(--lh-h2); font-weight: 600; }
.wb__count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  height: 24px;
  padding: 0 6px;
  border-radius: 12px;
  background: var(--accent);
  color: var(--accent-ink);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 600;
}
.wb__count.is-action { background: var(--status-pending-accept); color: #fff; }
.wb__empty { padding: var(--space-4) 0; color: var(--ink-3); font-size: var(--fs-label); }
.wb__item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 120px minmax(0, 140px) 54px;
  align-items: center;
  gap: var(--space-2);
  width: 100%;
  padding: var(--space-2) 0;
  border: 0;
  border-bottom: 1px solid var(--line-hair);
  background: transparent;
  text-align: left;
  font-size: var(--fs-label);
}
.wb__item:hover { background: var(--bg-sunken); }
.wb__item-main { min-width: 0; display: flex; align-items: baseline; gap: var(--space-2); }
.wb__story { color: var(--accent); flex: 0 0 auto; }
.wb__name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink); }
.wb__branch { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink-3); font-size: 11px; }
.wb__reason { color: var(--status-pending-accept); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wb__go { color: var(--ink-2); font-size: 11px; white-space: nowrap; text-align: right; }
.wb__foot {
  margin-top: auto;
  padding-top: var(--space-3);
  font-size: 11px;
  color: var(--ink-3);
}
.card {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-6);
}
.card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-4);
}
.card__title { font-size: var(--fs-h2); line-height: var(--lh-h2); font-weight: 600; }
.filters { display: flex; align-items: center; gap: var(--space-3); }
.search { width: 220px; }
.status-select { width: 120px; }
.review-table { min-width: 1020px; }
.link-btn {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
}
.link-btn:hover { text-decoration: underline; }
.row-sub { margin-top: 2px; font-size: 11px; color: var(--ink-3); }
.ready {
  padding: 1px 8px;
  border: 1px solid var(--line-base);
  font-size: 11px;
}
.ready[data-tone="ok"] { color: var(--status-released); border-color: var(--status-released); }
.ready[data-tone="bad"] { color: var(--signal-error); border-color: var(--signal-error); }
.ready[data-tone="warn"] { color: var(--status-pending-accept); border-color: var(--status-pending-accept); }
.ready[data-tone="idle"] { color: var(--ink-3); }
.ok { color: var(--status-released); }
.bad { color: var(--signal-error); }
.warn { color: var(--status-pending-accept); }
.empty-tip { padding: var(--space-4) 0; }
.modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-3);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
@media (max-width: 992px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .filters { flex-wrap: wrap; }
  .workbench { grid-template-columns: 1fr; }
  .wb__item { grid-template-columns: minmax(0, 1fr) 90px 48px; }
  .wb__branch { display: none; }
}
</style>
