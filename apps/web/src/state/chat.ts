import type { Citation, EscalationInfo, FinalPayload, StoredMessage } from '@/api/types'

export interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
  streaming?: boolean
  failed?: boolean
  abstained?: boolean
}

export interface ChatState {
  conversationId: string | null
  messages: Message[]
  activity: string | null
  busy: boolean
  error: string | null
  escalation: EscalationInfo | null
}

export type Action =
  | { type: 'sent'; id: string; text: string }
  | { type: 'conversation'; id: string }
  | { type: 'status'; text: string }
  | { type: 'token'; text: string }
  | { type: 'reset' }
  | { type: 'escalation'; info: EscalationInfo }
  | { type: 'final'; payload: FinalPayload }
  | { type: 'failed'; message: string }
  | { type: 'stopped' }
  | { type: 'loaded'; conversationId: string; messages: StoredMessage[] }
  | { type: 'clear' }

export const initialState: ChatState = {
  conversationId: null,
  messages: [],
  activity: null,
  busy: false,
  error: null,
  escalation: null,
}

function updateLast(messages: Message[], change: (m: Message) => Message): Message[] {
  const last = messages[messages.length - 1]
  if (!last || last.role !== 'assistant') return messages
  return [...messages.slice(0, -1), change(last)]
}

export function chatReducer(state: ChatState, action: Action): ChatState {
  switch (action.type) {
    case 'sent':
      return {
        ...state,
        busy: true,
        error: null,
        activity: 'Thinking…',
        messages: [
          ...state.messages,
          { id: action.id, role: 'user', content: action.text, citations: [] },
          { id: `${action.id}-a`, role: 'assistant', content: '', citations: [], streaming: true },
        ],
      }
    case 'conversation':
      return { ...state, conversationId: action.id }
    case 'status':
      return { ...state, activity: action.text }
    case 'token':
      return {
        ...state,
        activity: null,
        messages: updateLast(state.messages, (m) => ({ ...m, content: m.content + action.text })),
      }
    case 'reset':
      // The model discarded what it streamed (it went on to call a tool).
      return { ...state, messages: updateLast(state.messages, (m) => ({ ...m, content: '' })) }
    case 'escalation':
      return { ...state, escalation: action.info }
    case 'final':
      return {
        ...state,
        busy: false,
        activity: null,
        messages: updateLast(state.messages, (m) => ({
          ...m,
          content: action.payload.answer,
          citations: action.payload.citations,
          failed: action.payload.failed,
          abstained: action.payload.abstained,
          streaming: false,
        })),
      }
    case 'failed':
    case 'stopped': {
      const text = action.type === 'failed' ? action.message : null
      const last = state.messages[state.messages.length - 1]
      // Drop an empty placeholder; keep whatever was already streamed.
      const messages =
        last?.role === 'assistant' && last.content === ''
          ? state.messages.slice(0, -1)
          : updateLast(state.messages, (m) => ({ ...m, streaming: false }))
      return { ...state, busy: false, activity: null, error: text, messages }
    }
    case 'loaded':
      return {
        ...initialState,
        conversationId: action.conversationId,
        messages: action.messages.map((m) => ({
          id: m.id,
          role: m.role,
          content: m.content,
          citations: m.citations,
        })),
      }
    case 'clear':
      return initialState
  }
}
