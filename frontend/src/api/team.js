import { request } from './http'

export const teamApi = {
  list: () => request('/teams/'),
  create: (data) => request('/teams/', { method: 'POST', data }),
  detail: (teamId) => request(`/teams/${teamId}/`),
  update: (teamId, data) =>
    request(`/teams/${teamId}/`, { method: 'PATCH', data }),
  remove: (teamId) => request(`/teams/${teamId}/`, { method: 'DELETE' }),
  members: (teamId) => request(`/teams/${teamId}/members/`),
  addMember: (teamId, data) =>
    request(`/teams/${teamId}/members/`, { method: 'POST', data }),
  updateRole: (teamId, userId, role) =>
    request(`/teams/${teamId}/members/${userId}/`, {
      method: 'PATCH',
      data: { role },
    }),
  removeMember: (teamId, userId) =>
    request(`/teams/${teamId}/members/${userId}/`, { method: 'DELETE' }),
  searchUsers: (q) => request('/users/search/', { params: { q } }),
  invites: (teamId) => request(`/teams/${teamId}/invites/`),
  createInvite: (teamId, data) =>
    request(`/teams/${teamId}/invites/`, { method: 'POST', data }),
  removeInvite: (teamId, inviteId) =>
    request(`/teams/${teamId}/invites/${inviteId}/`, { method: 'DELETE' }),
  inviteCode: (teamId) => request(`/teams/${teamId}/invite-code/`),
  rotateInviteCode: (teamId) =>
    request(`/teams/${teamId}/invite-code/`, { method: 'POST' }),
  disableInviteCode: (teamId) =>
    request(`/teams/${teamId}/invite-code/`, { method: 'DELETE' }),
  // 平台超管：团队管理员资格密钥
  adminKeys: () => request('/platform/team-admin-keys/'),
  createAdminKey: () =>
    request('/platform/team-admin-keys/', { method: 'POST' }),
  revokeAdminKey: (keyId) =>
    request(`/platform/team-admin-keys/${keyId}/`, { method: 'DELETE' }),
  platformTeams: () => request('/platform/teams/'),
  transferOwner: (teamId, userId) =>
    request(`/platform/teams/${teamId}/owner/`, {
      method: 'POST',
      data: { user_id: userId },
    }),
}
