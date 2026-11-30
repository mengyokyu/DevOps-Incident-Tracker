export type Application = {
  id: number
  name: string
  environment: string
  description: string
}
export type Service = {
  id: number
  name: string
  description: string
  active_incidents: number
}
export type Member = {
  id: number
  name: string
  role: string
  email: string
  active_incidents: number
}
export type Incident = {
  id: number
  app_id: number
  title: string
  description: string
  priority: string
  status: string
  service_id: number
  category: string
  assignee_id: number | null
  assignee: string
  created_at: string
}

const TOKEN_KEY = 'pulse-token'

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setToken(token: string | null) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    // Storage can be blocked; the session then lasts until the page is closed.
  }
}

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message)
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const token = getToken()
  if (token) headers.Authorization = 'Bearer ' + token
  const response = await fetch('/api' + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    let message = 'Request failed'
    try {
      const { detail } = await response.json()
      // Validation errors come back as a list; a plain message is a string.
      message = typeof detail === 'string' ? detail : 'Please check the values you entered'
    } catch {
      // Not JSON (for example a gateway error); keep the generic message.
    }
    throw new ApiError(message, response.status)
  }
  return response.status === 204 ? (undefined as T) : response.json()
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body: unknown) => request<T>('POST', path, body),
  patch: <T>(path: string, body: unknown) => request<T>('PATCH', path, body),
  remove: (path: string) => request<void>('DELETE', path),
  login: (password: string) =>
    request<{ token: string }>('POST', '/login', { password }).then((r) => r.token),
}
