<script setup>
import { ref } from 'vue'

const props = defineProps({
  title: { type: String, default: '展开查看' },
  subtitle: { type: String, default: '' },
  count: { type: [Number, String], default: null },
  defaultOpen: { type: Boolean, default: false },
  // bare：不画外框，直接把内容嵌进父级卡片
  bare: { type: Boolean, default: false },
})

const open = ref(props.defaultOpen)
</script>

<template>
  <section class="collapse" :class="{ 'is-open': open, 'collapse--bare': bare }">
    <button
      type="button"
      class="collapse__head"
      :aria-expanded="open"
      @click="open = !open"
    >
      <span class="collapse__marker" aria-hidden="true"></span>
      <span class="collapse__title">{{ title }}</span>
      <span v-if="subtitle" class="collapse__sub u-label">{{ subtitle }}</span>
      <span v-if="count !== null" class="collapse__count u-mono">{{ count }}</span>
      <span class="collapse__chevron" aria-hidden="true">
        <svg viewBox="0 0 12 12" fill="none">
          <path
            d="M2.2 4.4 6 8.2l3.8-3.8"
            stroke="currentColor"
            stroke-width="1.4"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
      </span>
    </button>

    <div class="collapse__grid">
      <div class="collapse__inner" :inert="!open" :aria-hidden="!open">
        <div class="collapse__body">
          <slot />
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.collapse {
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  background: var(--card-fill);
  overflow: hidden;
  box-shadow: var(--shadow-1);
  transition: border-color var(--t-hover) var(--ease-standard);
}
.collapse:hover {
  border-color: var(--line-base);
}
.collapse--bare {
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
.collapse__head {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-4) var(--space-5);
  border: 0;
  background: transparent;
  color: var(--ink);
  text-align: left;
}
.collapse--bare .collapse__head {
  padding: var(--space-2) 0 var(--space-3);
}
.collapse__head:hover {
  background: color-mix(in srgb, var(--ink) 3%, transparent);
}
.collapse--bare .collapse__head:hover {
  background: transparent;
}
.collapse__marker {
  width: 3px;
  height: 14px;
  flex: 0 0 3px;
  border-radius: var(--radius-pill);
  background: var(--accent);
}
.collapse__title {
  font-weight: 600;
  white-space: nowrap;
}
.collapse__sub {
  color: var(--ink-2);
  letter-spacing: 0.02em;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.collapse__count {
  margin-left: auto;
  padding: 0 8px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  color: var(--ink-2);
  font-size: 11px;
  line-height: 18px;
}
.collapse__chevron {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: var(--radius-pill);
  color: var(--ink-2);
  transition: transform var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.collapse__chevron svg {
  width: 12px;
  height: 12px;
}
.collapse__head:hover .collapse__chevron {
  background: color-mix(in srgb, var(--ink) 7%, transparent);
  color: var(--ink);
}
.collapse__count + .collapse__chevron {
  margin-left: 0;
}
.collapse.is-open .collapse__chevron {
  transform: rotate(180deg);
}
.collapse__grid {
  display: grid;
  grid-template-rows: 0fr;
  transition: grid-template-rows var(--t-panel) var(--ease-out);
}
.collapse.is-open .collapse__grid {
  grid-template-rows: 1fr;
}
.collapse__inner {
  min-height: 0;
  overflow: hidden;
}
.collapse__body {
  padding: 0 var(--space-4) var(--space-4);
}
.collapse--bare .collapse__body {
  padding: 0 0 var(--space-2);
}
@media (max-width: 640px) {
  .collapse__sub {
    display: none;
  }
}
</style>
