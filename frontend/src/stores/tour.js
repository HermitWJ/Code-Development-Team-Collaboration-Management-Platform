import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { getTourSteps } from '../config/tourConfig'

const SEEN_KEY = 'collab_tour_seen'

function readSeen() {
  try {
    return JSON.parse(localStorage.getItem(SEEN_KEY) || '{}') || {}
  } catch {
    return {}
  }
}

function writeSeen(map) {
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify(map))
  } catch {
    // 隐私模式下写不进去也不影响引导使用
  }
}

export const useTourStore = defineStore('tour', () => {
  const active = ref(false)
  const steps = ref([])
  const index = ref(0)
  const routeName = ref('')

  const current = computed(() => steps.value[index.value] || null)
  const total = computed(() => steps.value.length)
  const isLast = computed(() => index.value >= steps.value.length - 1)

  function start(name) {
    const list = getTourSteps(name)
    if (!list.length) return false
    routeName.value = name
    steps.value = list
    index.value = 0
    active.value = true
    return true
  }

  function next() {
    if (!active.value) return
    if (isLast.value) {
      finish()
      return
    }
    index.value += 1
  }

  function prev() {
    if (index.value > 0) index.value -= 1
  }

  function stop() {
    active.value = false
    steps.value = []
    index.value = 0
  }

  function markSeen(name = routeName.value) {
    if (!name) return
    const map = readSeen()
    map[name] = true
    writeSeen(map)
  }

  function finish() {
    markSeen()
    stop()
  }

  function skip() {
    markSeen()
    stop()
  }

  function shouldAutoStart(name) {
    if (!name) return false
    return name === 'dashboard' && !readSeen()[name]
  }

  return {
    active,
    steps,
    index,
    routeName,
    current,
    total,
    isLast,
    start,
    next,
    prev,
    stop,
    finish,
    skip,
    markSeen,
    shouldAutoStart,
  }
})
