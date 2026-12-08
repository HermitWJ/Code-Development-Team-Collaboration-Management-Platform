<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'

// 建议 + 自由输入的组合输入框：
// - 选项只是「带出默认值」的便利，不构成白名单；
// - 失焦时把输入内容原样提交，用户写什么就是什么。
const props = defineProps({
  modelValue: { type: String, default: '' },
  options: { type: Array, default: () => [] },
  placeholder: { type: String, default: '' },
  allowCustom: { type: Boolean, default: true },
  mono: { type: Boolean, default: false },
  emptyHint: { type: String, default: '没有匹配的建议，可直接输入自定义值' },
})
const emit = defineEmits(['update:modelValue', 'change'])

const root = ref(null)
const inputEl = ref(null)
const menuEl = ref(null)
const open = ref(false)
const focused = ref(false)
const query = ref('')
const active = ref(-1)
// 本次编辑开始前的值：失焦提交与 Esc 撤销都以它为基准
const baseline = ref(props.modelValue)

const normalized = computed(() =>
  (props.options || [])
    .map((item) => (typeof item === 'string' ? { value: item, label: item } : item))
    .filter((item) => item && item.value !== undefined && item.value !== null)
)

function labelOf(value) {
  const hit = normalized.value.find((item) => item.value === value)
  return hit ? hit.label : value || ''
}

const filtered = computed(() => {
  const text = query.value.trim().toLowerCase()
  if (!text) return normalized.value
  const baselineLabel = labelOf(baseline.value).toLowerCase()
  if (text === baselineLabel) return normalized.value
  return normalized.value.filter(
    (item) =>
      String(item.label).toLowerCase().includes(text) ||
      String(item.value).toLowerCase().includes(text)
  )
})

watch(
  () => props.modelValue,
  (value) => {
    if (focused.value) return
    query.value = labelOf(value)
    baseline.value = value
  }
)

onMounted(() => {
  query.value = labelOf(props.modelValue)
  baseline.value = props.modelValue
})

function currentIndex() {
  return normalized.value.findIndex((item) => item.value === props.modelValue)
}

function openMenu() {
  open.value = true
  active.value = currentIndex()
  nextTick(() => {
    if (menuEl.value && active.value >= 0) {
      const row = menuEl.value.querySelector('[data-active="true"]')
      if (row) row.scrollIntoView({ block: 'nearest' })
    }
  })
}

function onFocus() {
  focused.value = true
  baseline.value = props.modelValue
  query.value = labelOf(props.modelValue)
  openMenu()
}

function onInput(event) {
  query.value = event.target.value
  open.value = true
  active.value = -1
  if (props.allowCustom) emit('update:modelValue', query.value)
}

function commit() {
  const text = query.value.trim()
  const hit = normalized.value.find(
    (item) => item.label === text || item.value === text
  )
  let value = hit ? hit.value : text
  if (!props.allowCustom) value = hit ? hit.value : baseline.value
  const previous = baseline.value
  focused.value = false
  open.value = false
  query.value = labelOf(value)
  if (value !== props.modelValue) emit('update:modelValue', value)
  if (value !== previous) emit('change', { value, previous })
  baseline.value = value
}

function pick(option) {
  const previous = baseline.value
  query.value = option.label
  open.value = false
  active.value = -1
  if (option.value !== props.modelValue) emit('update:modelValue', option.value)
  if (option.value !== previous) {
    emit('change', { value: option.value, previous })
  }
  baseline.value = option.value
}

function move(step) {
  if (!open.value) openMenu()
  if (!filtered.value.length) return
  const total = filtered.value.length
  active.value = active.value < 0 ? (step > 0 ? 0 : total - 1) : (active.value + step + total) % total
  nextTick(() => {
    if (!menuEl.value) return
    const row = menuEl.value.querySelector('[data-active="true"]')
    if (row) row.scrollIntoView({ block: 'nearest' })
  })
}

function onKeydown(event) {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    move(1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    move(-1)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const option = filtered.value[active.value]
    if (open.value && option) pick(option)
    else commit()
  } else if (event.key === 'Escape') {
    event.preventDefault()
    open.value = false
    active.value = -1
    query.value = labelOf(baseline.value)
    focused.value = false
    if (props.modelValue !== baseline.value) {
      emit('update:modelValue', baseline.value)
    }
    inputEl.value?.blur()
  }
}

function toggle() {
  if (open.value) {
    open.value = false
    return
  }
  inputEl.value?.focus()
  openMenu()
}

function isPicked(option) {
  return option.value === props.modelValue
}
</script>

<template>
  <div ref="root" class="combo" :class="{ 'is-open': open }">
    <input
      ref="inputEl"
      class="underline-input combo__input"
      :class="{ 'combo__input--mono': mono }"
      type="text"
      role="combobox"
      :aria-expanded="open"
      :value="query"
      :title="query"
      :placeholder="placeholder"
      autocomplete="off"
      @focus="onFocus"
      @input="onInput"
      @blur="commit"
      @keydown="onKeydown"
    />
    <button
      type="button"
      class="combo__toggle"
      tabindex="-1"
      aria-label="展开建议"
      @mousedown.prevent="toggle"
    >
      <span class="combo__chevron" :class="{ 'is-open': open }"></span>
    </button>
    <Transition name="combo-pop">
      <div v-if="open" class="combo__menu" role="listbox">
        <div ref="menuEl" class="combo__scroll">
          <button
            v-for="(option, index) in filtered"
            :key="`${option.value}-${index}`"
            type="button"
            class="combo__option"
            :class="{ 'is-active': index === active, 'is-picked': isPicked(option) }"
            :data-active="index === active"
            role="option"
            :aria-selected="isPicked(option)"
            @mousedown.prevent="pick(option)"
            @mouseenter="active = index"
          >
            <span class="combo__label">{{ option.label }}</span>
            <span v-if="option.hint" class="combo__hint">{{ option.hint }}</span>
            <span v-if="isPicked(option)" class="combo__tick">✓</span>
          </button>
          <div v-if="!filtered.length" class="combo__empty">{{ emptyHint }}</div>
        </div>
        <div class="combo__foot">建议值仅用于快速填写，可直接输入其他内容</div>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
.combo {
  position: relative;
  width: 100%;
}
.combo__input {
  padding-right: 28px;
}
.combo__input--mono {
  font-family: var(--font-mono);
  font-size: 12px;
  letter-spacing: -0.01em;
}
.combo__toggle {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 1px;
  width: 26px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 0;
  background: transparent;
  cursor: pointer;
  color: var(--ink-3);
}
.combo__toggle:hover {
  color: var(--ink);
}
.combo__chevron {
  width: 6px;
  height: 6px;
  border-right: 1px solid currentColor;
  border-bottom: 1px solid currentColor;
  transform: translateY(-2px) rotate(45deg);
  transition: transform var(--t-hover) var(--ease-standard);
}
.combo__chevron.is-open {
  transform: translateY(2px) rotate(-135deg);
}

.combo__menu {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  right: 0;
  z-index: 40;
  overflow: hidden;
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-sm);
  background: var(--surface-glass-strong);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  box-shadow: var(--shadow-pop);
}
.combo__scroll {
  max-height: 264px;
  overflow-y: auto;
  padding: var(--space-1);
}
.combo__option {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 2px var(--space-2);
  width: 100%;
  padding: 7px var(--space-2);
  border: 0;
  border-radius: var(--radius-xs);
  background: transparent;
  color: var(--ink-2);
  font: inherit;
  font-size: var(--fs-label);
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
}
.combo__option.is-active {
  background: var(--accent-soft);
  color: var(--ink);
}
.combo__option.is-picked .combo__label {
  color: var(--accent);
}
.combo__label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.combo__hint {
  grid-column: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-3);
  font-size: 10px;
}
.combo__tick {
  grid-row: 1 / span 2;
  grid-column: 2;
  color: var(--accent);
  font-size: 11px;
}
.combo__empty {
  padding: var(--space-3) var(--space-2);
  color: var(--ink-3);
  font-size: var(--fs-label);
  line-height: 1.6;
}
.combo__foot {
  padding: 6px var(--space-3);
  border-top: 1px solid var(--line-hair);
  color: var(--ink-3);
  font-size: 10px;
  letter-spacing: 0.04em;
}

.combo-pop-enter-active,
.combo-pop-leave-active {
  transition: opacity var(--t-hover) var(--ease-out),
    transform var(--t-hover) var(--ease-out);
}
.combo-pop-enter-from,
.combo-pop-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
