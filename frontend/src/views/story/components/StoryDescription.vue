<script setup>
import { computed } from 'vue'

import { renderMarkdown } from '../../../utils/markdown'

const props = defineProps({
  text: { type: String, default: '' },
  format: { type: String, default: 'html' },
})

const html = computed(() =>
  props.format === 'markdown' ? renderMarkdown(props.text) : props.text || ''
)
</script>

<template>
  <div class="rich-content" v-html="html"></div>
</template>
