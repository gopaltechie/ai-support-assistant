/** Thin fetch wrapper: same-origin cookies, RFC 7807 errors, and nothing that logs payloads. */

export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

const BASE = import.meta.env.VITE_API_BASE ?? ''

export async function toApiError(response: Response): Promise<ApiError> {
  let code = 'http_error'
  let message = `The request failed (${response.status}).`
  try {
    const body = (await response.json()) as { code?: string; detail?: string }
    if (typeof body.code === 'string') code = body.code
    if (typeof body.detail === 'string') message = body.detail
  } catch {
    // Non-JSON error bodies (a proxy, a crash page) keep the generic message.
  }
  return new ApiError(response.status, code, message)
}

export async function request<T>(
  path: string,
  init: { method?: string; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      method: init.method ?? (init.body === undefined ? 'GET' : 'POST'),
      credentials: 'include',
      headers: init.body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal: init.signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'network', 'Could not reach the server. Check your connection.')
  }
  if (!response.ok) throw await toApiError(response)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export { BASE }
