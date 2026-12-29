<script setup>
import { computed, ref } from 'vue'

import { deliveryApi } from '../../../api/delivery'
import { useToastStore } from '../../../stores/toast'
import { copyText } from '../../../utils/clipboard'

const props = defineProps({
  teamId: { type: Number, required: true },
})
const emit = defineEmits(['close', 'done'])

const toast = useToastStore()
const downloading = ref(false)
const skillDownloading = ref(false)

const host = ref('')
const domain = ref('')
const user = ref('collab')
const repo = ref('')
const branch = ref('main')
const pubkey = ref('')
const dbPass = ref('')
const adminUser = ref('admin')

const scpCommand = computed(
  () => `scp collab-install.sh root@${host.value || '<服务器公网 IP>'}:/tmp/`
)
const sshCommand = computed(
  () => `ssh root@${host.value || '<服务器公网 IP>'}`
)
const runCommand = computed(() =>
  [
    'sudo bash /tmp/collab-install.sh',
    repo.value ? `--repo ${repo.value}` : '--repo <你的仓库地址>',
    `--branch ${branch.value || 'main'}`,
    `--domain ${domain.value || host.value || '<域名或公网 IP>'}`,
    `--user ${user.value || 'collab'}`,
    `--ssh-pubkey "${pubkey.value || '<你的公钥>'}"`,
    `--admin-user ${adminUser.value || 'admin'}`,
    dbPass.value ? `--db-password '${dbPass.value}'` : '',
  ]
    .filter(Boolean)
    .join(' ')
)

async function copy(text, label) {
  const ok = await copyText(text)
  toast.notify(ok ? `${label}已复制` : '复制失败，请手动选择', {
    tone: ok ? 'success' : 'error',
  })
}

async function saveBlob(loader, filename, label, flag) {
  flag.value = true
  try {
    const blob = await loader(props.teamId)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
    toast.notify(`${label}已下载`)
  } catch (err) {
    toast.notify(err.message, { tone: 'error' })
  } finally {
    flag.value = false
  }
}

function download() {
  saveBlob(deliveryApi.installScript, 'collab-install.sh', '一键部署脚本', downloading)
}

function downloadSkill() {
  saveBlob(
    deliveryApi.skillPackage,
    'collab-deploy-skill.zip',
    'Skill 包',
    skillDownloading
  )
}

const agentPrompt =
  '用 collab-deploy 把协作平台装到这台机器上，并创建自部署流水线'
</script>

<template>
  <div class="overlay overlay--modal" @click.self="emit('close')">
    <div class="modal guide-modal" role="dialog" aria-modal="true">
      <div class="modal__head">
        <div>
          <div class="u-label">全新服务器 · 一键首次部署</div>
          <h2 class="modal__title">安装平台并接入</h2>
        </div>
        <button class="btn btn--sm btn--quiet" aria-label="关闭" @click="emit('close')">✕</button>
      </div>

      <p class="guide-modal__lead">
        一个脚本完成「初始化 + 首次发布 + 建管理员」：装依赖、建用户/目录、克隆代码、装 venv、
        配 Nginx/systemd、迁移数据库、构建前端、启动服务，最后打印登录账号。
        国内网络默认使用清华 pip 与 npmmirror（自动探测，可用 <code>--mirror</code> 指定）。
      </p>

      <div class="agent-path">
        <div class="agent-path__head">
          <span class="agent-path__badge">推荐</span>
          <strong>服务器上有 CodeBuddy？直接让 Agent 做</strong>
        </div>
        <ol>
          <li>
            下载 Skill 包，执行
            <code class="u-mono">unzip collab-deploy-skill.zip -d ~/.codebuddy/skills/</code>，
            得到 <code class="u-mono">collab-deploy/</code> 目录
            <button class="btn btn--sm" :disabled="skillDownloading" @click="downloadSkill">
              {{ skillDownloading ? '下载中…' : '下载 Skill 包' }}
            </button>
          </li>
          <li>
            在服务器的 CodeBuddy 里说：
            <code class="agent-path__prompt">{{ agentPrompt }}</code>
            <button class="btn btn--sm btn--quiet" @click="copy(agentPrompt, '话术')">复制</button>
          </li>
        </ol>
        <p>
          Agent 会自己检测系统、执行 <code>install.sh --yes</code>、创建管理员与自部署流水线，
          最后把访问地址和初始密码告诉你。下面的手工命令只在没有 Agent 时使用。
        </p>
      </div>

      <div class="manual-divider">或者手工执行</div>

      <div class="prepare">
        <div class="prepare__col">
          <h3>脚本自动完成</h3>
          <ul>
            <li>装 git / python3 / node / nginx / MySQL（可选）</li>
            <li>创建部署用户、目录、venv 与依赖</li>
            <li>clone 仓库、迁移、构建前端、启动服务</li>
            <li>创建管理员与默认团队，打印初始密码</li>
          </ul>
        </div>
        <div class="prepare__col prepare__col--manual">
          <h3>需要你准备（脚本不能代替）</h3>
          <ul>
            <li><strong>安全组放行 22</strong>：腾讯云/阿里云/AWS 等都要在控制台放行，建议只对平台或办公出口 IP 开放</li>
            <li><strong>一对 SSH 密钥</strong>：私钥填平台，公钥给脚本</li>
            <li><strong>仓库读取权限</strong>：私有仓库先配 Deploy Key / Token</li>
            <li><strong>域名 / 数据库口令</strong>：可选，不填也能先用 IP 和本机库</li>
          </ul>
        </div>
      </div>

      <div class="guide-inputs">
        <label class="field">
          <span class="field__label">服务器公网 IP</span>
          <input v-model="host" class="field__control u-mono" placeholder="203.0.113.10" />
        </label>
        <label class="field">
          <span class="field__label">域名 <em>可选</em></span>
          <input v-model="domain" class="field__control u-mono" placeholder="collab.example.com（不填用 IP）" />
        </label>
        <label class="field">
          <span class="field__label">部署用户</span>
          <input v-model="user" class="field__control u-mono" placeholder="collab" />
        </label>
        <label class="field">
          <span class="field__label">管理员账号</span>
          <input v-model="adminUser" class="field__control u-mono" placeholder="admin" />
        </label>
        <label class="field">
          <span class="field__label">代码仓库</span>
          <input v-model="repo" class="field__control u-mono" placeholder="https://github.com/org/repo.git" />
        </label>
        <label class="field">
          <span class="field__label">分支</span>
          <input v-model="branch" class="field__control u-mono" placeholder="main" />
        </label>
        <label class="field">
          <span class="field__label">数据库口令 <em>可选</em></span>
          <input
            v-model="dbPass"
            type="password"
            class="field__control"
            placeholder="不填自动生成"
            autocomplete="new-password"
          />
        </label>
        <label class="field guide-inputs__full">
          <span class="field__label">平台将使用的 SSH 公钥</span>
          <textarea
            v-model="pubkey"
            class="field__control u-mono guide-key"
            rows="3"
            placeholder="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... platform-deploy"
          ></textarea>
          <span class="field__hint">
            私钥留在你手里，后面粘贴到平台；脚本只写公钥到 authorized_keys。
            没有密钥时本地执行
            <code class="u-mono">ssh-keygen -t ed25519 -f collab_deploy</code>，
            把 <code class="u-mono">collab_deploy.pub</code> 贴这里。
          </span>
        </label>
      </div>

      <ol class="guide-steps">
        <li>
          <div class="guide-steps__head">
            <span class="u-mono">01</span>
            <strong>下载并上传脚本</strong>
            <button class="btn btn--sm" :disabled="downloading" @click="download">
              {{ downloading ? '下载中…' : '下载 collab-install.sh' }}
            </button>
          </div>
          <div class="guide-code">
            <code class="u-mono">{{ scpCommand }}</code>
            <button class="btn btn--sm btn--quiet" @click="copy(scpCommand, '上传命令')">复制</button>
          </div>
        </li>
        <li>
          <div class="guide-steps__head">
            <span class="u-mono">02</span>
            <strong>登录服务器</strong>
            <button class="btn btn--sm btn--quiet" @click="copy(sshCommand, '登录命令')">复制</button>
          </div>
          <div class="guide-code">
            <code class="u-mono">{{ sshCommand }}</code>
          </div>
        </li>
        <li>
          <div class="guide-steps__head">
            <span class="u-mono">03</span>
            <strong>执行初始化</strong>
            <button class="btn btn--sm btn--quiet" @click="copy(runCommand, '初始化命令')">复制</button>
          </div>
          <div class="guide-code guide-code--wrap">
            <code class="u-mono">{{ runCommand }}</code>
          </div>
          <div class="guide-steps__hint">
            脚本会自动装 MySQL（本机没有时）、迁移数据库、构建前端、启动服务，并创建管理员。
            首次执行建议先加 <code>--dry-run</code> 看计划。
          </div>
        </li>
        <li>
          <div class="guide-steps__head">
            <span class="u-mono">04</span>
            <strong>完成后直接登录</strong>
          </div>
          <div class="guide-steps__hint">
            脚本最后会打印访问地址与管理员初始密码（只显示一次）。登录后到「服务器配置」可把本机加为服务器，
            或直接建「执行服务器留空」的本机流水线做发布实验。
          </div>
        </li>
      </ol>

      <div class="guide-modal__actions">
        <button class="btn" @click="emit('close')">关闭</button>
        <button class="btn btn--primary" @click="emit('done')">我已初始化，去添加服务器</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.guide-modal { width: min(820px, 100%); max-height: 90vh; }
.guide-modal__lead { color: var(--ink-2); font-size: var(--fs-label); line-height: 21px; margin-bottom: var(--space-4); }
.agent-path {
  padding: var(--space-4);
  border: 1px solid color-mix(in srgb, var(--accent) 42%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--accent) 6%, transparent);
  margin-bottom: var(--space-4);
}
.agent-path__head { display: flex; align-items: center; gap: var(--space-2); margin-bottom: var(--space-3); }
.agent-path__badge {
  padding: 0 7px;
  border-radius: var(--radius-pill);
  background: var(--accent-fill);
  color: var(--accent-ink);
  font-size: 10px;
  font-weight: 700;
}
.agent-path__head strong { font-size: var(--fs-body); color: var(--ink); }
.agent-path ol { display: flex; flex-direction: column; gap: var(--space-2); padding-left: 18px; }
.agent-path li {
  list-style: decimal;
  font-size: var(--fs-label);
  line-height: 20px;
  color: var(--ink-2);
}
.agent-path li .btn { margin-left: var(--space-2); vertical-align: middle; }
.agent-path__prompt {
  display: inline-block;
  margin: 2px 0;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--bg-void);
  color: var(--accent);
}
.agent-path p { margin-top: var(--space-2); font-size: 11px; line-height: 18px; color: var(--ink-3); }
.manual-divider {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin: var(--space-4) 0 var(--space-3);
  font-size: 11px;
  color: var(--ink-3);
}
.manual-divider::before,
.manual-divider::after {
  content: "";
  flex: 1;
  height: 1px;
  background: var(--line-hair);
}
.prepare {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}
.prepare__col {
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--accent) 5%, transparent);
}
.prepare__col--manual {
  background: color-mix(in srgb, var(--signal-warn) 6%, transparent);
  border-color: color-mix(in srgb, var(--signal-warn) 26%, transparent);
}
.prepare__col h3 {
  font-size: var(--fs-label);
  font-weight: 600;
  margin-bottom: var(--space-2);
}
.prepare__col--manual h3 { color: var(--signal-warn); }
.prepare__col ul { display: flex; flex-direction: column; gap: 4px; }
.prepare__col li {
  position: relative;
  padding-left: 12px;
  font-size: 11px;
  line-height: 18px;
  color: var(--ink-2);
}
.prepare__col li::before {
  content: "·";
  position: absolute;
  left: 0;
  color: var(--accent);
}
.prepare__col--manual li::before { color: var(--signal-warn); }
.prepare__col li strong { color: var(--ink); font-weight: 600; }
.prepare__col code { color: var(--accent-blue); }
.guide-inputs {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-3) var(--space-4);
  padding: var(--space-4);
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  margin-bottom: var(--space-4);
}
.guide-inputs__full { grid-column: 1 / -1; }
.guide-key { width: 100%; font-size: 11px; line-height: 17px; resize: vertical; }
.guide-steps { display: flex; flex-direction: column; gap: var(--space-3); }
.guide-steps > li {
  padding: var(--space-3);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-md);
}
.guide-steps__head {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-bottom: var(--space-2);
}
.guide-steps__head .u-mono { color: var(--accent-blue); font-size: 11px; }
.guide-steps__head strong { font-size: var(--fs-label); color: var(--ink); }
.guide-steps__head .btn { margin-left: auto; }
.guide-code {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--bg-void);
  color: var(--accent);
  font-size: 11px;
  overflow-x: auto;
}
.guide-code code { flex: 1; white-space: nowrap; }
.guide-code--wrap code { white-space: pre-wrap; overflow-wrap: anywhere; }
.guide-steps__hint { margin-top: var(--space-2); font-size: 11px; color: var(--ink-3); line-height: 18px; }
.guide-steps__hint code { color: var(--accent-blue); }
.guide-modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-2);
  margin-top: var(--space-4);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
}
@media (max-width: 720px) {
  .guide-inputs { grid-template-columns: 1fr; }
  .prepare { grid-template-columns: 1fr; }
}
</style>
