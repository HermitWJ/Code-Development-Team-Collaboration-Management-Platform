<script setup>
import { computed, ref } from 'vue'

import { deliveryApi } from '../../../api/delivery'
import { describeDetail } from '../../../api/http'
import { useToastStore } from '../../../stores/toast'

const FIELD_LABELS = {
  name: '名称',
  region: '地域',
  host: '服务器地址',
  ssh_port: 'SSH 端口',
  ssh_user: '登录用户',
  auth_type: '登录方式',
  credential: '私钥 / 密码',
  work_root: '代码工作根目录',
  web_root: '前端产物目录',
  deploy_dir: '部署脚本目录',
  repo_url: '默认代码仓库',
  repo_branch: '仓库默认分支',
  service_name: '服务名',
  python_bin: 'Python 路径',
  os_family: '系统类型',
  notes: '备注',
}

/** 校验失败时按字段翻成人话，而不是只显示「请求参数不合法」。 */
function explainError(err) {
  const detail = err?.detail
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const lines = Object.entries(detail)
      .map(([field, value]) => {
        const text = describeDetail(value)
        if (!text) return ''
        return FIELD_LABELS[field] ? `${FIELD_LABELS[field]}：${text}` : text
      })
      .filter(Boolean)
    if (lines.length) return lines.join('；')
  }
  return err?.message || '保存失败'
}

const props = defineProps({
  teamId: { type: Number, required: true },
  server: { type: Object, default: null },
  providers: { type: Array, default: () => [] },
  osFamilies: { type: Array, default: () => [] },
})
const emit = defineEmits(['close', 'saved'])

const toast = useToastStore()
const editing = computed(() => !!props.server?.id)
const busy = ref(false)
const error = ref('')
const clearCredential = ref(false)

const form = ref({
  name: props.server?.name || '',
  provider: props.server?.provider || 'tencent',
  region: props.server?.region || '',
  host: props.server?.host || '',
  ssh_port: props.server?.ssh_port || 22,
  ssh_user: props.server?.ssh_user || 'root',
  auth_type: props.server?.auth_type || 'key',
  credential: '',
  os_family: props.server?.os_family || 'auto',
  work_root: props.server?.work_root || '/www/wwwroot/collab',
  web_root: props.server?.web_root || '/www/wwwroot/collab-web',
  deploy_dir: props.server?.deploy_dir || '/www/wwwroot/deploy',
  repo_url: props.server?.repo_url || '',
  repo_branch: props.server?.repo_branch || 'main',
  service_name: props.server?.service_name || 'collab-web',
  python_bin: props.server?.python_bin || '.venv/bin/python',
  notes: props.server?.notes || '',
})

const currentProvider = computed(
  () => props.providers.find((row) => row.key === form.value.provider) || null
)

function pickProvider(key) {
  form.value.provider = key
  const provider = props.providers.find((row) => row.key === key)
  if (provider && !editing.value) {
    form.value.ssh_user = provider.default_user
  }
}

function switchAuth(type) {
  form.value.auth_type = type
  form.value.credential = ''
  clearCredential.value = false
}

async function submit() {
  if (!form.value.name.trim() || !form.value.host.trim()) {
    error.value = '请填写服务器名称与地址'
    return
  }
  if (!editing.value && !form.value.credential.trim()) {
    error.value = form.value.auth_type === 'key' ? '请粘贴 SSH 私钥' : '请填写登录密码'
    return
  }
  busy.value = true
  error.value = ''
  const payload = {
    name: form.value.name.trim(),
    provider: form.value.provider,
    region: form.value.region.trim(),
    host: form.value.host.trim(),
    ssh_port: Number(form.value.ssh_port) || 22,
    ssh_user: form.value.ssh_user.trim(),
    auth_type: form.value.auth_type,
    os_family: form.value.os_family,
    work_root: form.value.work_root.trim(),
    web_root: form.value.web_root.trim(),
    deploy_dir: form.value.deploy_dir.trim(),
    repo_url: form.value.repo_url.trim(),
    repo_branch: form.value.repo_branch.trim() || 'main',
    service_name: form.value.service_name.trim(),
    python_bin: form.value.python_bin.trim(),
    notes: form.value.notes.trim(),
  }
  if (form.value.credential.trim()) payload.credential = form.value.credential
  if (clearCredential.value) payload.clear_credential = true
  try {
    const saved = editing.value
      ? await deliveryApi.updateServer(props.teamId, props.server.id, payload)
      : await deliveryApi.createServer(props.teamId, payload)
    toast.notify(editing.value ? '服务器已更新' : '服务器已添加')
    emit('saved', saved)
  } catch (err) {
    error.value = explainError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="overlay overlay--modal" @click.self="emit('close')">
    <div class="modal server-modal" role="dialog" aria-modal="true">
      <div class="modal__head">
        <div>
          <div class="u-label">{{ editing ? '编辑服务器' : '添加服务器' }}</div>
          <h2 class="modal__title">{{ form.name || '未命名服务器' }}</h2>
        </div>
        <button class="btn btn--sm btn--quiet" aria-label="关闭" @click="emit('close')">✕</button>
      </div>

      <section class="server-section">
        <div class="server-section__head">
          <span class="server-section__num u-mono">01</span>
          <span class="server-section__title">选择云厂商</span>
        </div>
        <div class="provider-grid">
          <button
            v-for="item in providers"
            :key="item.key"
            class="provider"
            :data-active="form.provider === item.key"
            @click="pickProvider(item.key)"
          >
            <span class="provider__short">{{ item.short }}</span>
            <span class="provider__name">{{ item.name }}</span>
            <span class="provider__user u-mono">{{ item.default_user }}</span>
          </button>
        </div>
        <div v-if="currentProvider" class="provider-tips">
          <div class="provider-tips__head">
            <span>{{ currentProvider.name }} 接入提示</span>
            <span class="u-mono">{{ currentProvider.region_placeholder }}</span>
          </div>
          <ul>
            <li v-for="tip in currentProvider.tips" :key="tip">{{ tip }}</li>
          </ul>
          <div class="provider-tips__tags">
            <span v-for="os in currentProvider.os_hints" :key="os" class="tag">{{ os }}</span>
          </div>
        </div>
      </section>

      <section class="server-section">
        <div class="server-section__head">
          <span class="server-section__num u-mono">02</span>
          <span class="server-section__title">连接信息</span>
        </div>
        <div class="form-grid">
          <label class="field">
            <span class="field__label">名称</span>
            <input v-model="form.name" class="field__control" maxlength="64" placeholder="如：腾讯云 · 广州 · 生产" />
          </label>
          <label class="field">
            <span class="field__label">地域 <em>可选</em></span>
            <input v-model="form.region" class="field__control u-mono" :placeholder="currentProvider?.region_placeholder || 'ap-guangzhou'" />
          </label>
          <label class="field form-grid__full">
            <span class="field__label">服务器地址</span>
            <input v-model="form.host" class="field__control u-mono" placeholder="公网 IP 或域名（不带 https://）" />
          </label>
          <label class="field">
            <span class="field__label">SSH 端口</span>
            <input v-model.number="form.ssh_port" type="number" min="1" max="65535" class="field__control u-mono" />
          </label>
          <label class="field">
            <span class="field__label">登录用户</span>
            <input v-model="form.ssh_user" class="field__control u-mono" placeholder="root / ubuntu / ec2-user" />
            <span class="field__hint">以云控制台显示的登录名为准</span>
          </label>
        </div>

        <div class="auth-tabs">
          <button class="auth-tab" :data-active="form.auth_type === 'key'" @click="switchAuth('key')">
            SSH 私钥
          </button>
          <button class="auth-tab" :data-active="form.auth_type === 'password'" @click="switchAuth('password')">
            密码
          </button>
          <span v-if="editing && server?.has_credential" class="auth-tabs__hint">
            已配置（{{ server.credential_hint || '掩码' }}），留空表示不修改
          </span>
        </div>

        <label v-if="form.auth_type === 'key'" class="field">
          <span class="field__label">私钥内容</span>
          <textarea
            v-model="form.credential"
            class="field__control server-key u-mono"
            rows="6"
            :placeholder="editing && server?.has_credential ? '留空则不修改；粘贴新私钥可替换' : '粘贴私钥全文（-----BEGIN ... PRIVATE KEY----- 开头）；.pub 公钥不能登录'"
          ></textarea>
          <span class="field__hint">
            要的是私钥不是公钥：云控制台的密钥对里只显示公钥，私钥是创建时下载的 .pem，
            或在你本机 ~/.ssh 下；私钥不能带口令，加密后落库且不回显原文
          </span>
        </label>
        <label v-else class="field">
          <span class="field__label">登录密码</span>
          <input
            v-model="form.credential"
            type="password"
            class="field__control server-key"
            :placeholder="editing && server?.has_credential ? '留空则不修改' : '服务器登录密码'"
            autocomplete="new-password"
          />
        </label>

        <label v-if="editing && server?.has_credential" class="switch switch--danger">
          <input v-model="clearCredential" type="checkbox" />
          <span>清除已保存的凭据（清除后无法连接）</span>
        </label>
      </section>

      <section class="server-section">
        <div class="server-section__head">
          <span class="server-section__num u-mono">03</span>
          <span class="server-section__title">服务器目录</span>
        </div>
        <div class="form-grid">
          <label class="field">
            <span class="field__label">代码工作根目录</span>
            <input v-model="form.work_root" class="field__control u-mono" />
          </label>
          <label class="field">
            <span class="field__label">前端产物目录</span>
            <input v-model="form.web_root" class="field__control u-mono" />
          </label>
          <label class="field form-grid__full">
            <span class="field__label">默认代码仓库 <em>可选</em></span>
            <input
              v-model="form.repo_url"
              class="field__control u-mono"
              placeholder="https://github.com/org/repo.git"
            />
            <span class="field__hint">
              初始化脚本会把仓库 clone 到「代码工作根目录」；流水线在子目录里 fetch/checkout。
              只有一条流水线时可在这里记录，新建流水线会自动带出。
            </span>
          </label>
          <label class="field">
            <span class="field__label">仓库默认分支</span>
            <input v-model="form.repo_branch" class="field__control u-mono" />
          </label>
          <label class="field">
            <span class="field__label">部署脚本目录</span>
            <input v-model="form.deploy_dir" class="field__control u-mono" />
            <span class="field__hint">「下发部署脚本」会写入该目录</span>
          </label>
          <label class="field">
            <span class="field__label">服务名</span>
            <input v-model="form.service_name" class="field__control u-mono" />
          </label>
          <label class="field">
            <span class="field__label">Python 路径</span>
            <input v-model="form.python_bin" class="field__control u-mono" />
          </label>
          <label class="field">
            <span class="field__label">系统类型</span>
            <select v-model="form.os_family" class="field__control">
              <option v-for="item in osFamilies" :key="item.key" :value="item.key">
                {{ item.name }}
              </option>
            </select>
          </label>
          <label class="field form-grid__full">
            <span class="field__label">备注 <em>可选</em></span>
            <input v-model="form.notes" class="field__control" maxlength="120" placeholder="例如：只允许办公网段登录" />
          </label>
        </div>
      </section>

      <p v-if="error" class="server-modal__error">{{ error }}</p>

      <div class="server-modal__actions">
        <button class="btn" @click="emit('close')">取消</button>
        <button class="btn btn--primary" :disabled="busy" @click="submit">
          {{ busy ? '保存中…' : editing ? '保存修改' : '添加服务器' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.server-modal { width: min(880px, 100%); max-height: 90vh; }
.server-section { margin-bottom: var(--space-6); }
.server-section__head {
  display: flex;
  align-items: baseline;
  gap: var(--space-3);
  margin-bottom: var(--space-3);
}
.server-section__num { font-size: 11px; color: var(--ink-3); }
.server-section__title { font-size: var(--fs-h2); font-weight: 600; }
.provider-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-2);
}
.provider {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  text-align: left;
  transition: border-color var(--t-hover) var(--ease-standard),
    background-color var(--t-hover) var(--ease-standard);
}
.provider:hover { border-color: var(--line-base); }
.provider[data-active="true"] {
  border-color: color-mix(in srgb, var(--accent) 56%, transparent);
  background: color-mix(in srgb, var(--accent) 9%, transparent);
}
.provider__short { font-size: var(--fs-body); font-weight: 600; color: var(--ink); }
.provider__name { font-size: 10px; color: var(--ink-3); }
.provider__user { font-size: 10px; color: var(--accent-blue); }
.provider-tips {
  margin-top: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-left: 2px solid var(--accent-blue);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  background: color-mix(in srgb, var(--accent-blue) 7%, transparent);
}
.provider-tips__head {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  font-size: var(--fs-label);
  color: var(--ink-2);
  margin-bottom: var(--space-2);
}
.provider-tips ul { display: flex; flex-direction: column; gap: 3px; }
.provider-tips li { font-size: var(--fs-label); color: var(--ink-3); line-height: 19px; }
.provider-tips li::before { content: "· "; color: var(--accent-blue); }
.provider-tips__tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: var(--space-2); }
.tag {
  padding: 0 6px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-xs);
  font-size: 10px;
  color: var(--ink-3);
}
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
.form-grid__full { grid-column: 1 / -1; }
.auth-tabs {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin: var(--space-4) 0 var(--space-3);
  padding-bottom: var(--space-2);
  border-bottom: 1px dashed var(--line-hair);
}
.auth-tab {
  padding: 3px 12px;
  border: 0;
  border-radius: var(--radius-pill);
  background: transparent;
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.auth-tab[data-active="true"] {
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.auth-tabs__hint { margin-left: auto; font-size: 11px; color: var(--ink-3); }
.server-key { width: 100%; font-size: 12px; line-height: 18px; resize: vertical; }
.switch { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-label); color: var(--ink-2); cursor: pointer; }
.switch input { accent-color: var(--accent); }
.switch--danger { margin-top: var(--space-3); color: var(--signal-error); }
.switch--danger input { accent-color: var(--signal-error); }
.server-modal__error {
  padding: var(--space-2) var(--space-3);
  border-left: 2px solid var(--signal-error);
  color: var(--signal-error);
  font-size: var(--fs-label);
}
.server-modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  margin-top: var(--space-4);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
@media (max-width: 760px) {
  .provider-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .form-grid { grid-template-columns: 1fr; }
}
</style>
