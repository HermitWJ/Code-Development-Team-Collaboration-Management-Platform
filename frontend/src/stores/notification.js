import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { notificationApi } from '../api/notifications'

const POLL_INTERVAL = 30000

export const useNotificationStore = defineStore('notification', () => {
  const items = ref([])
  const unreadCount = ref(0)
  const loading = ref(false)
  const error = ref('')
  let timer = null

  const hasUnread = computed(() => unreadCount.value > 0)

  async function load() {
    loading.value = true
    try {
      const data = await notificationApi.list({ limit: 20 })
      items.value = data.results || []
      unreadCount.value = data.unread_count || 0
      error.value = ''
    } catch (err) {
      error.value = err.message
    } finally {
      loading.value = false
    }
  }

  async function refreshCount() {
    try {
      const data = await notificationApi.unreadCount()
      unreadCount.value = data.unread_count || 0
    } catch {
      // 角标刷新失败不该打扰用户，下一轮再试
    }
  }

  async function markRead(item) {
    if (!item || item.is_read) return
    item.is_read = true
    unreadCount.value = Math.max(0, unreadCount.value - 1)
    try {
      await notificationApi.markRead(item.id)
    } catch {
      await refreshCount()
    }
  }

  async function markAllRead() {
    const before = unreadCount.value
    unreadCount.value = 0
    items.value = items.value.map((item) => ({ ...item, is_read: true }))
    try {
      await notificationApi.markAllRead()
    } catch {
      unreadCount.value = before
      await refreshCount()
    }
  }

  function startPolling() {
    if (timer) return
    timer = setInterval(refreshCount, POLL_INTERVAL)
  }

  function stopPolling() {
    if (!timer) return
    clearInterval(timer)
    timer = null
  }

  function reset() {
    items.value = []
    unreadCount.value = 0
    stopPolling()
  }

  return {
    items,
    unreadCount,
    loading,
    error,
    hasUnread,
    load,
    refreshCount,
    markRead,
    markAllRead,
    startPolling,
    stopPolling,
    reset,
  }
})
