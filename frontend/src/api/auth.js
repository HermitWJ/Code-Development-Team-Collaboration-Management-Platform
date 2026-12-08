import { request } from './http'

export const authApi = {
  login: (username, password) =>
    request('/auth/login/', { method: 'POST', data: { username, password } }),
  me: () => request('/auth/me/'),
  logout: () => request('/auth/logout/', { method: 'POST' }),
  // 注册：能力探测 + 邮箱验证码 + 邀请链接
  registrationOptions: () => request('/auth/register/options/'),
  sendRegisterCode: (email) =>
    request('/auth/register/send-code/', { method: 'POST', data: { email } }),
  register: (data) => request('/auth/register/', { method: 'POST', data }),
  inviteInfo: (token) => request(`/auth/register/invite/${token}/`),
  registerByInvite: (token, data) =>
    request(`/auth/register/invite/${token}/`, { method: 'POST', data }),
  adminKeyInfo: (token) => request(`/auth/register/admin-key/${token}/`),
  registerByAdminKey: (token, data) =>
    request(`/auth/register/admin-key/${token}/`, { method: 'POST', data }),
}
