<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import ServerDeployModal from './components/ServerDeployModal.vue'
import ServerFormModal from './components/ServerFormModal.vue'
import ServerOnboardingModal from './components/ServerOnboardingModal.vue'
import ServerReportModal from './components/ServerReportModal.vue'
import { deliveryApi } from '../../api/delivery'
import { formatTime } from '../../config/constants'
import { useProjectStore } from '../../stores/project'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'

const route = useRoute()
const team = useTeamStore()
const project = useProjectStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const servers = ref([])
const summary = ref({ total: 0, online: 0, offline: 0, unknown: 0 })
const providers = ref([])
const osFamilies = ref([])
const installHints = ref({})
const loading = ref(false)
const error = ref('')
const formOpen = ref(false)
const guideOpen = ref(false)
const deployServer = ref(null)
const editing = ref(null)
const report = ref(null)
const busyKey = ref('')

const providerMap = computed(
  () => Object.fromEntries(providers.value.map((row) => [row.key, row]))
)
const statusTone = (status) =>
  ({ online: 'released', offline: 'failed' }[status] || 'planning')

function busy(server, action) {
  return busyKey.value === `${server.id}:${action}`
}

function nextStep(server) {
  return (server.onboarding?.steps || []).find((step) => !step.done) || null
}

async function load() {
  if (!teamId.value) return
  loading.value = true
  try {
    const data = await deliveryApi.servers(teamId.value)
    servers.value = data.results || []
    summary.value = data.summary || summary.value
    error.value = ''
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function loadCatalog() {
  try {
    const data = await deliveryApi.providers(teamId.value)
    providers.value = data.providers || []
    osFamilies.value = data.os_families || []
    installHints.value = data.install_hints || {}
  } catch {
    providers.value = []
  }
}

function openCreate() {
  editing.value = null
  formOpen.value = true
}

function openEdit(server) {
  editing.value = server
  formOpen.value = true
}

async function onSaved() {
  formOpen.value = false
  await load()
}

async function runAction(server, action) {
  busyKey.value = `${server.id}:${action}`
  try {
    let result
    if (action === 'test') {
      result = await deliveryApi.testServer(teamId.value, server.id)
      report.value = { server, mode: 'test', result }
    } else if (action === 'bootstrap') {
      result = await deliveryApi.bootstrapServer(teamId.value, server.id, {
        install: false,
      })
      report.value = { server, mode: 'bootstrap', result }
    }
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
    await load()
  } finally {
    busyKey.value = ''
  }
}

async function resetFingerprint(server) {
  if (!window.confirm(`清除 ${server.name} 的主机指纹吗？下次连接会重新记录。`)) return
  try {
    await deliveryApi.resetFingerprint(teamId.value, server.id)
    toast.notify('主机指纹已清除')
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

async function remove(server) {
  if (
    !window.confirm(
      `删除服务器「${server.name}」？已绑定流水线时需要先改绑，历史部署记录会保留。`
    )
  ) {
    return
  }
  try {
    await deliveryApi.removeServer(teamId.value, server.id)
    toast.notify('服务器已删除')
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

function onReportUpdated(result) {
  if (report.value) report.value = { ...report.value, result }
  load()
}

function onGuideDone() {
  guideOpen.value = false
  if (team.canManage) openCreate()
}

onMounted(async () => {
  await Promise.all([load(), loadCatalog()])
})

watch(team.epoch, () => {
  load()
  loadCatalog()
})
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 交付部署 / 服务器配置</nav>
        <h1 class="display">服务器配置</h1>
        <p class="u-muted page__lead">
          接入你已有的云主机：选厂商 → 填地址与凭据 → 测试并初始化，之后流水线就能直接把代码发上去。
        </p>
      </div>
      <div class="page__head-right">
        <button class="btn btn--sm" @click="guideOpen = true">接入指引</button>
        <button class="btn btn--sm" :disabled="loading" @click="load">刷新</button>
        <button v-if="team.canManage" class="btn btn--primary btn--sm" @click="openCreate">
          ＋ 添加服务器
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div class="summary-row">
      <div><span class="u-label">服务器</span><span class="u-num summary-row__value">{{ summary.total }}</span></div>
      <div><span class="u-label">在线</span><span class="u-num summary-row__value accent">{{ summary.online }}</span></div>
      <div><span class="u-label">连接失败</span><span class="u-num summary-row__value danger">{{ summary.offline }}</span></div>
      <div><span class="u-label">未检测</span><span class="u-num summary-row__value">{{ summary.unknown }}</span></div>
    </div>

    <div class="guide">
      <div class="guide__step">
        <span class="guide__num u-mono">01</span>
        <span><strong>选云厂商</strong><em>腾讯云 / 阿里云 / AWS / 华为云 / Azure / GCP</em></span>
      </div>
      <div class="guide__step">
        <span class="guide__num u-mono">02</span>
        <span><strong>填地址与凭据</strong><em>私钥或密码，加密落库、不回显</em></span>
      </div>
      <div class="guide__step">
        <span class="guide__num u-mono">03</span>
        <span><strong>检测并初始化</strong><em>识别系统与依赖，下发部署脚本</em></span>
      </div>
    </div>

    <div v-if="error" class="state-block">
      <div class="state-block__title">服务器列表没能加载</div>
      <div class="state-block__desc">{{ error }}</div>
      <button class="btn" @click="load">重试加载</button>
    </div>

    <div v-else-if="!servers.length && !loading" class="state-block">
      <div class="state-block__title">还没有接入服务器</div>
      <div class="state-block__desc">
        先用「接入指引」在服务器上跑一次初始化脚本，再回来添加服务器；
        流水线就能通过 SSH 在上面执行发布阶段。
      </div>
      <div class="empty-actions">
        <button class="btn" @click="guideOpen = true">查看接入指引</button>
        <button v-if="team.canManage" class="btn btn--primary" @click="openCreate">
          添加服务器
        </button>
      </div>
    </div>

    <div v-else class="server-grid" data-tour="server-list">
      <article
        v-for="server in servers"
        :key="server.id"
        class="server-card"
        :data-status="server.status"
      >
        <header class="server-card__head">
          <div class="server-card__identity">
            <span class="provider-badge">{{ providerMap[server.provider]?.short || server.provider_label }}</span>
            <h2 class="server-card__name">{{ server.name }}</h2>
            <span class="u-mono server-card__host">{{ server.host }}:{{ server.ssh_port }}</span>
          </div>
          <span class="status-chip" :data-tone="statusTone(server.status)">
            {{ server.status_label }}
          </span>
        </header>

        <div class="server-card__meta">
          <div>
            <span class="u-label">登录用户</span>
            <span class="u-mono">{{ server.ssh_user }}</span>
          </div>
          <div>
            <span class="u-label">系统</span>
            <span>{{ server.facts?.OS_NAME || server.os_label }}</span>
          </div>
          <div>
            <span class="u-label">流水线</span>
            <span class="u-num">{{ server.pipeline_count }}</span>
          </div>
          <div>
            <span class="u-label">最近检测</span>
            <span>{{ formatTime(server.last_checked_at) }}</span>
          </div>
        </div>

        <div class="server-card__paths u-mono">
          <span>{{ server.work_root }}</span>
          <span class="server-card__arrow">→</span>
          <span>{{ server.web_root }}</span>
        </div>

        <div v-if="server.repo_url" class="server-card__repo u-mono">
          <span class="u-label">仓库</span>
          <span>{{ server.repo_url }}</span>
          <span class="u-mono">@{{ server.repo_branch }}</span>
        </div>

        <div v-if="server.onboarding" class="onboarding">
          <div class="onboarding__head">
            <span class="u-label">接入进度</span>
            <span class="u-mono">{{ server.onboarding.done }}/{{ server.onboarding.total }}</span>
          </div>
          <div class="onboarding__steps">
            <span
              v-for="step in server.onboarding.steps"
              :key="step.key"
              class="onboarding__step"
              :data-done="step.done"
              :title="step.done ? `${step.label}：已完成` : `${step.label}：${step.hint}`"
            >
              {{ step.label }}
            </span>
          </div>
          <div v-if="nextStep(server)" class="onboarding__next">
            下一步：{{ nextStep(server).hint }}
          </div>
        </div>

        <p v-if="server.notes" class="server-card__notes">{{ server.notes }}</p>
        <p v-if="server.last_error" class="server-card__error">{{ server.last_error }}</p>

        <footer class="server-card__actions">
          <template v-if="team.canManage">
            <button
              class="btn btn--sm"
              :disabled="!!busyKey"
              @click="runAction(server, 'test')"
            >
              {{ busy(server, 'test') ? '连接中…' : '测试连接' }}
            </button>
            <button
              class="btn btn--sm"
              :disabled="!!busyKey"
              @click="runAction(server, 'bootstrap')"
            >
              {{ busy(server, 'bootstrap') ? '检查中…' : '初始化检查' }}
            </button>
            <button
              class="btn btn--sm"
              :disabled="!!busyKey"
              title="先只读探测服务器拓扑与已有脚本，确认后再下发"
              @click="deployServer = server"
            >
              下发部署脚本
            </button>
            <button class="btn btn--sm btn--quiet" @click="openEdit(server)">编辑</button>
            <button
              v-if="server.host_key_fingerprint"
              class="btn btn--sm btn--quiet"
              @click="resetFingerprint(server)"
            >
              清空指纹
            </button>
            <button class="btn btn--sm btn--danger" @click="remove(server)">删除</button>
          </template>
          <span v-else class="u-label">仅负责人/管理员可测试与修改服务器</span>
        </footer>
      </article>
    </div>

    <ServerOnboardingModal
      v-if="guideOpen"
      :team-id="teamId"
      @close="guideOpen = false"
      @done="onGuideDone"
    />

    <ServerDeployModal
      v-if="deployServer"
      :team-id="teamId"
      :server="deployServer"
      :project-id="project.currentProjectId"
      @close="deployServer = null"
      @updated="load"
    />

    <ServerFormModal
      v-if="formOpen"
      :team-id="teamId"
      :server="editing"
      :providers="providers"
      :os-families="osFamilies"
      @close="formOpen = false"
      @saved="onSaved"
    />

    <ServerReportModal
      v-if="report"
      :team-id="teamId"
      :server="report.server"
      :mode="report.mode"
      :result="report.result"
      :install-hints="installHints"
      @close="report = null"
      @updated="onReportUpdated"
    />
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-8) var(--margin) var(--space-12);
}
.page__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-6);
}
.page__crumb { margin-bottom: var(--space-4); }
.page__lead { margin-top: var(--space-2); max-width: 70ch; }
.page__head-right { display: flex; align-items: center; gap: var(--space-3); }
.page__rule {
  height: 1px;
  background: var(--line-hair);
  margin-bottom: var(--space-4);
}
.summary-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-8);
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--line-hair);
  margin-bottom: var(--space-4);
}
.summary-row > div { display: flex; align-items: baseline; gap: var(--space-2); }
.summary-row__value { font-size: 18px; font-weight: 600; }
.summary-row__value.accent { color: var(--accent); }
.summary-row__value.danger { color: var(--signal-error); }
.empty-actions { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.guide {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-6);
}
.guide__step {
  display: flex;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--card-fill);
}
.guide__num { color: var(--accent-blue); font-size: 11px; }
.guide__step span:last-child { display: flex; flex-direction: column; gap: 2px; }
.guide__step strong { font-size: var(--fs-label); color: var(--ink); }
.guide__step em { font-style: normal; font-size: 11px; color: var(--ink-3); }
.server-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(420px, 1fr));
  gap: var(--space-4);
}
.server-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-6);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  position: relative;
  overflow: hidden;
}
.server-card::before {
  content: "";
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 2px;
  background: var(--line-base);
}
.server-card[data-status="online"]::before { background: var(--accent); box-shadow: 0 0 14px -2px var(--accent); }
.server-card[data-status="offline"]::before { background: var(--signal-error); }
.server-card__head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-3);
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--line-hair);
}
.server-card__identity { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.provider-badge {
  align-self: flex-start;
  padding: 0 7px;
  border: 1px solid color-mix(in srgb, var(--accent-blue) 46%, transparent);
  border-radius: var(--radius-xs);
  font-family: var(--font-mono);
  font-size: 10px;
  line-height: 17px;
  color: var(--accent-blue);
}
.server-card__name { font-size: var(--fs-h2); font-weight: 600; }
.server-card__host { font-size: 11px; color: var(--ink-3); }
.server-card__meta {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-2);
}
.server-card__meta > div { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.server-card__meta > div span:last-child {
  font-size: 11px;
  color: var(--ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.server-card__paths {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  font-size: 10px;
  color: var(--ink-3);
  overflow-wrap: anywhere;
}
.server-card__arrow { color: var(--accent); }
.server-card__repo {
  display: flex;
  align-items: baseline;
  gap: var(--space-2);
  font-size: 10px;
  color: var(--ink-3);
  overflow-wrap: anywhere;
}
.onboarding {
  padding: var(--space-3);
  border: 1px dashed var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--bg-paper);
}
.onboarding__head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: var(--space-2);
}
.onboarding__steps { display: flex; flex-wrap: wrap; gap: 4px; }
.onboarding__step {
  padding: 1px 7px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  font-size: 10px;
  color: var(--ink-3);
}
.onboarding__step[data-done="true"] {
  border-color: color-mix(in srgb, var(--accent) 46%, transparent);
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 7%, transparent);
}
.onboarding__next {
  margin-top: var(--space-2);
  font-size: 11px;
  color: var(--signal-warn);
  line-height: 18px;
}
.server-card__notes { font-size: 11px; color: var(--ink-3); }
.server-card__error {
  padding: var(--space-2) var(--space-3);
  border-left: 2px solid var(--signal-error);
  background: color-mix(in srgb, var(--signal-error) 7%, transparent);
  font-size: 11px;
  color: var(--signal-error);
  overflow-wrap: anywhere;
}
.server-card__actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: var(--space-2);
  margin-top: auto;
  padding-top: var(--space-3);
  border-top: 1px solid var(--line-hair);
}
@media (max-width: 1180px) {
  .server-grid { grid-template-columns: 1fr; }
  .guide { grid-template-columns: 1fr; }
}
@media (max-width: 720px) {
  .page__head { flex-direction: column; align-items: flex-start; }
  .server-card__meta { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
