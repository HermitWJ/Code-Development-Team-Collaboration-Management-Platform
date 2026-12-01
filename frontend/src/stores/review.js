import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { reviewApi } from '../api/review'

// 评审工作台：导航红点用待我评审数，列表页同时展示评审方/被评审方两个模块
const POLL_INTERVAL = 60000

export const useReviewInboxStore = defineStore('reviewInbox', () => {
  const pendingCount = ref(0)
  const actionCount = ref(0)
  const reviewItems = ref([])
  const actionItems = ref([])
  let timer = null
  let currentTeamId = 0

  const totalCount = computed(() => pendingCount.value + actionCount.value)

  async function refresh(teamId) {
    const id = Number(teamId) || 0
    if (!id) {
      pendingCount.value = 0
      actionCount.value = 0
      reviewItems.value = []
      actionItems.value = []
      return
    }
    try {
      const data = await reviewApi.inbox(id)
      const review = data.review || { count: data.count || 0, items: data.items || [] }
      const action = data.action || { count: 0, items: [] }
      pendingCount.value = review.count || 0
      actionCount.value = action.count || 0
      reviewItems.value = review.items || []
      actionItems.value = action.items || []
    } catch {
      // 红点失败不打扰页面，下一轮再试
    }
  }

  function start(teamId) {
    stop()
    currentTeamId = Number(teamId) || 0
    pendingCount.value = 0
    actionCount.value = 0
    reviewItems.value = []
    actionItems.value = []
    refresh(currentTeamId)
    timer = setInterval(() => refresh(currentTeamId), POLL_INTERVAL)
  }

  function stop() {
    if (timer) clearInterval(timer)
    timer = null
  }

  function reset() {
    stop()
    currentTeamId = 0
    pendingCount.value = 0
    actionCount.value = 0
    reviewItems.value = []
    actionItems.value = []
  }

  return {
    pendingCount,
    actionCount,
    totalCount,
    reviewItems,
    actionItems,
    refresh,
    start,
    stop,
    reset,
  }
})
