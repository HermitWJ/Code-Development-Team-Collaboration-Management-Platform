<script setup>
import { computed, onMounted, ref } from 'vue'

import { teamApi } from '../api/team'
import { useToastStore } from '../stores/toast'
import { useUserStore } from '../stores/user'
import { copyText } from '../utils/clipboard'

const toast = useToastStore()
const userStore = useUserStore()

const keys = ref([])
const loading = ref(true)
const error = ref('')
const busy = ref(false)
const issued = ref(null)

const isSuperuser = computed(() => Boolean(userStore.user?.is_superuser))

const teams = ref([])
const expandedId = ref(0)
const ownerBusy = ref(0)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [keyRows, teamRows] = await Promise.all([
      teamApi.adminKeys(),
      teamApi.platformTeams(),
    ])
    keys.value = keyRows
    teams.value = teamRows
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}

async function setOwner(team, member) {
  if (
    !window.confirm(
      `把「${team.name}」的管理员转给 ${member.user.username}？原管理员会降为普通成员。`
    )
  ) {
    return
  }
  ownerBusy.value = member.user.id
  try {
    await teamApi.transferOwner(team.id, member.user.id)
    await load()
    toast.notify(`${member.user.username} 已成为「${team.name}」管理员`)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    ownerBusy.value = 0
  }
}

function adminKeyLink(key) {
  return `${window.location.origin}/register?adminkey=${encodeURIComponent(key)}`
}

async function generate() {
  if (
    !window.confirm(
      '生成一枚团队管理员密钥？把链接发给对方，对方注册后可以自建团队并成为该团队创建者。'
    )
  ) {
    return
  }
  busy.value = true
  try {
    const res = await teamApi.createAdminKey()
    issued.value = { key: res.key, link: adminKeyLink(res.key), id: res.id }
    await load()
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function revoke(row) {
  if (!window.confirm('作废这枚未使用的密钥？作废后旧链接立即失效。')) return
  busy.value = true
  try {
    await teamApi.revokeAdminKey(row.id)
    if (issued.value?.id === row.id) issued.value = null
    await load()
    toast.notify('密钥已作废')
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}

async function copy(text, label) {
  const ok = await copyText(text)
  toast.notify(ok ? `${label}已复制` : '复制失败，请手动选择', {
    tone: ok ? 'success' : 'error',
  })
}

function formatTime(value) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '-' : date.toLocaleString('zh-CN')
}

function keyState(row) {
  if (row.used_at) return `已使用 · ${row.used_by?.username || '-'}`
  return '待使用'
}

onMounted(() => {
  if (isSuperuser.value) load()
})
</script>

<template>
  <div class="page">
    <div class="page__head" data-tour="page-head">
      <div>
        <nav class="u-label page__crumb">协作平台 / 平台管理 / 团队管理员密钥</nav>
        <h1 class="display">团队管理员密钥</h1>
        <p class="u-muted page__lead">
          平台只负责发放密钥：持有密钥的人注册后获得「团队管理员」资格，由他自己创建团队并成为创建者，
          再生成邀请链接和团队邀请码邀请成员。密钥一次性有效，用掉即失效。
        </p>
      </div>
      <div class="page__head-right">
        <button class="btn btn--primary btn--sm" :disabled="busy" @click="generate">
          {{ busy ? '生成中…' : '＋ 生成管理员密钥' }}
        </button>
      </div>
    </div>
    <div class="page__rule"></div>

    <div v-if="!isSuperuser" class="state-block">
      <div class="state-block__title">仅平台管理员可访问</div>
      <div class="state-block__desc">当前账号没有平台超管权限。</div>
    </div>

    <div v-else-if="loading" class="state-block">
      <div class="state-block__desc">加载中…</div>
    </div>

    <div v-else-if="error" class="state-block">
      <div class="state-block__title">加载失败</div>
      <div class="state-block__desc">{{ error }}</div>
    </div>

    <template v-else>
    <section class="card">
      <div class="card__head">
        <h2 class="card__title">01 / 已发放的密钥</h2>
        <span class="u-label">密钥原文只在生成时显示一次</span>
      </div>

      <div v-if="issued" class="issued">
        <div class="issued__head">
          <span class="u-label">刚生成（未使用）</span>
          <button class="btn btn--sm btn--quiet" @click="issued = null">关闭</button>
        </div>
        <div class="issued__row">
          <code class="u-mono">{{ issued.key }}</code>
          <button class="btn btn--sm" @click="copy(issued.key, '密钥')">复制密钥</button>
        </div>
        <div class="issued__row">
          <code class="u-mono issued__link">{{ issued.link }}</code>
          <button class="btn btn--sm btn--quiet" @click="copy(issued.link, '注册链接')">
            复制链接
          </button>
        </div>
        <p class="field__hint">
          对方打开链接注册后即可自建团队；密钥只显示这一次，丢失就作废重发。
        </p>
      </div>

      <div v-if="!keys.length" class="field__hint">还没有发放过密钥。</div>

      <div v-else class="key-rows">
        <div v-for="row in keys" :key="row.id" class="key-row">
          <span class="u-mono key-row__id">#{{ row.id }}</span>
          <span class="u-label">{{ formatTime(row.created_at) }}</span>
          <span class="u-label">发放人：{{ row.created_by?.username || '-' }}</span>
          <span class="u-label">{{ keyState(row) }}</span>
          <span class="u-label">{{ row.used_at ? formatTime(row.used_at) : '' }}</span>
          <button
            v-if="!row.used_at"
            class="btn btn--quiet btn--sm btn--danger"
            :disabled="busy"
            @click="revoke(row)"
          >
            作废
          </button>
          <span v-else class="u-label">—</span>
        </div>
      </div>
    </section>

    <section class="card teams-card" data-tour="platform-team-list">
      <div class="card__head">
        <h2 class="card__title">02 / 团队与管理员</h2>
        <span class="u-label">管理员唯一：可转给团队内任意成员</span>
      </div>

      <div v-if="!teams.length" class="field__hint">还没有任何团队。</div>

      <div v-else class="team-list">
        <div v-for="team in teams" :key="team.id" class="team-block">
          <button
            class="team-block__head"
            type="button"
            @click="expandedId = expandedId === team.id ? 0 : team.id"
          >
            <span class="team-block__name">{{ team.name }}</span>
            <span class="u-mono team-block__slug">{{ team.slug }}</span>
            <span class="u-label">管理员：{{ team.owner?.username || '-' }}</span>
            <span class="u-label">{{ team.member_count }} 人</span>
            <span class="team-block__toggle">{{ expandedId === team.id ? '收起' : '成员' }}</span>
          </button>
          <div v-if="expandedId === team.id" class="team-block__members">
            <div v-for="member in team.members" :key="member.id" class="member-line">
              <span>{{ member.user.username }}</span>
              <span class="u-label">{{ member.role_label }}</span>
              <button
                v-if="member.role !== 'owner'"
                class="btn btn--sm btn--quiet"
                :disabled="ownerBusy === member.user.id"
                @click="setOwner(team, member)"
              >
                设为管理员
              </button>
              <span v-else class="u-label">当前管理员</span>
            </div>
          </div>
        </div>
      </div>
    </section>
    </template>
  </div>
</template>

<style scoped>
/* 页面骨架：.page / .card 系列在本项目是各页 scoped 定义，不是全局类 */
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
.page__lead { margin-top: var(--space-2); max-width: 70ch; }
.page__head-right { display: flex; align-items: center; gap: var(--space-3); flex: 0 0 auto; }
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
.card {
  padding: var(--space-6);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
}
.card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  padding-bottom: var(--space-4);
  border-bottom: 1px solid var(--line-hair);
}
.card__title {
  font-size: var(--fs-h2);
  line-height: var(--lh-h2);
  font-weight: 600;
}
.key-rows {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.key-row {
  display: grid;
  grid-template-columns: 56px 168px minmax(120px, 1fr) 150px 160px 56px;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-3) 0;
  border-bottom: 1px solid var(--line-hair);
}
.key-row:last-child { border-bottom: 0; }
.key-row__id { color: var(--ink-3); }
.teams-card { margin-top: var(--space-6); }
.team-list { display: flex; flex-direction: column; }
.team-block { border-bottom: 1px solid var(--line-hair); }
.team-block:last-child { border-bottom: 0; }
.team-block__head {
  display: grid;
  grid-template-columns: minmax(140px, 1fr) 90px minmax(160px, 1fr) 70px 48px;
  align-items: center;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-3) 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.team-block__head:hover { background: var(--bg-sunken); }
.team-block__name { font-weight: 600; }
.team-block__slug { font-size: 11px; color: var(--ink-3); }
.team-block__toggle {
  justify-self: end;
  font-size: 11px;
  color: var(--accent-blue);
}
.team-block__members {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: 0 0 var(--space-3) var(--space-4);
}
.member-line {
  display: grid;
  grid-template-columns: minmax(120px, 1fr) 110px 96px;
  align-items: center;
  gap: var(--space-3);
}
.issued {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin-bottom: var(--space-4);
  padding: var(--space-4);
  border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--accent) 7%, transparent);
}
.issued__head { display: flex; align-items: center; justify-content: space-between; }
.issued__row { display: flex; align-items: center; gap: var(--space-2); }
.issued__row code {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 6px 10px;
  border-radius: var(--radius-xs);
  background: var(--bg-sunken);
  color: var(--accent-blue);
  font-size: 12px;
}
.issued__link { color: var(--ink-2); }

@media (max-width: 1000px) {
  .key-row {
    grid-template-columns: 1fr 1fr;
    row-gap: var(--space-2);
  }
  .key-row button { grid-column: 1 / -1; justify-self: start; }
}

@media (max-width: 900px) {
  .page__head {
    flex-direction: column;
    align-items: flex-start;
    gap: var(--space-4);
  }
  .page__head-right { width: 100%; }
  .card__head { flex-direction: column; gap: var(--space-1); }
  .team-block__head {
    grid-template-columns: 1fr auto;
    row-gap: var(--space-1);
  }
  .team-block__toggle { grid-column: 1 / -1; justify-self: start; }
  .member-line { grid-template-columns: 1fr auto; }
  .member-line button { grid-column: 1 / -1; justify-self: start; }
}
</style>
