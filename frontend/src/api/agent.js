import { request } from './http'

// 智能体平台：智能体是产品对象（名称/英文名/标签/Prompt/模型/发布状态）
export const agentApi = {
  list: (teamId, params) => request(`/teams/${teamId}/agents/`, { params }),
  create: (teamId, data) =>
    request(`/teams/${teamId}/agents/`, { method: 'POST', data }),
  detail: (teamId, agentId) =>
    request(`/teams/${teamId}/agents/${agentId}/`),
  update: (teamId, agentId, data) =>
    request(`/teams/${teamId}/agents/${agentId}/`, { method: 'PATCH', data }),
  remove: (teamId, agentId) =>
    request(`/teams/${teamId}/agents/${agentId}/`, { method: 'DELETE' }),
  // action: publish / archive / draft；publish 可带 {bump, major, minor, note}
  publish: (teamId, agentId, action, data) =>
    request(`/teams/${teamId}/agents/${agentId}/publish/${action}/`, {
      method: 'POST',
      data: data || {},
    }),
  star: (teamId, agentId) =>
    request(`/teams/${teamId}/agents/${agentId}/star/`, { method: 'POST' }),
  unstar: (teamId, agentId) =>
    request(`/teams/${teamId}/agents/${agentId}/star/`, { method: 'DELETE' }),
  preview: (teamId, agentId, message) =>
    request(`/teams/${teamId}/agents/${agentId}/preview/`, {
      method: 'POST',
      data: { message },
    }),
  // 平台化：版本 / manifest / 度量 / 调用流水
  versions: (teamId, agentId) =>
    request(`/teams/${teamId}/agents/${agentId}/versions/`),
  manifest: (teamId, agentId) =>
    request(`/teams/${teamId}/agents/${agentId}/manifest/`),
  metrics: (teamId, agentId, days = 30) =>
    request(`/teams/${teamId}/agents/${agentId}/metrics/`, {
      params: { days },
    }),
  invocations: (teamId, agentId) =>
    request(`/teams/${teamId}/agents/${agentId}/invocations/`),
  // 配置面资产：MCP 目录、系统提示词模板、能力模块
  catalog: (teamId) => request(`/teams/${teamId}/agents/catalog/`),
  promptTemplates: {
    list: (teamId, params) =>
      request(`/teams/${teamId}/agents/prompt-templates/`, { params }),
    create: (teamId, data) =>
      request(`/teams/${teamId}/agents/prompt-templates/`, {
        method: 'POST',
        data,
      }),
    update: (teamId, templateId, data) =>
      request(`/teams/${teamId}/agents/prompt-templates/${templateId}/`, {
        method: 'PATCH',
        data,
      }),
    remove: (teamId, templateId) =>
      request(`/teams/${teamId}/agents/prompt-templates/${templateId}/`, {
        method: 'DELETE',
      }),
  },
  modules: {
    list: (teamId, params) =>
      request(`/teams/${teamId}/agents/modules/`, { params }),
    create: (teamId, data) =>
      request(`/teams/${teamId}/agents/modules/`, { method: 'POST', data }),
    update: (teamId, moduleId, data) =>
      request(`/teams/${teamId}/agents/modules/${moduleId}/`, {
        method: 'PATCH',
        data,
      }),
    remove: (teamId, moduleId) =>
      request(`/teams/${teamId}/agents/modules/${moduleId}/`, {
        method: 'DELETE',
      }),
  },
}
