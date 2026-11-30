<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { codeApi } from '../../api/code'
import { formatTime, repoLinks } from '../../config/constants'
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
const branchRows = ref([])
const commitRows = ref([])
const loading = ref(false)
const error = ref('')
const busyBranch = ref('')

async function load() {
  if (!teamId.value || !project.currentProjectId) {
    branchRows.value = []
    commitRows.value = []
    error.value = ''
    loading.value = false
    return
  }
  loading.value = true
  try {
    const [projectRows, branchData, commitData] = await Promise.all([
      codeApi.projects(teamId.value),
      codeApi.branches(teamId.value, { project_id: project.currentProjectId }),
      codeApi.commits(teamId.value, { project_id: project.currentProjectId }),
    ])
    projects.value = projectRows
    branchRows.value = branchData.results || []
    commitRows.value = commitData.results || []
    error.value = ''
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => team.epoch, load)
watch(() => project.epoch, load)

const groups = computed(() => {
  const projectRow = projects.value.find((row) => row.id === project.currentProjectId)
  return branchRows.value.map((branch) => {
    const commits = commitRows.value.filter((row) => row.branch_name === branch.name)
    const stories = []
    const seen = new Set()
    for (const row of commits) {
      if (row.story && row.story_no && !seen.has(row.story_no)) {
        seen.add(row.story_no)
        stories.push({ storyNo: row.story_no, id: row.story })
      }
    }
    return {
      ...branch,
      stories,
      authors: new Set(commits.map((row) => row.author).filter(Boolean)).size,
      additions: commits.reduce((sum, row) => sum + row.additions, 0),
      deletions: commits.reduce((sum, row) => sum + row.deletions, 0),
      files_changed: commits.reduce((sum, row) => sum + row.files_changed, 0),
      links: repoLinks(projectRow?.repo_url || '', branch.name, branch.base_branch),
    }
  })
})

function viewCommits(branch) {
  router.push({
    name: 'code-commits',
    params: { teamId: teamId.value },
    query: { branch },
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

function retry() {
  load().catch((err) => toast.notify(err.message, { tone: 'error' }))
}
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 代码工程 / 分支查看</nav>
        <h1 class="display">分支查看</h1>
        <p class="u-muted page__lead">
          每条开发分支记录它从基线切出的位置（迁出点）与当前 head，只统计基线之后的新增提交。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">当前项目</span>
        <span class="page__project">{{ project.currentProject?.name || '未选择' }}</span>
        <span class="u-label">分支数</span>
        <span class="u-num page__count">{{ groups.length }}</span>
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

    <div v-else-if="loading && !groups.length" class="state-block">
      <div class="state-block__desc">正在汇总当前项目的开发分支…</div>
    </div>

    <div v-else-if="!groups.length" class="state-block">
      <div class="state-block__title">当前项目还没有分支记录</div>
      <div class="state-block__desc">
        仓库接入并完成首次同步后，这里会出现分支、迁出点与同步状态。
      </div>
    </div>

    <div v-else class="branch-list">
      <section v-for="group in groups" :key="group.name" class="card branch">
        <div class="card__head">
          <div>
            <h2 class="card__title u-mono">{{ group.name }}</h2>
            <span class="u-label">基线 {{ group.base_branch }}</span>
          </div>
          <span class="u-label">{{ group.commit_count }} commit</span>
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
            <span class="u-label">同步状态</span>
            <span class="fork-row__status" :class="`is-${group.last_sync_status}`">
              {{ group.status_label }}
            </span>
          </div>
          <div class="fork-row__item">
            <span class="u-label">上次同步</span>
            <span class="u-mono">{{ group.last_synced_at ? formatTime(group.last_synced_at) : '—' }}</span>
          </div>
        </div>

        <div class="kpi-row">
          <div><span class="u-label">新增行</span><span class="u-num kpi add">+{{ group.additions }}</span></div>
          <div><span class="u-label">删除行</span><span class="u-num kpi del">−{{ group.deletions }}</span></div>
          <div><span class="u-label">变更文件</span><span class="u-num kpi">{{ group.files_changed }}</span></div>
          <div><span class="u-label">参与作者</span><span class="u-num kpi">{{ group.authors }}</span></div>
        </div>

        <div v-if="group.stories.length" class="story-row">
          <span class="u-label">关联需求单</span>
          <button
            v-for="story in group.stories"
            :key="story.id"
            class="btn btn--quiet btn--sm u-mono"
            @click="viewStory(story.id)"
          >
            {{ story.storyNo }} ↗
          </button>
        </div>

        <p v-if="group.last_sync_message" class="u-muted sync-error">
          {{ group.last_sync_message }}
        </p>

        <div class="card__actions">
          <a v-if="group.links.branch" :href="group.links.branch" target="_blank" rel="noopener" class="btn btn--sm">
            打开分支 ↗
          </a>
          <a v-if="group.links.compare" :href="group.links.compare" target="_blank" rel="noopener" class="btn btn--sm">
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
          <button class="btn btn--primary btn--sm" @click="viewCommits(group.name)">查看提交树</button>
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
.page__lead { margin-top: var(--space-2); }
.page__head-right { display: flex; align-items: center; gap: var(--space-3); }
.page__project { font-weight: 600; }
.page__count { font-size: var(--fs-h2); font-weight: 600; }
.page__rule { height: 2px; background: var(--line-base); margin-bottom: var(--space-8); }
.branch-list { display: flex; flex-direction: column; gap: var(--space-6); }
.card {
  border: 1px solid var(--line-base);
  background: var(--bg-surface);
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
.fork-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-6);
  padding: var(--space-4) 0;
  border-bottom: 1px solid var(--line-hair);
}
.fork-row__item { display: flex; flex-direction: column; gap: var(--space-1); }
.fork-row__sha { font-size: var(--fs-body); }
.fork-row__status { font-size: var(--fs-body); }
.fork-row__status.is-ok { color: var(--status-released); }
.fork-row__status.is-failed { color: var(--signal-error); }
.fork-row__status.is-pending { color: var(--ink-3); }
.kpi-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-4);
  padding: var(--space-6) 0;
}
.kpi-row > div { display: flex; flex-direction: column; gap: var(--space-1); }
.kpi { font-size: 18px; line-height: 26px; font-weight: 600; }
.kpi.add { color: var(--status-released); }
.kpi.del { color: var(--signal-error); }
.story-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding: var(--space-3) 0;
  border-top: 1px solid var(--line-hair);
}
.sync-error { margin-top: var(--space-3); color: var(--signal-error); font-size: var(--fs-label); }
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
  .kpi-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .page__head { flex-direction: column; align-items: flex-start; }
}
</style>
