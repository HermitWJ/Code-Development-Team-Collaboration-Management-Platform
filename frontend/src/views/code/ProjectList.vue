<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import ProjectFormModal from './components/ProjectFormModal.vue'
import { codeApi } from '../../api/code'
import { repoLinks } from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'
import { restoreShatter, shatter } from '../../utils/shatter'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const projects = ref([])
const loading = ref(false)
const error = ref('')

// 新建 / 编辑走弹窗，页面左侧只保留项目列表
const modalOpen = ref(false)
const editingProject = ref(null)

async function load() {
  if (!teamId.value) return
  loading.value = true
  try {
    projects.value = await codeApi.projects(teamId.value)
    error.value = ''
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => team.epoch, load)

function links(row) {
  return repoLinks(row.repo_url, row.main_branch)
}

function openCreate() {
  editingProject.value = null
  modalOpen.value = true
}

function startEdit(row) {
  editingProject.value = row
  modalOpen.value = true
}

async function onSaved() {
  await load()
  await project.loadProjects(teamId.value)
}

async function remove(row, event) {
  if (
    !window.confirm(
      `确定删除项目「${row.name}」吗？项目下的 commit 记录会一并删除，需求单会解除项目归属。`
    )
  ) return
  const el = event?.currentTarget?.closest('.card') || null
  await shatter(el)
  try {
    await codeApi.removeProject(teamId.value, row.id)
    await load()
    await project.loadProjects(teamId.value)
    toast.notify(`项目 ${row.slug} 已删除`)
  } catch (err) {
    restoreShatter(el)
    toast.notify(err.message, { tone: 'error' })
  }
}

function viewStories(row) {
  project.switchProject(row.id)
  router.push({
    name: 'stories',
    params: { teamId: teamId.value },
    query: { project_id: row.id },
  })
}

function viewCommits(row) {
  project.switchProject(row.id)
  router.push({
    name: 'code-commits',
    params: { teamId: teamId.value },
    query: { project_id: row.id },
  })
}
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 项目管理</nav>
        <h1 class="display">项目管理</h1>
        <p class="u-muted page__lead">
          一个团队下可以有多个项目；每个项目绑定自己的代码仓库与基线分支，全站数据按当前项目隔离。
        </p>
      </div>
      <div class="page__head-right">
        <span class="u-label">项目数</span>
        <span class="u-num page__count">{{ projects.length }}</span>
        <button
          v-if="team.canManage"
          class="btn btn--primary btn--sm"
          data-tour="project-create"
          @click="openCreate"
        >
          ＋ 新建项目
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">项目列表没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load">重试加载</button>
    </div>

    <div v-else-if="!projects.length && !loading" class="card empty-card">
      <div class="state-block__title">还没有项目</div>
      <div class="field__hint">
        点右上角「新建项目」创建第一个项目，再绑定代码仓库。
      </div>
    </div>

    <div v-else class="projects" data-tour="project-cards">
      <section v-for="row in projects" :key="row.id" class="card project">
        <div class="card__head">
          <div>
            <h2 class="card__title">{{ row.name }}</h2>
            <span class="u-mono project__slug">{{ row.slug }}</span>
          </div>
          <span class="u-label">{{ row.story_count }} 需求 · {{ row.commit_count }} commit</span>
        </div>
        <p v-if="row.description" class="u-muted project__desc">{{ row.description }}</p>
        <div class="meta-grid">
          <div>
            <div class="meta-grid__key">代码仓库</div>
            <div class="meta-grid__value project__repo">
              <a v-if="links(row).repo" :href="links(row).repo" target="_blank" rel="noopener">
                {{ row.repo_url }} ↗
              </a>
              <span v-else>{{ row.repo_url || '未绑定' }}</span>
            </div>
          </div>
          <div>
            <div class="meta-grid__key">基线分支</div>
            <div class="meta-grid__value">
              <a v-if="links(row).branch" :href="links(row).branch" target="_blank" rel="noopener"
                class="u-mono">{{ row.main_branch }} ↗</a>
              <span v-else class="u-mono">{{ row.main_branch }}</span>
            </div>
          </div>
          <div class="meta-grid__full">
            <div class="meta-grid__key">克隆地址（私有仓库可选，用只读 Deploy Key）</div>
            <div class="meta-grid__value u-mono">{{ row.clone_url || '与仓库地址相同' }}</div>
          </div>
          <div class="meta-grid__full">
            <div class="meta-grid__key">定时同步</div>
            <div class="meta-grid__value">
              {{ row.sync_enabled ? '已开启（定时校准分支 head）' : '未开启' }}
              <span v-if="row.webhook_token" class="u-mono project__webhook">
                · webhook /api/v1/webhooks/git/{{ row.webhook_token }}
              </span>
            </div>
          </div>
        </div>
        <div class="card__actions">
          <button class="btn btn--sm" @click="viewStories(row)">查看需求单</button>
          <button class="btn btn--sm" @click="viewCommits(row)">查看提交</button>
          <template v-if="team.canManage">
            <button class="btn btn--sm" @click="startEdit(row)">编辑</button>
            <button class="btn btn--sm btn--danger" @click="remove(row, $event)">删除</button>
          </template>
        </div>
      </section>
    </div>

    <ProjectFormModal
      v-if="modalOpen"
      :team-id="teamId"
      :project="editingProject"
      :can-manage="team.canManage"
      @close="modalOpen = false"
      @saved="onSaved"
    />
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
.page__count { font-size: var(--fs-h2); font-weight: 600; }
.page__rule { height: 1px; background: linear-gradient(90deg, color-mix(in srgb, var(--accent) 52%, transparent), color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%, var(--line-hair) 82%); margin-bottom: var(--space-8); }
.projects { display: flex; flex-direction: column; gap: var(--space-4); }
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
.project__slug { font-size: var(--fs-label); color: var(--ink-3); }
.project__desc { margin-top: var(--space-3); }
.project__repo { overflow-wrap: anywhere; }
.project__webhook { color: var(--ink-3); font-size: 11px; overflow-wrap: anywhere; }
.meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
  margin-top: var(--space-4);
}
.meta-grid__full { grid-column: 1 / -1; }
.meta-grid__key { font-size: var(--fs-label); color: var(--ink-3); margin-bottom: var(--space-1); }
.meta-grid__value { font-size: var(--fs-body); overflow-wrap: anywhere; }
.card__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: var(--space-6);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.empty-card { padding: var(--space-8); text-align: center; }
.field__hint { margin-top: var(--space-2); font-size: var(--fs-label); color: var(--ink-3); }
@media (max-width: 992px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .meta-grid { grid-template-columns: 1fr; }
}
</style>
