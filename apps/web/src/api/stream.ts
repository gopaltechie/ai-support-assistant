import { ApiError, BASE, toApiError } from './http'
import type { ChatEvent, EscalationInfo, FinalPayload } from './types'

/** Splits a text buffer into complete SSE frames, returning the unparsed remainder. */
export function splitFrames(buffer: string): { frames: string[]; rest: string } {
  const normalised = buffer.replace(/\r\n/g, '\n')
  const parts = normalised.split('\n\n')
  const rest = parts.pop() ?? ''
  return { frames: parts.filter((p) => p.trim() !== ''), rest }
}

/** Parses one SSE frame. Unknown events and malformed data are skipped, never thrown. */
export function parseFrame(frame: string): ChatEvent | null {
  let name = 'message'
  const data: string[] = []
  for (const line of frame.split('\n')) {
    if (line.startsWith(':')) continue
    if (line.startsWith('event:')) name = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  let payload: unknown
  try {
    payload = JSON.parse(data.join('\n'))
  } catch {
    return null
  }
  if (typeof payload !== 'object' || payload === null) return null
  const body = payload as Record<string, unknown>
  switch (name) {
    case 'conversation':
      return typeof body.conversation_id === 'string'
        ? { type: 'conversation', conversation_id: body.conversation_id }
        : null
    case 'status':
      return typeof body.text === 'string' ? { type: 'status', text: body.text } : null
    case 'token':
      return typeof body.text === 'string' ? { type: 'token', text: body.text } : null
    case 'reset':
      return { type: 'reset' }
    case 'escalation':
      return { type: 'escalation', data: body as unknown as EscalationInfo }
    case 'final':
      return { type: 'final', data: body as unknown as FinalPayload }
    case 'error':
      return { type: 'error', code: typeof body.code === 'string' ? body.code : 'error' }
    default:
      return null
  }
}

export async function* streamChat(
  message: string,
  conversationId: string | null,
  signal: AbortSignal,
): AsyncGenerator<ChatEvent> {
  let response: Response
  try {
    response = await fetch(`${BASE}/v1/chat/stream`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ message, conversation_id: conversationId }),
      signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'network', 'Could not reach the server. Check your connection.')
  }
  if (!response.ok) throw await toApiError(response)
  if (!response.body) throw new ApiError(0, 'network', 'The server sent an empty response.')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const { frames, rest } = splitFrames(buffer)
      buffer = rest
      for (const frame of frames) {
        const event = parseFrame(frame)
        if (event) yield event
      }
    }
    buffer += decoder.decode()
    const tail = parseFrame(buffer.replace(/\r\n/g, '\n'))
    if (buffer.trim() && tail) yield tail
  } finally {
    reader.releaseLock()
  }
}
