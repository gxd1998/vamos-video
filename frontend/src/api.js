const TOKEN_KEY = 'vamos_cinema_private_token'

let authExpiredHandler = null

export function setAuthExpiredHandler(fn) {
  authExpiredHandler = fn
}

export function getPrivateToken() {
  return sessionStorage.getItem(TOKEN_KEY) || ''
}

export function setPrivateToken(token) {
  if (token) {
    sessionStorage.setItem(TOKEN_KEY, token)
  } else {
    sessionStorage.removeItem(TOKEN_KEY)
  }
}

export async function apiFetch(path, options = {}) {
  const token = getPrivateToken()
  const headers = { ...(options.headers || {}) }
  if (token) {
    headers['X-Private-Token'] = token
  }
  if (options.body && !(options.body instanceof FormData) && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json'
  }
  const resp = await fetch(path, {
    credentials: 'same-origin',
    ...options,
    headers,
  })
  const contentType = resp.headers.get('content-type') || ''
  const data = contentType.includes('application/json') ? await resp.json() : await resp.text()
  if (resp.status === 401 && !options.skipAuthRedirect) {
    if (typeof authExpiredHandler === 'function') {
      authExpiredHandler()
    }
  }
  if (!resp.ok) {
    const msg = typeof data === 'object' && data?.detail ? data.detail : `请求失败 (${resp.status})`
    throw new Error(msg)
  }
  return data
}

export function withPt(url) {
  if (!url) return ''
  const token = getPrivateToken()
  if (!token || url.includes('pt=')) return url
  return url + (url.includes('?') ? '&' : '?') + 'pt=' + encodeURIComponent(token)
}
