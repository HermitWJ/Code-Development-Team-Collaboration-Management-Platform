<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useTeamStore } from '../stores/team'
import Dashboard from './Dashboard.vue'
import TeamSettings from './TeamSettings.vue'

// 工作台把「看我在做什么」与「管团队与成员」收在同一个入口，
// 用页签切换；团队设置不再单独占一条导航。
const route = useRoute()
const router = useRouter()
const team = useTeamStore()

const TABS = [
  { key: 'board', label: '工作看板', hint: '项目指标与我的工作' },
  { key: 'team', label: '团队设置', hint: '团队、成员与邀请' },
]

const tab = computed(() => (route.query.tab === 'team' ? 'team' : 'board'))
const teamId = computed(() => Number(route.params.teamId) || 0)

function switchTab(key) {
  router.replace({
    name: 'workbench',
    params: { teamId: teamId.value },
    query: key === 'team' ? { tab: 'team' } : {},
  })
}
</script>

<template>
  <div class="workbench">
    <div class="workbench__head">
      <div>
        <nav class="u-label workbench__crumb">
          协作平台 / 工作台 / {{ tab === 'team' ? '团队设置' : '工作看板' }}
        </nav>
        <h1 class="display">工作台</h1>
        <p class="u-muted workbench__lead">
          一个入口看完当前项目的团队指标与我的工作，并在同一页维护团队与成员。
        </p>
      </div>
      <div class="workbench__head-right">
        <span class="u-label">当前团队</span>
        <span class="workbench__team">{{ team.currentTeam?.name || '—' }}</span>
      </div>
    </div>
    <div class="workbench__rule"></div>

    <div class="workbench__tabs" role="tablist">
      <button
        v-for="item in TABS"
        :key="item.key"
        class="workbench__tab"
        :class="{ 'is-active': tab === item.key }"
        role="tab"
        :aria-selected="tab === item.key"
        @click="switchTab(item.key)"
      >
        <span class="workbench__tab-label">{{ item.label }}</span>
        <span class="u-label workbench__tab-hint">{{ item.hint }}</span>
      </button>
    </div>

    <Dashboard v-if="tab === 'board'" embedded />
    <TeamSettings v-else embedded />
  </div>
</template>

<style scoped>
.workbench {
  max-width: var(--maxw);
  margin: 0 auto;
  padding: var(--space-12) var(--margin) var(--space-16);
}
.workbench__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--gutter);
  padding-bottom: var(--space-8);
}
.workbench__crumb { margin-bottom: var(--space-4); }
.workbench__lead { margin-top: var(--space-2); max-width: 760px; }
.workbench__head-right {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  white-space: nowrap;
}
.workbench__team { font-weight: 600; }
.workbench__rule {
  height: 1px;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--accent) 52%, transparent),
    color-mix(in srgb, var(--accent-blue) 30%, transparent) 42%,
    var(--line-hair) 82%
  );
  margin-bottom: var(--space-6);
}
.workbench__tabs {
  display: flex;
  gap: var(--space-3);
  margin-bottom: var(--space-6);
  border-bottom: 1px solid var(--line-hair);
  padding-bottom: var(--space-3);
}
.workbench__tab {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  min-width: 168px;
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--bg-sunken) 60%, transparent);
  color: var(--ink-2);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard),
    color var(--t-hover) var(--ease-standard);
}
.workbench__tab:hover { border-color: var(--line-lit); color: var(--ink); }
.workbench__tab.is-active {
  border-color: color-mix(in srgb, var(--accent) 45%, transparent);
  background: var(--accent-grad-soft);
  color: var(--ink);
  box-shadow: inset 3px 0 0 var(--accent);
}
.workbench__tab-label { font-size: var(--fs-body); font-weight: 600; }
.workbench__tab-hint { color: var(--ink-3); }
@media (max-width: 992px) {
  .workbench__head { flex-direction: column; align-items: flex-start; }
  .workbench__tabs { flex-wrap: wrap; }
  .workbench__tab { min-width: 140px; flex: 1 1 140px; }
}
</style>
