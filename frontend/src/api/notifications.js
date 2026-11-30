import { request } from './http'

export const notificationApi = {
  list: (params) => request('/notifications/', { params }),
  unreadCount: () => request('/notifications/unread-count/'),
  markRead: (id) => request(`/notifications/${id}/read/`, { method: 'POST' }),
  markAllRead: () => request('/notifications/read-all/', { method: 'POST' }),
}
