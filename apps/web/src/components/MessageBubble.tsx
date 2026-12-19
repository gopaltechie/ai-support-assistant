import { AlertTriangle, Bot } from 'lucide-react'
import type { Citation } from '@/api/types'
import { RichText } from '@/lib/richtext'
import { cn } from '@/lib/utils'
import type { Message } from '@/state/chat'

export function MessageBubble({
  message,
  activity,
  onCite,
}: {
  message: Message
  activity: string | null
  onCite: (citation: Citation) => void
}) {
  if (message.role === 'user') {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-sm whitespace-pre-wrap text-primary-foreground">
          {message.content}
        </div>
      </div>
    )
  }

  const pickCitation = (index: number) => {
    const found = message.citations.find((c) => c.index === index)
    if (found) onCite(found)
  }
  const waiting = message.streaming && message.content === ''

  return (
    <div className="flex gap-3">
      <div
        aria-hidden
        className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground"
      >
        <Bot className="size-4" />
      </div>
      <div className="min-w-0 max-w-[85%] flex-1 text-sm">
        {waiting ? (
          <p className="flex items-center gap-2 text-muted-foreground" role="status">
            <span className="flex gap-1" aria-hidden>
              <span className="size-1.5 animate-bounce rounded-full bg-current [animation-delay:-0.3s]" />
              <span className="size-1.5 animate-bounce rounded-full bg-current [animation-delay:-0.15s]" />
              <span className="size-1.5 animate-bounce rounded-full bg-current" />
            </span>
            {activity ?? 'Thinking…'}
          </p>
        ) : (
          <>
            <div className={cn(message.failed && 'text-muted-foreground')}>
              <RichText
                text={message.content}
                onCite={pickCitation}
                maxCitation={message.citations.length}
              />
              {message.streaming && (
                <span className="ml-0.5 inline-block h-4 w-0.5 animate-pulse bg-foreground align-middle" />
              )}
            </div>
            {message.failed && (
              <p className="mt-2 flex items-center gap-1.5 text-xs text-amber-600 dark:text-amber-500">
                <AlertTriangle className="size-3.5" /> This answer could not be completed.
              </p>
            )}
            {message.citations.length > 0 && (
              <ul className="mt-3 flex flex-wrap gap-1.5" aria-label="Sources">
                {message.citations.map((c) => (
                  <li key={c.index}>
                    <button
                      type="button"
                      onClick={() => onCite(c)}
                      className="inline-flex max-w-56 items-center gap-1.5 rounded-full border bg-background px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                    >
                      <span className="flex size-4 items-center justify-center rounded-full bg-primary/10 text-[0.65rem] font-medium text-primary">
                        {c.index}
                      </span>
                      <span className="truncate">{c.document_title}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </div>
  )
}
