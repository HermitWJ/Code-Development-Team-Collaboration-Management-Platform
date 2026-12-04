<script setup>
/** 顶栏通知铃铛：未读角标 + 最近通知下拉。站内通知是权威来源，外部通道只是补充。 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { formatTime } from '../config/constants'
import { useNotificationStore } from '../stores/notification'

const store = useNotificationStore()
const route = useRoute()
const router = useRouter()
const open = ref(false)
const root = ref(null)

const recent = computed(() => store.items.slice(0, 8))

function toggle() {
  open.value = !open.value
  if (open.value) store.load()
}

async function openItem(item) {
  await store.markRead(item)
  open.value = false
  if (!item.url) return
  const target = new URL(item.url, window.location.origin)
  const storyId = Number(target.searchParams.get('story')) || 0
  // 已经在同一页看同一单时：先把 story 参数清掉再进，保证抽屉能重新打开
  if (storyId && target.pathname === route.path && Number(route.query.story) === storyId) {
    await router.replace({ path: route.path, query: { ...route.query, story: undefined } })
  }
  router.push(item.url)
}

function onDocumentClick(event) {
  if (root.value && !root.value.contains(event.target)) open.value = false
}

onMounted(() => {
  store.startPolling()
  store.refreshCount()
  document.addEventListener('click', onDocumentClick)
})

onBeforeUnmount(() => {
  store.stopPolling()
  document.removeEventListener('click', onDocumentClick)
})
</script>

<template>
  <div ref="root" class="bell">
    <button
      class="bell__btn"
      :aria-label="`通知，${store.unreadCount} 条未读`"
      @click.stop="toggle"
    >
      <svg
        class="bell__icon"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.6"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
        <path d="M13.7 21a2 2 0 0 1-3.4 0" />
      </svg>
      <span v-if="store.unreadCount" class="bell__badge">
        {{ store.unreadCount > 99 ? '99+' : store.unreadCount }}
      </span>
    </button>

    <div v-if="open" class="bell__panel">
      <div class="bell__head">
        <span class="u-label">通知</span>
        <div class="bell__ops">
          <button class="btn btn--quiet btn--sm" @click="store.markAllRead()">全部已读</button>
          <button class="btn btn--quiet btn--sm" @click="store.load()">刷新</button>
        </div>
      </div>

      <div v-if="store.loading && !recent.length" class="bell__empty">正在读取…</div>
      <div v-else-if="!recent.length" class="bell__empty">暂时没有通知</div>

      <ul v-else class="bell__list">
        <li
          v-for="item in recent"
          :key="item.id"
          class="bell__item"
          :class="{ 'is-unread': !item.is_read }"
          @click="openItem(item)"
        >
          <div class="bell__item-top">
            <span class="bell__label">{{ item.event_label }}</span>
            <span class="u-label u-mono">{{ formatTime(item.created_at) }}</span>
          </div>
          <div class="bell__title">{{ item.title }}</div>
          <div v-if="item.body" class="bell__body">{{ item.body }}</div>
        </li>
      </ul>
    </div>
  </div>
</template>

<style scoped>
.bell {
  position: relative;
}
.bell__btn {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  padding: 0;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--ink-2);
  cursor: pointer;
  transition: border-color var(--t-hover) var(--ease-standard),
    color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.bell__btn:hover {
  border-color: color-mix(in srgb, var(--accent) 55%, transparent);
  color: var(--accent);
  background: var(--accent-soft);
}
.bell__icon {
  width: 15px;
  height: 15px;
}
.bell__badge {
  position: absolute;
  top: -6px;
  right: -6px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: 8px;
  background: var(--signal-error);
  color: #fff;
  font-size: 10px;
  line-height: 16px;
  font-weight: 600;
  text-align: center;
}
.bell__panel {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  z-index: 30;
  width: 336px;
  overflow: hidden;
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-md);
  background: var(--surface-glass-strong);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  box-shadow: var(--shadow-pop);
}
.bell__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--line-hair);
}
.bell__ops {
  display: flex;
  gap: var(--space-2);
}
.bell__list {
  margin: 0;
  padding: 0;
  list-style: none;
  max-height: 360px;
  overflow-y: auto;
}
.bell__item {
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  cursor: pointer;
}
.bell__item:hover {
  background: var(--bg-sunken);
}
.bell__item.is-unread {
  background: color-mix(in srgb, var(--accent) 6%, transparent);
  box-shadow: inset 2px 0 0 var(--accent);
}
.bell__item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  margin-bottom: var(--space-1);
}
.bell__label {
  font-size: var(--fs-label);
  color: var(--accent);
}
.bell__title {
  font-size: var(--fs-body);
  color: var(--ink);
}
.bell__body {
  margin-top: var(--space-1);
  font-size: var(--fs-label);
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.bell__empty {
  padding: var(--space-6) var(--space-4);
  color: var(--ink-3);
  font-size: var(--fs-body);
  text-align: center;
}
</style>
