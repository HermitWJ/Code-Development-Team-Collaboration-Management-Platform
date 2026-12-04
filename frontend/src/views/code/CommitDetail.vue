<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { codeApi } from '../../api/code'
import { formatTime } from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { copyText } from '../../utils/clipboard'

const route = useRoute()
const router = useRouter()
const project = useProjectStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const sha = computed(() => route.params.sha || '')
const detail = ref(null)
const loading = ref(false)
const error = ref('')

// 变更内容：实时从镜像仓库取，不落库
const diff = ref({ files: [], binary_files: 0 })
const diffLoading = ref(false)
const diffError = ref('')
const openFiles = ref({})

async function load() {
  if (!teamId.value || !sha.value) return
  loading.value = true
  try {
    detail.value = await codeApi.commit(
      teamId.value,
      sha.value,
      project.currentProjectId
    )
    error.value = ''
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function loadDiff() {
  if (!teamId.value || !sha.value) return
  diffLoading.value = true
  diffError.value = ''
  try {
    diff.value = await codeApi.commitDiff(
      teamId.value,
      sha.value,
      project.currentProjectId
    )
  } catch (err) {
    diffError.value = err.message
  } finally {
    diffLoading.value = false
  }
}

onMounted(() => {
  load()
  loadDiff()
})
watch([sha, () => project.epoch], () => {
  load()
  loadDiff()
})

function toggleFile(path) {
  openFiles.value = { ...openFiles.value, [path]: !openFiles.value[path] }
}

const copiedPath = ref('')
const copyTimer = ref(null)

async function copyPath(path) {
  const ok = await copyText(path)
  if (ok) {
    copiedPath.value = path
    clearTimeout(copyTimer.value)
    copyTimer.value = setTimeout(() => {
      copiedPath.value = ''
    }, 1500)
  }
}

// 把 unified diff 原文解析成结构化行：hunk 头 / 新增 / 删除 / 上下文，带双行号
function parsePatch(patch) {
  const rows = []
  let oldNo = 0
  let newNo = 0
  for (const line of (patch || '').split('\n')) {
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

function openStory() {
  if (!detail.value?.story_brief?.id) return
  router.push({
    name: 'stories',
    params: { teamId: teamId.value },
    query: { story: detail.value.story_brief.id },
  })
}
</script>

<template>
  <div class="page">
    <div class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 代码工程 / 代码提交 / commit 详情</nav>
        <h1 class="display">Commit 详情</h1>
        <p class="u-muted page__lead">
          {{ project.currentProject?.name || '当前项目' }} 下，开发分支相对基线的一条新增提交。
        </p>
      </div>
      <button class="btn btn--sm" @click="router.push({ name: 'code-commits', params: { teamId } })">
        ← 返回提交列表
      </button>
    </div>
    <div class="page__rule"></div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">commit 详情没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load">重试加载</button>
    </div>

    <div v-else-if="loading && !detail" class="state-block">
      <div class="state-block__desc">正在读取 commit 详情…</div>
    </div>

    <template v-else-if="detail">
      <section class="card">
        <div class="card__head">
          <div>
            <span class="u-label">SHA</span>
            <div class="sha u-mono">{{ detail.sha }}</div>
          </div>
          <span class="u-mono chip">{{ detail.short_sha }}</span>
        </div>
        <h2 class="commit-title">{{ detail.title }}</h2>
        <pre v-if="detail.message" class="message">{{ detail.message }}</pre>

        <div class="meta-grid">
          <div>
            <div class="meta-grid__key">所属项目</div>
            <div class="meta-grid__value">{{ detail.project_name }}</div>
          </div>
          <div>
            <div class="meta-grid__key">开发分支 → 基线</div>
            <div class="meta-grid__value u-mono">{{ detail.branch_name }} ← {{ detail.base_branch }}</div>
          </div>
          <div>
            <div class="meta-grid__key">作者</div>
            <div class="meta-grid__value">{{ detail.author || '—' }}</div>
          </div>
          <div>
            <div class="meta-grid__key">提交时间</div>
            <div class="meta-grid__value u-mono">{{ formatTime(detail.committed_at) }}</div>
          </div>
          <div>
            <div class="meta-grid__key">关联需求单</div>
            <div class="meta-grid__value">
              <button v-if="detail.story_brief?.id" class="btn btn--quiet btn--sm u-mono" @click="openStory">
                {{ detail.story_brief.story_no }} · {{ detail.story_brief.title }} ↗
              </button>
              <span v-else>—</span>
            </div>
          </div>
          <div>
            <div class="meta-grid__key">变更统计</div>
            <div class="meta-grid__value u-mono">
              <span class="add">+{{ detail.additions }}</span> /
              <span class="del">−{{ detail.deletions }}</span> ·
              {{ detail.files_changed }} 个文件
            </div>
          </div>
          <div>
            <div class="meta-grid__key">父提交</div>
            <div class="meta-grid__value u-mono">
              {{ (detail.parents || []).length ? detail.parents.map((p) => p.slice(0, 8)).join(' / ') : '—' }}
            </div>
          </div>
          <div>
            <div class="meta-grid__key">迁出点</div>
            <div class="meta-grid__value u-mono">
              {{ detail.fork_point_sha ? detail.fork_point_sha.slice(0, 8) : '—' }}
            </div>
          </div>
        </div>

        <div class="card__actions">
          <a v-if="detail.repo_links?.repo" :href="detail.repo_links.repo" target="_blank" rel="noopener" class="btn btn--sm">
            打开仓库 ↗
          </a>
          <a v-if="detail.repo_links?.branch" :href="detail.repo_links.branch" target="_blank" rel="noopener" class="btn btn--sm">
            打开分支 ↗
          </a>
          <a v-if="detail.repo_links?.compare" :href="detail.repo_links.compare" target="_blank" rel="noopener" class="btn btn--sm">
            分支对比 ↗
          </a>
          <a v-if="detail.repo_links?.commit" :href="detail.repo_links.commit" target="_blank" rel="noopener" class="btn btn--primary btn--sm">
            在仓库中查看 commit ↗
          </a>
        </div>
      </section>

      <section class="card">
        <div class="card__head">
          <h2 class="card__title">变更内容</h2>
          <span class="u-label">
            {{ diff.files.length }} 个文件
            <template v-if="diff.binary_files">· {{ diff.binary_files }} 个二进制</template>
          </span>
        </div>

        <div v-if="diffLoading" class="u-muted">正在读取变更内容…</div>
        <div v-else-if="diffError" class="u-muted">
          {{ diffError }}（镜像仓库尚未同步该 commit 时会这样）
        </div>
        <div v-else-if="!diff.files.length" class="u-muted">
          暂时取不到变更内容；平台只在同步时记录标题与统计，diff 实时从镜像仓库读取。
        </div>

        <div v-else class="diff-list">
          <div v-for="file in diff.files" :key="file.path" class="diff-file">
            <div class="diff-file__head" @click="toggleFile(file.path)">
              <span class="diff-file__arrow">{{ openFiles[file.path] ? '▾' : '▸' }}</span>
              <span class="u-mono diff-file__path">{{ file.path }}</span>
              <button
                class="btn btn--quiet btn--sm u-mono"
                @click.stop="copyPath(file.path)"
              >
                {{ copiedPath === file.path ? '已复制' : '复制路径' }}
              </button>
              <span v-if="file.binary" class="u-label">二进制</span>
              <span class="diff-file__stat u-mono">
                <span class="add">+{{ file.additions }}</span>
                <span class="del">−{{ file.deletions }}</span>
              </span>
              <span class="diff-file__bars">
                <i
                  class="diff-file__bar diff-file__bar--add"
                  :style="{ flexGrow: Math.max(file.additions, 1) }"
                ></i>
                <i
                  v-if="file.deletions"
                  class="diff-file__bar diff-file__bar--del"
                  :style="{ flexGrow: file.deletions }"
                ></i>
              </span>
            </div>
            <div v-if="openFiles[file.path] && file.binary" class="diff-empty u-muted">
              二进制文件，不展示内容对比。
            </div>
            <div v-else-if="openFiles[file.path] && !file.patch" class="diff-empty u-muted">
              暂时取不到这个文件的内容差异。
            </div>
            <div v-else-if="openFiles[file.path]" class="diff-code">
              <div
                v-for="(row, index) in parsePatch(file.patch)"
                :key="index"
                class="diff-code__row"
                :class="`is-${row.type}`"
              >
                <span class="diff-code__no">{{ row.oldNo }}</span>
                <span class="diff-code__no">{{ row.newNo }}</span>
                <span class="diff-code__sign">
                  {{ row.type === 'add' ? '+' : row.type === 'del' ? '−' : '' }}
                </span>
                <span class="diff-code__text">{{ row.text }}</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="card note">
        <div class="u-label">数据来源</div>
        <p class="u-muted">
          记录来自当前项目下开发分支相对基线的新增提交：平台自动同步（webhook / 定时校准）或手工导入；
          diff 实时从服务器上的镜像仓库读取，<strong>不入库</strong>，所以平台数据库里不保存成员源码。
        </p>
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
.page__rule { height: 1px; background: linear-gradient(90deg, color-mix(in srgb, var(--accent) 52%, transparent), color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%, var(--line-hair) 82%); margin-bottom: var(--space-8); }
.card {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  padding: var(--space-6);
  margin-bottom: var(--space-6);
}
.card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-6);
}
.sha { font-size: var(--fs-h2); line-height: var(--lh-h2); word-break: break-all; }
.chip {
  padding: 2px 8px;
  border: 1px solid var(--accent);
  color: var(--accent);
}
.commit-title { font-size: var(--fs-h2); line-height: var(--lh-h2); margin-bottom: var(--space-4); }
.message {
  margin: 0 0 var(--space-6);
  padding: var(--space-3) var(--space-4);
  background: var(--bg-sunken);
  font-family: var(--font-ui);
  font-size: var(--fs-body);
  white-space: pre-wrap;
  color: var(--ink-2);
}
.meta-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-4);
  margin-bottom: var(--space-6);
}
.meta-grid__key {
  font-size: var(--fs-label);
  color: var(--ink-3);
  margin-bottom: var(--space-1);
}
.meta-grid__value { font-size: var(--fs-body); }
.card__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.card__actions a { text-decoration: none; }
.add { color: var(--status-released); }
.del { color: var(--signal-error); }
.diff-list { display: flex; flex-direction: column; gap: var(--space-2); }
.diff-file { border-bottom: 1px solid var(--line-hair); padding-bottom: var(--space-2); }
.diff-file__head {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) 0;
  color: var(--ink);
  cursor: pointer;
}
.diff-file__head:hover .diff-file__path { color: var(--accent); }
.diff-file__arrow { color: var(--ink-3); font-size: 12px; flex-shrink: 0; }
.diff-file__path { flex: 1 1 auto; font-size: var(--fs-mono); overflow-wrap: anywhere; }
.diff-file__stat { display: flex; gap: var(--space-2); font-size: var(--fs-label); flex-shrink: 0; }
.diff-file__bars {
  display: flex;
  width: 64px;
  height: 6px;
  overflow: hidden;
  border-radius: 2px;
  flex-shrink: 0;
}
.diff-file__bar--add { background: var(--status-released); }
.diff-file__bar--del { background: var(--signal-error); }
.diff-empty { padding: var(--space-2) 0 var(--space-3); }
.diff-code {
  margin: var(--space-2) 0 var(--space-3);
  border: 1px solid var(--line-hair);
  background: var(--bg-surface);
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 20px;
  overflow-x: auto;
}
.diff-code__row {
  display: grid;
  grid-template-columns: 44px 44px 18px 1fr;
  min-width: max-content;
}
.diff-code__no {
  padding: 0 var(--space-2);
  color: var(--ink-3);
  text-align: right;
  background: var(--bg-sunken);
  user-select: none;
}
.diff-code__sign {
  text-align: center;
  color: transparent;
  user-select: none;
}
.diff-code__text {
  padding: 0 var(--space-3);
  white-space: pre;
  color: var(--ink-2);
}
.diff-code__row.is-add { background: color-mix(in srgb, var(--status-released) 14%, transparent); }
.diff-code__row.is-add .diff-code__sign { color: var(--status-released); }
.diff-code__row.is-add .diff-code__text { color: var(--ink); }
.diff-code__row.is-del { background: color-mix(in srgb, var(--signal-error) 14%, transparent); }
.diff-code__row.is-del .diff-code__sign { color: var(--signal-error); }
.diff-code__row.is-del .diff-code__text { color: var(--ink); }
.diff-code__row.is-hunk {
  background: var(--bg-sunken);
  color: var(--ink-3);
  border-top: 1px solid var(--line-hair);
  border-bottom: 1px solid var(--line-hair);
}
.note p { margin-top: var(--space-2); line-height: 1.7; }
@media (max-width: 992px) {
  .meta-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .page__head { flex-direction: column; align-items: flex-start; }
}
</style>
