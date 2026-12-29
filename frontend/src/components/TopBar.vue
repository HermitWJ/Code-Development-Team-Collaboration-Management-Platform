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
const userName = computed(
  () => userStore.user?.display_name || userStore.user?.username || '—'
)
const userInitial = computed(() => userName.value.slice(0, 1).toUpperCase())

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
        class="btn btn--quiet top__icon-btn top__help"
        type="button"
        title="页面引导"
        aria-label="页面引导"
        data-tour="help-entry"
        @click="startTour"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="9" />
          <path d="M9.6 9a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.1-2.4 3.6M12 17h.01" />
        </svg>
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
        <span class="top__avatar" aria-hidden="true">{{ userInitial }}</span>
        <span class="top__name">{{ userName }}</span>
        <span class="top__role u-mono" :title="`当前角色：${roleLabel}`">{{ roleLabel }}</span>
      </div>
      <button class="btn btn--quiet btn--sm top__logout" @click="logout">退出</button>
    </div>
  </header>
</template>

<style scoped>
.top {
  position: sticky;
  top: 12px;
  z-index: 20;
  height: calc(var(--topbar-h) - 4px);
  flex: 0 0 calc(var(--topbar-h) - 4px);
  margin: 12px var(--space-4) 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: 0 var(--space-3);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  background: var(--surface-glass);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  box-shadow: var(--shadow-1);
}
.top__left {
  display: flex;
  align-items: center;
  gap: var(--space-3);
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
  gap: var(--space-2);
  font-size: var(--fs-body);
  flex: 0 0 auto;
}
.top__sep {
  width: 1px;
  height: 20px;
  background: var(--line-base);
}
.top__icon-btn {
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 10px;
  color: var(--ink-2);
}
.top__icon-btn svg {
  width: 16px;
  height: 16px;
}
.top__theme {
  border: 1px solid var(--glass-border);
  background: color-mix(in srgb, var(--bg-raised) 38%, transparent);
  min-width: 72px;
  border-radius: 10px;
}
.top__theme svg {
  width: 14px;
  height: 14px;
}
.top__who {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-left: var(--space-1);
}
.top__avatar {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent);
  border-radius: 50%;
  background: var(--accent-grad-soft);
  color: var(--accent-strong);
  font-size: 12px;
  font-weight: 650;
}
.top__name {
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 550;
}
.top__role {
  padding: 1px 8px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--accent) 8%, transparent);
  color: var(--ink-2);
  font-size: 11px;
}
.top__logout {
  color: var(--ink-3);
}
.top__logout:hover {
  color: var(--signal-error);
}
@media (max-width: 1280px) {
  .top__name,
  .top__role {
    display: none;
  }
}
@media (max-width: 1100px) {
  .top__who {
    display: none;
  }
}
@media (max-width: 992px) {
  .top {
    top: 8px;
    margin: 8px var(--space-3) 0;
  }
  .top__manage {
    display: none;
  }
}
@media (max-width: 720px) {
  .top {
    margin: 8px 8px 0;
    padding: 0 6px;
    gap: 6px;
  }
  .top__left {
    flex: 1 1 auto;
    gap: 6px;
  }
  .top__left > .top__sep,
  .top__help {
    display: none;
  }
  .top__slot {
    flex: 1 1 0;
    max-width: 88px;
  }
  .top__right {
    gap: 3px;
  }
  .top__theme {
    min-width: 32px;
    width: 32px;
    padding: 0;
    font-size: 0;
    justify-content: center;
  }
  .top__logout {
    padding: 0 6px;
  }
}
</style>
