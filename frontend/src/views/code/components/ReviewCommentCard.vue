<script setup>
import { computed, ref } from 'vue'

import { reviewApi } from '../../../api/review'
import { SEVERITY_LABELS, formatTime } from '../../../config/constants'
import { useToastStore } from '../../../stores/toast'

const props = defineProps({
  comment: { type: Object, required: true },
  teamId: { type: Number, default: 0 },
  changeSetId: { type: Number, default: 0 },
})
const emit = defineEmits(['changed'])

const toast = useToastStore()
const replyBody = ref('')
const replyBusy = ref(false)
const resolveBusy = ref(false)

const replies = computed(() => props.comment.replies || [])
const initial = computed(() => {
  const name = props.comment.author?.display_name || 'AI'
  return name.slice(0, 1).toUpperCase()
})

async function submitReply() {
  const body = replyBody.value.trim()
  if (!body || replyBusy.value) return
  replyBusy.value = true
  try {
    await reviewApi.addComment(props.teamId, props.changeSetId, {
      parent_id: props.comment.id,
      body,
    })
    replyBody.value = ''
    emit('changed')
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    replyBusy.value = false
  }
}

async function toggleResolved() {
  if (resolveBusy.value) return
  resolveBusy.value = true
  try {
    await reviewApi.updateComment(
      props.teamId,
      props.changeSetId,
      props.comment.id,
      { resolved: !props.comment.resolved }
    )
    emit('changed')
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    resolveBusy.value = false
  }
}
</script>

<template>
  <article class="rc" :class="{ 'is-resolved': comment.resolved }">
    <header class="rc__head">
      <span class="rc__avatar">{{ initial }}</span>
      <div class="rc__who">
        <span class="rc__name">{{ comment.author?.display_name || 'AI' }}</span>
        <span class="rc__role u-label">评审参与者</span>
      </div>
      <span class="rc__sev" :data-sev="comment.severity">
        {{ SEVERITY_LABELS[comment.severity] || comment.severity }}
      </span>
      <span
        v-if="comment.is_ai && comment.confidence"
        class="rc__conf"
        :data-conf="comment.confidence"
      >
        {{ comment.confidence === 'certain' ? '确定' : '已核实' }}
      </span>
      <span class="rc__time u-mono">{{ formatTime(comment.created_at) }}</span>
    </header>

    <div class="rc__loc u-mono">
      Comment on line R{{ comment.line_no }} · {{ comment.file_path }}
      <span v-if="comment.resolved" class="rc__resolved">已解决</span>
    </div>

    <div class="rc__body">{{ comment.body }}</div>

    <div v-if="replies.length" class="rc__replies">
      <div v-for="reply in replies" :key="reply.id" class="rc__reply">
        <span class="rc__reply-avatar">{{ (reply.author?.display_name || 'AI').slice(0, 1) }}</span>
        <div>
          <div class="rc__reply-head">
            <span class="rc__name">{{ reply.author?.display_name || 'AI' }}</span>
            <span class="u-mono rc__time">{{ formatTime(reply.created_at) }}</span>
          </div>
          <div class="rc__reply-body">{{ reply.body }}</div>
        </div>
      </div>
    </div>

    <div v-if="!comment.resolved" class="rc__reply-form">
      <textarea
        v-model="replyBody"
        class="rc__reply-input"
        rows="2"
        placeholder="Write a reply…"
        @keydown.meta.enter="submitReply"
        @keydown.ctrl.enter="submitReply"
      ></textarea>
      <button
        class="btn btn--sm"
        :disabled="replyBusy || !replyBody.trim()"
        @click="submitReply"
      >
        {{ replyBusy ? '发送中…' : '回复' }}
      </button>
    </div>

    <footer class="rc__foot">
      <button
        class="btn btn--sm"
        :disabled="resolveBusy"
        @click="toggleResolved"
      >
        {{ comment.resolved ? '重新打开' : '标记已解决' }}
      </button>
      <span class="u-label">未解决的意见会阻断验收</span>
    </footer>
  </article>
</template>

<style scoped>
.rc {
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--card-fill);
  box-shadow: var(--shadow-1);
  overflow: hidden;
  margin: var(--space-3) 0;
  font-family: var(--font-ui);
  line-height: normal;
}
.rc__loc { font-family: var(--font-mono); }
.rc.is-resolved { opacity: 0.6; }
.rc__head {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--line-hair);
  background: var(--bg-sunken);
}
.rc__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  flex: 0 0 26px;
  border-radius: 50%;
  background: var(--accent-fill);
  color: var(--accent-ink);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 600;
}
.rc__who { display: flex; align-items: baseline; gap: var(--space-2); }
.rc__name { font-weight: 600; font-size: var(--fs-label); }
.rc__role { font-size: 10px; }
.rc__sev {
  margin-left: auto;
  padding: 1px 6px;
  border: 1px solid var(--line-base);
  border-radius: var(--radius-pill);
  padding: 1px 8px;
  font-family: var(--font-mono);
  font-size: 10px;
  white-space: nowrap;
}
.rc__sev[data-sev="p0"] { color: var(--signal-error); border-color: var(--signal-error); }
.rc__sev[data-sev="p1"] { color: var(--status-pending-accept); border-color: var(--status-pending-accept); }
.rc__sev[data-sev="p2"] { color: var(--ink-2); }
.rc__conf { font-size: 10px; padding: 0 4px; border: 1px dashed var(--line-hair); color: var(--ink-3); }
.rc__conf[data-conf='certain'] { border-style: solid; color: var(--ink-2); }
.rc__time { font-size: 10px; color: var(--ink-3); }
.rc__loc {
  padding: var(--space-2) var(--space-4) 0;
  font-size: 10px;
  color: var(--accent);
}
.rc__resolved {
  margin-left: var(--space-2);
  color: var(--status-released);
}
.rc__body {
  padding: var(--space-2) var(--space-4);
  font-size: var(--fs-body);
  line-height: 1.7;
  color: var(--ink);
  white-space: pre-wrap;
}
.rc__replies {
  margin: 0 var(--space-4);
  border-left: 2px solid var(--line-base);
}
.rc__reply {
  display: flex;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--line-hair);
}
.rc__reply-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  flex: 0 0 20px;
  border-radius: 50%;
  background: var(--bg-sunken);
  border: 1px solid var(--line-base);
  font-size: 10px;
  font-family: var(--font-mono);
}
.rc__reply-head { display: flex; align-items: center; gap: var(--space-2); }
.rc__reply-body { margin-top: 2px; font-size: var(--fs-label); line-height: 1.6; color: var(--ink-2); white-space: pre-wrap; }
.rc__reply-form {
  display: flex;
  gap: var(--space-2);
  padding: var(--space-3) var(--space-4);
  border-top: 1px solid var(--line-hair);
}
.rc__reply-input {
  flex: 1 1 auto;
  padding: var(--space-2);
  border: 1px solid var(--line-base);
  background: var(--bg-sunken);
  color: var(--ink);
  font-family: var(--font-ui);
  font-size: var(--fs-label);
  resize: vertical;
}
.rc__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-2) var(--space-4);
  border-top: 1px solid var(--line-hair);
}
</style>
