<script setup>
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'

import { mcpApi } from '../../api/mcp'
import { useTeamStore } from '../../stores/team'
import { useToastStore } from '../../stores/toast'
import { copyText } from '../../utils/clipboard'

const route = useRoute()
const team = useTeamStore()
const toast = useToastStore()

const teamId = computed(() => Number(route.params.teamId) || 0)
const catalog = ref(null)
const tokens = ref([])
const invocations = ref([])
const loading = ref(false)
const busy = ref(false)
const tokenScope = ref('mine')
const secret = ref('')
const secretBox = ref(null)
const secretPulse = ref(false)

const form = reactive({
  name: 'CodeBuddy',
  scopes: [],
  days: 30,
})

const DAY_OPTIONS = [1, 7, 30, 90, 180]
const STATUS_TEXT = { available: '可用', building: '开发中' }
const TOKEN_STATUS = { active: '生效中', expired: '已过期', revoked: '已吊销' }

const canManageTeam = computed(() => catalog.value?.role === 'owner')
const endpoints = computed(() => catalog.value?.endpoints || [])
const scopes = computed(() => catalog.value?.scopes || [])
const templates = computed(() => catalog.value?.templates || [])

const highRiskKeys = computed(
  () => new Set(scopes.value.filter((row) => row.high_risk).map((row) => row.key))
)
const hasHighRisk = computed(() =>
  form.scopes.some((key) => highRiskKeys.value.has(key))
)

const configSnippet = computed(() => {
  const servers = {}
  endpoints.value
    .filter((row) => row.status === 'available')
    .forEach((row) => {
      servers[`collab-${row.key}`] = {
        type: 'http',
        url: `${window.location.origin}${row.path}`,
        headers: { Authorization: 'Bearer <粘贴你的令牌>' },
      }
    })
  return JSON.stringify({ mcpServers: servers }, null, 2)
})

function scopeMeta(key) {
  return scopes.value.find((row) => row.key === key) || null
}

function applyTemplate(tpl) {
  if (!tpl.allowed) {
    toast.notify('当前角色不能签发全流程令牌', { tone: 'error' })
    return
  }
  form.scopes = [...tpl.scopes]
}

async function loadCatalog() {
  if (!teamId.value) return
  catalog.value = await mcpApi.catalog(teamId.value)
}

async function loadTokens() {
  if (!teamId.value) return
  const data = await mcpApi.tokens(teamId.value, tokenScope.value)
  tokens.value = data.results || []
}

async function loadInvocations() {
  if (!teamId.value) return
  const data = await mcpApi.invocations(teamId.value)
  invocations.value = (data.results || []).slice(0, 20)
}

async function loadAll() {
  if (!teamId.value) return
  loading.value = true
  try {
    await Promise.all([loadCatalog(), loadTokens(), loadInvocations()])
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    loading.value = false
  }
}

async function switchTokenScope(scope) {
  tokenScope.value = scope
  try {
    await loadTokens()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

async function createToken() {
  const available = new Set(
    scopes.value.filter((row) => row.allowed).map((row) => row.key)
  )
  const picked = form.scopes.filter((key) => available.has(key))
  if (!picked.length) {
    toast.notify('至少选择一个能力', { tone: 'error' })
    return
  }
  busy.value = true
  try {
    const data = await mcpApi.createToken(teamId.value, {
      name: form.name.trim() || 'AI 客户端',
      scopes: picked,
      expires_in_days: form.days,
    })
    secret.value = data.token
    toast.notify('令牌已生成，请立即复制', { tone: 'success' })
    form.scopes = []
    await Promise.all([loadTokens(), loadInvocations()])
    await nextTick()
    secretPulse.value = true
    secretBox.value?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    secretBox.value?.focus({ preventScroll: true })
    window.setTimeout(() => {
      secretPulse.value = false
    }, 1800)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function revoke(row) {
  if (!window.confirm(`确定吊销「${row.name}」（${row.prefix}）吗？`)) return
  busy.value = true
  try {
    await mcpApi.revokeToken(teamId.value, row.id)
    toast.notify('令牌已吊销', { tone: 'success' })
    await loadTokens()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function copy(value, label) {
  const ok = await copyText(value)
  toast.notify(ok ? `${label}已复制` : '复制失败，请手动选中', {
    tone: ok ? 'success' : 'error',
  })
}

onMounted(async () => {
  await team.loadTeams().catch(() => {})
  await team.ensureRole(teamId.value)
  await loadAll()
})
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 智能能力 / 能力外接</nav>
        <h1 class="display">能力外接</h1>
        <p class="u-muted page__lead">
          平台把需求单、代码评审、流水线部署做成 MCP 端点。端点与工具由系统后台配置，
          你只需要按当前角色勾选能力，生成令牌后填进自己的 AI 客户端。
        </p>
      </div>
      <div class="page__head-right">
        <span v-if="catalog" class="chip">当前角色：{{ catalog.role_label }}</span>
      </div>
    </div>
    <div class="page__rule"></div>

    <section class="endpoint-grid" data-tour="mcp-catalog">
      <article v-for="row in endpoints" :key="row.key" class="endpoint">
        <header class="endpoint__head">
          <h2 class="endpoint__name">{{ row.name }}</h2>
          <span class="chip" :data-status="row.status">
            {{ STATUS_TEXT[row.status] || row.status }}
          </span>
        </header>
        <p class="endpoint__desc">{{ row.description }}</p>
        <div class="endpoint__path u-mono">{{ row.path }}</div>
        <div class="endpoint__tools u-label">
          {{ row.tool_count }} 个工具
          <span v-if="row.tools.length">
            · {{ row.tools.slice(0, 3).map((tool) => tool.title).join(' / ') }}
          </span>
        </div>
      </article>
    </section>

    <div class="split">
      <section class="box">
        <div class="box__head">
          <div>
            <div class="u-label u-mono">issue token</div>
            <h2 class="box__title">生成令牌</h2>
          </div>
          <span class="u-muted box__hint">令牌只显示一次</span>
        </div>

        <div class="field">
          <label class="field__label" for="token-name">名称</label>
          <input
            id="token-name"
            v-model="form.name"
            class="field__control"
            maxlength="64"
            placeholder="例如：CodeBuddy 本机"
          />
        </div>

        <div class="field">
          <div class="field__label">能力</div>
          <div class="templates">
            <button
              v-for="tpl in templates"
              :key="tpl.key"
              class="btn btn--quiet btn--sm"
              :disabled="!tpl.allowed"
              :title="tpl.description"
              @click="applyTemplate(tpl)"
            >
              {{ tpl.label }}
            </button>
          </div>
          <div class="scope-list">
            <label
              v-for="row in scopes"
              :key="row.key"
              class="scope"
              :class="{ 'is-disabled': !row.allowed }"
            >
              <input
                v-model="form.scopes"
                type="checkbox"
                :value="row.key"
                :disabled="!row.allowed"
              />
              <span class="scope__main">
                <span class="scope__label">{{ row.label }}</span>
                <span class="scope__key u-mono">{{ row.key }}</span>
              </span>
              <span class="scope__meta">
                <span v-if="row.high_risk" class="scope__risk">高风险</span>
                {{ row.min_role_label }}
              </span>
            </label>
          </div>
        </div>

        <div class="field">
          <label class="field__label" for="token-days">有效期</label>
          <select
            id="token-days"
            v-model.number="form.days"
            class="field__control"
          >
            <option v-for="day in DAY_OPTIONS" :key="day" :value="day">
              {{ day }} 天
            </option>
          </select>
          <p v-if="hasHighRisk" class="field__hint">
            含最终决定能力（验收/评审通过/生产部署）的令牌建议选 1–7 天；
            泄露时可在下方列表立即吊销。
          </p>
        </div>

        <button class="btn btn--primary" :disabled="busy" @click="createToken">
          {{ busy ? '生成中…' : '生成令牌' }}
        </button>

        <div
          v-if="secret"
          ref="secretBox"
          class="secret"
          :class="{ 'is-fresh': secretPulse }"
          tabindex="-1"
          aria-live="polite"
        >
          <div class="secret__head">
            <span class="secret__title">令牌已生成</span>
            <span class="u-label u-mono">只显示这一次</span>
          </div>
          <div class="secret__text u-mono">{{ secret }}</div>
          <div class="secret__ops">
            <button class="btn btn--primary btn--sm" @click="copy(secret, '令牌')">
              复制令牌
            </button>
            <button class="btn btn--quiet btn--sm" @click="secret = ''">
              我已保存
            </button>
          </div>
          <p class="u-muted secret__note">
            关闭后无法再次查看。泄露时到下方令牌列表立即吊销。
          </p>
        </div>
      </section>

      <section class="box">
        <div class="box__head">
          <div>
            <div class="u-label u-mono">client config</div>
            <h2 class="box__title">填进 AI 客户端</h2>
          </div>
          <button class="btn btn--quiet btn--sm" @click="copy(configSnippet, '配置')">
            复制配置
          </button>
        </div>
        <p class="u-muted box__hint">
          各客户端字段名可能不同，核心是 HTTP 端点 + Bearer 头。
        </p>
        <pre class="code u-mono">{{ configSnippet }}</pre>
      </section>
    </div>

    <section class="box">
      <div class="box__head">
        <div>
          <div class="u-label u-mono">tokens</div>
          <h2 class="box__title">令牌</h2>
        </div>
        <div class="box__tabs">
          <button
            class="tab"
            :class="{ 'is-active': tokenScope === 'mine' }"
            @click="switchTokenScope('mine')"
          >
            我的
          </button>
          <button
            v-if="canManageTeam"
            class="tab"
            :class="{ 'is-active': tokenScope === 'team' }"
            @click="switchTokenScope('team')"
          >
            团队
          </button>
        </div>
      </div>

      <div v-if="tokens.length" class="table-wrap">
        <table class="data-table token-table">
          <thead>
            <tr>
              <th>名称</th>
              <th>前缀</th>
              <th>能力</th>
              <th>到期</th>
              <th>最近使用</th>
              <th>状态</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in tokens" :key="row.id">
              <td>
                {{ row.name }}
                <span v-if="row.user" class="u-muted">· {{ row.user.display_name }}</span>
              </td>
              <td class="u-mono">{{ row.prefix }}</td>
              <td class="cell-wrap">{{ row.scope_labels.join(' / ') }}</td>
              <td class="u-mono">{{ row.expires_at.slice(0, 10) }}</td>
              <td class="u-mono">
                {{ row.last_used_at ? row.last_used_at.slice(0, 16).replace('T', ' ') : '—' }}
              </td>
              <td>
                <span class="chip" :data-status="row.status">
                  {{ TOKEN_STATUS[row.status] || row.status }}
                </span>
              </td>
              <td>
                <button
                  v-if="row.status === 'active'"
                  class="btn btn--quiet btn--sm btn--danger"
                  :disabled="busy"
                  @click="revoke(row)"
                >
                  吊销
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else-if="!loading" class="empty">
        <p class="u-muted">还没有令牌。勾选上方能力生成一个。</p>
      </div>
    </section>

    <section class="box">
      <div class="box__head">
        <div>
          <div class="u-label u-mono">audit</div>
          <h2 class="box__title">最近调用</h2>
        </div>
        <button class="btn btn--quiet btn--sm" @click="loadInvocations">
          刷新
        </button>
      </div>

      <div v-if="invocations.length" class="call-list">
        <div v-for="row in invocations" :key="row.id" class="call">
          <span class="call__time u-mono">{{ row.created_at.slice(11, 19) }}</span>
          <span class="call__tool u-mono">{{ row.endpoint }}.{{ row.tool }}</span>
          <span class="call__user u-muted">{{ row.user?.display_name || '—' }}</span>
          <span class="call__result" :class="{ 'is-bad': !row.ok }">
            {{ row.ok ? '成功' : row.denied ? '拒绝' : '失败' }}
            <span v-if="row.error_code" class="u-mono">{{ row.error_code }}</span>
          </span>
          <span class="call__ms u-mono">{{ row.latency_ms }}ms</span>
        </div>
      </div>
      <div v-else-if="!loading" class="empty">
        <p class="u-muted">还没有调用记录。把令牌填进客户端后，这里会出现每次调用。</p>
      </div>
    </section>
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
.page__head-right { display: flex; gap: var(--space-2); }
.page__lead { margin-top: var(--space-2); max-width: 780px; }
.page__rule {
  height: 1px;
  margin-bottom: var(--space-8);
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--accent) 52%, transparent),
    color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%,
    var(--line-hair) 82%
  );
}
.chip {
  padding: 1px 6px;
  border: 1px solid var(--line-hair);
  font-size: 10px;
  color: var(--ink-2);
  white-space: nowrap;
}
.chip[data-status='available'] { border-color: var(--status-released); color: var(--status-released); }
.chip[data-status='building'] { border-style: dashed; }
.chip[data-status='active'] { border-color: var(--accent); color: var(--accent); }
.chip[data-status='expired'],
.chip[data-status='revoked'] { color: var(--ink-3); }

.endpoint-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: var(--space-4);
  margin-bottom: var(--space-6);
}
.endpoint {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-5);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
}
.endpoint__head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.endpoint__name { margin: 0; font-size: 15px; font-weight: 600; }
.endpoint__desc { margin: 0; min-height: 42px; color: var(--ink-2); font-size: var(--fs-label); line-height: 1.7; }
.endpoint__path { color: var(--ink-3); font-size: 11px; word-break: break-all; }
.endpoint__tools { color: var(--ink-3); font-size: 10px; }

.split {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  gap: var(--space-4);
  margin-bottom: var(--space-6);
}
@media (max-width: 1024px) {
  .split { grid-template-columns: 1fr; }
}
.box {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-5);
  margin-bottom: var(--space-6);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
}
.split .box { margin-bottom: 0; }
.box__head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-3); }
.box__title { margin: 2px 0 0; font-size: 15px; font-weight: 600; }
.box__hint { font-size: var(--fs-label); }
.box__tabs { display: flex; gap: var(--space-3); }
.tab {
  padding: 3px 0;
  border: 0;
  border-bottom: 2px solid transparent;
  background: none;
  color: var(--ink-2);
  font: inherit;
  font-size: var(--fs-label);
  cursor: pointer;
}
.tab.is-active { color: var(--ink); border-bottom-color: var(--accent); font-weight: 600; }

.secret {
  padding: var(--space-4);
  border: 1px solid color-mix(in srgb, var(--accent) 36%, transparent);
  border-radius: var(--radius-md);
  background: var(--accent-soft);
  outline: none;
  scroll-margin-top: calc(var(--topbar-h) + var(--space-4));
  transition: border-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.secret:focus-visible,
.secret:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 22%, transparent);
}
.secret.is-fresh {
  animation: secret-pop 720ms var(--ease-spring);
}
.secret__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  margin-bottom: var(--space-3);
}
.secret__title {
  color: var(--accent);
  font-weight: 650;
  font-size: var(--fs-label);
}
.secret__text {
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: var(--bg-void);
  color: var(--ink);
  font-size: 12px;
  word-break: break-all;
}
.secret__ops { display: flex; gap: var(--space-2); margin-top: var(--space-3); }
.secret__note { margin: var(--space-2) 0 0; font-size: 11px; }
@keyframes secret-pop {
  0% { opacity: 0; transform: translateY(8px); }
  55% { opacity: 1; transform: translateY(0); }
  100% { opacity: 1; transform: translateY(0); }
}

.templates { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.scope-list {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.scope {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: 8px var(--space-3);
  border-bottom: 1px solid var(--line-hair);
  font-size: var(--fs-label);
  cursor: pointer;
}
.scope:last-child { border-bottom: 0; }
.scope.is-disabled { cursor: not-allowed; opacity: 0.55; }
.scope__main { display: flex; align-items: center; gap: var(--space-3); min-width: 0; }
.scope__label { font-weight: 600; }
.scope__key { color: var(--ink-3); font-size: 10px; }
.scope__meta { margin-left: auto; display: flex; align-items: center; gap: 6px; color: var(--ink-3); font-size: 10px; white-space: nowrap; }
.scope__risk { color: var(--status-failed, #e06c75); }

.code {
  margin: 0;
  padding: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--bg-void);
  color: var(--ink-2);
  font-size: 11px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-all;
}

.token-table { min-width: 960px; }
.cell-wrap { white-space: normal; }
.empty { padding: var(--space-8) 0; }

.call-list { display: flex; flex-direction: column; }
.call {
  display: grid;
  grid-template-columns: 70px minmax(160px, 1.4fr) minmax(80px, 0.8fr) minmax(120px, 1fr) 60px;
  align-items: center;
  gap: var(--space-3);
  padding: 9px 0;
  border-bottom: 1px solid var(--line-hair);
  font-size: var(--fs-label);
}
.call:last-child { border-bottom: 0; }
.call__time { color: var(--ink-3); font-size: 11px; }
.call__tool { font-size: 11px; }
.call__result { color: var(--status-released); }
.call__result.is-bad { color: var(--status-failed, #e06c75); }
.call__ms { color: var(--ink-3); font-size: 10px; text-align: right; }
</style>
