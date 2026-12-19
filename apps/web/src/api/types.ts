export interface User {
  username: string
  display_name: string
  role: 'customer' | 'agent' | 'admin'
  verified_customer: boolean
}

export interface Citation {
  index: number
  document_title: string
  source_path: string
  location: string
  snippet: string
}

export interface EscalationInfo {
  handoff_id: string
  reason: string
  needs_contact: boolean
  expected_response: string
}

export interface HandoffStatus extends Omit<EscalationInfo, 'handoff_id'> {
  handoff_id: string
  status: 'open' | 'claimed' | 'resolved'
  created: boolean
}

export interface FinalPayload {
  answer: string
  citations: Citation[]
  grounded: boolean
  abstained: boolean
  failed: boolean
}

export interface StoredMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
  created_at: string
}

export type ChatEvent =
  | { type: 'conversation'; conversation_id: string }
  | { type: 'status'; text: string }
  | { type: 'token'; text: string }
  | { type: 'reset' }
  | { type: 'escalation'; data: EscalationInfo }
  | { type: 'final'; data: FinalPayload }
  | { type: 'error'; code: string }

export interface Handoff {
  id: string
  conversation_id: string
  reason: string
  priority: 'low' | 'normal' | 'high' | 'urgent'
  status: 'open' | 'claimed' | 'resolved'
  intent: string
  summary: string
  tried: string[]
  sources: string[]
  created_at: string
  customer_id: string | null
  contact_email: string | null
  needs_contact: boolean
  claimed_by: string | null
  resolution_note: string | null
}

export interface TranscriptMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
  created_at: string
  /** An AI draft written for staff; the customer never saw it. */
  shadow?: boolean
}

export interface HandoffDetail {
  handoff: Handoff
  transcript: TranscriptMessage[]
}
