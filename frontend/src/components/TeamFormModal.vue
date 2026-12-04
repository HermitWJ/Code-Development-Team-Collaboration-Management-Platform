<script setup>
import { computed, ref } from 'vue'

import { teamApi } from '../api/team'
import { useToastStore } from '../stores/toast'

const props = defineProps({
  teamId: { type: Number, default: 0 },
  team: { type: Object, default: null },
})
const emit = defineEmits(['close', 'created', 'saved'])

const toast = useToastStore()
const busy = ref(false)
const error = ref('')

const editing = computed(() => !!props.team)
const form = ref({
  name: props.team?.name || '',
  slug: props.team?.slug || '',
  git_repo_url: props.team?.git_repo_url || '',
})

async function submit() {
  error.value = ''
  if (!form.value.name.trim() || (!editing.value && !form.value.slug.trim())) {
    error.value = '请填写团队名与单号前缀'
    return
  }
  busy.value = true
  try {
    if (editing.value) {
      await teamApi.update(props.teamId, {
        name: form.value.name.trim(),
        git_repo_url: form.value.git_repo_url.trim(),
      })
      toast.notify('团队设置已保存')
      emit('saved')
    } else {
      const created = await teamApi.create({
        name: form.value.name.trim(),
        slug: form.value.slug.trim().toUpperCase(),
        git_repo_url: form.value.git_repo_url.trim(),
      })
      toast.notify(`已创建团队 ${created.name}`)
      emit('created', created)
    }
    emit('close')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Transition name="panel" appear>
    <div class="overlay overlay--modal" @click.self="emit('close')">
      <div class="modal team-modal">
        <div class="modal__head">
          <div>
            <div class="u-label">{{ editing ? '编辑团队' : '新建团队' }}</div>
            <div class="modal__title">{{ editing ? props.team.name : '建一支协作团队' }}</div>
          </div>
          <button class="btn btn--quiet btn--sm" @click="emit('close')">关闭 ×</button>
        </div>

        <p class="u-muted modal__lead">
          {{ editing
            ? '团队名可随时修改；单号前缀创建后不可变更。'
            : '前缀用于需求单编号（如 STAR-1024）；创建者自动成为团队 owner。' }}
        </p>

        <div class="field">
          <label class="field__label">团队名 <em>*</em></label>
          <input v-model="form.name" class="underline-input" placeholder="例如：星河交付组" />
        </div>

        <div class="field">
          <label class="field__label">单号前缀 <em>*</em></label>
          <input
            v-model="form.slug"
            class="underline-input u-mono"
            placeholder="STAR"
            maxlength="16"
            :disabled="editing"
          />
          <div class="field__hint">
            {{ editing ? '前缀创建后不可修改' : '大写字母；后续需求单按此前缀发号' }}
          </div>
        </div>

        <div class="field">
          <label class="field__label">Git 仓库地址（可选）</label>
          <input
            v-model="form.git_repo_url"
            class="underline-input u-mono"
            placeholder="https://github.com/org/repo.git"
          />
          <div class="field__hint">团队的默认仓库；具体仓库与基线分支在「项目管理」里按项目维护</div>
        </div>

        <div v-if="error" class="field__error">{{ error }}</div>

        <div class="modal__actions">
          <button class="btn btn--quiet btn--sm" @click="emit('close')">取消</button>
          <button class="btn btn--primary btn--sm" :disabled="busy" @click="submit">
            {{ busy ? '保存中…' : editing ? '保存修改' : '＋ 创建团队' }}
          </button>
        </div>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.team-modal { width: min(520px, 100%); }
.modal__lead { margin-bottom: var(--space-6); }
.field { margin-bottom: var(--space-6); }
.field__label { display: block; font-size: var(--fs-label); color: var(--ink-2); margin-bottom: var(--space-2); }
.field__label em { color: var(--signal-error); font-style: normal; }
.field__hint { margin-top: var(--space-2); font-size: var(--fs-label); color: var(--ink-3); }
.field__error { margin-top: var(--space-2); color: var(--signal-error); font-size: var(--fs-label); }
.underline-input {
  width: 100%;
  padding: var(--space-2) 0;
  border: 0;
  border-bottom: 1px solid var(--line-base);
  background: transparent;
  color: var(--ink);
  font-size: var(--fs-body);
}
.underline-input:focus { outline: none; border-bottom-color: var(--accent); }
.modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  padding-top: var(--space-6);
  border-top: 1px solid var(--line-base);
}
</style>
