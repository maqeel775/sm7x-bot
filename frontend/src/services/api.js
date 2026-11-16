// One place for every call to the Python backend.
// In development Vite forwards /api to http://localhost:8000 (see vite.config.js).

const BASE = import.meta.env.VITE_API_BASE || '/api'

// Pulls a readable message out of an error response.
// FastAPI sends { detail: "text" } or, for invalid input, { detail: [{ loc, msg }, ...] }.
function readMessage(data) {
  if (!data) return ''
  const detail = data.detail ?? data.message
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0]
    const field = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : ''
    const text = String(first.msg || '').replace(/^Value error, /, '')
    return field && field !== 'body' ? `${field}: ${text}` : text
  }
  return ''
}

async function request(path, { method = 'GET', body } = {}) {
  const res = await fetch(BASE + path, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    credentials: 'include',
    body: body ? JSON.stringify(body) : undefined,
  })

  let data = null
  try {
    data = await res.json()
  } catch {
    // response had no JSON body
  }

  if (!res.ok) {
    const error = new Error(readMessage(data) || `Request failed (${res.status})`)
    error.status = res.status
    error.data = data
    throw error
  }
  return data
}

export const api = {
  get: (path) => request(path),
  post: (path, body) => request(path, { method: 'POST', body }),
  put: (path, body) => request(path, { method: 'PUT', body }),
  delete: (path) => request(path, { method: 'DELETE' }),
}
