import { ArrowUp, Square } from 'lucide-react'
import { useRef, useState, type KeyboardEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { MAX_MESSAGE_CHARS } from '@/hooks/useChat'

export function Composer({
  busy,
  onSend,
  onStop,
}: {
  busy: boolean
  onSend: (text: string) => void
  onStop: () => void
}) {
  const [value, setValue] = useState('')
  const ref = useRef<HTMLTextAreaElement>(null)
  const over = value.length > MAX_MESSAGE_CHARS
  const canSend = value.trim() !== '' && !over && !busy

  const submit = () => {
    if (!canSend) return
    onSend(value)
    setValue('')
    ref.current?.focus()
  }
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
      className="relative"
    >
      <label htmlFor="message" className="sr-only">
        Message
      </label>
      <Textarea
        id="message"
        ref={ref}
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={onKey}
        placeholder="Ask about orders, returns, setup…"
        rows={2}
        className="max-h-40 min-h-[3.25rem] resize-none pr-14"
        aria-invalid={over}
        autoFocus
      />
      {busy ? (
        <Button
          type="button"
          size="icon"
          variant="secondary"
          onClick={onStop}
          className="absolute right-2 bottom-2"
          aria-label="Stop generating"
        >
          <Square className="size-3.5 fill-current" />
        </Button>
      ) : (
        <Button
          type="submit"
          size="icon"
          disabled={!canSend}
          className="absolute right-2 bottom-2"
          aria-label="Send message"
        >
          <ArrowUp className="size-4" />
        </Button>
      )}
      {value.length > MAX_MESSAGE_CHARS * 0.8 && (
        <p className={`mt-1 text-right text-xs ${over ? 'text-destructive' : 'text-muted-foreground'}`}>
          {value.length} / {MAX_MESSAGE_CHARS}
        </p>
      )}
    </form>
  )
}
