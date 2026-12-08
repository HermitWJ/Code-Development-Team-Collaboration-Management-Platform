<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import TeamFormModal from '../components/TeamFormModal.vue'
import { teamApi } from '../api/team'
import { ASSIGNABLE_ROLES, ROLE_LABELS } from '../config/constants'
import { useTeamStore } from '../stores/team'
import { useUserStore } from '../stores/user'
import { copyText } from '../utils/clipboard'
import { restoreShatter, shatter } from '../utils/shatter'
import { useToastStore } from '../stores/toast'

const route = useRoute()
const router = useRouter()
const team = useTeamStore()
const userStore = useUserStore()
const toast = useToastStore()

// 工作台把团队设置作为页签嵌入，标题与面包屑由工作台统一提供
defineProps({
  embedded: { type: Boolean, default: false },
})

// 团队创建只对团队管理员开放（资格来自平台超管发放的密钥）
const canCreateTeam = computed(() => Boolean(userStore.user?.is_team_admin))

const teamId = computed(() => Number(route.params.teamId) || 0)

function goWorkbench(query = {}) {
  router.push({
    name: 'workbench',
    params: { teamId: teamId.value },
    query,
  })
}
const current = computed(
  () => team.teams.find((item) => item.id === teamId.value) || null
)
const isOwner = computed(() => team.myRole === 'owner')
const canManage = computed(() => team.canManage)
const canOpenRepo = computed(() =>
  /^https?:\/\//i.test(settingsForm.value.git_repo_url || '')
)

const settingsForm = ref({ name: '', git_repo_url: '' })
const settingsBusy = ref(false)
const keyword = ref('')
const candidates = ref([])
const roleToAdd = ref('member')
const busyId = ref(null)

// 新建 / 编辑团队走弹窗，页面只保留概览与成员管理
const modalOpen = ref(false)
const editingTeam = ref(null)

function openCreate() {
  editingTeam.value = null
  modalOpen.value = true
}

function openEdit() {
  editingTeam.value = current.value
  modalOpen.value = true
}

async function onTeamCreated(created) {
  await team.loadTeams()
  await team.switchTeam(created.id, { reload: false })
  goWorkbench({ tab: 'team' })
}

async function onTeamSaved() {
  await team.loadTeams()
  fillSettings()
}

function fillSettings() {
  settingsForm.value = {
    name: current.value?.name || '',
    git_repo_url: current.value?.git_repo_url || '',
  }
}

async function refreshAll() {
  await team.loadTeams().catch(() => {})
  await team.refreshMembers().catch(() => {})
  fillSettings()
  newTeamCode.value = ''
  await loadInvites()
  await loadInviteCode()
}

onMounted(refreshAll)
watch(() => team.epoch, refreshAll)

async function switchTo(row) {
  await team.switchTeam(row.id, { reload: false })
  router.push({
    name: 'workbench',
    params: { teamId: row.id },
    query: { tab: 'team' },
  })
}

async function deleteTeam(row, event) {
  if (
    !window.confirm(
      `确定删除团队「${row.name}」(${row.slug}) 吗？\n团队内的需求单、成员与流转记录会一并删除，且不可恢复。`
    )
  ) {
    return
  }
  const el = event?.currentTarget?.closest('.team-row, .danger-zone') || null
  await shatter(el)
  try {
    await teamApi.remove(row.id)
    await team.loadTeams()
    if (team.currentTeamId === row.id) {
      const next = team.teams[0]?.id || 0
      await team.switchTeam(next, { reload: false })
      router.push({
        name: 'workbench',
        params: { teamId: next },
        query: { tab: 'team' },
      })
    }
    toast.notify(`团队 ${row.slug} 已删除`)
  } catch (err) {
    restoreShatter(el)
    toast.notify(err.message, { tone: 'error' })
  }
}

// ---- 添加成员：输入即搜的下拉候选 ----
const dropdownOpen = ref(false)
const searching = ref(false)
const addBox = ref(null)
let searchTimer = null

const memberUserIds = computed(
  () => new Set(team.members.map((row) => row.user.id))
)
// 已在团队的人不再出现在候选里，避免"能点但必然报错"
const candidateRows = computed(() =>
  candidates.value.filter((user) => !memberUserIds.value.has(user.id))
)

function onKeywordInput() {
  window.clearTimeout(searchTimer)
  dropdownOpen.value = true
  const text = keyword.value.trim()
  if (!text) {
    candidates.value = []
    searching.value = false
    return
  }
  searching.value = true
  // 停顿 250ms 再查，避免每敲一个字都打接口
  searchTimer = window.setTimeout(() => runSearch(text), 250)
}

async function runSearch(text) {
  try {
    candidates.value = await teamApi.searchUsers(text)
  } catch (err) {
    candidates.value = []
    toast.notify(err.message, { tone: 'error' })
  } finally {
    if (keyword.value.trim() === text) searching.value = false
  }
}

function roleLabel(role) {
  return ASSIGNABLE_ROLES.find((item) => item.value === role)?.label || role
}

function handleOutsideClick(event) {
  if (addBox.value && !addBox.value.contains(event.target)) {
    dropdownOpen.value = false
  }
}

onMounted(() => document.addEventListener('mousedown', handleOutsideClick))
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', handleOutsideClick)
  window.clearTimeout(searchTimer)
})

async function addMember(user) {
  busyId.value = user.id
  try {
    await teamApi.addMember(teamId.value, {
      user_id: user.id,
      role: roleToAdd.value,
    })
    await team.refreshMembers()
    candidates.value = candidates.value.filter((row) => row.id !== user.id)
    keyword.value = ''
    dropdownOpen.value = false
    toast.notify(`${user.username} 已加入，角色：${roleLabel(roleToAdd.value)}`)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyId.value = null
  }
}

async function changeRole(row, event) {
  const role = event.target.value
  busyId.value = row.user.id
  try {
    await teamApi.updateRole(teamId.value, row.user.id, role)
    await team.refreshMembers()
    toast.notify(`${row.user.display_name} 已设为${ROLE_LABELS[role]}`)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
    await team.refreshMembers().catch(() => {})
  } finally {
    busyId.value = null
  }
}

async function removeMember(row, event) {
  if (!window.confirm(`确定从团队移除 ${row.user.display_name} 吗？`)) return
  const el = event?.currentTarget?.closest('.member-row') || null
  busyId.value = row.user.id
  await shatter(el)
  try {
    await teamApi.removeMember(teamId.value, row.user.id)
    await team.refreshMembers()
    toast.notify('成员已移除')
  } catch (err) {
    restoreShatter(el)
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busyId.value = null
  }
}

// ---- 注册邀请：一次性链接，持链接的人可自助注册并自动入队 ----
const invites = ref([])
const inviteRole = ref('member')
const inviteBusy = ref(false)
const newInviteUrl = ref('')

async function loadInvites() {
  if (!canManage.value || !teamId.value) {
    invites.value = []
    return
  }
  try {
    invites.value = await teamApi.invites(teamId.value)
  } catch {
    invites.value = []
  }
}

function inviteUrl(token) {
  return `${window.location.origin}/register?invite=${encodeURIComponent(token)}`
}

async function createInvite() {
  inviteBusy.value = true
  try {
    const row = await teamApi.createInvite(teamId.value, { role: inviteRole.value })
    newInviteUrl.value = inviteUrl(row.token)
    await loadInvites()
    await copyInviteLink()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    inviteBusy.value = false
  }
}

async function copyInviteLink() {
  if (!newInviteUrl.value) return
  const ok = await copyText(newInviteUrl.value)
  toast.notify(ok ? '邀请链接已复制，发给对方即可' : '复制失败，请手动选择', {
    tone: ok ? 'success' : 'error',
  })
}

async function revokeInvite(row) {
  if (!window.confirm(`撤销这条「${row.role_label}」邀请？撤销后链接立即失效。`)) return
  try {
    await teamApi.removeInvite(teamId.value, row.id)
    await loadInvites()
    toast.notify('邀请已撤销')
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  }
}

function inviteState(row) {
  if (row.is_used) return `已使用 · ${row.used_by?.username || '-'}`
  if (row.is_expired) return '已过期'
  return '待使用'
}

function inviteExpiry(row) {
  const date = new Date(row.expires_at)
  return Number.isNaN(date.getTime()) ? '-' : date.toLocaleDateString('zh-CN')
}

// ---- 团队统一邀请码：邀请链接之外的第二道校验 ----
const codeStatus = ref({ configured: false, updated_at: null })
const newTeamCode = ref('')
const codeBusy = ref(false)

async function loadInviteCode() {
  if (!canManage.value || !teamId.value) {
    codeStatus.value = { configured: false, updated_at: null }
    return
  }
  try {
    codeStatus.value = await teamApi.inviteCode(teamId.value)
  } catch {
    codeStatus.value = { configured: false, updated_at: null }
  }
}

async function rotateTeamCode() {
  const tip = codeStatus.value.configured
    ? '重新生成后旧邀请码立即失效，已发出的邀请链接需要新码才能注册，确定？'
    : '生成团队邀请码？设置后，凭邀请链接注册的人还要填对邀请码。'
  if (!window.confirm(tip)) return
  codeBusy.value = true
  try {
    const res = await teamApi.rotateInviteCode(teamId.value)
    newTeamCode.value = res.code
    await loadInviteCode()
    await copyTeamCode()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    codeBusy.value = false
  }
}

async function disableTeamCode() {
  if (!window.confirm('停用后，凭邀请链接即可注册（不再要求邀请码），确定？')) return
  codeBusy.value = true
  try {
    await teamApi.disableInviteCode(teamId.value)
    newTeamCode.value = ''
    await loadInviteCode()
    toast.notify('团队邀请码已停用')
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    codeBusy.value = false
  }
}

async function copyTeamCode() {
  if (!newTeamCode.value) return
  const ok = await copyText(newTeamCode.value)
  toast.notify(ok ? '团队邀请码已复制' : '复制失败，请手动选择', {
    tone: ok ? 'success' : 'error',
  })
}
</script>

<template>
  <div class="page" :class="{ 'is-embedded': embedded }">
    <div v-if="!embedded" class="page__head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 团队管理 / 团队设置</nav>
        <h1 class="display">团队管理</h1>
        <p class="u-muted page__lead">创建、切换、删除团队，管理成员与验收负责人。</p>
      </div>
      <div class="page__head-right">
        <span class="u-label">当前团队</span>
        <span class="page__team">{{ current?.name || '—' }}</span>
        <button
          v-if="canCreateTeam"
          class="btn btn--primary btn--sm"
          @click="openCreate"
        >
          ＋ 新建团队
        </button>
      </div>
    </div>
    <div v-if="embedded" class="page__bar">
      <span class="u-label">共 {{ team.teams.length }} 个团队</span>
      <button
        v-if="canCreateTeam"
        class="btn btn--primary btn--sm"
        @click="openCreate"
      >
        ＋ 新建团队
      </button>
    </div>
    <div v-if="!embedded" class="page__rule"></div>

    <div class="grid">
      <section class="card">
        <div class="card__head">
          <h2 class="card__title">01 / 我的团队</h2>
          <span class="u-label">共 {{ team.teams.length }} 个</span>
        </div>

        <div v-if="team.teams.length" class="team-list">
          <div
            v-for="row in team.teams"
            :key="row.id"
            class="team-row"
            :class="{ 'is-current': row.id === teamId }"
          >
            <div class="team-row__main">
              <div>
                {{ row.name }}
                <span v-if="row.id === teamId" class="chip-current">当前</span>
              </div>
              <div class="u-label u-mono">
                {{ row.slug }} · 我的角色 {{ ROLE_LABELS[row.my_role] || row.my_role || '—' }}
              </div>
            </div>
            <div class="team-row__ops">
              <button v-if="row.id !== teamId" class="btn btn--sm" @click="switchTo(row)">
                切换
              </button>
              <button
                v-if="row.my_role === 'owner'"
                class="btn btn--sm btn--danger"
                @click="deleteTeam(row, $event)"
              >
                删除
              </button>
            </div>
          </div>
        </div>
        <div v-else class="field__hint">
          {{
            canCreateTeam
              ? '还没有团队，用右上角「新建团队」创建第一个。'
              : '你还没有加入任何团队，请联系团队管理员邀请你。'
          }}
        </div>

        <div class="subform">
          <div class="field__hint">
            团队前缀用于需求单发号；创建者自动成为团队 owner，成员在下方统一管理。
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card__head">
          <h2 class="card__title">02 / 当前团队设置</h2>
          <span class="u-label u-mono">{{ current?.slug || '—' }}</span>
        </div>

        <template v-if="current">
          <div class="field">
            <label class="field__label">团队名</label>
            <div class="meta-grid__value">{{ current.name }}</div>
          </div>
          <div class="meta-grid">
            <div>
              <div class="meta-grid__key">单号前缀</div>
              <div class="meta-grid__value u-mono">{{ current.slug }}</div>
            </div>
            <div>
              <div class="meta-grid__key">我的角色</div>
              <div class="meta-grid__value">
                {{ ROLE_LABELS[team.myRole] || team.myRole || '—' }}
              </div>
            </div>
          </div>
          <div class="meta-grid">
            <div class="meta-grid__full">
              <div class="meta-grid__key">团队默认仓库</div>
              <div class="meta-grid__value">
                <a v-if="canOpenRepo" :href="current.git_repo_url" target="_blank" rel="noopener"
                  class="u-mono">{{ current.git_repo_url }} ↗</a>
                <span v-else class="u-mono u-muted">{{ current.git_repo_url || '未绑定' }}</span>
              </div>
            </div>
          </div>

          <div class="field">
            <label class="field__label">项目与代码仓库</label>
            <div class="field__hint">
              仓库地址、基线分支与本地仓库路径按项目维护；一个团队可以有多个项目，需求单在项目下绑定开发分支。
            </div>
            <button
              class="btn btn--sm"
              @click="router.push({ name: 'projects', params: { teamId } })"
            >
              前往项目与仓库 →
            </button>
          </div>

          <div class="card__actions">
            <button v-if="canManage" class="btn btn--primary btn--sm" @click="openEdit">
              编辑团队信息
            </button>
          </div>

          <div v-if="isOwner" class="danger-zone">
            <div>
              <div class="field__label">删除当前团队</div>
              <div class="field__hint">会一并删除需求单、成员与流转记录，不可恢复。</div>
            </div>
            <button class="btn btn--sm btn--danger" @click="deleteTeam(current, $event)">
              删除团队
            </button>
          </div>
        </template>
        <div v-else class="field__hint">请先创建或选择一个团队。</div>
      </section>
    </div>

    <section class="card members">
      <div class="card__head">
        <h2 class="card__title">03 / 团队成员</h2>
        <span class="u-label">验收负责人负责「待验收」的通过或打回</span>
      </div>

      <template v-if="current">
        <div class="member-list">
          <div v-for="row in team.members" :key="row.id" class="member-row">
            <span class="member-row__name">{{ row.user.display_name }}</span>
            <span class="u-label">{{ row.user.username }}</span>
            <select
              v-if="canManage && row.role !== 'owner'"
              class="member-role"
              :value="row.role"
              :disabled="busyId === row.user.id"
              :aria-label="`设置 ${row.user.display_name} 的角色`"
              @change="changeRole(row, $event)"
            >
              <option v-for="item in ASSIGNABLE_ROLES" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <span v-else class="u-label">
              {{ row.role_label || ROLE_LABELS[row.role] || row.role }}
            </span>
            <button
              v-if="canManage && row.role !== 'owner'"
              class="btn btn--quiet btn--sm btn--danger"
              :disabled="busyId === row.user.id"
              @click="removeMember(row, $event)"
            >
              移除
            </button>
            <span v-else class="u-label">—</span>
          </div>
        </div>

        <div v-if="canManage" class="subform">
          <div class="subform__head">
            <span class="field__label">添加成员</span>
            <span class="field__hint">
              输入用户名或邮箱，从下拉结果里选择；已在团队的人不会出现
            </span>
          </div>
          <div ref="addBox" class="add-member">
            <div class="add-member__row">
              <input
                v-model="keyword"
                class="underline-input add-member__input"
                placeholder="搜索用户名或邮箱"
                @input="onKeywordInput"
                @focus="dropdownOpen = true"
              />
              <select
                v-model="roleToAdd"
                class="underline-select add-member__role"
                aria-label="新成员角色"
              >
                <option v-for="item in ASSIGNABLE_ROLES" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </div>
            <div v-if="dropdownOpen" class="add-member__menu">
              <div v-if="searching" class="add-member__empty">搜索中…</div>
              <template v-else-if="candidateRows.length">
                <button
                  v-for="user in candidateRows"
                  :key="user.id"
                  class="add-member__option"
                  :disabled="busyId === user.id"
                  @mousedown.prevent="addMember(user)"
                >
                  <span class="add-member__name">{{ user.username }}</span>
                  <span class="add-member__hint">添加为{{ roleLabel(roleToAdd) }}</span>
                </button>
              </template>
              <div v-else class="add-member__empty">
                {{ keyword.trim() ? '没有匹配的用户，或对方已在团队中' : '输入关键字开始搜索' }}
              </div>
            </div>
          </div>
        </div>

        <div v-if="canManage" class="subform">
          <div class="field__label">注册邀请</div>
          <div class="field__hint">
            生成一次性链接，对方打开即可自助注册并自动加入本团队；链接 7 天内有效、使用后失效。
          </div>
          <div class="invite-code">
            <div class="invite-code__head">
              <span class="field__label">团队邀请码</span>
              <span class="u-label">
                {{ codeStatus.configured ? '已设置 · 链接 + 邀请码双重校验' : '未设置 · 仅凭链接即可注册' }}
              </span>
              <button class="btn btn--sm" :disabled="codeBusy" @click="rotateTeamCode">
                {{ codeStatus.configured ? '重新生成' : '生成邀请码' }}
              </button>
              <button
                v-if="codeStatus.configured"
                class="btn btn--quiet btn--sm btn--danger"
                :disabled="codeBusy"
                @click="disableTeamCode"
              >
                停用
              </button>
            </div>
            <div v-if="newTeamCode" class="invite-result">
              <code class="u-mono">{{ newTeamCode }}</code>
              <button class="btn btn--sm btn--quiet" @click="copyTeamCode">复制</button>
            </div>
            <div class="field__hint">
              邀请码只显示这一次，丢失就重新生成；同一团队共用一个码，设置后凭链接注册也必须填对。
            </div>
          </div>
          <div class="subform__row">
            <select v-model="inviteRole" class="underline-select subform__role" aria-label="邀请角色">
              <option v-for="item in ASSIGNABLE_ROLES" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <button class="btn btn--sm" :disabled="inviteBusy" @click="createInvite">
              {{ inviteBusy ? '生成中…' : '生成邀请链接' }}
            </button>
          </div>
          <div v-if="newInviteUrl" class="invite-result">
            <code class="u-mono">{{ newInviteUrl }}</code>
            <button class="btn btn--sm btn--quiet" @click="copyInviteLink">复制</button>
          </div>
          <div v-if="invites.length" class="invite-list">
            <div v-for="row in invites" :key="row.id" class="invite-row">
              <span class="invite-row__role">{{ row.role_label }}</span>
              <span class="u-label">{{ inviteState(row) }}</span>
              <span class="u-label">{{ inviteExpiry(row) }} 到期</span>
              <button
                class="btn btn--quiet btn--sm btn--danger"
                @click="revokeInvite(row)"
              >
                撤销
              </button>
            </div>
          </div>
          <div v-else class="field__hint">还没有生成过邀请链接。</div>
        </div>
      </template>
      <div v-else class="field__hint">选择团队后可管理成员。</div>
    </section>

    <section class="card agents-entry">
      <div class="card__head">
        <h2 class="card__title">04 / 智能体</h2>
        <span class="u-label">代码评审等能力由智能体提供</span>
      </div>
      <div class="field__hint">
        智能体是独立的可配置对象（名称、Prompt、模型、发布状态）。
        到「智能体平台」新建或编辑，发布后在代码评审页选择使用。
      </div>
      <div class="card__actions">
        <button
          class="btn btn--sm"
          @click="router.push({ name: 'agents', params: { teamId } })"
        >
          前往智能体平台 →
        </button>
      </div>
    </section>

    <TeamFormModal
      v-if="modalOpen"
      :team-id="teamId"
      :team="editingTeam"
      @close="modalOpen = false"
      @created="onTeamCreated"
      @saved="onTeamSaved"
    />
  </div>
</template>

<style scoped>
.page {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-12) var(--margin) var(--space-16);
}
/* 嵌入工作台页签时去掉重复的页边距与标题区 */
.page.is-embedded {
  max-width: none;
  padding: 0;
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
.page__head-right {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.page__team { font-weight: 600; }
/* 嵌入工作台时的精简工具栏 */
.page__bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}
.page__rule {
  height: 1px;
  background: linear-gradient(90deg, color-mix(in srgb, var(--accent) 52%, transparent), color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%, var(--line-hair) 82%);
  margin-bottom: var(--space-8);
}
.grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--space-6);
  margin-bottom: var(--space-6);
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
  margin-bottom: var(--space-6);
}
.card__title {
  font-size: var(--fs-h2);
  line-height: var(--lh-h2);
  font-weight: 600;
}
.card__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--space-2);
}
.team-list {
  border-top: 1px solid var(--line-base);
  margin-bottom: var(--space-8);
}
.team-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  min-height: 56px;
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--line-hair);
}
.team-row.is-current {
  background: var(--bg-sunken);
  box-shadow: inset 3px 0 0 var(--accent);
}
.team-row__main { min-width: 0; }
.team-row__ops {
  display: flex;
  gap: var(--space-2);
  flex: 0 0 auto;
}
.chip-current {
  margin-left: var(--space-2);
  padding: 0 6px;
  border: 1px solid var(--accent);
  border-radius: var(--radius-sm);
  color: var(--accent);
  font-size: 11px;
}
.subform {
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.subform__grid {
  display: grid;
  grid-template-columns: 1fr 140px;
  gap: var(--space-4);
}
.subform__row {
  display: flex;
  align-items: flex-end;
  gap: var(--space-4);
}
.subform__role { flex: 0 0 130px; font-size: var(--fs-label); }
.invite-result {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-3);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
}
.invite-result code {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--accent-blue);
}
.invite-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.invite-row {
  display: grid;
  grid-template-columns: 90px 1fr 110px 56px;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-2) 0;
  border-bottom: 1px solid var(--line-hair);
}
.invite-row__role { font-size: var(--fs-label); color: var(--ink); }
.invite-code {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
}
.invite-code__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2) var(--space-3);
}
.danger-zone {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  margin-top: var(--space-8);
  padding: var(--space-3) var(--space-4);
  border: 1px solid color-mix(in srgb, var(--signal-error) 55%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--signal-error) 7%, transparent);
}
.members { margin-top: var(--space-6); }
.agents-entry { margin-top: var(--space-6); }
.member-list {
  border-top: 1px solid var(--line-base);
  margin-bottom: var(--space-8);
}
.member-row {
  display: grid;
  grid-template-columns: 1fr 1fr 130px 56px;
  align-items: center;
  gap: var(--space-4);
  min-height: 48px;
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--line-hair);
  transition: background-color var(--t-hover) var(--ease-standard);
}
.member-row:hover {
  background: color-mix(in srgb, var(--accent) 5%, transparent);
}
.member-row__name { font-weight: 600; }
.member-role {
  padding: 2px 0;
  border: 0;
  border-bottom: 1px solid var(--line-base);
  background: transparent;
  font-size: var(--fs-label);
}
.subform__head {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}
.add-member { position: relative; }
.add-member__row {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.add-member__input { flex: 1; }
.add-member__role {
  flex: 0 0 140px;
  font-size: var(--fs-label);
}
.add-member__menu {
  position: absolute;
  z-index: 20;
  top: calc(100% + 6px);
  left: 0;
  right: 0;
  max-height: 260px;
  overflow-y: auto;
  padding: var(--space-1);
  border: 1px solid var(--line-base);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--bg-surface) 96%, transparent);
  box-shadow: var(--shadow-2);
  backdrop-filter: blur(12px);
}
.add-member__option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-2) var(--space-3);
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.add-member__option:hover:not(:disabled) { background: var(--bg-sunken); }
.add-member__option:disabled { opacity: 0.55; cursor: not-allowed; }
.add-member__name { font-size: var(--fs-body); color: var(--ink); }
.add-member__hint { font-size: 11px; color: var(--accent-blue); }
.add-member__empty {
  padding: var(--space-3);
  font-size: var(--fs-label);
  color: var(--ink-3);
}
@media (max-width: 992px) {
  .grid { grid-template-columns: 1fr; }
  .page__head { flex-direction: column; align-items: flex-start; }
  .member-row { grid-template-columns: 1fr 100px 56px; }
  .member-row > .u-label:nth-child(2) { display: none; }
}
</style>
