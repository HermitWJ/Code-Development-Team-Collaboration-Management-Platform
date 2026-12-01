<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { reviewApi } from '../../api/review'
import { storyApi } from '../../api/story'
import {
  REVIEW_STATUS_LABELS,
  REVIEW_STATUS_TONES,
  SEVERITY_OPTIONS,
  formatTime,
} from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { useReviewInboxStore } from '../../stores/review'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'
import { useUserStore } from '../../stores/user'
import ReviewCommentCard from './components/ReviewCommentCard.vue'

const route = useRoute()
const router = useRouter()
const project = useProjectStore()
const team = useTeamStore()
const toast = useToastStore()
const user = useUserStore()
const reviewInbox = useReviewInboxStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const changeSetId = computed(() => Number(route.params.changeSetId) || 0)

const detail = ref(null)
const loading = ref(false)
const error = ref('')
const activeTab = ref('files')

const activePath = ref('')
const patch = ref('')
const patchLoading = ref(false)
const patchError = ref('')

const commentTarget = ref(null)
const commentBody = ref('')
const commentSeverity = ref('p2')
const commentBusy = ref(false)

const reviewVerdict = ref('approve')
const reviewSummary = ref('')
const reviewBusy = ref(false)
const gateComments = ref([])
const acceptBusy = ref(false)

const comments = computed(() => detail.value?.comments || [])
const reviews = computed(() => detail.value?.reviews || [])
const readiness = computed(() => detail.value?.readiness || { items: [], ready: false })
const files = computed(() => detail.value?.files || [])
const commits = computed(() => detail.value?.commits || [])
const parsed = computed(() => parsePatch(patch.value))
const openCount = computed(() => comments.value.filter((row) => !row.resolved).length)

const canAbandon = computed(() => {
  if (!detail.value) return false
  return team.canManage || detail.value.creator?.id === user.user?.id
})

const canReview = computed(() =>
  ['owner', 'admin', 'acceptor'].includes(team.myRole)
)

const storyStatus = computed(() => detail.value?.story_brief?.status || '')
const canAcceptStory = computed(
  () =>
    canReview.value &&
    storyStatus.value === 'pending_accept' &&
    detail.value?.story_brief?.version
)
const acceptBlocked = computed(
  () => storyStatus.value === 'pending_accept' && !readiness.value.ready
)

// ---- AI 评审 ----------------------------------------------------------
const ai = ref(null)
const aiBusy = ref(false)
const aiOpen = ref(true)
const selectedAgentId = ref(0)
const AI_VERDICT_LABELS = {
  issues_found: '发现问题',
  clean: '未发现问题',
  insufficient_info: '无法判断',
}
const AI_SECURITY_LABELS = {
  pass: '通过',
  finding: '发现问题',
  na: '不适用',
  unknown: '无法判断',
}
const COVERAGE_LABELS = { satisfied: '满足', violated: '不满足', unknown: '无法判断' }

const aiLatest = computed(() => ai.value?.latest || null)
const aiConfig = computed(() => ai.value?.config || {})
const aiAgents = computed(() => ai.value?.agents || [])
const aiStates = computed(
  () => ai.value?.comments?.states || { new: 0, persisting: 0, fixed: 0, stale: 0 }
)
const aiCovered = computed(() =>
  (aiLatest.value?.requirement_coverage || []).filter((row) => row.status !== 'unknown')
)
const aiCounts = computed(
  () => aiLatest.value?.counts || { p0: 0, p1: 0, p2: 0 }
)

function coverageLabel(status) {
  return COVERAGE_LABELS[status] || status
}

async function loadAi() {
  if (!teamId.value || !changeSetId.value) return
  try {
    const data = await reviewApi.aiReview(teamId.value, changeSetId.value)
    ai.value = data
    const list = data?.agents || []
    if (!selectedAgentId.value && list.length) {
      const preferred = list.find((row) => row.is_default) || list[0]
      selectedAgentId.value = preferred.id
    }
  } catch (err) {
    // AI 面板失败不影响评审主流程，静默隐藏即可
    ai.value = null
  }
}

async function triggerAi() {
  if (aiBusy.value) return
  aiBusy.value = true
  try {
    ai.value = await reviewApi.triggerAiReview(
      teamId.value,
      changeSetId.value,
      { force: true, agent_id: selectedAgentId.value || undefined }
    )
    toast.notify('已触发 AI 评审', { tone: 'success' })
    if (ai.value?.latest?.status === 'failed') {
      toast.notify(ai.value.latest.error || 'AI 评审失败', { tone: 'error' })
    }
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    aiBusy.value = false
  }
}

// 流转提示：让评审方/被评审方一眼看到现在该谁动
const ballHint = computed(() => {
  if (!detail.value) return null
  if (detail.value.status === 'changes_requested') {
    return {
      tone: 'action',
      label: '下一步：开发者',
      detail: '评审结论为「要求修改」，推送新 commit 后会自动回到评审中。',
    }
  }
  if (readiness.value.open_comments) {
    return {
      tone: 'action',
      label: '下一步：开发者',
      detail: `还有 ${readiness.value.open_comments} 条意见未解决，解决后自动回到评审方。`,
    }
  }
  if (detail.value.status === 'approved' || detail.value.status === 'merged') {
    return {
      tone: 'review',
      label: '下一步：验收人',
      detail: '代码评审已通过，可以进行需求单验收。',
    }
  }
  return {
    tone: 'review',
    label: '下一步：评审方',
    detail: '等待团队管理员 / 验收负责人给出评审结论。',
  }
})

// 评论记录按评审轮次分组；没有挂到轮次上的属于「本轮进行中」
const rounds = computed(() => {
  const groups = []
  const pending = comments.value.filter((row) => !row.review)
  if (pending.length) {
    groups.push({ key: 'pending', review: null, comments: pending })
  }
  reviews.value.forEach((review) => {
    groups.push({
      key: `review-${review.id}`,
      review,
      comments: comments.value.filter((row) => row.review === review.id),
    })
  })
  return groups
})

async function load() {
  if (!teamId.value || !changeSetId.value) return
  loading.value = true
  try {
    detail.value = await reviewApi.detail(teamId.value, changeSetId.value)
    error.value = ''
    const nextPath =
      activePath.value && files.value.some((row) => row.path === activePath.value)
        ? activePath.value
        : files.value[0]?.path || ''
    if (nextPath) await loadPatch(nextPath)
    reviewInbox.refresh(teamId.value)
    await loadAi()
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function refreshState() {
  if (!teamId.value || !changeSetId.value) return
  try {
    // 只刷新状态/意见/轮次，不重算 diff，避免评论后整页卡顿
    const data = await reviewApi.state(teamId.value, changeSetId.value)
    if (detail.value) detail.value = { ...detail.value, ...data }
    reviewInbox.refresh(teamId.value)
    await loadAi()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

async function loadPatch(path) {
  activePath.value = path
  patchLoading.value = true
  patchError.value = ''
  commentTarget.value = null
  try {
    const data = await reviewApi.diff(teamId.value, changeSetId.value, path)
    patch.value = data.patch || ''
  } catch (err) {
    patch.value = ''
    patchError.value = err.message
  } finally {
    patchLoading.value = false
  }
}

onMounted(load)
watch(() => project.epoch, load)

function parsePatch(text) {
  const rows = []
  let oldNo = 0
  let newNo = 0
  for (const line of (text || '').split('\n')) {
    if (
      line.startsWith('diff ') ||
      line.startsWith('index ') ||
      line.startsWith('new file') ||
      line.startsWith('deleted file') ||
      line.startsWith('old mode') ||
      line.startsWith('new mode') ||
      line.startsWith('similarity') ||
      line.startsWith('rename ') ||
      line.startsWith('--- ') ||
      line.startsWith('+++ ')
    ) {
      continue
    }
    if (line.startsWith('@@')) {
      const match = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/)
      if (match) {
        oldNo = Number(match[1])
        newNo = Number(match[2])
      }
      rows.push({ type: 'hunk', oldNo: '', newNo: '', text: line })
    } else if (line.startsWith('+')) {
      rows.push({ type: 'add', oldNo: '', newNo: newNo++, text: line.slice(1) })
    } else if (line.startsWith('-')) {
      rows.push({ type: 'del', oldNo: oldNo++, newNo: '', text: line.slice(1) })
    } else {
      rows.push({
        type: 'ctx',
        oldNo: oldNo++,
        newNo: newNo++,
        text: line.startsWith(' ') ? line.slice(1) : line,
      })
    }
  }
  return rows
}

function commentCount(path) {
  return comments.value.filter((row) => row.file_path === path && !row.resolved).length
}

function lineComments(row) {
  if (row.type === 'hunk') return []
  return comments.value.filter((row2) => {
    if (row2.file_path !== activePath.value) return false
    if (row2.side === 'old') return row.type === 'del' && row2.line_no === row.oldNo
    return row.type !== 'del' && row2.line_no === row.newNo
  })
}

function openComment(index, row) {
  const side = row.type === 'del' ? 'old' : 'new'
  const lineNo = side === 'old' ? row.oldNo : row.newNo
  if (!lineNo) return
  commentTarget.value = {
    index,
    path: activePath.value,
    line_no: lineNo,
    side,
  }
  commentBody.value = ''
  commentSeverity.value = 'p2'
}

async function submitComment() {
  if (!commentTarget.value || !commentBody.value.trim()) return
  commentBusy.value = true
  try {
    await reviewApi.addComment(teamId.value, changeSetId.value, {
      file_path: commentTarget.value.path,
      line_no: commentTarget.value.line_no,
      side: commentTarget.value.side,
      body: commentBody.value.trim(),
      severity: commentSeverity.value,
    })
    commentTarget.value = null
    commentBody.value = ''
    toast.notify('意见已记录')
    await refreshState()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    commentBusy.value = false
  }
}

async function submitReview() {
  if (reviewBusy.value || !detail.value) return
  const label =
    reviewVerdict.value === 'approve'
      ? '通过'
      : reviewVerdict.value === 'request_changes'
        ? '要求修改'
        : '仅评论'
  if (!window.confirm(`确认提交评审结论「${label}」？`)) return
  reviewBusy.value = true
  gateComments.value = []
  try {
    await reviewApi.submitReview(teamId.value, changeSetId.value, {
      verdict: reviewVerdict.value,
      summary: reviewSummary.value.trim(),
    })
    reviewSummary.value = ''
    toast.notify('评审结论已提交')
    await refreshState()
  } catch (err) {
    if (err.code === 'CODE_REVIEW_BLOCKED') {
      gateComments.value = err.detail?.comments || []
    }
    toast.notify(err.message, { tone: 'error' })
  } finally {
    reviewBusy.value = false
  }
}

async function abandon() {
  if (!window.confirm('确定废弃这个变更集吗？废弃后不参与发布门禁。')) return
  try {
    await reviewApi.update(teamId.value, changeSetId.value, { status: 'abandoned' })
    toast.notify('变更集已废弃')
    await refreshState()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

async function acceptStory() {
  if (!detail.value?.story_brief?.id || acceptBusy.value) return
  if (!readiness.value.ready) {
    toast.notify('代码评审还没通过，不能验收', { tone: 'error' })
    return
  }
  if (!window.confirm(`确认需求单 ${detail.value.story_brief.story_no} 验收通过？`)) return
  acceptBusy.value = true
  try {
    await storyApi.doTransition(teamId.value, detail.value.story_brief.id, {
      action: 'accept',
      version: detail.value.story_brief.version,
      remark: '代码评审通过，验收通过',
    })
    toast.notify('需求单已验收通过，可以进入发布')
    await refreshState()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    acceptBusy.value = false
  }
}

function openStory() {
  const story = detail.value?.story_brief
  if (!story?.id) return
  router.push({
    name: 'stories',
    params: { teamId: teamId.value },
    query: { story: story.id },
  })
}

function openCommit(row) {
  router.push({
    name: 'code-commit-detail',
    params: { teamId: teamId.value, sha: row.sha },
  })
}
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 代码工程 / 代码评审 / 变更集</nav>
        <h1 class="display">变更评审</h1>
        <p class="u-muted page__lead" v-if="detail">
          <span class="u-mono">{{ detail.branch_name }}</span>
          ← 基线 <span class="u-mono">{{ detail.base_branch }}</span>
          · {{ detail.files_changed }} 个文件 ·
          <span class="ok">+{{ detail.additions }}</span> /
          <span class="bad">−{{ detail.deletions }}</span>
        </p>
      </div>
      <button
        class="btn btn--sm"
        @click="router.push({ name: 'code-reviews', params: { teamId } })"
      >
        ← 返回评审队列
      </button>
    </div>
    <div class="page__rule"></div>

    <div v-if="loading && !detail" class="state-block">
      <div class="state-block__desc">正在读取变更集与 diff…</div>
    </div>
    <div v-else-if="error" class="state-block">
      <div class="state-block__title">变更集没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load">重试</button>
    </div>

    <template v-else-if="detail">
      <div v-if="detail.refresh_error" class="notice warn">
        仓库刷新失败：{{ detail.refresh_error }}（以下按上次快照展示）
      </div>

      <div v-if="ballHint" class="ball" :data-tone="ballHint.tone">
        <span class="ball__dot"></span>
        <strong>{{ ballHint.label }}</strong>
        <span class="ball__detail">{{ ballHint.detail }}</span>
      </div>

      <section class="card meta-card">
        <div class="meta-top">
          <span
            class="status-chip"
            :data-tone="REVIEW_STATUS_TONES[detail.status] || 'planning'"
          >
            {{ REVIEW_STATUS_LABELS[detail.status] || detail.status }}
          </span>
          <span class="ready" :data-tone="readiness.ready ? 'ok' : 'idle'">
            {{ readiness.ready ? '门禁通过' : '未就绪' }}
          </span>
          <span v-if="readiness.open_comments" class="ready" data-tone="bad">
            {{ readiness.open_comments }} 条未解决意见
          </span>
          <span class="u-label" style="margin-left: auto">
            更新 {{ formatTime(detail.updated_at) }}
          </span>
        </div>

        <h2 class="title">
          {{ detail.story_brief?.title || detail.title || detail.branch_name }}
        </h2>

        <div class="meta-grid">
          <div>
            <div class="meta-grid__key">需求单</div>
            <div class="meta-grid__value">
              <button
                v-if="detail.story_brief"
                class="link-btn u-mono"
                @click="openStory"
              >
                {{ detail.story_brief.story_no }} · {{ detail.story_brief.title }} ↗
              </button>
              <span v-else class="u-muted">未关联</span>
            </div>
          </div>
          <div>
            <div class="meta-grid__key">HEAD / 迁出点</div>
            <div class="meta-grid__value u-mono">
              {{ detail.short_head_sha || '—' }} / {{ detail.short_fork_sha || '—' }}
            </div>
          </div>
          <div>
            <div class="meta-grid__key">发起人</div>
            <div class="meta-grid__value">{{ detail.creator?.display_name || '—' }}</div>
          </div>
          <div>
            <div class="meta-grid__key">评审对接人</div>
            <div class="meta-grid__value">{{ detail.assignee?.display_name || '未指定' }}</div>
          </div>
        </div>

        <div class="card__actions">
          <a
            v-if="detail.repo_links?.compare"
            :href="detail.repo_links.compare"
            target="_blank"
            rel="noopener"
            class="btn btn--sm"
          >
            在仓库中对比 ↗
          </a>
          <a
            v-if="detail.repo_links?.branch"
            :href="detail.repo_links.branch"
            target="_blank"
            rel="noopener"
            class="btn btn--sm"
          >
            打开分支 ↗
          </a>
          <button
            v-if="canAcceptStory"
            class="btn btn--primary btn--sm"
            :disabled="acceptBlocked || acceptBusy"
            :title="acceptBlocked ? '代码评审通过后才能验收' : '把需求单推进到验收通过'"
            @click="acceptStory"
          >
            {{ acceptBusy ? '验收中…' : acceptBlocked ? '评审通过后才能验收' : '需求单验收通过' }}
          </button>
          <button
            v-else-if="storyStatus === 'accepted'"
            class="btn btn--sm"
            disabled
          >
            需求单已验收，等待发布
          </button>
          <button
            v-if="canAbandon && detail.status !== 'abandoned'"
            class="btn btn--sm btn--danger"
            @click="abandon"
          >
            废弃变更集
          </button>
        </div>
      </section>

      <nav class="tabs">
        <button
          class="tab"
          :class="{ 'is-active': activeTab === 'comments' }"
          @click="activeTab = 'comments'"
        >
          评论记录
          <span class="tab__n">{{ comments.length }}</span>
        </button>
        <button
          class="tab"
          :class="{ 'is-active': activeTab === 'commits' }"
          @click="activeTab = 'commits'"
        >
          变更 Commit
          <span class="tab__n">{{ commits.length }}</span>
        </button>
        <button
          class="tab"
          :class="{ 'is-active': activeTab === 'files' }"
          @click="activeTab = 'files'"
        >
          File Changes
          <span class="tab__n">{{ files.length }}</span>
        </button>
      </nav>

      <div class="review">
        <div class="review__main">
          <section v-if="activeTab === 'comments'" class="card">
            <div class="card__head">
              <h2 class="card__title">评论记录</h2>
              <span class="u-label">{{ rounds.length }} 轮 / {{ openCount }} 条未解决</span>
            </div>

            <div v-if="!rounds.length" class="u-muted empty-tip">
              还没有评论。去「File Changes」页签，在代码行右侧点评论图标。
            </div>

            <div v-else class="rounds">
              <section v-for="round in rounds" :key="round.key" class="round">
                <header class="round__head">
                  <span v-if="round.review" class="verdict" :data-verdict="round.review.verdict">
                    {{ round.review.verdict_label }}
                  </span>
                  <span v-else class="verdict" data-verdict="pending">本轮进行中</span>
                  <span v-if="round.review" class="round__title">
                    {{ round.review.reviewer?.display_name }} ·
                    {{ round.review.head_short_sha || '—' }} ·
                    {{ formatTime(round.review.created_at) }}
                  </span>
                  <span v-else class="round__title">提交结论后，这一轮评论会归档</span>
                  <span class="u-label round__count">{{ round.comments.length }} 条意见</span>
                </header>
                <p v-if="round.review?.summary" class="round__summary">
                  {{ round.review.summary }}
                </p>
                <div v-if="!round.comments.length" class="u-muted round__empty">
                  这一轮没有行级意见。
                </div>
                <ReviewCommentCard
                  v-for="comment in round.comments"
                  :key="comment.id"
                  :comment="comment"
                  :team-id="teamId"
                  :change-set-id="changeSetId"
                  @changed="refreshState"
                />
              </section>
            </div>
          </section>

          <section v-else-if="activeTab === 'commits'" class="card">
            <div class="card__head">
              <h2 class="card__title">变更 Commit</h2>
              <span class="u-label">相对基线 {{ detail.base_branch }} 的提交</span>
            </div>
            <div v-if="!commits.length" class="u-muted empty-tip">
              镜像仓库里没有取到相对基线的提交。
            </div>
            <div v-else class="commit-list">
              <button
                v-for="commit in commits"
                :key="commit.sha"
                class="commit-row"
                @click="openCommit(commit)"
              >
                <span class="u-mono commit-row__sha">{{ commit.sha.slice(0, 8) }}</span>
                <span class="commit-row__title">{{ commit.title }}</span>
                <span class="commit-row__author">{{ commit.author }}</span>
                <span class="u-mono commit-row__stat">
                  <span class="ok">+{{ commit.additions }}</span> /
                  <span class="bad">−{{ commit.deletions }}</span>
                </span>
                <span class="u-mono commit-row__time">{{ formatTime(commit.committed_at) }}</span>
              </button>
            </div>
          </section>

          <section v-else class="card diff-card">
            <div class="card__head">
              <h2 class="card__title">File Changes</h2>
              <span class="u-label">悬停代码行，右侧出现评论图标</span>
            </div>

            <div class="file-list">
              <button
                v-for="file in files"
                :key="file.path"
                class="file"
                :class="{ 'is-active': file.path === activePath }"
                @click="loadPatch(file.path)"
              >
                <span class="u-mono file__path">{{ file.path }}</span>
                <span class="file__stat u-mono">
                  <span class="ok">+{{ file.additions }}</span>
                  <span class="bad">−{{ file.deletions }}</span>
                  <span v-if="commentCount(file.path)" class="file__dot">
                    {{ commentCount(file.path) }}
                  </span>
                </span>
              </button>
            </div>

            <div v-if="patchLoading" class="u-muted empty-tip">正在读取 diff…</div>
            <div v-else-if="patchError" class="u-muted empty-tip">{{ patchError }}</div>
            <div v-else-if="!files.length" class="u-muted empty-tip">
              镜像仓库里没有取到这次变更的文件列表。
            </div>
            <div v-else class="diff-code">
              <template v-for="(row, index) in parsed" :key="index">
                <div
                  class="drow"
                  :class="[
                    `is-${row.type}`,
                    {
                      'has-comment': lineComments(row).length,
                      'is-focused': commentTarget && commentTarget.index === index,
                    },
                  ]"
                >
                  <span class="dno">{{ row.newNo }}</span>
                  <span class="dno">{{ row.oldNo }}</span>
                  <span class="dsign">
                    {{ row.type === 'add' ? '+' : row.type === 'del' ? '−' : '' }}
                  </span>
                  <span class="dtext">{{ row.text }}</span>
                  <button
                    v-if="row.type !== 'hunk' && (row.newNo || row.oldNo)"
                    class="dcom"
                    title="评论这一行"
                    @click="openComment(index, row)"
                  >
                    <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
                      <path
                        d="M2.5 2.5h11v8h-6l-3 2.6v-2.6h-2z"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.2"
                      />
                    </svg>
                    <span v-if="lineComments(row).length" class="dcom__n">
                      {{ lineComments(row).length }}
                    </span>
                  </button>
                  <span v-else></span>
                </div>

                <div
                  v-if="commentTarget && commentTarget.index === index"
                  class="composer"
                >
                  <div class="composer__head u-label">
                    Comment on line R{{ commentTarget.line_no }} ·
                    {{ commentTarget.path }}
                  </div>
                  <textarea
                    v-model="commentBody"
                    class="composer__input"
                    rows="3"
                    placeholder="写下问题与建议…"
                  ></textarea>
                  <div class="composer__actions">
                    <select v-model="commentSeverity" class="underline-select composer__sev">
                      <option v-for="item in SEVERITY_OPTIONS" :key="item.value" :value="item.value">
                        {{ item.label }}
                      </option>
                    </select>
                    <button class="btn btn--quiet btn--sm" @click="commentTarget = null">
                      取消
                    </button>
                    <button
                      class="btn btn--primary btn--sm"
                      :disabled="commentBusy || !commentBody.trim()"
                      @click="submitComment"
                    >
                      {{ commentBusy ? '提交中…' : '提交评论' }}
                    </button>
                  </div>
                </div>

                <ReviewCommentCard
                  v-for="comment in lineComments(row)"
                  :key="comment.id"
                  :comment="comment"
                  :team-id="teamId"
                  :change-set-id="changeSetId"
                  @changed="refreshState"
                />
              </template>
            </div>
          </section>
        </div>

        <aside class="side">
          <section class="card ai-card">
            <div class="card__head">
              <h2 class="card__title">AI 评审</h2>
              <span class="u-label">
                {{ aiLatest ? `第 ${aiLatest.round_no} 轮` : '未运行' }}
              </span>
            </div>

            <div v-if="!aiConfig.ready" class="u-muted empty-tip">
              {{ aiConfig.reason || 'AI 评审不可用' }}
              <button
                class="btn btn--quiet btn--sm ai-agent__link"
                @click="router.push({ name: 'agents', params: { teamId } })"
              >
                去智能体平台 →
              </button>
            </div>

            <template v-if="aiLatest">
              <div class="ai-head" :data-verdict="aiLatest.verdict">
                <span class="ai-verdict">
                  {{ AI_VERDICT_LABELS[aiLatest.verdict] || '—' }}
                </span>
                <span class="u-label">
                  P0 {{ aiCounts.p0 }} · P1 {{ aiCounts.p1 }} · P2 {{ aiCounts.p2 }}
                </span>
              </div>
              <p v-if="aiLatest.summary" class="ai-summary">{{ aiLatest.summary }}</p>
              <p v-if="ai.value?.stale" class="ai-stale">
                有新提交，当前结论已过期，建议重新评审
              </p>
              <p v-if="aiLatest.status === 'failed'" class="ai-error">
                评审失败：{{ aiLatest.error }}
              </p>
              <p
                v-else-if="aiLatest.status !== 'done'"
                class="u-muted empty-tip"
              >
                评审{{ aiLatest.status_label }}，稍后刷新查看结果
              </p>

              <div class="ai-section">
                <button class="ai-toggle" type="button" @click="aiOpen = !aiOpen">
                  需求符合度 {{ aiCovered.length }}/{{ (aiLatest.requirement_coverage || []).length }}
                  <span class="u-muted">{{ aiOpen ? '收起' : '展开' }}</span>
                </button>
                <ul v-if="aiOpen && aiLatest.requirement_coverage?.length" class="ai-list">
                  <li v-for="(row, index) in aiLatest.requirement_coverage" :key="index">
                    <span class="ai-tag" :data-status="row.status">
                      {{ coverageLabel(row.status) }}
                    </span>
                    <span class="ai-text">{{ row.requirement }}</span>
                    <span v-if="row.evidence" class="u-mono ai-evidence">
                      {{ row.evidence }}
                    </span>
                    <span v-else-if="row.missing_info" class="ai-evidence ai-evidence--muted">
                      {{ row.missing_info }}
                    </span>
                  </li>
                </ul>
                <p
                  v-else-if="aiOpen"
                  class="u-muted empty-tip"
                >
                  需求单还没有验收标准，AI 无法逐条对照。
                </p>
              </div>

              <div v-if="aiLatest.security_check?.length" class="ai-section">
                <div class="ai-sub">安全检查（六类逐项）</div>
                <div class="ai-security">
                  <span
                    v-for="row in aiLatest.security_check"
                    :key="row.category"
                    class="ai-pill"
                    :data-status="row.status"
                    :title="row.note || row.name"
                  >
                    {{ row.name }} · {{ AI_SECURITY_LABELS[row.status] || row.status }}
                  </span>
                </div>
              </div>

              <div class="ai-section">
                <div class="ai-sub">意见汇总</div>
                <div class="ai-states">
                  <span>新增 {{ aiStates.new || 0 }}</span>
                  <span>仍存在 {{ aiStates.persisting || 0 }}</span>
                  <span>已修复 {{ aiStates.fixed || 0 }}</span>
                  <span>已过期 {{ aiStates.stale || 0 }}</span>
                </div>
                <p v-if="aiLatest.not_covered?.length" class="ai-not-covered">
                  未覆盖：{{ aiLatest.not_covered.join('；') }}
                </p>
              </div>
            </template>

            <div v-if="aiAgents.length > 1" class="ai-agent">
              <label class="u-label" for="ai-agent">使用智能体</label>
              <select
                id="ai-agent"
                v-model.number="selectedAgentId"
                class="underline-select ai-agent__select"
              >
                <option v-for="item in aiAgents" :key="item.id" :value="item.id">
                  {{ item.name }} · {{ item.model }}{{ item.is_default ? '（默认）' : '' }}
                </option>
              </select>
            </div>
            <p v-else-if="aiAgents.length === 1" class="u-label ai-agent__single">
              智能体：{{ aiAgents[0].name }} · {{ aiAgents[0].model }}
            </p>
            <p class="ai-hint">
              复评默认关闭：有新提交时只刷新汇总并把旧结论标为过期，点下面的按钮才会重跑。
            </p>

            <div class="ai-actions">
              <button
                class="btn btn--ghost"
                type="button"
                :disabled="aiBusy || !canReview || !aiConfig.ready"
                @click="triggerAi"
              >
                {{ aiBusy ? '评审中…' : aiLatest ? '重新评审' : '触发 AI 评审' }}
              </button>
            </div>
          </section>

          <section class="card">
            <div class="card__head">
              <h2 class="card__title">门禁清单</h2>
              <span class="u-label">{{ readiness.ready ? '可以合并' : '还差什么' }}</span>
            </div>
            <ul class="gate">
              <li
                v-for="item in readiness.items"
                :key="item.key"
                :class="{
                  'is-skip': item.skipped,
                  'is-ok': item.ok && !item.skipped,
                  'is-bad': !item.ok && !item.skipped,
                }"
              >
                <span class="gate__mark">{{ item.skipped ? '·' : item.ok ? '✓' : '✕' }}</span>
                <div>
                  <div class="gate__label">
                    {{ item.label }}
                    <span class="u-label">{{ item.level === 'hard' ? '硬门禁' : '提示' }}</span>
                  </div>
                  <div v-if="item.detail" class="gate__detail">{{ item.detail }}</div>
                </div>
              </li>
            </ul>
          </section>

          <section class="card">
            <div class="card__head">
              <h2 class="card__title">评审结论</h2>
              <span class="u-label">{{ reviews.length }} 轮</span>
            </div>

            <div v-if="reviews.length" class="review-log">
              <div v-for="review in reviews" :key="review.id" class="review-log__item">
                <span class="verdict" :data-verdict="review.verdict">
                  {{ review.verdict_label }}
                </span>
                <span class="u-mono">
                  {{ review.reviewer?.display_name }} · {{ review.head_short_sha || '—' }} ·
                  {{ formatTime(review.created_at) }}
                </span>
                <p v-if="review.summary" class="review-log__summary">{{ review.summary }}</p>
              </div>
            </div>
            <div v-else class="u-muted empty-tip">还没有评审结论。</div>

            <div v-if="canReview" class="verdict-form">
              <div class="field">
                <label class="field__label" for="verdict">本轮结论</label>
                <select id="verdict" v-model="reviewVerdict" class="underline-select">
                  <option value="approve">通过</option>
                  <option value="request_changes">要求修改</option>
                  <option value="comment">仅评论</option>
                </select>
              </div>
              <div class="field">
                <label class="field__label" for="verdict-summary">评审汇总</label>
                <textarea
                  id="verdict-summary"
                  v-model="reviewSummary"
                  class="underline-textarea"
                  rows="3"
                  placeholder="说明本次结论的依据"
                ></textarea>
              </div>

              <div v-if="gateComments.length" class="blocker-box">
                <div class="u-label">还有未解决的意见，不能通过：</div>
                <div v-for="row in gateComments" :key="row.id" class="blocker-box__row u-mono">
                  {{ row.file_path }}:{{ row.line_no }} · {{ row.body }}
                </div>
              </div>

              <button
                class="btn btn--primary"
                :disabled="reviewBusy || detail.status === 'abandoned'"
                @click="submitReview"
              >
                {{ reviewBusy ? '提交中…' : '提交结论' }}
              </button>
              <div class="field__hint">
                不能给自己的变更集下「通过」；通过前必须没有未解决的评审意见。
              </div>
            </div>
            <div v-else class="field__hint">
              只有团队创建者、管理员或验收负责人可以提交评审结论；你可以继续在 diff 上留行级意见。
            </div>
          </section>
        </aside>
      </div>
    </template>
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
.page__rule { height: 2px; background: var(--line-base); margin-bottom: var(--space-8); }
.card {
  border: 1px solid var(--line-base);
  background: var(--bg-surface);
  padding: var(--space-6);
  margin-bottom: var(--space-4);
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
.card__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.card__actions a { text-decoration: none; }
.meta-top { display: flex; align-items: center; gap: var(--space-2); margin-bottom: var(--space-3); }
.ready { padding: 1px 8px; border: 1px solid var(--line-base); font-size: 11px; color: var(--ink-3); }
.ready[data-tone="ok"] { color: var(--status-released); border-color: var(--status-released); }
.ready[data-tone="bad"] { color: var(--signal-error); border-color: var(--signal-error); }
.title { font-size: var(--fs-h2); line-height: var(--lh-h2); margin-bottom: var(--space-4); }
.meta-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-4);
  margin-bottom: var(--space-4);
}
.meta-grid__key { font-size: var(--fs-label); color: var(--ink-3); margin-bottom: var(--space-1); }
.meta-grid__value { font-size: var(--fs-body); overflow-wrap: anywhere; }
.link-btn { padding: 0; border: 0; background: transparent; color: var(--accent); }
.link-btn:hover { text-decoration: underline; }
.notice { padding: var(--space-3) var(--space-4); margin-bottom: var(--space-4); border: 1px solid var(--line-base); font-size: var(--fs-label); }
.notice.warn { border-color: var(--status-pending-accept); color: var(--status-pending-accept); }
.ball {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-bottom: var(--space-4);
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--accent);
  background: color-mix(in srgb, var(--accent) 8%, transparent);
  font-size: var(--fs-label);
}
.ball[data-tone="action"] {
  border-color: var(--status-pending-accept);
  background: color-mix(in srgb, var(--status-pending-accept) 10%, transparent);
}
.ball__dot {
  width: 8px;
  height: 8px;
  flex: 0 0 8px;
  border-radius: 50%;
  background: var(--accent);
}
.ball[data-tone="action"] .ball__dot { background: var(--status-pending-accept); }
.ball strong { white-space: nowrap; }
.ball__detail { color: var(--ink-2); }

.tabs {
  display: flex;
  align-items: flex-end;
  gap: var(--space-2);
  border-bottom: 2px solid var(--line-base);
  margin-bottom: var(--space-4);
}
.tab {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-3) var(--space-4);
  border: 0;
  background: transparent;
  color: var(--ink-2);
  font-size: var(--fs-body);
  border-bottom: 2px solid transparent;
  margin-bottom: -2px;
}
.tab:hover { color: var(--ink); }
.tab.is-active { color: var(--ink); font-weight: 600; border-bottom-color: var(--accent); }
.tab__n {
  padding: 0 5px;
  border: 1px solid var(--line-base);
  font-family: var(--font-mono);
  font-size: 10px;
  color: var(--ink-3);
}

.review { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(320px, 1fr); gap: var(--space-4); align-items: start; }
.review__main { min-width: 0; }
.diff-card { min-width: 0; }
.file-list { max-height: 240px; overflow-y: auto; border-bottom: 1px solid var(--line-hair); margin-bottom: var(--space-3); }
.file {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-2) var(--space-2);
  border: 0;
  border-bottom: 1px solid var(--line-hair);
  background: transparent;
  text-align: left;
  font-size: 12px;
}
.file:hover, .file.is-active { background: var(--bg-sunken); }
.file.is-active .file__path { color: var(--accent); font-weight: 600; }
.file__path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.file__stat { display: flex; gap: var(--space-2); flex: 0 0 auto; font-size: 11px; }
.file__dot { min-width: 16px; padding: 0 4px; border-radius: 8px; background: var(--signal-error); color: var(--bg-paper); text-align: center; }

.diff-code { border: 1px solid var(--line-hair); font-family: var(--font-mono); font-size: 12px; line-height: 20px; overflow-x: auto; }
.drow {
  display: grid;
  grid-template-columns: 44px 44px 18px 1fr 30px;
  min-width: max-content;
  position: relative;
}
.drow:hover { background: color-mix(in srgb, var(--accent) 10%, transparent); }
.drow.is-focused { box-shadow: inset 2px 0 0 var(--accent); }
.dno { padding: 0 var(--space-2); color: var(--ink-3); text-align: right; background: var(--bg-sunken); user-select: none; }
.dsign { text-align: center; color: transparent; user-select: none; }
.dtext { padding: 0 var(--space-3); white-space: pre; color: var(--ink-2); }
.drow.is-add { background: color-mix(in srgb, var(--status-released) 14%, transparent); }
.drow.is-add .dsign { color: var(--status-released); }
.drow.is-add .dtext { color: var(--ink); }
.drow.is-del { background: color-mix(in srgb, var(--signal-error) 14%, transparent); }
.drow.is-del .dsign { color: var(--signal-error); }
.drow.is-del .dtext { color: var(--ink); }
.drow.is-hunk { background: var(--bg-sunken); color: var(--ink-3); border-top: 1px solid var(--line-hair); border-bottom: 1px solid var(--line-hair); }
.drow.is-hunk:hover { background: var(--bg-sunken); }
.dcom {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 2px;
  width: 28px;
  height: 20px;
  padding: 0;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-3);
  opacity: 0.35;
  cursor: pointer;
}
.drow:hover .dcom, .drow.has-comment .dcom { opacity: 1; }
.dcom:hover { color: var(--accent); border-color: var(--accent); }
.dcom__n {
  font-size: 9px;
  line-height: 1;
  color: var(--signal-error);
  font-family: var(--font-mono);
}
.composer {
  margin: var(--space-2) var(--space-3) var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--accent);
  background: var(--bg-surface);
}
.composer__head { margin-bottom: var(--space-2); color: var(--accent); }
.composer__input {
  width: 100%;
  padding: var(--space-2);
  border: 1px solid var(--line-base);
  background: var(--bg-sunken);
  color: var(--ink);
  font-family: var(--font-ui);
  font-size: var(--fs-label);
  resize: vertical;
}
.composer__actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-2);
}
.composer__sev { width: 120px; }

.rounds { display: flex; flex-direction: column; gap: var(--space-6); }
.round { border-top: 1px solid var(--line-base); padding-top: var(--space-3); }
.round:first-child { border-top: 0; padding-top: 0; }
.round__head { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.round__title { font-size: 11px; color: var(--ink-3); }
.round__count { margin-left: auto; }
.round__summary {
  margin: var(--space-2) 0;
  padding: var(--space-2) var(--space-3);
  border-left: 2px solid var(--line-base);
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.6;
}
.round__empty { padding: var(--space-2) 0; font-size: var(--fs-label); }

.verdict { padding: 0 6px; border: 1px solid var(--line-base); font-size: 11px; }
.verdict[data-verdict="approve"] { color: var(--status-released); border-color: var(--status-released); }
.verdict[data-verdict="request_changes"] { color: var(--signal-error); border-color: var(--signal-error); }
.verdict[data-verdict="pending"] { color: var(--accent); border-color: var(--accent); }

.commit-list { display: flex; flex-direction: column; }
.commit-row {
  display: grid;
  grid-template-columns: 64px 1fr 100px 90px 96px;
  align-items: center;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-3) 0;
  border: 0;
  border-bottom: 1px solid var(--line-hair);
  background: transparent;
  text-align: left;
  font-size: var(--fs-label);
}
.commit-row:hover { background: var(--bg-sunken); }
.commit-row__sha { color: var(--accent); }
.commit-row__title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.commit-row__author, .commit-row__time { color: var(--ink-3); font-size: 11px; }
.commit-row__stat { font-size: 11px; }

.gate { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-3); }
.gate li { display: flex; gap: var(--space-3); font-size: var(--fs-label); }
.gate li.is-skip { opacity: 0.55; }
.gate__mark { font-family: var(--font-mono); width: 14px; flex: 0 0 14px; color: var(--ink-3); }
.gate li.is-ok .gate__mark { color: var(--status-released); }
.gate li.is-bad .gate__mark { color: var(--signal-error); }
.gate li.is-bad .gate__label { color: var(--signal-error); }
.gate__label { color: var(--ink); }
.gate__label .u-label { margin-left: var(--space-2); }
.gate__detail { margin-top: 2px; font-size: 11px; color: var(--ink-3); }

.review-log { border-bottom: 1px solid var(--line-hair); margin-bottom: var(--space-4); }
.review-log__item { padding: var(--space-2) 0; border-bottom: 1px solid var(--line-hair); font-size: 11px; }
.review-log__item:last-child { border-bottom: 0; }
.review-log__item .u-mono { display: block; margin-top: 2px; color: var(--ink-3); }
.review-log__summary { margin-top: var(--space-1); color: var(--ink-2); line-height: 1.6; }
.verdict-form { padding-top: var(--space-2); }
.blocker-box { margin-bottom: var(--space-3); padding: var(--space-2) var(--space-3); border: 1px solid var(--signal-error); font-size: 11px; }
.blocker-box__row { margin-top: 2px; color: var(--signal-error); overflow-wrap: anywhere; }
.empty-tip { padding: var(--space-3) 0; }
.ok { color: var(--status-released); }
.bad { color: var(--signal-error); }

/* AI 评审面板 */
.ai-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); padding: var(--space-2) 0; border-bottom: 1px dashed var(--line); }
.ai-verdict { font-size: 13px; font-weight: 600; letter-spacing: .02em; }
.ai-head[data-verdict='issues_found'] .ai-verdict { color: var(--signal-error); }
.ai-head[data-verdict='clean'] .ai-verdict { color: var(--status-released); }
.ai-head[data-verdict='insufficient_info'] .ai-verdict { color: var(--ink-2); }
.ai-summary { margin: var(--space-2) 0; font-size: 12px; line-height: 1.7; color: var(--ink-2); }
.ai-stale { margin: var(--space-2) 0; padding: 4px var(--space-2); border-left: 2px solid var(--signal-warn, #c08b2e); font-size: 11px; color: var(--ink-2); }
.ai-error { margin: var(--space-2) 0; font-size: 11px; color: var(--signal-error); overflow-wrap: anywhere; }
.ai-section { margin-top: var(--space-3); }
.ai-sub { font-size: 11px; letter-spacing: .08em; text-transform: uppercase; color: var(--ink-3); margin-bottom: var(--space-1); }
.ai-toggle { display: flex; width: 100%; justify-content: space-between; gap: var(--space-2); padding: 0 0 var(--space-1); border: 0; background: none; font: inherit; font-size: 11px; letter-spacing: .08em; color: var(--ink-3); text-transform: uppercase; cursor: pointer; }
.ai-list { list-style: none; margin: 0; padding: 0; }
.ai-list li { display: grid; grid-template-columns: 56px 1fr; gap: var(--space-2); padding: 4px 0; font-size: 12px; line-height: 1.6; border-bottom: 1px solid var(--line-soft, var(--line)); }
.ai-text { color: var(--ink); }
.ai-evidence { grid-column: 2; font-size: 10px; color: var(--ink-3); overflow-wrap: anywhere; }
.ai-evidence--muted { color: var(--ink-3); font-style: italic; }
.ai-tag { align-self: start; padding: 1px 4px; font-size: 10px; text-align: center; border: 1px solid var(--line); color: var(--ink-2); }
.ai-tag[data-status='satisfied'] { border-color: var(--status-released); color: var(--status-released); }
.ai-tag[data-status='violated'] { border-color: var(--signal-error); color: var(--signal-error); }
.ai-security { display: flex; flex-wrap: wrap; gap: 4px; }
.ai-pill { padding: 1px 6px; font-size: 10px; border: 1px solid var(--line); color: var(--ink-2); white-space: nowrap; }
.ai-pill[data-status='pass'] { border-color: var(--status-released); color: var(--status-released); }
.ai-pill[data-status='finding'] { border-color: var(--signal-error); color: var(--signal-error); }
.ai-pill[data-status='unknown'] { border-style: dashed; color: var(--ink-3); }
.ai-states { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--space-1); font-size: 11px; color: var(--ink-2); }
.ai-not-covered { margin-top: var(--space-2); font-size: 10px; line-height: 1.6; color: var(--ink-3); }
.ai-actions { margin-top: var(--space-3); padding-top: var(--space-2); border-top: 1px solid var(--line); }
.ai-agent { display: flex; align-items: center; gap: var(--space-2); margin-top: var(--space-3); }
.ai-agent__select { flex: 1; font-size: 11px; }
.ai-agent__single { margin-top: var(--space-3); }
.ai-agent__link { margin-left: var(--space-2); }
.ai-hint { margin-top: var(--space-2); font-size: 10px; line-height: 1.6; color: var(--ink-3); }

@media (max-width: 1200px) {
  .review { grid-template-columns: 1fr; }
  .side { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
}
@media (max-width: 992px) {
  .meta-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .page__head { flex-direction: column; align-items: flex-start; }
  .side { grid-template-columns: 1fr; }
  .commit-row { grid-template-columns: 60px 1fr 80px; }
  .commit-row__author, .commit-row__time { display: none; }
}
</style>
