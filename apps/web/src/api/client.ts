import { request } from './http'
import type {
  Handoff,
  HandoffDetail,
  HandoffStatus,
  StoredMessage,
  User,
} from './types'

export const api = {
  me: () => request<User | null>('/v1/auth/me'),
  login: (username: string, password: string) =>
    request<User>('/v1/auth/login', { body: { username, password } }),
  logout: () => request<void>('/v1/auth/logout', { method: 'POST', body: {} }),

  messages: (conversationId: string) =>
    request<StoredMessage[]>(`/v1/conversations/${conversationId}/messages`),
  escalate: (conversationId: string, note?: string) =>
    request<HandoffStatus>(`/v1/conversations/${conversationId}/escalate`, {
      body: { note: note ?? null },
    }),
  handoff: (conversationId: string) =>
    request<HandoffStatus>(`/v1/conversations/${conversationId}/handoff`),
  leaveContact: (conversationId: string, email: string) =>
    request<HandoffStatus>(`/v1/conversations/${conversationId}/handoff/contact`, {
      body: { email },
    }),

  queue: (status: 'open' | 'claimed' | 'resolved') =>
    request<Handoff[]>(`/v1/agent/handoffs?status=${status}`),
  handoffDetail: (id: string) => request<HandoffDetail>(`/v1/agent/handoffs/${id}`),
  claim: (id: string) => request<Handoff>(`/v1/agent/handoffs/${id}/claim`, { method: 'POST', body: {} }),
  resolve: (id: string, note: string) =>
    request<Handoff>(`/v1/agent/handoffs/${id}/resolve`, { body: { note } }),
  rate: (messageId: string, rating: 'up' | 'down', note = '') =>
    request<void>(`/v1/agent/messages/${messageId}/feedback`, { body: { rating, note } }),
}
