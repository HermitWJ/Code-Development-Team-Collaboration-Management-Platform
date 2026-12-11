<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '../api/auth'
import { ROLE_LABELS } from '../config/constants'
import { useNotificationStore } from '../stores/notification'
import { useReviewInboxStore } from '../stores/review'
import { useTeamStore } from '../stores/team'
import { useThemeStore } from '../stores/theme'
import { useTourStore } from '../stores/tour'
import { useUserStore } from '../stores/user'
import NotificationBell from './NotificationBell.vue'
import ProjectSwitcher from './ProjectSwitcher.vue'
import TeamSwitcher from './TeamSwitcher.vue'

const userStore = useUserStore()
const teamStore = useTeamStore()
const theme = useThemeStore()
const tour = useTourStore()
const route = useRoute()
const router = useRouter()

function startTour() {
  tour.start(route.name)
}

const roleLabel = computed(
  () => ROLE_LABELS[teamStore.myRole] || teamStore.myRole || '—'
)

function openTeamSettings() {
  const teamId = teamStore.currentTeamId || teamStore.teams[0]?.id || 0
  router.push({ name: 'team-settings', params: { teamId } })
}

async function logout() {
  try {
    await authApi.logout()
  } catch {
    // 退出以本地为主，接口失败也照常清理
  }
  userStore.signOut()
  useNotificationStore().reset()
  useReviewInboxStore().reset()
  router.replace({ name: 'login' })
}
</script>

<template>
  <header class="top">
    <div class="top__left">
      <span class="top__slot" data-tour="team-switcher" data-tour-label="团队切换">
        <TeamSwitcher />
      </span>
      <span class="top__sep"></span>
      <span class="top__slot" data-tour="project-switcher" data-tour-label="项目切换">
        <ProjectSwitcher />
      </span>
    </div>
    <div class="top__right">
      <button
        class="btn btn--quiet btn--sm top__help"
        type="button"
        title="页面引导"
        aria-label="页面引导"
        data-tour="help-entry"
        @click="startTour"
      >
        ?
      </button>
      <NotificationBell />
      <button class="top__manage btn btn--quiet btn--sm" @click="openTeamSettings">
        团队设置
      </button>
      <button
        v-if="userStore.user?.is_superuser"
        class="top__manage btn btn--quiet btn--sm"
        @click="router.push({ name: 'platform-teams' })"
      >
        平台管理
      </button>
      <button
        class="btn btn--quiet btn--sm top__theme"
        :aria-label="theme.mode === 'dark' ? '切换到浅色主题' : '切换到深色主题'"
        @click="theme.toggle()"
      >
        <svg
          v-if="theme.mode === 'dark'"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.7"
          stroke-linecap="round"
          aria-hidden="true"
        >
          <circle cx="12" cy="12" r="4.2" />
          <path d="M12 2.6v2.2M12 19.2v2.2M2.6 12h2.2M19.2 12h2.2M5.2 5.2l1.6 1.6M17.2 17.2l1.6 1.6M18.8 5.2l-1.6 1.6M6.8 17.2l-1.6 1.6" />
        </svg>
        <svg
          v-else
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.7"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path d="M20.4 14.6A8.4 8.4 0 0 1 9.4 3.6a7.2 7.2 0 1 0 11 11Z" />
        </svg>
        {{ theme.mode === 'dark' ? '浅色' : '深色' }}
      </button>
      <div class="top__who">
        <span class="top__sep"></span>
        <span class="u-label">角色</span>
        <span class="top__role u-mono">{{ roleLabel }}</span>
        <span class="top__sep"></span>
        <span class="u-label">当前身份</span>
        <span class="top__name">{{ userStore.user?.display_name || '—' }}</span>
      </div>
      <button class="btn btn--quiet btn--sm" @click="logout">退出</button>
    </div>
  </header>
</template>

<style scoped>
.top {
  position: sticky;
  top: 0;
  z-index: 20;
  height: var(--topbar-h);
  flex: 0 0 var(--topbar-h);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-6);
  padding: 0 var(--margin);
  border-bottom: 1px solid var(--glass-border);
  background: var(--surface-glass);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
}
.top::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: -1px;
  height: 1px;
  background: linear-gradient(
    90deg,
    transparent,
    color-mix(in srgb, var(--accent) 32%, transparent) 22%,
    color-mix(in srgb, var(--accent-blue) 30%, transparent) 62%,
    transparent
  );
  pointer-events: none;
}
.top__left {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  min-width: 0;
}
.top__slot {
  display: inline-flex;
  align-items: center;
  min-width: 0;
}
.top__right {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  font-size: var(--fs-body);
  flex: 0 0 auto;
}
.top__sep {
  width: 1px;
  height: 16px;
  background: var(--line-base);
}
.top__who {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.top__name {
  white-space: nowrap;
}
.top__role {
  color: var(--ink);
  padding: 1px 8px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--accent) 8%, transparent);
}
.top__theme {
  border: 1px solid var(--line-base);
  min-width: 74px;
}
.top__help {
  width: 28px;
  height: 28px;
  padding: 0;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-pill);
  color: var(--ink-2);
  font-family: var(--font-mono);
  font-size: 12px;
}
.top__help:hover {
  color: var(--ink);
  border-color: color-mix(in srgb, var(--accent) 48%, var(--line-base));
}
.top__theme svg {
  width: 14px;
  height: 14px;
}
@media (max-width: 1240px) {
  .top__who {
    display: none;
  }
}
@media (max-width: 992px) {
  .top__manage {
    display: none;
  }
}
</style>
