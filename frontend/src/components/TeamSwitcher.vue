<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'

import { useProjectStore } from '../stores/project'
import { useTeamStore } from '../stores/team'

const teamStore = useTeamStore()
const projectStore = useProjectStore()
const router = useRouter()
const open = ref(false)

async function pick(team) {
  open.value = false
  await teamStore.switchTeam(team.id, { reload: false })
  // 团队切换后项目列表必须重拉，项目 ID 是全局唯一的
  await projectStore.loadProjects(team.id)
  router.push({ name: 'workbench', params: { teamId: team.id } })
}

function createTeam() {
  open.value = false
  router.push({
    name: 'workbench',
    params: { teamId: teamStore.currentTeamId || 0 },
    query: { tab: 'team' },
  })
}
</script>

<template>
  <div class="switcher">
    <button class="switcher__trigger" @click="open = !open" :aria-expanded="open">
      <span class="u-label switcher__label">团队</span>
      <span class="switcher__name">{{ teamStore.currentTeam?.name || '选择团队' }}</span>
      <span class="switcher__slug u-mono">{{ teamStore.currentTeam?.slug || '—' }}</span>
      <span class="switcher__caret">⌄</span>
    </button>

    <div v-if="open" class="switcher__menu">
      <div class="switcher__menu-label u-label">我加入的团队</div>
      <button
        v-for="team in teamStore.teams"
        :key="team.id"
        class="switcher__row"
        :class="{ 'is-current': team.id === teamStore.currentTeamId }"
        @click="pick(team)"
      >
        <span>{{ team.name }}</span>
        <span class="u-mono">{{ team.slug }}</span>
      </button>
      <button class="switcher__create" @click="createTeam">
        ＋ 新建团队
      </button>
    </div>
  </div>
</template>

<style scoped>
.switcher {
  position: relative;
}
.switcher__trigger {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  border: 0;
  background: transparent;
  padding: 0;
  height: var(--topbar-h);
}
.switcher__name {
  border-bottom: 1px solid var(--line-base);
  padding-bottom: 2px;
  font-size: var(--fs-body);
  white-space: nowrap;
}
.switcher__trigger:hover .switcher__name {
  border-bottom-color: var(--ink);
}
.switcher__slug {
  color: var(--ink-3);
}
.switcher__caret {
  color: var(--ink-2);
  font-size: 16px;
}
.switcher__menu {
  position: absolute;
  top: calc(var(--topbar-h) - 2px);
  left: 0;
  z-index: 30;
  width: 264px;
  padding: var(--space-2);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-md);
  background: var(--surface-glass-strong);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  box-shadow: var(--shadow-pop);
}
.switcher__menu-label {
  padding: 0 var(--space-4) var(--space-2);
}
.switcher__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  margin: 1px 0;
  padding: var(--space-2) var(--space-3);
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  text-align: left;
  font-size: var(--fs-body);
  transition: background-color var(--t-fast) var(--ease-standard),
    color var(--t-fast) var(--ease-standard);
}
.switcher__row:hover {
  background: color-mix(in srgb, var(--ink) 6%, transparent);
}
.switcher__row.is-current {
  background: var(--accent-grad-soft);
  box-shadow: inset 2px 0 0 var(--accent);
}
.switcher__row .u-mono {
  color: var(--ink-3);
}
.switcher__create {
  width: 100%;
  border: 0;
  border-top: 1px solid var(--line-hair);
  background: transparent;
  padding: var(--space-3) var(--space-4);
  margin-top: var(--space-2);
  text-align: left;
  font-size: var(--fs-body);
  color: var(--ink-2);
}
.switcher__create:hover {
  color: var(--ink);
  background: var(--bg-sunken);
}
@media (max-width: 1240px) {
  .switcher__label {
    display: none;
  }
}
@media (max-width: 1040px) {
  .switcher__slug {
    display: none;
  }
}
</style>
