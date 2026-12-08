const BASE = '/api/v1'
const TOKEN_KEY = 'collab_token'

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

function authHeaders() {
  const headers = {}
  if (getToken()) headers.Authorization = `Token ${getToken()}`
  return headers
}

/** 把 DRF 的 detail（字符串 / 数组 / 字段字典）摊平成一句话，避免只看到笼统的提示。 */
export function describeDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map(describeDetail).filter(Boolean).join('；')
  }
  if (typeof detail === 'object') {
    return Object.entries(detail)
      .map(([field, value]) => {
        const text = describeDetail(value)
        if (!text) return ''
        if (field === 'detail' || field === 'non_field_errors') return text
        return `${field}: ${text}`
      })
      .filter(Boolean)
      .join('；')
  }
  return String(detail)
}

function normalizeError(response, payload) {
  const message = payload?.message || `请求失败 (${response.status})`
  const reason = describeDetail(payload?.detail)
  const error = new Error(reason ? `${message}（${reason}）` : message)
  error.code = payload?.code || 'REQUEST_FAILED'
  error.status = response.status
  error.detail = payload?.detail
  return error
}

export async function request(path, { method = 'GET', data, params } = {}) {
  const url = new URL(BASE + path, window.location.origin)
  if (params) {
    Object.entries(params).forEach(([key, value]) => {
      if (value !== '' && value !== null && value !== undefined) {
        url.searchParams.set(key, value)
      }
    })
  }

  const headers = authHeaders()
  if (data !== undefined) headers['Content-Type'] = 'application/json'

  let response
  try {
    response = await fetch(url.toString(), {
      method,
      headers,
      body: data === undefined ? undefined : JSON.stringify(data),
    })
  } catch {
    const error = new Error('无法连接服务，请确认后端已启动')
    error.code = 'NETWORK_ERROR'
    throw error
  }

  if (response.status === 204) return null

  let payload = null
  try {
    payload = await response.json()
  } catch {
    payload = null
  }

  if (!response.ok) throw normalizeError(response, payload)
  return payload
}

/** 富文本图片/视频上传：走 multipart，不设 Content-Type，交给浏览器带 boundary。 */
export async function upload(path, file) {
  const url = new URL(BASE + path, window.location.origin)
  const body = new FormData()
  body.append('file', file)

  let response
  try {
    response = await fetch(url.toString(), {
      method: 'POST',
      headers: authHeaders(),
      body,
    })
  } catch {
    const error = new Error('无法连接服务，请确认后端已启动')
    error.code = 'NETWORK_ERROR'
    throw error
  }

  let payload = null
  try {
    payload = await response.json()
  } catch {
    payload = null
  }

  if (!response.ok) throw normalizeError(response, payload)
  return payload
}
