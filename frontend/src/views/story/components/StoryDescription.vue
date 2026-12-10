<script setup>
import { computed } from 'vue'

import { renderMarkdown } from '../../../utils/markdown'

const props = defineProps({
  text: { type: String, default: '' },
  // 缺失/未知格式一律按 markdown 渲染（先转义），避免漏传时把原文当 HTML 直出
  format: { type: String, default: 'markdown' },
})

const html = computed(() =>
  props.format === 'html' ? props.text || '' : renderMarkdown(props.text)
)
</script>

<template>
  <div class="rich-content" v-html="html"></div>
</template>
