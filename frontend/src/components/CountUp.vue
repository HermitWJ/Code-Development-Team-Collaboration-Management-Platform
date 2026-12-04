<script setup>
/**
 * 数字滚动：值变化时从旧值缓动到新值，模拟仪表盘指针归位。
 * 支持纯数字、带单位后缀的字符串（如 "50%"），非数字原样展示。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  value: { type: [Number, String], default: 0 },
  duration: { type: Number, default: 720 },
})

const shown = ref(format(props.value, parse(props.value).current))

function parse(raw) {
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    return { numeric: true, current: 0, target: raw, suffix: '' }
  }
  const text = String(raw ?? '')
  const match = text.match(/^(-?\d+(?:\.\d+)?)(.*)$/)
  if (!match) return { numeric: false, current: 0, target: 0, suffix: '' }
  return { numeric: true, current: 0, target: Number(match[1]), suffix: match[2] }
}

function format(info, value) {
  if (!info.numeric) return String(props.value ?? '')
  return `${Math.round(value)}${info.suffix}`
}

let frame = 0

function animate(from, to, suffix) {
  cancelAnimationFrame(frame)
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (reduced || from === to) {
    shown.value = `${Math.round(to)}${suffix}`
    return
  }
  const start = performance.now()
  const step = (now) => {
    const progress = Math.min(1, (now - start) / props.duration)
    const eased = 1 - Math.pow(1 - progress, 3)
    shown.value = `${Math.round(from + (to - from) * eased)}${suffix}`
    if (progress < 1) frame = requestAnimationFrame(step)
  }
  frame = requestAnimationFrame(step)
}

watch(
  () => props.value,
  (next) => {
    const info = parse(next)
    if (!info.numeric) {
      shown.value = String(next ?? '')
      return
    }
    const currentNumber = Number(String(shown.value).replace(/[^\d.-]/g, '')) || 0
    animate(currentNumber, info.target, info.suffix)
  }
)

onMounted(() => {
  const info = parse(props.value)
  if (!info.numeric) return
  shown.value = `0${info.suffix}`
  animate(0, info.target, info.suffix)
})

onBeforeUnmount(() => cancelAnimationFrame(frame))
</script>

<template>
  <span class="count-up">{{ shown }}</span>
</template>

<style scoped>
.count-up {
  font-variant-numeric: tabular-nums;
  font-feature-settings: "tnum" 1;
}
</style>
