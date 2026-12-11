<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '../api/auth'
import { useTeamStore } from '../stores/team'
import { useUserStore } from '../stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const teamStore = useTeamStore()

const username = ref('')
const password = ref('')
const saving = ref(false)
const error = ref('')

async function submit() {
  if (!username.value.trim() || !password.value) {
    error.value = '请填写用户名与密码'
    return
  }
  saving.value = true
  error.value = ''
  try {
    const payload = await authApi.login(username.value.trim(), password.value)
    userStore.signIn(payload)
    const teams = await teamStore.loadTeams()
    const next = route.query.next
    if (typeof next === 'string' && next.startsWith('/teams/')) {
      router.replace(next)
      return
    }
    const first = teams[0]
    if (first) {
      await teamStore.switchTeam(first.id, { reload: false })
      router.replace({ name: 'stories', params: { teamId: first.id } })
    } else {
      router.replace({ name: 'stories', params: { teamId: 0 } })
    }
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="login">
    <section class="login__intro">
      <div class="login__index u-mono">
        <span class="login__pulse" aria-hidden="true"></span>
        workspace / v0.1.0
      </div>

      <div class="login__mark" aria-hidden="true">
        <span class="login__orbit"></span>
        <svg viewBox="0 0 24 24" fill="none">
          <path
            d="M12 1.6c.5 3.4 1.9 5.9 4.4 7.6 1.7 1.2 3.6 1.9 5.6 2.3-3.4.5-5.9 1.9-7.6 4.4-1.2 1.7-1.9 3.6-2.3 5.6-.5-3.4-1.9-5.9-4.4-7.6-1.7-1.2-3.6-1.9-5.6-2.3 3.4-.5 5.9-1.9 7.6-4.4C10.9 5.5 11.6 3.6 12 1.6Z"
          />
        </svg>
      </div>

      <h1 class="display login__title">协作平台</h1>
      <p class="login__lead">
        迭代、需求、代码与交付，在同一个工作区里协作。<br />
        从迭代看板开始，建需求或缺陷，绑分支、过评审、验收后直接发布。
      </p>

      <ul class="login__caps">
        <li><span class="login__cap-dot" aria-hidden="true"></span>迭代看板 · 需求与缺陷分组</li>
        <li><span class="login__cap-dot" aria-hidden="true"></span>代码工程 · 提交与评审门禁</li>
        <li><span class="login__cap-dot" aria-hidden="true"></span>交付部署 · 流水线与回滚</li>
      </ul>

      <div class="login__note">
        <div class="u-label">关于演示数据</div>
        <p class="u-muted">
          本地演示账号由 seed_demo.py 生成，账号与口令见项目 README。<br />
          登录后可在顶部「团队与成员」里组建新团队。
        </p>
      </div>
    </section>

    <form class="login__form" @submit.prevent="submit">
      <div class="login__form-head">
        <div class="login__form-title heading-2">登录工作区</div>
        <div class="login__form-sub u-mono">sign in to continue</div>
      </div>

      <div class="field">
        <label class="field__label" for="login-user">用户名</label>
        <input
          id="login-user"
          v-model="username"
          class="underline-input login__input"
          autocomplete="username"
          placeholder="用户名"
        />
      </div>
      <div class="field">
        <label class="field__label" for="login-pass">密码</label>
        <input
          id="login-pass"
          v-model="password"
          type="password"
          class="underline-input login__input"
          autocomplete="current-password"
          placeholder="密码"
        />
      </div>
      <div v-if="error" class="field__error login__error">
        {{ error }}
      </div>
      <button class="btn btn--primary login__submit" type="submit" :disabled="saving">
        {{ saving ? '登录中…' : '进入工作区' }}
      </button>

      <div class="login__register">
        没有账号？
        <RouterLink :to="{ name: 'register' }">用邀请链接或邮箱验证码注册</RouterLink>
      </div>

      <RouterLink class="login__guide" to="/guide">
        第一次使用？查看新手指南与技术文档 →
      </RouterLink>

      <div class="login__foot u-mono">local / engineering console</div>
    </form>
  </div>
</template>

<style scoped>
.login {
  position: relative;
  min-height: 100vh;
  max-width: 1320px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: 1.15fr 0.85fr;
  align-items: center;
  gap: clamp(40px, 6vw, 96px);
  padding: var(--space-16) var(--margin);
}
.login__intro {
  padding: var(--space-8) 0;
  animation: float-in 700ms var(--ease-spring) both;
}
.login__index {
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
.login__pulse {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 22%, transparent);
  animation: pulse-ring 2.6s var(--ease-standard) infinite;
}
.login__mark {
  position: relative;
  width: 56px;
  height: 56px;
  margin: var(--space-8) 0 var(--space-6);
  display: grid;
  place-items: center;
  color: var(--accent);
}
.login__mark svg {
  width: 30px;
  height: 30px;
  fill: var(--accent);
  stroke: var(--accent-blue);
  stroke-width: 0.5;
  filter: drop-shadow(0 0 14px rgba(70, 211, 174, 0.55));
  animation: float-soft 6s ease-in-out infinite;
}
.login__orbit {
  position: absolute;
  inset: -10px;
  border-radius: 50%;
  border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent);
  border-right-color: transparent;
  border-bottom-color: transparent;
  animation: orbit-spin 14s linear infinite;
}
.login__title {
  font-size: clamp(44px, 5.2vw, 72px);
  line-height: 1.04;
  letter-spacing: -0.04em;
  margin-bottom: var(--space-6);
}
.login__lead {
  max-width: 44ch;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.85;
}
.login__caps {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin: var(--space-8) 0 0;
  padding: 0;
  list-style: none;
}
.login__caps li {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: 6px 14px;
  border: 1px solid var(--line-hair);
  border-radius: var(--radius-pill);
  background: color-mix(in srgb, var(--bg-surface) 55%, transparent);
  font-size: var(--fs-label);
  color: var(--ink-2);
  transition: border-color var(--t-hover) var(--ease-standard),
    color var(--t-hover) var(--ease-standard);
}
.login__caps li:hover {
  border-color: color-mix(in srgb, var(--accent) 42%, transparent);
  color: var(--ink);
}
.login__cap-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--accent-grad);
}
.login__note {
  margin-top: var(--space-12);
  padding-top: var(--space-6);
  border-top: 1px solid var(--line-hair);
  max-width: 46ch;
}
.login__note p {
  margin-top: var(--space-2);
  font-size: var(--fs-body);
  line-height: 1.7;
}

/* 玻璃登录卡 */
.login__form {
  position: relative;
  padding: var(--space-8);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-xl);
  background: var(--surface-glass);
  backdrop-filter: var(--blur-glass);
  -webkit-backdrop-filter: var(--blur-glass);
  box-shadow: var(--shadow-pop);
  animation: float-in 800ms var(--ease-spring) 80ms both;
}
.login__form::before {
  content: "";
  position: absolute;
  inset: 0;
  border-radius: inherit;
  pointer-events: none;
  background: var(--glass-sheen);
  opacity: 0.7;
}
.login__form::after {
  content: "";
  position: absolute;
  top: -1px;
  left: 12%;
  right: 12%;
  height: 1px;
  background: linear-gradient(
    90deg,
    transparent,
    color-mix(in srgb, var(--accent) 60%, transparent),
    color-mix(in srgb, var(--accent-blue) 45%, transparent),
    transparent
  );
}
.login__form-head {
  position: relative;
  margin-bottom: var(--space-8);
}
.login__form-title {
  font-size: 22px;
}
.login__form-sub {
  margin-top: var(--space-1);
  color: var(--ink-3);
  font-size: 11px;
  letter-spacing: 0.12em;
}
.login__form .field {
  position: relative;
}
.login__input {
  height: 40px;
  font-size: 15px;
}
.login__error {
  margin: calc(-1 * var(--space-3)) 0 var(--space-4);
}
.login__submit {
  position: relative;
  width: 100%;
  min-height: 44px;
  margin-top: var(--space-2);
  font-size: 15px;
  letter-spacing: 0.02em;
}
.login__register {
  margin-top: var(--space-4);
  text-align: center;
  font-size: var(--fs-label);
  color: var(--ink-3);
}
.login__register a {
  color: var(--accent-blue);
}
.login__guide {
  display: block;
  margin-top: var(--space-3);
  text-align: center;
  font-size: var(--fs-label);
  color: var(--accent);
}
.login__guide:hover {
  color: var(--accent-strong);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.login__foot {
  margin-top: var(--space-6);
  text-align: center;
  font-size: 11px;
  letter-spacing: 0.08em;
  color: var(--ink-3);
}

@keyframes float-in {
  from {
    opacity: 0;
    transform: translate3d(0, 18px, 0);
  }
  to {
    opacity: 1;
    transform: translate3d(0, 0, 0);
  }
}
@keyframes orbit-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 992px) {
  .login {
    grid-template-columns: 1fr;
    gap: var(--space-8);
    padding-top: var(--space-12);
    align-items: start;
    align-content: start;
  }
  .login__intro {
    padding: 0;
  }
  .login__mark {
    margin: var(--space-6) 0;
  }
  .login__note {
    margin-top: var(--space-8);
  }
  .login__form {
    padding: var(--space-6);
  }
}
</style>
