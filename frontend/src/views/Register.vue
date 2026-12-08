<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '../api/auth'
import { describeDetail, getToken } from '../api/http'
import { teamApi } from '../api/team'
import { useTeamStore } from '../stores/team'
import { useToastStore } from '../stores/toast'
import { useUserStore } from '../stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const teamStore = useTeamStore()
const toast = useToastStore()

function queryValue(key) {
  const raw = route.query[key]
  return typeof raw === 'string' ? raw.trim() : ''
}

const inviteToken = ref(queryValue('invite'))
const adminKey = ref(queryValue('adminkey'))
const invite = ref(null)
const adminKeyInfo = ref(null)
const linkError = ref('')
const options = ref({ email_code: false, invite: true, admin_key: true })
const pastedLink = ref('')

const form = reactive({
  username: '',
  email: '',
  phone: '',
  password: '',
  confirm: '',
  code: '',
  teamCode: '',
})
const error = ref('')
const busy = ref(false)
const codeBusy = ref(false)
const cooldown = ref(0)
let cooldownTimer = null

// 团队管理员注册后在这里自建团队；普通成员注册后只能等待被邀请
const needTeam = ref(false)
const waiting = ref(false)
const createdUsername = ref('')
const teamForm = reactive({ name: '', slug: '' })
const teamBusy = ref(false)

const mode = computed(() => {
  if (inviteToken.value) return 'invite'
  if (adminKey.value) return 'adminKey'
  return 'email'
})
const canEmail = computed(() => Boolean(options.value.email_code))
const canSubmit = computed(() => {
  if (mode.value === 'invite') return Boolean(invite.value)
  if (mode.value === 'adminKey') return Boolean(adminKeyInfo.value)
  return canEmail.value
})
const targetTeam = computed(() => invite.value?.team || null)

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const USERNAME_RE = /^[A-Za-z0-9._-]{3,32}$/
const PHONE_RE = /^1[3-9]\d{9}$/
const SLUG_RE = /^[A-Z0-9]{2,16}$/

const FIELD_LABELS = {
  username: '用户名',
  email: '邮箱',
  phone: '手机号',
  password: '密码',
  code: '验证码',
  team_code: '团队邀请码',
}

/** 后端字段级校验错误翻成人话："手机号：手机号不合法…"。 */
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
  return err?.message || '操作失败'
}

const intro = computed(() => {
  if (mode.value === 'invite') {
    return {
      title: '加入团队',
      lead: '你拿到的是团队邀请链接。确认团队与角色后，填写账号信息即可完成注册并自动入队。',
    }
  }
  if (mode.value === 'adminKey') {
    return {
      title: '开通团队',
      lead: '你拿到的是平台管理员发放的团队管理员密钥。完成注册后即可创建团队，并成为该团队的创建者。',
    }
  }
  return {
    title: '加入协作平台',
    lead: '协作平台采用邀请制：由团队管理员生成邀请链接与邀请码，成员凭链接注册入队。',
  }
})

async function loadOptions() {
  try {
    options.value = await authApi.registrationOptions()
  } catch {
    // 探测失败按"只开放邀请"处理，避免误显示发不出去验证码的入口
  }
}

async function loadTarget() {
  linkError.value = ''
  try {
    if (inviteToken.value) {
      invite.value = await authApi.inviteInfo(inviteToken.value)
    } else if (adminKey.value) {
      adminKeyInfo.value = await authApi.adminKeyInfo(adminKey.value)
    }
  } catch (err) {
    invite.value = null
    adminKeyInfo.value = null
    linkError.value = err.message
  }
}

function startCooldown(seconds) {
  cooldown.value = seconds
  window.clearInterval(cooldownTimer)
  cooldownTimer = window.setInterval(() => {
    cooldown.value -= 1
    if (cooldown.value <= 0) {
      cooldown.value = 0
      window.clearInterval(cooldownTimer)
    }
  }, 1000)
}

function validate() {
  if (!USERNAME_RE.test(form.username.trim())) {
    return '用户名需 3-32 位，只允许字母、数字、. _ -'
  }
  if (!EMAIL_RE.test(form.email.trim())) {
    return '请填写正确的邮箱'
  }
  if (!PHONE_RE.test(form.phone.trim())) {
    return '请填写 11 位大陆手机号'
  }
  if (invite.value?.code_required && !form.teamCode.trim()) {
    return '请填写团队邀请码'
  }
  if (form.password.length < 8) return '密码至少 8 位'
  if (form.password !== form.confirm) return '两次输入的密码不一致'
  if (mode.value === 'email' && !/^\d{6}$/.test(form.code.trim())) {
    return '请填写 6 位邮箱验证码'
  }
  return ''
}

async function sendCode() {
  const email = form.email.trim()
  if (!EMAIL_RE.test(email)) {
    error.value = '请先填写正确的邮箱'
    return
  }
  codeBusy.value = true
  error.value = ''
  try {
    await authApi.sendRegisterCode(email)
    startCooldown(60)
    toast.notify('验证码已发送，请检查收件箱（含垃圾邮件）')
  } catch (err) {
    error.value = err.message
  } finally {
    codeBusy.value = false
  }
}

async function enterWorkspace(payload, teams) {
  const target = payload.team?.id || teams[0]?.id || 0
  if (target) {
    await teamStore.switchTeam(target, { reload: false })
    router.replace({ name: 'stories', params: { teamId: target } })
    return
  }
  if (payload.user?.is_team_admin) {
    needTeam.value = true
  } else {
    waiting.value = true
  }
  createdUsername.value = payload.user?.username || form.username.trim()
}

async function submit() {
  const problem = validate()
  if (problem) {
    error.value = problem
    return
  }
  busy.value = true
  error.value = ''
  try {
    let payload
    if (mode.value === 'invite') {
      payload = await authApi.registerByInvite(inviteToken.value, {
        username: form.username.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        password: form.password,
        team_code: form.teamCode.trim(),
      })
    } else if (mode.value === 'adminKey') {
      payload = await authApi.registerByAdminKey(adminKey.value, {
        username: form.username.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        password: form.password,
      })
    } else {
      payload = await authApi.register({
        username: form.username.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        password: form.password,
        code: form.code.trim(),
      })
    }
    userStore.signIn(payload)
    const teams = await teamStore.loadTeams().catch(() => [])
    await enterWorkspace(payload, teams)
    if (!needTeam.value && !waiting.value) {
      toast.notify(
        payload.team?.name ? `已加入「${payload.team.name}」` : '注册成功，已进入工作区'
      )
    } else if (needTeam.value) {
      toast.notify('已获得团队管理员资格，请创建团队')
    }
  } catch (err) {
    error.value = explainError(err)
  } finally {
    busy.value = false
  }
}

function openPastedLink() {
  const text = pastedLink.value.trim()
  if (!text) {
    linkError.value = '请粘贴邀请链接或管理员密钥'
    return
  }
  const inviteMatch = text.match(/[?&]invite=([^&\s]+)/)
  const keyMatch = text.match(/[?&]adminkey=([^&\s]+)/)
  if (inviteMatch) {
    inviteToken.value = decodeURIComponent(inviteMatch[1])
    adminKey.value = ''
  } else if (keyMatch) {
    adminKey.value = decodeURIComponent(keyMatch[1])
    inviteToken.value = ''
  } else if (/^[A-Za-z0-9_-]{16,}$/.test(text)) {
    adminKey.value = text
    inviteToken.value = ''
  } else {
    linkError.value = '链接里没有找到邀请参数，请让管理员重新复制'
    return
  }
  linkError.value = ''
  loadTarget()
}

async function createTeam() {
  const name = teamForm.name.trim()
  const slug = teamForm.slug.trim().toUpperCase()
  if (!name) {
    error.value = '请填写团队名称'
    return
  }
  if (!SLUG_RE.test(slug)) {
    error.value = '单号前缀需 2-16 位大写字母或数字'
    return
  }
  teamBusy.value = true
  error.value = ''
  try {
    const team = await teamApi.create({ name, slug })
    await teamStore.loadTeams()
    await teamStore.switchTeam(team.id, { reload: false })
    router.replace({ name: 'stories', params: { teamId: team.id } })
  } catch (err) {
    error.value = explainError(err)
  } finally {
    teamBusy.value = false
  }
}

onMounted(async () => {
  await loadOptions()
  await loadTarget()
  if (!getToken()) return
  // 已登录用户刷新注册页：有团队回工作区；没有团队时按资格分流
  // （团队管理员去建团，普通成员等待邀请）。请求失败保持注册页。
  const teams = await teamStore.loadTeams().catch(() => null)
  if (!teams) return
  if (teams.length) {
    await teamStore.switchTeam(teams[0].id, { reload: false })
    router.replace({ name: 'stories', params: { teamId: teams[0].id } })
    return
  }
  if (userStore.user?.is_team_admin) needTeam.value = true
  else waiting.value = true
  createdUsername.value = userStore.user?.username || ''
})

function signOut() {
  userStore.signOut()
  router.replace({ name: 'login' })
}
</script>

<template>
  <div class="register">
    <section class="register__intro">
      <div class="register__index u-mono">
        <span class="register__pulse" aria-hidden="true"></span>
        workspace / 注册
      </div>
      <h1 class="display register__title">{{ intro.title }}</h1>
      <p class="register__lead">{{ intro.lead }}</p>

      <ol class="register__steps">
        <li>
          <span class="register__step-no u-mono">01</span>
          <div>
            <strong>拿到凭据</strong>
            <span>邀请链接（团队管理员生成）或管理员密钥（平台超管生成）</span>
          </div>
        </li>
        <li>
          <span class="register__step-no u-mono">02</span>
          <div>
            <strong>填写账号</strong>
            <span>用户名、邮箱、手机号与密码；团队设了邀请码时一并填写</span>
          </div>
        </li>
        <li>
          <span class="register__step-no u-mono">03</span>
          <div>
            <strong>进入团队</strong>
            <span>邀请注册自动入队；管理员密钥注册后由你创建团队</span>
          </div>
        </li>
      </ol>
    </section>

    <div class="register__panel">
      <div class="register__card">
        <div class="register__card-head">
          <div class="u-label">{{ needTeam ? '下一步' : waiting ? '完成' : '账号信息' }}</div>
          <h2 class="register__card-title">
            {{ needTeam ? '创建你的第一个团队' : waiting ? '账号已创建' : intro.title }}
          </h2>
        </div>

        <template v-if="needTeam">
          <p class="register__hint">
            账号 <strong>{{ createdUsername || '已创建' }}</strong> 已具备团队管理员资格。
            创建团队后你就是该团队创建者，可以继续生成邀请链接与邀请码邀请成员。
          </p>
          <form class="register__form" @submit.prevent="createTeam">
            <label class="field">
              <span class="field__label">团队名称</span>
              <input v-model="teamForm.name" class="underline-input" maxlength="64" placeholder="如：支付平台组" />
            </label>
            <label class="field">
              <span class="field__label">单号前缀</span>
              <input v-model="teamForm.slug" class="underline-input u-mono" maxlength="16" placeholder="2-16 位大写字母或数字，如 PAY" />
              <span class="field__hint">需求单号会以此为前缀，创建后不可修改</span>
            </label>
            <p v-if="error" class="field__error">{{ error }}</p>
            <button class="btn btn--primary register__submit" type="submit" :disabled="teamBusy">
              {{ teamBusy ? '创建中…' : '创建团队并进入' }}
            </button>
          </form>
        </template>

        <template v-else-if="waiting">
          <p class="register__hint">
            账号 <strong>{{ createdUsername || '已创建' }}</strong> 已创建，但还没有加入团队。
            请把用户名发给团队管理员，等他把你的账号加入团队后刷新页面即可。
          </p>
          <button class="btn register__submit" @click="signOut">退出，稍后再登录</button>
        </template>

        <template v-else>
          <div v-if="targetTeam" class="register__target">
            <span class="register__target-team">{{ targetTeam.name }}</span>
            <span class="u-label">{{ targetTeam.slug }}</span>
            <span class="register__tag">{{ invite.role_label }}</span>
          </div>
          <p v-if="mode === 'invite' && invite?.code_required" class="register__hint">
            该团队开启了二次校验：除了链接，还需要团队邀请码才能注册。
          </p>
          <p v-if="mode === 'adminKey' && adminKeyInfo?.used" class="register__hint register__hint--error">
            这个管理员密钥已经被使用过了，请联系平台管理员重新发放。
          </p>

          <form v-if="canSubmit" class="register__form" @submit.prevent="submit">
            <label class="field">
              <span class="field__label">用户名</span>
              <input
                v-model="form.username"
                class="underline-input"
                autocomplete="username"
                placeholder="3-32 位，字母/数字/. _ -"
              />
            </label>
            <label class="field">
              <span class="field__label">邮箱</span>
              <input
                v-model="form.email"
                class="underline-input u-mono"
                type="email"
                autocomplete="email"
                placeholder="you@example.com"
              />
            </label>
            <label class="field">
              <span class="field__label">手机号</span>
              <input
                v-model="form.phone"
                class="underline-input u-mono"
                type="tel"
                maxlength="20"
                autocomplete="tel"
                placeholder="11 位大陆手机号"
              />
              <span class="field__hint">用于身份识别与账号找回，不会公开</span>
            </label>
            <label v-if="mode === 'invite' && invite?.code_required" class="field">
              <span class="field__label">团队邀请码</span>
              <input
                v-model="form.teamCode"
                class="underline-input u-mono"
                maxlength="32"
                placeholder="向团队管理员索取 8 位邀请码"
              />
            </label>
            <label v-if="mode === 'email' && canEmail" class="field">
              <span class="field__label">邮箱验证码</span>
              <span class="register__code">
                <input
                  v-model="form.code"
                  class="underline-input u-mono"
                  maxlength="6"
                  inputmode="numeric"
                  placeholder="6 位数字"
                />
                <button
                  class="btn btn--sm"
                  type="button"
                  :disabled="codeBusy || cooldown > 0"
                  @click="sendCode"
                >
                  {{ cooldown > 0 ? `${cooldown}s 后重发` : codeBusy ? '发送中…' : '发送验证码' }}
                </button>
              </span>
            </label>
            <label class="field">
              <span class="field__label">密码</span>
              <input
                v-model="form.password"
                class="underline-input"
                type="password"
                autocomplete="new-password"
                placeholder="至少 8 位，不能是纯数字"
              />
            </label>
            <label class="field">
              <span class="field__label">确认密码</span>
              <input
                v-model="form.confirm"
                class="underline-input"
                type="password"
                autocomplete="new-password"
                placeholder="再输入一次"
              />
            </label>

            <p v-if="error" class="field__error">{{ error }}</p>
            <button class="btn btn--primary register__submit" type="submit" :disabled="busy">
              {{
                busy
                  ? '注册中…'
                  : mode === 'invite'
                    ? '注册并加入团队'
                    : mode === 'adminKey'
                      ? '注册并开通团队'
                      : '创建账号'
              }}
            </button>
          </form>

          <template v-else>
            <p v-if="linkError" class="register__hint register__hint--error">{{ linkError }}</p>
            <p class="register__hint">
              平台当前未开启邮箱注册。请让团队管理员在「团队设置 → 团队成员」里生成邀请链接；
              或让平台管理员为你的团队生成管理员密钥。
            </p>
            <div class="register__paste">
              <input
                v-model="pastedLink"
                class="underline-input u-mono"
                placeholder="粘贴邀请链接 / 管理员密钥"
                @keyup.enter="openPastedLink"
              />
              <button class="btn btn--sm" @click="openPastedLink">打开</button>
            </div>
          </template>

          <div class="register__foot">
            <RouterLink class="register__link" :to="{ name: 'login' }">已有账号？去登录</RouterLink>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.register {
  min-height: 100vh;
  max-width: 1320px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: 1.05fr 0.95fr;
  align-items: center;
  gap: clamp(32px, 5vw, 80px);
  padding: var(--space-16) var(--margin);
}
.register__intro {
  animation: float-in 700ms var(--ease-spring) both;
}
.register__index {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: 4px 12px 4px 8px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--bg-surface) 60%, transparent);
  color: var(--ink-3);
  letter-spacing: 0.1em;
}
.register__pulse {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 22%, transparent);
  animation: pulse-ring 2.6s var(--ease-standard) infinite;
}
.register__title {
  margin: var(--space-6) 0 var(--space-4);
  font-size: clamp(38px, 4.4vw, 58px);
  line-height: 1.08;
  letter-spacing: -0.03em;
}
.register__lead {
  max-width: 46ch;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.85;
}
.register__steps {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  margin: var(--space-8) 0 0;
  padding: 0;
  list-style: none;
  max-width: 48ch;
}
.register__steps li {
  display: flex;
  gap: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px solid var(--line-hair);
}
.register__steps strong {
  display: block;
  font-size: var(--fs-label);
  color: var(--ink);
}
.register__steps span:last-child {
  font-size: 12px;
  color: var(--ink-3);
  line-height: 1.7;
}
.register__step-no { color: var(--accent-blue); font-size: 11px; padding-top: 2px; }

.register__panel { width: 100%; }
.register__card {
  width: min(520px, 100%);
  padding: var(--space-8);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: color-mix(in srgb, var(--bg-surface) 78%, transparent);
  box-shadow: var(--shadow-lift);
  backdrop-filter: blur(18px);
}
.register__card-head { margin-bottom: var(--space-4); }
.register__card-title {
  margin-top: var(--space-2);
  font-size: 22px;
}
.register__target {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-3);
  margin-bottom: var(--space-4);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
}
.register__target-team { font-weight: 600; }
.register__tag {
  margin-left: auto;
  padding: 2px 10px;
  border-radius: var(--radius-pill);
  background: var(--accent-soft);
  color: var(--accent-strong);
  font-size: 11px;
}
.register__tag--admin {
  background: color-mix(in srgb, var(--accent-blue) 16%, transparent);
  color: var(--accent-blue);
}
.register__hint {
  color: var(--ink-3);
  font-size: var(--fs-label);
  line-height: 1.75;
  margin-bottom: var(--space-3);
}
.register__hint--error { color: var(--signal-error); }
.register__form {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
.register__code { display: flex; gap: var(--space-2); align-items: center; }
.register__code .underline-input { flex: 1; }
.register__submit { margin-top: var(--space-2); }
.register__paste { display: flex; gap: var(--space-2); margin-top: var(--space-2); }
.register__paste .underline-input { flex: 1; }
.register__foot {
  margin-top: var(--space-6);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
  font-size: var(--fs-label);
}
.register__link { color: var(--accent-blue); }

@media (max-width: 960px) {
  .register {
    grid-template-columns: 1fr;
    align-items: start;
    align-content: start;
    gap: var(--space-8);
    padding: var(--space-8) var(--margin);
  }
  .register__steps { display: none; }
  .register__card { width: 100%; }
}
</style>
