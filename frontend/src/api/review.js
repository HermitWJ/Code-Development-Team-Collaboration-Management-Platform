import { request } from './http'

// 评审域：变更集是平台自己的评审对象，不直接依赖 GitHub PR。
export const reviewApi = {
  list: (teamId, params) =>
    request(`/teams/${teamId}/code/change-sets/`, { params }),
  inbox: (teamId) => request(`/teams/${teamId}/code/review-inbox/`),
  create: (teamId, data) =>
    request(`/teams/${teamId}/code/change-sets/`, { method: 'POST', data }),
  detail: (teamId, changeSetId) =>
    request(`/teams/${teamId}/code/change-sets/${changeSetId}/`),
  state: (teamId, changeSetId) =>
    request(`/teams/${teamId}/code/change-sets/${changeSetId}/state/`),
  update: (teamId, changeSetId, data) =>
    request(`/teams/${teamId}/code/change-sets/${changeSetId}/`, {
      method: 'PATCH',
      data,
    }),
  submitReview: (teamId, changeSetId, data) =>
    request(`/teams/${teamId}/code/change-sets/${changeSetId}/reviews/`, {
      method: 'POST',
      data,
    }),
  comments: (teamId, changeSetId) =>
    request(`/teams/${teamId}/code/change-sets/${changeSetId}/comments/`),
  addComment: (teamId, changeSetId, data) =>
    request(`/teams/${teamId}/code/change-sets/${changeSetId}/comments/`, {
      method: 'POST',
      data,
    }),
  updateComment: (teamId, changeSetId, commentId, data) =>
    request(
      `/teams/${teamId}/code/change-sets/${changeSetId}/comments/${commentId}/`,
      { method: 'PATCH', data }
    ),
  diff: (teamId, changeSetId, path) =>
    request(`/teams/${teamId}/code/change-sets/${changeSetId}/diff/`, {
      params: { path },
    }),
}
