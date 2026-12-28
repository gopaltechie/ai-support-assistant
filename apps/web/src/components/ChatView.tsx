import { useEffect, useRef, useState } from 'react'
import type { Citation, User } from '@/api/types'
import { CitationDialog } from '@/components/CitationDialog'
import { Composer } from '@/components/Composer'
import { EscalationBanner } from '@/components/EscalationBanner'
import { MessageBubble } from '@/components/MessageBubble'
import { useChat } from '@/hooks/useChat'

const PUBLIC_STARTERS = [
  'How long do I have to return a Lumio Hub?',
  'What does the amber light on the hub mean?',
  'What does the warranty cover?',
]
const CUSTOMER_STARTERS = ['Where is my order?', 'When does my subscription renew?', ...PUBLIC_STARTERS.slice(0, 1)]

export function ChatView({
  user,
  chat,
}: {
  user: User | null
  chat: ReturnType<typeof useChat>
}) {
  const { state, send, stop, leaveContact } = chat
  const [citation, setCitation] = useState<Citation | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const starters = user?.verified_customer ? CUSTOMER_STARTERS : PUBLIC_STARTERS

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [state.messages, state.escalation, state.error])

  return (
    <div className="mx-auto flex h-full w-full max-w-3xl flex-col">
      <div
        className="flex-1 space-y-6 overflow-y-auto px-4 py-6"
        role="log"
        aria-live="polite"
        aria-label="Conversation"
      >
        {state.messages.length === 0 ? (
          <div className="mt-16 text-center">
            <h2 className="text-xl font-semibold">How can we help?</h2>
            <p className="mx-auto mt-2 max-w-md text-sm text-muted-foreground">
              Ask about products, returns and shipping. Answers cite their sources.
              {user?.verified_customer
                ? ' You are signed in, so you can also ask about your own orders and subscription.'
                : ' Sign in to ask about your own orders and subscription.'}
            </p>
            <div className="mt-6 flex flex-wrap justify-center gap-2">
              {starters.map((question) => (
                <button
                  key={question}
                  type="button"
                  onClick={() => void send(question)}
                  className="rounded-full border bg-background px-3.5 py-1.5 text-sm transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                >
                  {question}
                </button>
              ))}
            </div>
          </div>
        ) : (
          state.messages.map((message) => (
            <MessageBubble
              key={message.id}
              message={message}
              activity={state.activity}
              onCite={setCitation}
            />
          ))
        )}
        {state.escalation && (
          <EscalationBanner key={state.escalation.handoff_id} info={state.escalation} onLeaveContact={leaveContact} />
        )}
        {state.error && (
          <p
            role="alert"
            className="rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive"
          >
            {state.error}
          </p>
        )}
        <div ref={bottom} />
      </div>
      <div className="border-t bg-background/80 px-4 py-3 backdrop-blur">
        <Composer busy={state.busy} onSend={(text) => void send(text)} onStop={stop} />
        <p className="mt-2 text-center text-xs text-muted-foreground">
          AI answers can be wrong. Check the cited sources, or talk to a human.
        </p>
      </div>
      <CitationDialog citation={citation} onClose={() => setCitation(null)} />
    </div>
  )
}
