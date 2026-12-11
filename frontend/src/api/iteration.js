import { request } from './http'

export const iterationApi = {
  list: (teamId, params) =>
    request(`/teams/${teamId}/iterations/`, { params }),
  detail: (teamId, iterationId) =>
    request(`/teams/${teamId}/iterations/${iterationId}/`),
  create: (teamId, data) =>
    request(`/teams/${teamId}/iterations/`, { method: 'POST', data }),
  update: (teamId, iterationId, data) =>
    request(`/teams/${teamId}/iterations/${iterationId}/`, {
      method: 'PATCH',
      data,
    }),
  remove: (teamId, iterationId) =>
    request(`/teams/${teamId}/iterations/${iterationId}/`, {
      method: 'DELETE',
    }),
}
