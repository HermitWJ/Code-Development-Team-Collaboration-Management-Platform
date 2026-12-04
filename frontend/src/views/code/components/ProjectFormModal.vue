<script setup>
import { computed, ref } from 'vue'

import GitGraph from '../../../components/GitGraph.vue'
import { codeApi } from '../../../api/code'
import { useToastStore } from '../../../stores/toast'

const props = defineProps({
  teamId: { type: Number, required: true },
  project: { type: Object, default: null },
  canManage: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'saved'])

const toast = useToastStore()

const editingId = ref(props.project?.id || null)
const busy = ref(false)
const formError = ref('')
const inspectBusy = ref(false)
const inspectError = ref('')
const repoBranches = ref([])
const previewBusy = ref(false)
const previewNodes = ref([])
const previewOpen = ref(false)

const emptyForm = () => ({
  name: '',
  slug: '',
  repo_url: '',
  clone_url: '',
  main_branch: 'main',
  local_repo_path: '',
  description: '',
  sync_enabled: false,
})

const form = ref(
  props.project
    ? {
        name: props.project.name,
        slug: props.project.slug,
        repo_url: props.project.repo_url || '',
        clone_url: props.project.clone_url || '',
        main_branch: props.project.main_branch || 'main',
        local_repo_path: props.project.local_repo_path || '',
        description: props.project.description || '',
        sync_enabled: !!props.project.sync_enabled,
      }
    : emptyForm()
)

const title = computed(() => (editingId.value ? '编辑项目' : '新建项目'))

async function inspectRepo() {
  if (!form.value.repo_url.trim()) {
    inspectError.value = '请先填写仓库地址'
    return
  }
  inspectBusy.value = true
  inspectError.value = ''
  repoBranches.value = []
  previewNodes.value = []
  previewOpen.value = false
  try {
    const result = await codeApi.inspectRepo(props.teamId, {
      repo_url: form.value.repo_url.trim(),
    })
    repoBranches.value = result.branches || []
    toast.notify(`仓库可达，远端分支 ${repoBranches.value.length} 个`)
  } catch (err) {
    inspectError.value = err.message
  } finally {
    inspectBusy.value = false
  }
}

async function previewTree() {
  if (!form.value.repo_url.trim()) {
    inspectError.value = '请先填写仓库地址'
    return
  }
  previewBusy.value = true
  inspectError.value = ''
  try {
    const result = await codeApi.previewRepo(props.teamId, {
      repo_url: form.value.repo_url.trim(),
      branch: form.value.main_branch || 'main',
    })
    previewNodes.value = result.nodes || []
    previewOpen.value = true
  } catch (err) {
    inspectError.value = err.message
  } finally {
    previewBusy.value = false
  }
}

function pickBranch(name) {
  form.value.main_branch = name
  previewOpen.value = false
}

async function submit() {
  if (!form.value.name.trim() || (!editingId.value && !form.value.slug.trim())) {
    formError.value = '请填写项目名与项目标识'
    return
  }
  busy.value = true
  formError.value = ''
  try {
    const payload = {
      ...form.value,
      name: form.value.name.trim(),
      repo_url: form.value.repo_url.trim(),
      clone_url: form.value.clone_url.trim(),
      main_branch: form.value.main_branch.trim() || 'main',
      local_repo_path: form.value.local_repo_path.trim(),
    }
    if (editingId.value) {
      delete payload.slug
      await codeApi.updateProject(props.teamId, editingId.value, payload)
      toast.notify('项目已保存')
    } else {
      await codeApi.createProject(props.teamId, payload)
      toast.notify('项目已创建')
    }
    emit('saved')
    emit('close')
  } catch (err) {
    formError.value = err.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Transition name="panel" appear>
    <div class="overlay overlay--modal" @click.self="emit('close')">
      <div class="modal project-modal">
        <div class="modal__head">
          <div>
            <div class="u-label">{{ editingId ? '编辑项目' : '新建项目' }}</div>
            <div class="modal__title">{{ title }}</div>
          </div>
          <button class="btn btn--quiet btn--sm" @click="emit('close')">关闭 ×</button>
        </div>

        <p class="u-muted modal__lead">
          项目绑定自己的代码仓库与基线分支；全站数据按当前项目隔离。
        </p>

        <div class="field">
          <label class="field__label">项目名 <em>*</em></label>
          <input v-model="form.name" class="underline-input" placeholder="例如：星河前端" />
        </div>
        <div class="field">
          <label class="field__label">项目标识 <em>*</em></label>
          <input
            v-model="form.slug"
            class="underline-input u-mono"
            placeholder="STAR-WEB"
            maxlength="32"
            :disabled="!!editingId"
          />
          <div class="field__hint">创建后不可修改；字母、数字、点、下划线与短横线</div>
        </div>
        <div class="field">
          <label class="field__label">代码仓库地址</label>
          <input
            v-model="form.repo_url"
            class="underline-input u-mono"
            placeholder="https://github.com/org/repo.git"
          />
          <div class="field__hint">填完可以先「检查仓库」，确认能连通并看到远端分支</div>
          <div class="inspect-actions">
            <button class="btn btn--sm" :disabled="inspectBusy" @click="inspectRepo">
              {{ inspectBusy ? '检查中…' : '检查仓库' }}
            </button>
            <button class="btn btn--sm" :disabled="previewBusy" @click="previewTree">
              {{ previewBusy ? '读取中…' : '预览提交树' }}
            </button>
          </div>
          <div v-if="inspectError" class="field__error">{{ inspectError }}</div>
          <div v-if="repoBranches.length" class="branch-picker">
            <span class="u-label">远端分支</span>
            <button
              v-for="item in repoBranches"
              :key="item.name"
              class="btn btn--quiet btn--sm u-mono"
              @click="pickBranch(item.name)"
            >
              {{ item.name }}
            </button>
          </div>
        </div>
        <div v-if="previewOpen" class="preview-box">
          <div class="u-label">预览：{{ form.main_branch }} 最近提交</div>
          <GitGraph :nodes="previewNodes" />
        </div>
        <div class="field">
          <label class="field__label">基线分支</label>
          <input v-model="form.main_branch" class="underline-input u-mono" placeholder="main" />
          <div class="field__hint">开发分支以它为对照计算迁出点与「待合入」提交</div>
        </div>
        <div class="field">
          <label class="field__label">克隆地址（可选）</label>
          <input
            v-model="form.clone_url"
            class="underline-input u-mono"
            placeholder="git@github.com:org/repo.git"
          />
          <div class="field__hint">私有仓库填带只读 Deploy Key 的 SSH 地址；只读，不写回</div>
        </div>
        <div class="field">
          <label class="field__label">本地仓库路径（可选）</label>
          <input
            v-model="form.local_repo_path"
            class="underline-input u-mono"
            placeholder="D:/repos/star-web"
          />
          <div class="field__hint">配置后可在需求单详情按基线..开发分支 同步真实 commit</div>
        </div>
        <div class="field">
          <label class="u-label field__label-inline">
            <input v-model="form.sync_enabled" type="checkbox" />
            参与定时同步校准
          </label>
          <div class="field__hint">开启后，worker 会定期比对远端分支 head，把漏掉的事件补齐</div>
        </div>
        <div class="field">
          <label class="field__label">说明</label>
          <input v-model="form.description" class="underline-input" placeholder="项目用途" />
        </div>
        <div v-if="formError" class="field__error">{{ formError }}</div>

        <div class="modal__actions">
          <button class="btn btn--quiet btn--sm" @click="emit('close')">取消</button>
          <button
            v-if="canManage"
            class="btn btn--primary btn--sm"
            :disabled="busy"
            @click="submit"
          >
            {{ busy ? '保存中…' : editingId ? '保存修改' : '＋ 创建项目' }}
          </button>
          <span v-else class="field__hint">只有创建者或管理员可以维护项目</span>
        </div>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.project-modal { width: min(620px, 100%); }
.modal__lead { margin-bottom: var(--space-6); }
.field { margin-bottom: var(--space-6); }
.field__label { display: block; font-size: var(--fs-label); color: var(--ink-2); margin-bottom: var(--space-2); }
.field__label em { color: var(--signal-error); font-style: normal; }
.field__label-inline { display: flex; align-items: center; gap: var(--space-2); }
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
.inspect-actions { display: flex; gap: var(--space-2); margin-top: var(--space-3); }
.branch-picker {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: var(--space-3);
  align-items: center;
}
.preview-box { margin-bottom: var(--space-4); }
.preview-box .u-label { display: block; margin-bottom: var(--space-2); }
.modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  padding-top: var(--space-6);
  border-top: 1px solid var(--line-base);
}
</style>
