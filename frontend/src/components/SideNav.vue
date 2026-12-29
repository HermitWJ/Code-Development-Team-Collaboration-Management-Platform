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

const NAV_ICONS = {
  dashboard: [
    'M3.5 3.5h6.5v6.5H3.5z',
    'M14 3.5h6.5v4H14z',
    'M14 11.5h6.5v9H14z',
    'M3.5 14h6.5v6.5H3.5z',
  ],
  'team-settings': [
    'M16 20v-1.5A4.5 4.5 0 0 0 11.5 14h-4A4.5 4.5 0 0 0 3 18.5V20',
    'M9.5 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Z',
    'M17 11a3 3 0 1 0-1-5.8',
  ],
  projects: ['M3 7.5A1.5 1.5 0 0 1 4.5 6h5l2 2h8A1.5 1.5 0 0 1 21 9.5v8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z'],
  iteration: ['M4 6.5h16M4 12h11M4 17.5h8', 'm17.5 14.5 3 3-3 3'],
  story: [
    'M6 3.5h8.5L19 8v11.5a.5.5 0 0 1-.5.5h-12a.5.5 0 0 1-.5-.5z',
    'M14 3.5V8h5M9.5 12.5h5M9.5 16h3.5',
  ],
  bug: [
    'M8 8a4 4 0 0 1 8 0v6.5a4 4 0 0 1-8 0z',
    'M3 12.5h5M16 12.5h5M5 6.5 8 9M19 6.5 16 9M5 20l3-3M19 20l-3-3',
  ],
  branch: [
    'M6 3v12',
    'M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z',
    'M6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z',
    'M18 9a9 9 0 0 1-9 9',
  ],
  commit: ['M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4Z', 'M2.5 12H8.8M15.2 12h6.3'],
  review: ['M20 11.5a8 8 0 1 1-4.5-7.2', 'm8.5 11.5 2.5 2.5 8-8'],
  assistant: ['M4 4.5h16v12H9l-5 4z', 'M12 8v5M9.5 10.5h5'],
  'mcp-access': ['M8 3v4M16 3v4', 'M6 7h12v4a6 6 0 0 1-12 0z', 'M12 17v4'],
  pipeline: ['M4 5h5v5H4zM15 14h5v5h-5z', 'M9 7.5h6a2 2 0 0 1 2 2V14'],
  deploy: ['M12 15V4M7 9l5-5 5 5', 'M4 20h16'],
  env: ['M3 4h18v6H3zM3 14h18v6H3z', 'M7 7h.01M7 17h.01'],
  report: ['M5 20v-8M11 20V4M17 20v-5M3 20h18'],
}

function iconPaths(key) {
  return NAV_ICONS[key] || ['M12 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z']
}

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
    <div class="side__brand">
      <div class="side__brand-row">
        <span class="side__brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="6" cy="6" r="2.4" />
            <circle cx="18" cy="6" r="2.4" />
            <circle cx="12" cy="18" r="2.4" />
            <path d="M8.4 6h7.2M7.3 8l3.5 7.8M16.7 8l-3.5 7.8" />
          </svg>
        </span>
        <div class="side__brand-copy">
          <span class="side__brand-title">协作平台</span>
          <span class="side__brand-sub u-mono">workspace · v0.1.0</span>
        </div>
      </div>
    </div>

    <nav class="side__nav" aria-label="平台主导航">
      <div v-for="group in groups" :key="group.name" class="side__group">
        <div class="side__group-label">{{ group.name }}</div>
        <template v-for="item in group.items" :key="item.key">
          <router-link
            v-if="item.enabled"
            :to="`/teams/${teamId}/${item.path}`"
            class="side__item"
            :class="{ 'is-active': isActive(item) }"
            :data-tour="navTour(item.key)"
            :aria-current="isActive(item) ? 'page' : undefined"
          >
            <span class="side__icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round">
                <path v-for="d in iconPaths(item.key)" :key="d" :d="d" />
              </svg>
            </span>
            <span class="side__item-text">{{ item.title }}</span>
            <span
              v-if="item.key === 'review' && reviewInbox.totalCount"
              class="side__badge"
              :title="`${reviewInbox.pendingCount} 张待我评审 / ${reviewInbox.actionCount} 张待我处理`"
            >
              {{ reviewInbox.totalCount > 99 ? '99+' : reviewInbox.totalCount }}
            </span>
          </router-link>
          <div v-else class="side__item is-disabled">
            <span class="side__icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round">
                <path v-for="d in iconPaths(item.key)" :key="d" :d="d" />
              </svg>
            </span>
            <span class="side__item-text">{{ item.title }}</span>
            <span class="side__soon">待开放</span>
          </div>
        </template>
      </div>
    </nav>

    <div class="side__help" data-tour="side-help">
      <button class="side__help-btn" type="button" @click="startTour">
        <span class="side__help-dot" aria-hidden="true"></span>
        新手引导
      </button>
      <router-link class="side__help-btn" to="/guide">
        技术文档
        <span class="side__help-arrow" aria-hidden="true">↗</span>
      </router-link>
    </div>

    <div class="side__foot u-mono">engineering console</div>
  </aside>
</template>

<style scoped>
.side {
  width: var(--sidebar-w);
  flex: 0 0 var(--sidebar-w);
  position: sticky;
  top: 12px;
  height: calc(100vh - 24px);
  margin: 12px 0 12px 12px;
  overflow: hidden;
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-xl);
  background:
    linear-gradient(155deg, rgba(255, 255, 255, 0.06), transparent 36%),
    var(--surface-glass);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  box-shadow: var(--shadow-2);
  display: flex;
  flex-direction: column;
  z-index: 21;
}
.side__brand {
  height: 64px;
  flex: 0 0 64px;
  padding: 0 var(--space-4);
  display: flex;
  align-items: center;
  border-bottom: 1px solid var(--line-hair);
}
.side__brand-row {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  min-width: 0;
}
.side__brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  flex: 0 0 36px;
  border: 1px solid color-mix(in srgb, var(--accent) 32%, transparent);
  border-radius: 11px;
  background: var(--accent-grad-soft);
  color: var(--accent-strong);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.16);
}
.side__brand-mark svg {
  width: 21px;
  height: 21px;
}
.side__brand-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.side__brand-title {
  font-size: 16px;
  font-weight: 650;
  letter-spacing: 0.02em;
  color: var(--ink);
}
.side__brand-sub {
  margin-top: 2px;
  font-size: 10.5px;
  line-height: 14px;
  color: var(--ink-3);
  letter-spacing: 0.02em;
}
.side__nav {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  scrollbar-width: none;
  padding: var(--space-1) 10px var(--space-2);
}
.side__nav::-webkit-scrollbar {
  width: 0;
  height: 0;
}
.side__group {
  padding: 3px 0 0;
}
.side__group-label {
  padding: 4px 10px 3px;
  font-size: 10.5px;
  line-height: 15px;
  letter-spacing: 0.08em;
  color: var(--ink-3);
}
.side__item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 34px;
  margin-top: 1px;
  padding: 0 10px;
  border-radius: 10px;
  font-size: 13.5px;
  color: var(--ink-2);
  transition: background-color var(--t-hover) var(--ease-standard),
    color var(--t-hover) var(--ease-standard),
    box-shadow var(--t-hover) var(--ease-standard);
}
.side__icon {
  display: inline-flex;
  width: 18px;
  height: 18px;
  flex: 0 0 18px;
  color: var(--ink-3);
  transition: color var(--t-hover) var(--ease-standard);
}
.side__icon svg {
  width: 100%;
  height: 100%;
}
.side__item-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.side__item:not(.is-disabled):hover {
  background: color-mix(in srgb, var(--ink) 6%, transparent);
  color: var(--ink);
}
.side__item:not(.is-disabled):hover .side__icon {
  color: var(--ink);
}
.side__item:not(.is-disabled):active {
  transform: scale(0.99);
}
.side__item.is-active {
  background: var(--accent-grad-soft);
  color: var(--ink);
  font-weight: 600;
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--accent) 26%, transparent),
    inset 0 1px 0 rgba(255, 255, 255, 0.09);
}
.side__item.is-active::before {
  content: "";
  position: absolute;
  left: -1px;
  top: 10px;
  width: 3px;
  height: 16px;
  border-radius: 0 3px 3px 0;
  background: var(--accent);
}
.side__item.is-active .side__icon {
  color: var(--accent-strong);
}
.side__item.is-disabled {
  color: var(--ink-3);
  cursor: default;
  opacity: 0.68;
}
.side__soon {
  margin-left: auto;
  font-size: 10px;
  font-family: var(--font-mono);
  color: var(--ink-3);
  padding: 0 5px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
}
.side__badge {
  margin-left: auto;
  min-width: 19px;
  height: 18px;
  padding: 0 5px;
  border-radius: var(--radius-pill);
  background: var(--accent-fill);
  color: var(--accent-ink);
  font-family: var(--font-mono);
  font-size: 10.5px;
  line-height: 18px;
  font-weight: 700;
  text-align: center;
}
.side__help {
  margin-top: auto;
  padding: var(--space-3) 10px var(--space-2);
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  border-top: 1px solid var(--line-hair);
}
.side__help-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 32px;
  padding: 0 8px;
  border: 1px solid var(--glass-border);
  border-radius: 9px;
  background: color-mix(in srgb, var(--bg-raised) 42%, transparent);
  color: var(--ink-2);
  font-size: var(--fs-label);
  white-space: nowrap;
  transition: border-color var(--t-hover) var(--ease-standard),
    color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.side__help-btn:hover {
  border-color: var(--line-lit);
  background: color-mix(in srgb, var(--bg-raised) 70%, transparent);
  color: var(--ink);
}
.side__help-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--accent);
}
.side__help-arrow {
  color: var(--ink-3);
}
.side__foot {
  padding: 0 var(--space-4) var(--space-3);
  font-size: 10px;
  letter-spacing: 0.06em;
  color: var(--ink-3);
  text-align: center;
}
@media (max-height: 780px) {
  .side__foot { display: none; }
  .side__group { padding-top: 2px; }
  .side__item { height: 33px; }
}
@media (max-width: 992px) {
  .side {
    margin: 8px 0 8px 8px;
    height: calc(100vh - 16px);
    top: 8px;
  }
  .side__brand-sub,
  .side__soon,
  .side__foot,
  .side__group-label {
    display: none;
  }
  .side__brand {
    height: 60px;
    flex-basis: 60px;
    padding: 0 var(--space-3);
  }
  .side__brand-mark {
    width: 32px;
    height: 32px;
    flex-basis: 32px;
  }
  .side__brand-title {
    font-size: 14px;
  }
  .side__group {
    padding: var(--space-2) var(--space-1) 0;
  }
  .side__item {
    height: 34px;
    padding: 0 var(--space-2);
    gap: var(--space-2);
    font-size: var(--fs-label);
  }
  .side__help {
    grid-template-columns: 1fr;
    padding: var(--space-2);
  }
}
@media (max-width: 720px) {
  .side {
    margin: 8px 0 8px 8px;
    border-radius: 18px;
  }
  .side__brand {
    height: 56px;
    flex-basis: 56px;
    padding: 0;
    justify-content: center;
  }
  .side__brand-mark {
    width: 34px;
    height: 34px;
    flex-basis: 34px;
  }
  .side__brand-copy,
  .side__item-text,
  .side__soon {
    display: none;
  }
  .side__nav {
    padding: var(--space-1) 6px var(--space-2);
  }
  .side__item {
    justify-content: center;
    height: 38px;
    padding: 0;
  }
  .side__icon {
    width: 19px;
    height: 19px;
    flex-basis: 19px;
  }
  .side__badge {
    position: absolute;
    top: 3px;
    right: 3px;
    min-width: 14px;
    height: 14px;
    padding: 0 3px;
    font-size: 9px;
    line-height: 14px;
  }
  .side__help-btn {
    font-size: 0;
    padding: 0;
    min-height: 32px;
  }
  .side__help-dot {
    display: none;
  }
  .side__help-btn:first-child::after {
    content: "?";
    font-size: 13px;
    font-weight: 650;
  }
  .side__help-arrow {
    font-size: 14px;
    color: var(--ink-2);
  }
}
</style>
