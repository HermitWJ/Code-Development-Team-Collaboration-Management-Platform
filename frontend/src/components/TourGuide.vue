<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useTourStore } from '../stores/tour'

const route = useRoute()
const router = useRouter()
const tour = useTourStore()

const rect = ref(null)
const placement = ref('center')
const tooltipStyle = ref({})
const arrowStyle = ref({})
const tooltipRef = ref(null)
const nextButton = ref(null)
const arrowClass = ref('tour__arrow--center')

function getTooltipWidth() {
  return Math.min(360, window.innerWidth - 32)
}

let scrollTimer = null
let retryTimer = null
let retryCount = 0
let rafId = 0
let autoTimer = null
let previousFocus = null

const PAD = 6
const GAP = 14

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max)
}

function currentTarget() {
  const step = tour.current
  if (!step?.target) return null
  return document.querySelector(step.target)
}

function readRect(el) {
  const box = el.getBoundingClientRect()
  return {
    top: Math.max(4, box.top - PAD),
    left: Math.max(4, box.left - PAD),
    width: Math.min(window.innerWidth - 8, box.right + PAD) - Math.max(4, box.left - PAD),
    height: Math.min(window.innerHeight - 8, box.bottom + PAD) - Math.max(4, box.top - PAD),
  }
}

function computePosition() {
  const step = tour.current
  if (!tour.active || !step) return
  const width = getTooltipWidth()
  if (!step.target || !rect.value) {
    const height = tooltipRef.value?.offsetHeight || 220
    placement.value = 'center'
    tooltipStyle.value = {
      left: `${(window.innerWidth - width) / 2}px`,
      top: `${Math.max(24, (window.innerHeight - height) / 2)}px`,
      width: `${width}px`,
    }
    arrowStyle.value = {}
    arrowClass.value = 'tour__arrow--center'
    return
  }

  const vw = window.innerWidth
  const vh = window.innerHeight
  const height = tooltipRef.value?.offsetHeight || 220
  const r = rect.value
  const space = {
    bottom: vh - (r.top + r.height) - GAP,
    top: r.top - GAP,
    right: vw - (r.left + r.width) - GAP,
    left: r.left - GAP,
  }
  const fits = (place) => {
    if (place === 'bottom') return space.bottom >= height
    if (place === 'top') return space.top >= height
    if (place === 'right') return space.right >= width
    if (place === 'left') return space.left >= width
    return false
  }
  const requested = step.placement || 'bottom'
  const place =
    ['top', 'bottom', 'left', 'right'].includes(requested) && fits(requested)
      ? requested
      : ['bottom', 'top', 'right', 'left'].find(fits) || 'bottom'

  let left = 0
  let top = 0
  if (place === 'bottom') {
    left = clamp(r.left + r.width / 2 - width / 2, 12, vw - width - 12)
    top = Math.max(12, r.top + r.height + GAP)
  } else if (place === 'top') {
    left = clamp(r.left + r.width / 2 - width / 2, 12, vw - width - 12)
    top = Math.max(12, r.top - GAP - height)
  } else if (place === 'right') {
    left = Math.min(vw - width - 12, r.left + r.width + GAP)
    top = clamp(r.top + r.height / 2 - height / 2, 12, vh - height - 12)
  } else {
    left = Math.max(12, r.left - GAP - width)
    top = clamp(r.top + r.height / 2 - height / 2, 12, vh - height - 12)
  }

  placement.value = place
  tooltipStyle.value = {
    left: `${left}px`,
    top: `${top}px`,
    width: `${width}px`,
  }

  const cx = r.left + r.width / 2
  const cy = r.top + r.height / 2
  if (place === 'bottom') {
    arrowStyle.value = { left: `${clamp(cx - left - 7, 18, width - 32)}px`, top: '-7px' }
  } else if (place === 'top') {
    arrowStyle.value = { left: `${clamp(cx - left - 7, 18, width - 32)}px`, bottom: '-7px' }
  } else if (place === 'right') {
    arrowStyle.value = { top: `${clamp(cy - top - 7, 18, height - 32)}px`, left: '-7px' }
  } else {
    arrowStyle.value = { top: `${clamp(cy - top - 7, 18, height - 32)}px`, right: '-7px' }
  }
  arrowClass.value = `tour__arrow--${place}`
}

function measure({ scroll = true } = {}) {
  const step = tour.current
  if (!tour.active || !step) return
  if (!step.target) {
    rect.value = null
    nextTick(computePosition)
    return
  }

  const el = currentTarget()
  if (!el) {
    if (retryCount < 8) {
      retryCount += 1
      window.clearTimeout(retryTimer)
      retryTimer = window.setTimeout(() => measure({ scroll }), 160)
      return
    }
    retryCount = 0
    if (tour.isLast) tour.finish()
    else tour.next()
    return
  }

  retryCount = 0
  if (scroll) {
    el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' })
  }
  window.clearTimeout(scrollTimer)
  scrollTimer = window.setTimeout(() => {
    rect.value = readRect(el)
    nextTick(computePosition)
  }, scroll ? 300 : 0)
}

function syncRect() {
  if (!tour.active) return
  const el = currentTarget()
  if (!el) return
  cancelAnimationFrame(rafId)
  rafId = requestAnimationFrame(() => {
    rect.value = readRect(el)
    computePosition()
  })
}

function goNext() {
  tour.next()
}

function goPrev() {
  tour.prev()
}

function openGuide() {
  tour.stop()
  router.push('/guide')
}

function isTypingTarget(target) {
  if (!target) return false
  const tag = target.tagName
  return (
    tag === 'INPUT' ||
    tag === 'TEXTAREA' ||
    tag === 'SELECT' ||
    target.isContentEditable === true
  )
}

function trapTab(event) {
  const nodes = tooltipRef.value?.querySelectorAll(
    'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
  )
  if (!nodes?.length) return
  const first = nodes[0]
  const last = nodes[nodes.length - 1]
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

function onKeydown(event) {
  if (!tour.active) return
  if (event.key === 'Escape') {
    event.preventDefault()
    tour.skip()
    return
  }
  if (event.key === 'Tab') {
    trapTab(event)
    return
  }
  // 输入框里的方向键属于光标移动，不切引导步骤
  if (isTypingTarget(event.target)) return
  if (event.key === 'ArrowRight') {
    event.preventDefault()
    goNext()
  }
  if (event.key === 'ArrowLeft') {
    event.preventDefault()
    goPrev()
  }
}

watch(
  () => tour.active,
  (active) => {
    if (active) {
      previousFocus = document.activeElement
    } else if (previousFocus?.isConnected) {
      previousFocus.focus?.()
      previousFocus = null
    } else {
      previousFocus = null
    }
  }
)

watch(
  () => [tour.active, tour.index],
  () => {
    if (!tour.active) {
      rect.value = null
      return
    }
    retryCount = 0
    nextTick(() => {
      measure()
      nextButton.value?.focus({ preventScroll: true })
    })
  },
  { flush: 'post' }
)

watch(
  () => route.fullPath,
  () => {
    if (tour.active) tour.stop()
  }
)

watch(
  () => route.name,
  (name) => {
    window.clearTimeout(autoTimer)
    if (name === 'dashboard' && tour.shouldAutoStart(name)) {
      autoTimer = window.setTimeout(() => {
        if (!tour.active) tour.start(name)
      }, 1400)
    }
    if (name === 'guide' && tour.active) tour.stop()
  },
  { immediate: true }
)

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('resize', syncRect)
  window.addEventListener('scroll', syncRect, true)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', syncRect)
  window.removeEventListener('scroll', syncRect, true)
  window.clearTimeout(scrollTimer)
  window.clearTimeout(retryTimer)
  window.clearTimeout(autoTimer)
  cancelAnimationFrame(rafId)
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="tour.active && tour.current"
      class="tour"
      role="dialog"
      aria-modal="true"
      aria-label="新手引导"
    >
      <div v-if="!rect" class="tour__shade tour__shade--full"></div>
      <template v-else>
        <div
          class="tour__shade"
          :style="{ left: 0, right: 0, top: 0, height: `${rect.top}px` }"
        ></div>
        <div
          class="tour__shade"
          :style="{
            left: 0,
            top: `${rect.top}px`,
            width: `${rect.left}px`,
            height: `${rect.height}px`,
          }"
        ></div>
        <div
          class="tour__shade"
          :style="{
            left: `${rect.left + rect.width}px`,
            right: 0,
            top: `${rect.top}px`,
            height: `${rect.height}px`,
          }"
        ></div>
        <div
          class="tour__shade"
          :style="{
            left: 0,
            right: 0,
            top: `${rect.top + rect.height}px`,
            bottom: 0,
          }"
        ></div>
      </template>

      <div
        v-if="rect"
        class="tour__ring"
        :style="{
          top: `${rect.top}px`,
          left: `${rect.left}px`,
          width: `${rect.width}px`,
          height: `${rect.height}px`,
        }"
      />

      <div
        ref="tooltipRef"
        class="tour__card"
        :data-placement="placement"
        :style="tooltipStyle"
      >
        <span
          v-if="placement !== 'center'"
          class="tour__arrow"
          :class="arrowClass"
          :style="arrowStyle"
          aria-hidden="true"
        ></span>

        <div class="tour__meta">
          <span class="tour__step u-mono">{{ tour.index + 1 }} / {{ tour.total }}</span>
          <span class="tour__kind u-label">{{ placement === 'center' ? '页面说明' : '功能提示' }}</span>
        </div>

        <h3 class="tour__title">{{ tour.current.title }}</h3>
        <p class="tour__body">{{ tour.current.body }}</p>

        <div class="tour__dots" aria-hidden="true">
          <span
            v-for="(step, i) in tour.steps"
            :key="i"
            class="tour__dot"
            :class="{ 'is-on': i === tour.index, 'is-done': i < tour.index }"
          ></span>
        </div>

        <div class="tour__actions">
          <button class="tour__doc" type="button" @click="openGuide">
            看不懂？看完整技术文档 →
          </button>
          <div class="tour__buttons">
            <button class="btn btn--quiet btn--sm" type="button" @click="tour.skip()">
              跳过
            </button>
            <button
              v-if="tour.index > 0"
              class="btn btn--sm"
              type="button"
              @click="goPrev"
            >
              上一步
            </button>
            <button
              ref="nextButton"
              class="btn btn--primary btn--sm"
              type="button"
              @click="goNext"
            >
              {{ tour.isLast ? '完成' : '下一步' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.tour {
  position: fixed;
  inset: 0;
  z-index: 120;
}
.tour__shade {
  position: fixed;
  background: rgba(3, 6, 12, 0.8);
  pointer-events: none;
}
.tour__shade--full {
  inset: 0;
}
.tour__ring {
  position: fixed;
  border: 1.5px solid var(--accent);
  border-radius: 12px;
  box-shadow:
    0 0 0 1px color-mix(in srgb, var(--accent) 40%, transparent),
    0 0 34px -8px color-mix(in srgb, var(--accent) 70%, transparent),
    inset 0 0 24px -14px var(--accent);
  pointer-events: none;
  transition: top 160ms var(--ease-out), left 160ms var(--ease-out),
    width 160ms var(--ease-out), height 160ms var(--ease-out);
}
.tour__card {
  position: fixed;
  z-index: 121;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-5);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  background:
    linear-gradient(
      158deg,
      rgba(96, 168, 255, 0.08) 0%,
      rgba(255, 255, 255, 0.02) 42%,
      rgba(255, 255, 255, 0) 74%
    ),
    var(--surface-glass-strong);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  box-shadow: var(--shadow-pop);
  animation: tour-in 240ms var(--ease-spring);
}
@keyframes tour-in {
  from {
    opacity: 0;
    transform: translateY(6px) scale(0.985);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
.tour__arrow {
  position: absolute;
  width: 14px;
  height: 14px;
  background: var(--surface-glass-strong);
  border: 1px solid var(--glass-border);
  transform: rotate(45deg);
}
.tour__arrow--bottom {
  border-right: 0;
  border-bottom: 0;
}
.tour__arrow--top {
  border-left: 0;
  border-top: 0;
}
.tour__arrow--right {
  border-top: 0;
  border-right: 0;
}
.tour__arrow--left {
  border-bottom: 0;
  border-left: 0;
}
.tour__meta {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.tour__step {
  padding: 1px 8px;
  border: 1px solid color-mix(in srgb, var(--accent) 42%, transparent);
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--accent) 12%, transparent);
  color: var(--accent-strong);
  font-size: 11px;
  line-height: 18px;
}
.tour__kind {
  color: var(--ink-2);
}
.tour__title {
  font-size: var(--fs-h2);
  line-height: var(--lh-h2);
  color: var(--ink);
}
.tour__body {
  color: var(--ink-2);
  font-size: var(--fs-body);
  line-height: 1.75;
}
.tour__dots {
  display: flex;
  gap: 5px;
}
.tour__dot {
  width: 18px;
  height: 3px;
  border-radius: var(--radius-pill);
  background: var(--line-base);
  transition: background-color var(--t-hover) var(--ease-standard);
}
.tour__dot.is-done {
  background: color-mix(in srgb, var(--accent) 45%, var(--line-base));
}
.tour__dot.is-on {
  background: var(--accent-grad);
  box-shadow: 0 0 10px -2px var(--accent);
}
.tour__actions {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px solid var(--line-hair);
}
.tour__doc {
  align-self: flex-start;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-size: var(--fs-label);
  text-align: left;
}
.tour__doc:hover {
  color: var(--accent-strong);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.tour__buttons {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  flex-wrap: wrap;
}
@media (max-width: 480px) {
  .tour__card {
    padding: var(--space-4);
  }
  .tour__title {
    font-size: 17px;
  }
}
</style>
