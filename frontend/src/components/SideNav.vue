<script setup>
import { computed, onBeforeUnmount, watch } from 'vue'
import { useRoute } from 'vue-router'

import menuConfig from '../config/menuConfig'
import { useReviewInboxStore } from '../stores/review'
import { useTeamStore } from '../stores/team'
import { useTourStore } from '../stores/tour'

const route = useRoute()
const team = useTeamStore()
const reviewInbox = useReviewInboxStore()
const tour = useTourStore()

const groups = computed(() => {
  const map = new Map()
  menuConfig.forEach((item) => {
    if (!map.has(item.group)) map.set(item.group, [])
    map.get(item.group).push(item)
  })
  return Array.from(map, ([name, items]) => ({ name, items }))
})

const teamId = computed(() => route.params.teamId || 0)

watch(
  [teamId, () => team.epoch],
  ([id]) => {
    if (id) reviewInbox.start(id)
    else reviewInbox.reset()
  },
  { immediate: true }
)

onBeforeUnmount(() => reviewInbox.stop())

function isActive(item) {
  return item.enabled && route.path.endsWith(`/${item.path}`)
}

const NAV_TOUR_KEYS = {
  iteration: 'nav-iteration',
  story: 'nav-story',
  bug: 'nav-bug',
  review: 'nav-review',
  pipeline: 'nav-pipeline',
  deploy: 'nav-deploy',
}

function navTour(key) {
  return NAV_TOUR_KEYS[key] || null
}

function startTour() {
  tour.start(route.name)
}
</script>

<template>
  <aside class="side" data-tour="side-nav">
    <!-- 平台品牌区：只显示平台名，禁止写当前页名称 -->
    <div class="side__brand">
      <div class="side__brand-row">
        <span class="side__brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none">
            <path
              d="M12 1.6c.5 3.4 1.9 5.9 4.4 7.6 1.7 1.2 3.6 1.9 5.6 2.3-3.4.5-5.9 1.9-7.6 4.4-1.2 1.7-1.9 3.6-2.3 5.6-.5-3.4-1.9-5.9-4.4-7.6-1.7-1.2-3.6-1.9-5.6-2.3 3.4-.5 5.9-1.9 7.6-4.4C10.9 5.5 11.6 3.6 12 1.6Z"
            />
          </svg>
        </span>
        <span class="side__brand-title">协作平台</span>
      </div>
      <div class="side__brand-sub">workspace / v0.1.0</div>
    </div>

    <div v-for="group in groups" :key="group.name" class="side__group">
      <div class="side__group-label">{{ group.name }}</div>
      <template v-for="item in group.items" :key="item.key">
        <router-link
          v-if="item.enabled"
          :to="`/teams/${teamId}/${item.path}`"
          class="side__item"
          :class="{ 'is-active': isActive(item) }"
          :data-tour="navTour(item.key)"
        >
          <span class="side__mark"></span>
          <span>{{ item.title }}</span>
          <span
            v-if="item.key === 'review' && reviewInbox.totalCount"
            class="side__badge"
            :title="`${reviewInbox.pendingCount} 张待我评审 / ${reviewInbox.actionCount} 张待我处理`"
          >
            {{ reviewInbox.totalCount > 99 ? '99+' : reviewInbox.totalCount }}
          </span>
        </router-link>
        <div v-else class="side__item is-disabled">
          <span class="side__mark"></span>
          <span>{{ item.title }}</span>
          <span class="side__soon">待开放</span>
        </div>
      </template>
    </div>

    <div class="side__help" data-tour="side-help">
      <button class="side__help-btn" type="button" @click="startTour">
        <span class="side__help-dot" aria-hidden="true"></span>
        新手引导
      </button>
      <router-link class="side__help-btn" to="/guide">
        技术文档
        <span aria-hidden="true">↗</span>
      </router-link>
    </div>

    <div class="side__foot u-mono">local / engineering console</div>
  </aside>
</template>

<style scoped>
.side {
  width: var(--sidebar-w);
  flex: 0 0 var(--sidebar-w);
  position: sticky;
  top: 0;
  height: 100vh;
  overflow-y: auto;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--bg-paper) 78%, transparent) 0%,
    color-mix(in srgb, var(--bg-void) 88%, transparent) 100%
  );
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  border-right: 1px solid var(--glass-border);
  display: flex;
  flex-direction: column;
  z-index: 2;
}
.side::after {
  content: "";
  position: absolute;
  top: 0;
  right: -1px;
  width: 1px;
  height: 220px;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--accent) 45%, transparent),
    transparent
  );
  pointer-events: none;
}
/* 浅色下用一道极淡的投影把侧栏与内容分开 */
:root[data-theme="light"] .side {
  box-shadow: 8px 0 24px -22px rgba(23, 42, 66, 0.55);
}
.side__brand {
  height: var(--topbar-h);
  flex: 0 0 var(--topbar-h);
  padding: 0 var(--space-6);
  display: flex;
  flex-direction: column;
  justify-content: center;
  border-bottom: 1px solid var(--line-hair);
}
.side__brand-row {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.side__brand-mark {
  display: inline-flex;
  width: 18px;
  height: 18px;
  flex: 0 0 18px;
  filter: drop-shadow(0 0 8px rgba(70, 211, 174, 0.45));
}
.side__brand-mark svg {
  width: 100%;
  height: 100%;
  fill: var(--accent);
  stroke: var(--accent-blue);
  stroke-width: 0.6;
}
.side__brand-title {
  font-size: 16px;
  font-weight: 650;
  letter-spacing: 0.01em;
}
.side__brand-sub {
  margin: 3px 0 0 30px;
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 14px;
  color: var(--ink-3);
  letter-spacing: 0.04em;
}
.side__group {
  padding: var(--space-4) var(--space-3) var(--space-2);
  border-bottom: 1px solid var(--line-hair);
}
.side__group-label {
  padding: 0 var(--space-3) var(--space-3);
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.14em;
  color: var(--ink-3);
  text-transform: uppercase;
}
.side__item {
  position: relative;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  height: 38px;
  padding: 0 var(--space-3);
  border-radius: var(--radius-sm);
  font-size: var(--fs-body);
  color: var(--ink-2);
  transition: background-color var(--t-hover) var(--ease-standard),
    color var(--t-hover) var(--ease-standard),
    transform var(--t-hover) var(--ease-standard);
}
.side__mark {
  width: 2px;
  height: 14px;
  border-radius: var(--radius-pill);
  background: transparent;
  flex: 0 0 2px;
  transition: background-color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.side__item:not(.is-disabled):hover {
  background: color-mix(in srgb, var(--ink) 6%, transparent);
  color: var(--ink);
  transform: translateX(2px);
}
.side__item:not(.is-disabled):active {
  transform: scale(0.99);
}
.side__item.is-active {
  background: var(--accent-grad-soft);
  color: var(--ink);
  font-weight: 600;
  box-shadow: inset 0 0 0 1px
    color-mix(in srgb, var(--accent) 16%, transparent);
}
.side__item.is-active .side__mark {
  background: var(--accent-grad);
  box-shadow: 0 0 12px -2px var(--accent);
  animation: bar-grow 260ms var(--ease-spring);
}
.side__item.is-disabled {
  color: var(--ink-3);
  cursor: default;
}
.side__soon {
  margin-left: auto;
  font-size: 10px;
  font-family: var(--font-mono);
  letter-spacing: 0.06em;
  color: var(--ink-3);
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
}
.side__badge {
  margin-left: auto;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: var(--radius-pill);
  background: var(--accent-grad);
  color: var(--accent-ink);
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 18px;
  font-weight: 700;
  text-align: center;
  box-shadow: 0 4px 12px -6px var(--accent);
}
.side__help {
  margin-top: auto;
  padding: var(--space-4) var(--space-3);
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  border-top: 1px solid var(--line-hair);
}
.side__help-btn {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  width: 100%;
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--ink) 3%, transparent);
  color: var(--ink-2);
  font-size: var(--fs-label);
  text-align: left;
  transition: border-color var(--t-hover) var(--ease-standard),
    color var(--t-hover) var(--ease-standard);
}
.side__help-btn:hover {
  border-color: color-mix(in srgb, var(--accent) 42%, var(--line-hair));
  color: var(--ink);
}
.side__help-btn > span:last-child {
  margin-left: auto;
  color: var(--ink-3);
}
.side__help-dot {
  width: 6px;
  height: 6px;
  border-radius: var(--radius-pill);
  background: var(--accent);
  box-shadow: 0 0 8px -1px var(--accent);
}
.side__foot {
  margin-top: 0;
  padding: var(--space-6);
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--ink-3);
}
@media (max-width: 992px) {
  .side__brand-sub,
  .side__soon,
  .side__foot,
  .side__group-label {
    display: none;
  }
  .side__brand {
    padding: 0 var(--space-4);
  }
  .side__group {
    padding: var(--space-4) var(--space-2);
  }
  .side__item {
    height: 34px;
    padding: 0 var(--space-2);
    gap: var(--space-2);
    font-size: var(--fs-label);
  }
}
</style>
