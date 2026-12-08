<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '../api/auth'
import { getToken } from '../api/http'
import { teamApi } from '../api/team'
import { useTeamStore } from '../stores/team'
import { useToastStore } from '../stores/toast'
import { useUserStore } from '../stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const teamStore = useTeamStore()
const toast = useToastStore()

const inviteToken = ref(
  typeof route.query.invite === 'string' ? route.query.invite.trim() : ''
)
const options = ref({ email_code: false, invite: true, invite_ttl_days: 7 })
const invite = ref(null)
const inviteError = ref('')

const form = reactive({
  username: '',
  email: '',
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

// 邮箱注册后没有团队时，直接在这里建一个，避免把用户丢进空工作区
const needTeam = ref(false)
const createdUsername = ref('')
const teamForm = reactive({ name: '', slug: '' })
const teamBusy = ref(false)

const mode = computed(() => (inviteToken.value ? 'invite' : 'email'))
const canEmail = computed(() => Boolean(options.value.email_code))
const canSubmit = computed(() => {
  if (mode.value === 'invite') return Boolean(invite.value)
  return canEmail.value
})

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
const USERNAME_RE = /^[A-Za-z0-9._-]{3,32}$/
const SLUG_RE = /^[A-Z0-9]{2,16}$/

async function loadOptions() {
  try {
    options.value = await authApi.registrationOptions()
  } catch {
    // 探测失败按"只开放邀请"处理，避免误显示发不出去的验证码入口
  }
}

async function loadInvite() {
  inviteError.value = ''
  try {
    invite.value = await authApi.inviteInfo(inviteToken.value)
  } catch (err) {
    invite.value = null
    inviteError.value = err.message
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
  if (mode.value === 'email' && !EMAIL_RE.test(form.email.trim())) {
    return '请填写正确的邮箱'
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
  needTeam.value = true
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
    const payload =
      mode.value === 'invite'
        ? await authApi.registerByInvite(inviteToken.value, {
            username: form.username.trim(),
            email: form.email.trim(),
            password: form.password,
            team_code: form.teamCode.trim(),
          })
        : await authApi.register({
            username: form.username.trim(),
            email: form.email.trim(),
            password: form.password,
            code: form.code.trim(),
          })
    userStore.signIn(payload)
    const teams = await teamStore.loadTeams().catch(() => [])
    await enterWorkspace(payload, teams)
    if (!needTeam.value) {
      toast.notify(
        payload.team?.name ? `已加入「${payload.team.name}」` : '注册成功，已进入工作区'
      )
    }
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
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
    error.value = err.message
  } finally {
    teamBusy.value = false
  }
}

onMounted(async () => {
  await loadOptions()
  if (inviteToken.value) await loadInvite()
  if (getToken()) {
    // 已登录用户刷新注册页：有团队回工作区，没有团队就展示建团面板
    const teams = await teamStore.loadTeams().catch(() => [])
    if (teams.length) {
      await teamStore.switchTeam(teams[0].id, { reload: false })
      router.replace({ name: 'stories', params: { teamId: teams[0].id } })
      return
    }
    needTeam.value = true
    createdUsername.value = userStore.user?.username || ''
  }
})
</script>

<template>
  <div class="register">
    <div class="register__card">
      <div class="u-label">workspace / 注册</div>
      <h1 class="register__title">
        {{ needTeam ? '创建你的第一个团队' : '加入协作平台' }}
      </h1>

      <template v-if="needTeam">
        <p class="register__lead">
          账号 <strong>{{ createdUsername || '已创建' }}</strong> 已生效，但还没有加入任何团队。
          新建一个团队即可开始；也可以让已有团队的管理员把你加进去。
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

      <template v-else>
        <p v-if="mode === 'invite' && invite" class="register__lead">
          受邀加入「{{ invite.team.name }}」，角色：{{ invite.role_label }}。
          填写以下信息即可完成注册并自动入队。
        </p>
        <p v-else-if="mode === 'invite' && inviteError" class="register__lead register__lead--error">
          {{ inviteError }}
        </p>
        <p v-else-if="mode === 'email' && !canEmail" class="register__lead">
          平台当前未开启邮箱注册。请联系团队管理员，让对方在「团队设置 → 团队成员」里生成邀请链接。
        </p>
        <p v-else class="register__lead">
          使用邮箱验证码注册。注册后需要由团队管理员把你加入团队。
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
            <span class="field__label">
              邮箱
              <em v-if="mode === 'invite'">可选</em>
            </span>
            <input
              v-model="form.email"
              class="underline-input u-mono"
              type="email"
              autocomplete="email"
              placeholder="you@example.com"
            />
          </label>
          <label v-if="mode === 'invite' && invite?.code_required" class="field">
            <span class="field__label">团队邀请码</span>
            <input
              v-model="form.teamCode"
              class="underline-input u-mono"
              maxlength="32"
              placeholder="向团队管理员索取 8 位邀请码"
            />
            <span class="field__hint">
              团队开启了二次校验：光有链接不够，还要填对邀请码才能入队
            </span>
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
          <button
            class="btn btn--primary register__submit"
            type="submit"
            :disabled="busy || !canSubmit"
          >
            {{ busy ? '注册中…' : mode === 'invite' ? '注册并加入团队' : '创建账号' }}
          </button>
        </form>

        <div class="register__foot">
          <RouterLink class="register__link" :to="{ name: 'login' }">已有账号？去登录</RouterLink>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.register {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: var(--space-12) var(--margin);
}
.register__card {
  width: min(520px, 100%);
  padding: var(--space-10) var(--space-8);
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-lg);
  background: color-mix(in srgb, var(--bg-surface) 78%, transparent);
  box-shadow: var(--shadow-lift);
  backdrop-filter: blur(18px);
}
.register__title {
  margin: var(--space-3) 0 var(--space-4);
  font-size: clamp(26px, 3vw, 34px);
  letter-spacing: -0.02em;
}
.register__lead {
  color: var(--ink-2);
  font-size: var(--fs-label);
  line-height: 1.75;
  margin-bottom: var(--space-5);
}
.register__lead--error { color: var(--signal-error); }
.register__form {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
.register__code {
  display: flex;
  gap: var(--space-2);
  align-items: center;
}
.register__code .underline-input { flex: 1; }
.register__submit { margin-top: var(--space-2); }
.register__foot {
  margin-top: var(--space-5);
  padding-top: var(--space-4);
  border-top: 1px solid var(--line-hair);
  font-size: var(--fs-label);
}
.register__link { color: var(--accent-blue); }
</style>
