import { request } from './http'

// 能力外接：团队侧只做发现、授权与审计，端点与工具由后端注册表定义
export const mcpApi = {
  catalog: (teamId) => request(`/teams/${teamId}/mcp/catalog/`),
  tokens: (teamId, scope = 'mine') =>
    request(`/teams/${teamId}/mcp/tokens/`, { params: { scope } }),
  createToken: (teamId, data) =>
    request(`/teams/${teamId}/mcp/tokens/`, { method: 'POST', data }),
  revokeToken: (teamId, tokenId) =>
    request(`/teams/${teamId}/mcp/tokens/${tokenId}/`, { method: 'DELETE' }),
  invocations: (teamId, params) =>
    request(`/teams/${teamId}/mcp/invocations/`, { params }),
}
