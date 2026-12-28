import { getToken, request } from './http'

export const deliveryApi = {
  providers: (teamId) => request(`/teams/${teamId}/delivery/providers/`),
  bootstrapScript: async (teamId) => {
    const response = await fetch(
      `/api/v1/teams/${teamId}/delivery/bootstrap-script/`,
      { headers: { Authorization: `Token ${getToken()}` } }
    )
    if (!response.ok) {
      throw new Error('初始化脚本下载失败，请刷新后重试')
    }
    return response.blob()
  },
  installScript: async (teamId) => {
    const response = await fetch(
      `/api/v1/teams/${teamId}/delivery/install-script/`,
      { headers: { Authorization: `Token ${getToken()}` } }
    )
    if (!response.ok) {
      throw new Error('一键部署脚本下载失败，请刷新后重试')
    }
    return response.blob()
  },
  skillPackage: async (teamId) => {
    const response = await fetch(
      `/api/v1/teams/${teamId}/delivery/skill-package/`,
      { headers: { Authorization: `Token ${getToken()}` } }
    )
    if (!response.ok) {
      throw new Error('Skill 包下载失败，请刷新后重试')
    }
    return response.blob()
  },
  servers: (teamId, params) =>
    request(`/teams/${teamId}/delivery/servers/`, { params }),
  server: (teamId, serverId) =>
    request(`/teams/${teamId}/delivery/servers/${serverId}/`),
  createServer: (teamId, data) =>
    request(`/teams/${teamId}/delivery/servers/`, { method: 'POST', data }),
  updateServer: (teamId, serverId, data) =>
    request(`/teams/${teamId}/delivery/servers/${serverId}/`, {
      method: 'PATCH',
      data,
    }),
  removeServer: (teamId, serverId) =>
    request(`/teams/${teamId}/delivery/servers/${serverId}/`, {
      method: 'DELETE',
    }),
  testServer: (teamId, serverId) =>
    request(`/teams/${teamId}/delivery/servers/${serverId}/test/`, {
      method: 'POST',
    }),
  bootstrapServer: (teamId, serverId, data) =>
    request(`/teams/${teamId}/delivery/servers/${serverId}/bootstrap/`, {
      method: 'POST',
      data: data || {},
    }),
  preflightDeployScript: (teamId, serverId, data) =>
    request(`/teams/${teamId}/delivery/servers/${serverId}/deploy-preflight/`, {
      method: 'POST',
      data: data || {},
    }),
  uploadSkill: (teamId, serverId, data) =>
    request(`/teams/${teamId}/delivery/servers/${serverId}/upload-skill/`, {
      method: 'POST',
      data: data || {},
    }),
  resetFingerprint: (teamId, serverId) =>
    request(
      `/teams/${teamId}/delivery/servers/${serverId}/reset-fingerprint/`,
      { method: 'POST' }
    ),
  pipelines: (teamId, params) =>
    request(`/teams/${teamId}/delivery/pipelines/`, { params }),
  pipeline: (teamId, pipelineId, params) =>
    request(`/teams/${teamId}/delivery/pipelines/${pipelineId}/`, { params }),
  createPipeline: (teamId, data) =>
    request(`/teams/${teamId}/delivery/pipelines/`, { method: 'POST', data }),
  updatePipeline: (teamId, pipelineId, data) =>
    request(`/teams/${teamId}/delivery/pipelines/${pipelineId}/`, {
      method: 'PATCH',
      data,
    }),
  removePipeline: (teamId, pipelineId, params) =>
    request(`/teams/${teamId}/delivery/pipelines/${pipelineId}/`, {
      method: 'DELETE',
      params,
    }),
  runPipeline: (teamId, pipelineId, data) =>
    request(`/teams/${teamId}/delivery/pipelines/${pipelineId}/run/`, {
      method: 'POST',
      data,
    }),
  branchOptions: (teamId, pipelineId, params) =>
    request(`/teams/${teamId}/delivery/pipelines/${pipelineId}/branches/`, { params }),
  deployments: (teamId, params) =>
    request(`/teams/${teamId}/delivery/deployments/`, { params }),
  deployment: (teamId, deploymentId, params) =>
    request(`/teams/${teamId}/delivery/deployments/${deploymentId}/`, { params }),
  log: (teamId, deploymentId, params) =>
    request(`/teams/${teamId}/delivery/deployments/${deploymentId}/log/`, {
      params,
    }),
  cancel: (teamId, deploymentId, data) =>
    request(`/teams/${teamId}/delivery/deployments/${deploymentId}/cancel/`, {
      method: 'POST',
      data: data || {},
    }),
  rollback: (teamId, deploymentId, data) =>
    request(`/teams/${teamId}/delivery/deployments/${deploymentId}/rollback/`, {
      method: 'POST',
      data: data || {},
    }),
}
