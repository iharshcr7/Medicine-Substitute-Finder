import axios from 'axios'

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'

export const ADMIN_TOKEN_KEY = 'medfinder_admin_token'

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 20000,
})

// Bearer token for protected admin operations; public endpoints ignore it.
apiClient.interceptors.request.use((config) => {
  try {
    const token = sessionStorage.getItem(ADMIN_TOKEN_KEY)
    if (token) config.headers.Authorization = `Bearer ${token}`
  } catch {
    // storage unavailable: no token is attached
  }
  return config
})

/** Drop empty query values so the backend sees only real filters. */
export function compactParams(params = {}) {
  return Object.fromEntries(
    Object.entries(params).filter(
      ([, value]) => value !== '' && value !== null && value !== undefined,
    ),
  )
}

/** Human-readable API error, without leaking request internals. */
export function apiErrorMessage(error) {
  if (!error) return 'Unexpected error'
  if (error.code === 'ERR_CANCELED') return 'Request cancelled'
  if (error.code === 'ERR_NETWORK') {
    return `Cannot reach the API at ${API_BASE_URL}. Is the backend running?`
  }
  const detail = error.response?.data?.detail
  if (Array.isArray(detail)) {
    return detail.map((item) => item.msg || JSON.stringify(item)).join('; ')
  }
  if (typeof detail === 'string') return detail
  if (error.response?.status === 404) return 'Medicine not found in the catalogue.'
  return error.message || 'Unexpected API error'
}
