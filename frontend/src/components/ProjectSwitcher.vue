<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useProjectStore } from '../stores/project'

const route = useRoute()
const router = useRouter()
const project = useProjectStore()
const open = ref(false)

function pick(row) {
  open.value = false
  project.switchProject(row.id)
}

function manage() {
  open.value = false
  router.push({
    name: 'projects',
    params: { teamId: Number(route.params.teamId) || 0 },
  })
}
</script>

<template>
  <div class="switcher">
    <button class="switcher__trigger" @click="open = !open" :aria-expanded="open">
      <span class="u-label switcher__label">项目</span>
      <span class="switcher__name">{{ project.currentProject?.name || '选择项目' }}</span>
      <span class="switcher__slug u-mono">{{ project.currentProject?.slug || '—' }}</span>
      <span class="switcher__caret">⌄</span>
    </button>

    <div v-if="open" class="switcher__menu">
      <div class="switcher__menu-label u-label">当前团队的项目</div>
      <button
        v-for="row in project.projects"
        :key="row.id"
        class="switcher__row"
        :class="{ 'is-current': row.id === project.currentProjectId }"
        @click="pick(row)"
      >
        <span>{{ row.name }}</span>
        <span class="u-mono">{{ row.slug }}</span>
      </button>
      <div v-if="!project.projects.length" class="switcher__empty u-label">还没有项目</div>
      <button class="switcher__create" @click="manage">项目管理 ＋</button>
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
.switcher__empty {
  padding: var(--space-2) var(--space-4);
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
