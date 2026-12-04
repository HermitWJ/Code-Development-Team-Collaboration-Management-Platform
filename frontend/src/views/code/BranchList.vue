<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { codeApi } from '../../api/code'
import { STATUS_LABELS, STATUS_TONES, formatTime, repoLinks } from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const projects = ref([])
const storyRows = ref([])
const branchRows = ref([])
const unboundStories = ref([])
const baseBranch = ref('main')
const loading = ref(false)
const error = ref('')
const keyword = ref('')
const busyBranch = ref('')

async function load() {
  if (!teamId.value || !project.currentProjectId) {
    storyRows.value = []
    branchRows.value = []
    unboundStories.value = []
    error.value = ''
    loading.value = false
    return
  }
  loading.value = true
  try {
    const [projectRows, data] = await Promise.all([
      codeApi.projects(teamId.value),
      codeApi.storyBranches(teamId.value, { project_id: project.currentProjectId }),
    ])
    projects.value = projectRows
    storyRows.value = data.stories || []
    branchRows.value = data.branches || []
    unboundStories.value = data.unbound_stories || []
    baseBranch.value = data.base_branch || 'main'
    error.value = ''
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

// 首屏先用本地镜像出数据，远程同步放后台；同步完成后再静默补一次
async function syncInBackground() {
  if (!teamId.value || !project.currentProjectId) return
  try {
    const result = await codeApi.autoSync(teamId.value, {
      project_id: project.currentProjectId,
    })
    if (result && !result.skipped) await load()
  } catch {
    // 后台同步失败不打扰首屏
  }
}

onMounted(async () => {
  await load()
  syncInBackground()
})
watch(() => team.epoch, async () => {
  await load()
  syncInBackground()
})
watch(() => project.epoch, async () => {
  await load()
  syncInBackground()
})

const filteredStories = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return storyRows.value
  return storyRows.value.filter(
    (row) =>
      row.story_no.toLowerCase().includes(text) ||
      row.title.toLowerCase().includes(text) ||
      row.branch_name.toLowerCase().includes(text)
  )
})

const branchGroups = computed(() => {
  const projectRow = projects.value.find((row) => row.id === project.currentProjectId)
  return branchRows.value.map((branch) => ({
    ...branch,
    stories: storyRows.value.filter((row) => row.branch_name === branch.name),
    links: repoLinks(projectRow?.repo_url || '', branch.name, branch.base_branch),
  }))
})

function viewCommits(branchName, storyId = '') {
  router.push({
    name: 'code-commits',
    params: { teamId: teamId.value },
    query: { branch: branchName, ...(storyId ? { story: storyId } : {}) },
  })
}

function viewStory(storyId) {
  router.push({
    name: 'stories',
    params: { teamId: teamId.value },
    query: { story: storyId },
  })
}

async function syncNow(branch) {
  busyBranch.value = branch.name
  try {
    const result = await codeApi.syncNow(teamId.value, {
      project_id: project.currentProjectId,
      branch_name: branch.name,
    })
    const fork = result.fork_point ? result.fork_point.slice(0, 8) : '—'
    toast.notify(`同步完成：新增 ${result.created} 条 commit，迁出点 ${fork}`)
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyBranch.value = ''
  }
}

async function syncAll() {
  busyBranch.value = '__all__'
  try {
    const result = await codeApi.syncNow(teamId.value, {
      project_id: project.currentProjectId,
    })
    const count = (result.synced || []).length
    toast.notify(count ? `同步完成：更新了 ${count} 条分支` : '已是最新，无需同步')
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyBranch.value = ''
  }
}

function retry() {
  load().catch((err) => toast.notify(err.message, { tone: 'error' }))
}
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 代码工程 / 需求单分支</nav>
        <h1 class="display">需求单分支</h1>
        <p class="u-muted page__lead">
          按需求单查看：它绑定的开发分支相对基线（{{ baseBranch }}）的提交，基线实时跟随主线。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">当前项目</span>
        <span class="page__project">{{ project.currentProject?.name || '未选择' }}</span>
        <span class="u-label">开发分支</span>
        <span class="u-num page__count">{{ branchRows.length }}</span>
        <button
          v-if="team.canManage"
          class="btn btn--sm"
          :disabled="busyBranch === '__all__'"
          @click="syncAll"
        >
          {{ busyBranch === '__all__' ? '同步中…' : '同步全部' }}
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">分支数据没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="retry">重试加载</button>
    </div>

    <div v-else-if="!project.currentProjectId" class="state-block">
      <div class="state-block__title">还没有选择项目</div>
      <div class="state-block__desc">请在顶部下拉选择项目，分支数据按项目隔离。</div>
    </div>

    <div v-else-if="loading && !storyRows.length" class="state-block">
      <div class="state-block__desc">正在汇总需求单与开发分支…</div>
    </div>

    <template v-else>
      <section class="card">
        <div class="card__head">
          <div>
            <h2 class="card__title">按需求单</h2>
            <span class="u-label">
              基线 {{ baseBranch }} · 实时计算（主线合并后立即生效）
            </span>
          </div>
          <input
            v-model="keyword"
            class="underline-input search"
            placeholder="搜需求单号 / 标题 / 分支"
          />
        </div>

        <div v-if="!filteredStories.length" class="u-muted empty-tip">
          没有匹配的需求单；需求单在创建时绑定开发分支后才会出现在这里。
        </div>

        <div v-else class="table-wrap">
          <table class="data-table story-table">
            <thead>
              <tr>
                <th scope="col">需求单</th>
                <th scope="col">标题</th>
                <th scope="col">开发分支</th>
                <th class="num" scope="col">待合入</th>
                <th class="num" scope="col">已合入</th>
                <th scope="col">基线</th>
                <th class="num" scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="story in filteredStories" :key="story.id">
                <td>
                  <button class="link-btn u-mono" @click="viewStory(story.id)">
                    {{ story.story_no }} ↗
                  </button>
                  <span class="status-dot" :class="`tone-${STATUS_TONES[story.status]}`"></span>
                </td>
                <td>
                  <span class="story-title" :title="story.title">{{ story.title }}</span>
                </td>
                <td><span class="u-mono branch-cell">{{ story.branch_name }}</span></td>
                <td class="num u-mono">
                  <span :class="story.ahead_count ? 'pending' : 'u-muted'">
                    {{ story.ahead_count }}
                  </span>
                </td>
                <td class="num u-mono u-muted">{{ story.merged_count }}</td>
                <td>
                  <span class="u-mono baseline-cell">
                    {{ story.fork_short_sha || '—' }}
                  </span>
                  <span v-if="story.outdated" class="u-label warn">快照过期</span>
                  <span v-else-if="story.source === 'store'" class="u-label">快照</span>
                </td>
                <td class="num">
                  <button
                    class="btn btn--quiet btn--sm"
                    @click="viewCommits(story.branch_name, story.id)"
                  >
                    查看提交树
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <p v-if="unboundStories.length" class="u-muted unbound">
          另有 {{ unboundStories.length }} 张需求单未绑定开发分支，绑定后才会出现在上表。
        </p>
      </section>

      <section class="branch-section">
        <div class="branch-section__head">
          <h2 class="card__title">按分支</h2>
          <span class="u-label">分支视角：迁出点、HEAD 与同步状态</span>
        </div>

        <div v-if="!branchGroups.length" class="u-muted empty-tip">
          当前项目还没有开发分支记录。
        </div>

        <div v-else class="branch-list">
          <section v-for="group in branchGroups" :key="group.name" class="card branch">
            <div class="card__head">
              <div>
                <h2 class="card__title u-mono">{{ group.name }}</h2>
                <span class="u-label">
                  基线 {{ group.base_branch }} · 待合入 {{ group.ahead_count }} 条
                  <template v-if="group.merged_count"> · 已合入 {{ group.merged_count }} 条</template>
                </span>
              </div>
              <span
                class="sync-badge"
                :data-tone="group.status === 'ok' ? 'ok' : 'warn'"
              >
                <span class="sync-badge__dot"></span>
                {{ group.status === 'ok' ? '同步正常' : group.status }}
              </span>
            </div>

            <div class="fork-row">
              <div class="fork-row__item">
                <span class="u-label">迁出点</span>
                <span class="u-mono fork-row__sha">{{ group.fork_short_sha || '—' }}</span>
              </div>
              <div class="fork-row__item">
                <span class="u-label">HEAD</span>
                <span class="u-mono fork-row__sha">{{ group.head_short_sha || '—' }}</span>
              </div>
              <div class="fork-row__item">
                <span class="u-label">来源</span>
                <span class="u-label">{{ group.source === 'live' ? '实时仓库' : '库内快照' }}</span>
              </div>
              <div class="fork-row__item">
                <span class="u-label">上次同步</span>
                <span class="u-mono">
                  {{ group.last_synced_at ? formatTime(group.last_synced_at) : '—' }}
                </span>
              </div>
            </div>

            <div v-if="group.stories.length" class="story-row">
              <span class="u-label">关联需求单</span>
              <button
                v-for="story in group.stories"
                :key="story.id"
                class="btn btn--quiet btn--sm u-mono"
                @click="viewStory(story.id)"
              >
                {{ story.story_no }} ↗
              </button>
            </div>

            <div class="card__actions">
              <a
                v-if="group.links.branch"
                :href="group.links.branch"
                target="_blank"
                rel="noopener"
                class="btn btn--sm"
              >
                打开分支 ↗
              </a>
              <a
                v-if="group.links.compare"
                :href="group.links.compare"
                target="_blank"
                rel="noopener"
                class="btn btn--sm"
              >
                对比 {{ group.base_branch }}...{{ group.name }} ↗
              </a>
              <button
                v-if="team.canManage"
                class="btn btn--sm"
                :disabled="busyBranch === group.name"
                @click="syncNow(group)"
              >
                {{ busyBranch === group.name ? '同步中…' : '立即同步' }}
              </button>
              <button class="btn btn--primary btn--sm" @click="viewCommits(group.name)">
                查看提交树
              </button>
            </div>
          </section>
        </div>
      </section>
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
.page__head-right { display: flex; align-items: center; gap: var(--space-3); }
.page__project { font-weight: 600; }
.page__count { font-size: var(--fs-h2); font-weight: 600; }
.page__rule { height: 1px; background: linear-gradient(90deg, color-mix(in srgb, var(--accent) 52%, transparent), color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%, var(--line-hair) 82%); margin-bottom: var(--space-8); }
.card {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-6);
}
.card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--line-hair);
}
.card__title { font-size: var(--fs-h2); line-height: var(--lh-h2); font-weight: 600; }
.search { max-width: 260px; }
.empty-tip { padding: var(--space-4) 0; }
.story-table { min-width: 860px; }
.story-table tbody td { height: 46px; }
.link-btn {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
}
.link-btn:hover { text-decoration: underline; }
.story-title { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.branch-cell { font-size: 11px; color: var(--ink-2); }
.baseline-cell { font-size: 12px; }
.warn { color: var(--signal-warn); margin-left: var(--space-2); }
.pending { color: var(--status-pending-accept); font-weight: 600; }
.status-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-left: var(--space-2);
  border-radius: 50%;
  vertical-align: middle;
  background: var(--ink-3);
}
.tone-planning { background: var(--status-planning); }
.tone-developing { background: var(--status-developing); }
.tone-pending_test { background: var(--status-pending-test); }
.tone-pending_accept { background: var(--status-pending-accept); }
.tone-accepted { background: var(--status-accepted); }
.tone-released { background: var(--status-released); }
.tone-branch { background: var(--status-branch); }
.unbound { margin-top: var(--space-4); font-size: var(--fs-label); }
.branch-section { margin-top: var(--space-8); }
.sync-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 10px;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-pill);
  font-size: var(--fs-label);
  line-height: 18px;
  white-space: nowrap;
}
.sync-badge[data-tone="ok"] {
  color: var(--status-released);
  border-color: color-mix(in srgb, var(--status-released) 45%, transparent);
  background: color-mix(in srgb, var(--status-released) 10%, transparent);
}
.sync-badge[data-tone="warn"] {
  color: var(--status-pending-accept);
  border-color: color-mix(in srgb, var(--status-pending-accept) 45%, transparent);
  background: color-mix(in srgb, var(--status-pending-accept) 10%, transparent);
}
.sync-badge__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 8px -1px currentColor;
}
.branch-section__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: var(--space-3);
}
.branch-list { display: flex; flex-direction: column; gap: var(--space-4); }
.fork-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-6);
  padding: var(--space-4) 0;
  border-bottom: 1px solid var(--line-hair);
}
.fork-row__item { display: flex; flex-direction: column; gap: var(--space-1); }
.fork-row__sha { font-size: var(--fs-body); }
.story-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding: var(--space-3) 0;
}
.card__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.card__actions a { text-decoration: none; }
@media (max-width: 992px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .card__head { flex-direction: column; }
}
</style>
