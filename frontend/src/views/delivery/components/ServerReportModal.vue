<script setup>
import { computed, ref } from 'vue'

import { deliveryApi } from '../../../api/delivery'
import { useToastStore } from '../../../stores/toast'

const props = defineProps({
  teamId: { type: Number, required: true },
  server: { type: Object, required: true },
  mode: { type: String, default: 'test' },
  result: { type: Object, required: true },
  installHints: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['close', 'updated'])

const toast = useToastStore()
const report = ref(props.result)
const busy = ref(false)

const title = computed(() => {
  if (props.mode === 'upload') return '部署脚本下发结果'
  if (props.mode === 'bootstrap') return '环境初始化报告'
  return '连接测试报告'
})

const checks = computed(() => report.value.checks || [])
const missing = computed(() => checks.value.filter((row) => row.status === 'missing'))
const facts = computed(() => report.value.facts || {})
const installed = computed(() => report.value.installed || [])
const files = computed(() => report.value.files || [])

const familyHints = computed(
  () => props.installHints?.[report.value.family] || {}
)

async function installMissing() {
  busy.value = true
  try {
    const data = await deliveryApi.bootstrapServer(props.teamId, props.server.id, {
      install: true,
    })
    report.value = data
    toast.notify('已尝试安装缺失依赖')
    emit('updated', data)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="overlay overlay--modal" @click.self="emit('close')">
    <div class="modal report-modal" role="dialog" aria-modal="true">
      <div class="modal__head">
        <div>
          <div class="u-label">{{ server.name }} · {{ server.host }}</div>
          <h2 class="modal__title">{{ title }}</h2>
        </div>
        <button class="btn btn--sm btn--quiet" aria-label="关闭" @click="emit('close')">✕</button>
      </div>

      <div class="report-banner" :data-ok="report.ok !== false">
        <span class="report-banner__dot"></span>
        <span v-if="mode === 'upload'">
          已写入 {{ files.length }} 个文件到 <code class="u-mono">{{ report.root }}</code>
        </span>
        <span v-else-if="report.ok !== false">环境检查通过，可以开始配置流水线</span>
        <span v-else>还有 {{ missing.length }} 项依赖缺失，按下方命令补齐即可</span>
      </div>

      <div v-if="report.fingerprint" class="report-fingerprint">
        <span class="u-label">主机指纹</span>
        <span class="u-mono">{{ report.fingerprint }}</span>
        <span class="u-label">（已固定，换机请清空指纹后重连）</span>
      </div>

      <template v-if="mode === 'upload'">
        <ol class="file-list">
          <li v-for="file in files" :key="file" class="u-mono">{{ file }}</li>
        </ol>
        <div class="report-hint">
          在流水线阶段里使用 <code class="u-mono">bash {{ report.script }} backend --branch {branch}</code>
          即可调用服务器上的部署引擎。
        </div>
      </template>

      <template v-else>
        <div class="fact-grid">
          <div>
            <span class="u-label">系统</span>
            <span class="fact-grid__value">{{ facts.OS_NAME || '—' }}</span>
          </div>
          <div>
            <span class="u-label">内核 / 架构</span>
            <span class="fact-grid__value u-mono">{{ facts.KERNEL || '—' }} · {{ facts.ARCH || '—' }}</span>
          </div>
          <div>
            <span class="u-label">包管理器</span>
            <span class="fact-grid__value u-mono">{{ facts.PM || '—' }}</span>
          </div>
          <div>
            <span class="u-label">磁盘</span>
            <span class="fact-grid__value u-mono">{{ facts.DISK || '—' }}</span>
          </div>
          <div>
            <span class="u-label">云厂商标识</span>
            <span class="fact-grid__value u-mono">{{ facts.VENDOR || facts.DMI || '—' }}</span>
          </div>
          <div>
            <span class="u-label">登录用户</span>
            <span class="fact-grid__value u-mono">{{ facts.WHOAMI || '—' }}</span>
          </div>
        </div>

        <ul class="check-list">
          <li v-for="item in checks" :key="item.key" class="check" :data-status="item.status">
            <span class="check__dot"></span>
            <span class="check__label">{{ item.label }}</span>
            <span class="check__value u-mono">{{ item.value || '—' }}</span>
            <span class="check__hint">{{ item.hint }}</span>
          </li>
        </ul>

        <div v-if="missing.length" class="install-block">
          <div class="install-block__head">
            <span>缺失依赖的安装命令（{{ facts.PM || '按发行版' }}）</span>
            <button
              v-if="server.ssh_user === 'root' || facts.SUDO === 'yes'"
              class="btn btn--sm"
              :disabled="busy"
              @click="installMissing"
            >
              {{ busy ? '安装中…' : '尝试自动安装' }}
            </button>
          </div>
          <pre class="install-block__code u-mono"><template v-for="item in missing" :key="item.key">{{ familyHints[item.key === 'python3' ? 'python3' : item.key] || '按发行版文档安装 ' + item.label }}
</template></pre>
          <div class="install-block__hint">
            自动安装只处理 git / python3 / nginx；Node.js 建议按官方源安装 20.x。
          </div>
        </div>

        <div v-if="installed.length" class="installed">
          <div class="u-label">本次自动安装</div>
          <div v-for="item in installed" :key="item.item" class="installed__row">
            <span class="u-mono">{{ item.item }}</span>
            <span :data-status="item.status">{{ item.status === 'ok' ? '成功' : '失败' }}</span>
            <span class="u-mono installed__cmd">{{ item.command }}</span>
          </div>
        </div>
      </template>

      <div class="report-actions">
        <button class="btn" @click="emit('close')">关闭</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.report-modal { width: min(820px, 100%); max-height: 90vh; }
.report-banner {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-3) var(--space-4);
  margin-bottom: var(--space-4);
  border: 1px solid color-mix(in srgb, var(--accent) 42%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--accent) 8%, transparent);
  color: var(--accent-strong);
  font-size: var(--fs-body);
}
.report-banner[data-ok="false"] {
  border-color: color-mix(in srgb, var(--signal-warn) 46%, transparent);
  background: color-mix(in srgb, var(--signal-warn) 9%, transparent);
  color: var(--signal-warn);
}
.report-banner__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 9px -1px currentColor;
}
.report-fingerprint {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: var(--space-2);
  margin-bottom: var(--space-4);
  font-size: 11px;
  color: var(--ink-3);
  overflow-wrap: anywhere;
}
.fact-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3) var(--space-4);
  padding: var(--space-4);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  margin-bottom: var(--space-4);
}
.fact-grid > div { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.fact-grid__value { font-size: var(--fs-label); color: var(--ink-2); overflow-wrap: anywhere; }
.check-list { display: flex; flex-direction: column; margin-bottom: var(--space-4); }
.check {
  display: grid;
  grid-template-columns: 10px 120px minmax(120px, 1fr) minmax(0, 1.2fr);
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) 0;
  border-bottom: 1px dashed var(--line-hair);
  font-size: var(--fs-label);
}
.check:last-child { border-bottom: 0; }
.check__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--accent);
}
.check[data-status="warn"] .check__dot { background: var(--signal-warn); }
.check[data-status="missing"] .check__dot { background: var(--signal-error); }
.check__label { color: var(--ink); }
.check__value { color: var(--ink-2); overflow-wrap: anywhere; }
.check__hint { color: var(--ink-3); }
.install-block {
  padding: var(--space-3);
  border: 1px dashed var(--line-base);
  border-radius: var(--radius-md);
  margin-bottom: var(--space-4);
}
.install-block__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-3);
  margin-bottom: var(--space-2);
  font-size: var(--fs-label);
  color: var(--ink-2);
}
.install-block__code {
  padding: var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--bg-void);
  color: var(--accent-blue);
  font-size: 11px;
  line-height: 19px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.install-block__hint { margin-top: var(--space-2); font-size: 11px; color: var(--ink-3); }
.installed { display: flex; flex-direction: column; gap: var(--space-2); }
.installed__row {
  display: grid;
  grid-template-columns: 80px 60px 1fr;
  gap: var(--space-2);
  font-size: 11px;
  color: var(--ink-2);
}
.installed__row [data-status="ok"] { color: var(--accent); }
.installed__row [data-status="failed"] { color: var(--signal-error); }
.installed__cmd { color: var(--ink-3); overflow-wrap: anywhere; }
.file-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--space-3);
  border-radius: var(--radius-md);
  background: var(--bg-void);
  font-size: 11px;
  color: var(--accent-blue);
  overflow-wrap: anywhere;
}
.report-hint {
  margin-top: var(--space-3);
  font-size: var(--fs-label);
  color: var(--ink-3);
  line-height: 20px;
}
.report-hint code { color: var(--accent); }
.report-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--space-4);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
@media (max-width: 760px) {
  .fact-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .check { grid-template-columns: 10px 100px 1fr; }
  .check__hint { display: none; }
}
</style>
