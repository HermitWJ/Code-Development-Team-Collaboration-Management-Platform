import { request } from './http'

export const codeApi = {
  projects: (teamId) => request(`/teams/${teamId}/code/projects/`),
  createProject: (teamId, data) =>
    request(`/teams/${teamId}/code/projects/`, { method: 'POST', data }),
  updateProject: (teamId, projectId, data) =>
    request(`/teams/${teamId}/code/projects/${projectId}/`, {
      method: 'PATCH',
      data,
    }),
  removeProject: (teamId, projectId) =>
    request(`/teams/${teamId}/code/projects/${projectId}/`, {
      method: 'DELETE',
    }),
  commits: (teamId, params) =>
    request(`/teams/${teamId}/code/commits/`, { params }),
  importCommits: (teamId, data) =>
    request(`/teams/${teamId}/code/commits/`, { method: 'POST', data }),
  commit: (teamId, sha, projectId) =>
    request(`/teams/${teamId}/code/commits/${sha}/`, {
      params: { project_id: projectId || 0 },
    }),
  syncBranch: (teamId, data) =>
    request(`/teams/${teamId}/code/sync-branch/`, { method: 'POST', data }),
  branches: (teamId, params) =>
    request(`/teams/${teamId}/code/branches/`, { params }),
  storyBranches: (teamId, params) =>
    request(`/teams/${teamId}/code/story-branches/`, { params }),
  graph: (teamId, params) =>
    request(`/teams/${teamId}/code/graph/`, { params }),
  commitDiff: (teamId, sha, projectId) =>
    request(`/teams/${teamId}/code/commits/${sha}/diff/`, {
      params: { project_id: projectId || 0 },
    }),
  syncNow: (teamId, data) =>
    request(`/teams/${teamId}/code/sync/`, { method: 'POST', data }),
  autoSync: (teamId, data) =>
    request(`/teams/${teamId}/code/sync/auto/`, { method: 'POST', data }),
  inspectRepo: (teamId, data) =>
    request(`/teams/${teamId}/code/projects/inspect/`, { method: 'POST', data }),
  previewRepo: (teamId, data) =>
    request(`/teams/${teamId}/code/projects/preview/`, { method: 'POST', data }),
}
