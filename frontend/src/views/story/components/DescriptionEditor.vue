<script setup>
import { computed, ref } from 'vue'

import { htmlToMarkdown, renderMarkdown } from '../../../utils/markdown'
import RichTextEditor from './RichTextEditor.vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  format: { type: String, default: 'html' },
  teamId: { type: Number, default: 0 },
  placeholder: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue', 'update:format'])

const previewing = ref(false)
const isMarkdown = computed(() => props.format === 'markdown')
const markdownPlaceholder = computed(
  () =>
    props.placeholder ||
    '用 Markdown 写背景、范围与验收口径，支持标题、列表、表格、代码块与链接'
)

function switchFormat(next) {
  if (next === props.format) return
  // 切换格式时把正文一并转换，避免把 HTML 当成 Markdown 原文展示
  if (next === 'markdown') {
    emit('update:modelValue', htmlToMarkdown(props.modelValue))
  } else {
    emit('update:modelValue', renderMarkdown(props.modelValue))
  }
  emit('update:format', next)
  previewing.value = false
}

function updateText(event) {
  emit('update:modelValue', event.target.value)
}
</script>

<template>
  <div class="desc-editor">
    <div class="desc-editor__bar">
      <div class="desc-editor__tabs" role="tablist">
        <button
          type="button"
          class="desc-editor__tab"
          :class="{ 'is-active': !isMarkdown }"
          @click="switchFormat('html')"
        >
          富文本
        </button>
        <button
          type="button"
          class="desc-editor__tab"
          :class="{ 'is-active': isMarkdown }"
          @click="switchFormat('markdown')"
        >
          Markdown
        </button>
      </div>
      <button
        v-if="isMarkdown"
        type="button"
        class="btn btn--quiet btn--sm"
        @click="previewing = !previewing"
      >
        {{ previewing ? '继续编辑' : '预览' }}
      </button>
    </div>

    <RichTextEditor
      v-if="!isMarkdown"
      :model-value="modelValue"
      :team-id="teamId"
      :placeholder="placeholder"
      @update:model-value="emit('update:modelValue', $event)"
    />

    <template v-else>
      <div v-if="previewing" class="desc-editor__preview rich-content" v-html="renderMarkdown(modelValue)"></div>
      <textarea
        v-else
        class="desc-editor__textarea"
        :value="modelValue"
        :placeholder="markdownPlaceholder"
        spellcheck="false"
        @input="updateText"
      ></textarea>
      <div class="desc-editor__foot">
        <span>支持 # 标题、**加粗**、列表、表格、代码块与链接</span>
        <span>{{ (modelValue || '').length }} 字</span>
      </div>
    </template>
  </div>
</template>
