import { Check, ThumbsDown, ThumbsUp } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { api } from '@/api/client'
import type { Handoff, HandoffDetail } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { describeError } from '@/hooks/useChat'
import { cn } from '@/lib/utils'

type Tab = 'open' | 'claimed' | 'resolved'
const TABS: Tab[] = ['open', 'claimed', 'resolved']
const PRIORITY_STYLE: Record<Handoff['priority'], string> = {
  urgent: 'bg-destructive/15 text-destructive',
  high: 'bg-amber-500/15 text-amber-700 dark:text-amber-400',
  normal: 'bg-muted text-muted-foreground',
  low: 'bg-muted text-muted-foreground',
}

const label = (value: string) => value.replace(/_/g, ' ')

export function AgentDesk() {
  const [tab, setTab] = useState<Tab>('open')
  const [queue, setQueue] = useState<Handoff[] | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      setQueue(await api.queue(tab))
      setError(null)
    } catch (e) {
      setError(describeError(e))
    }
  }, [tab])

  useEffect(() => {
    // Fetch on mount, then poll: synchronising with the server is what effects are for.
    // oxlint-disable-next-line react/set-state-in-effect
    void refresh()
    const timer = setInterval(() => void refresh(), 15_000)
    return () => clearInterval(timer)
  }, [refresh])

  return (
    <div className="mx-auto grid h-full w-full max-w-6xl gap-4 p-4 md:grid-cols-[22rem_1fr]">
      <section aria-label="Queue" className="flex min-h-0 flex-col rounded-xl border">
        <div role="tablist" className="flex border-b p-1">
          {TABS.map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={tab === t}
              onClick={() => {
                setTab(t)
                setSelected(null)
              }}
              className={cn(
                'flex-1 rounded-lg px-3 py-1.5 text-sm capitalize transition-colors',
                tab === t ? 'bg-muted font-medium' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {t}
            </button>
          ))}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {error && (
            <p role="alert" className="p-3 text-sm text-destructive">
              {error}
            </p>
          )}
          {queue?.length === 0 && (
            <p className="p-6 text-center text-sm text-muted-foreground">Nothing here.</p>
          )}
          <ul>
            {queue?.map((h) => (
              <li key={h.id}>
                <button
                  onClick={() => setSelected(h.id)}
                  aria-current={selected === h.id}
                  className={cn(
                    'w-full space-y-1 border-b p-3 text-left text-sm transition-colors hover:bg-muted/50',
                    selected === h.id && 'bg-muted',
                  )}
                >
                  <span className="flex items-center gap-2">
                    <Badge className={cn('capitalize', PRIORITY_STYLE[h.priority])} variant="secondary">
                      {h.priority}
                    </Badge>
                    <span className="font-medium capitalize">{label(h.reason)}</span>
                  </span>
                  <span className="line-clamp-2 text-muted-foreground">{h.summary}</span>
                  <span className="block text-xs text-muted-foreground">
                    {new Date(h.created_at).toLocaleString()} · {h.customer_id ?? 'anonymous'}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section aria-label="Handoff" className="min-h-0 overflow-y-auto rounded-xl border">
        {selected ? (
          <HandoffPanel key={selected} id={selected} onChanged={() => void refresh()} />
        ) : (
          <p className="p-10 text-center text-sm text-muted-foreground">
            Select a handoff to see the conversation and what the assistant already tried.
          </p>
        )}
      </section>
    </div>
  )
}

function HandoffPanel({ id, onChanged }: { id: string; onChanged: () => void }) {
  const [detail, setDetail] = useState<HandoffDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const [rated, setRated] = useState<Record<string, 'up' | 'down'>>({})

  const load = useCallback(async () => {
    try {
      setDetail(await api.handoffDetail(id))
    } catch (e) {
      setError(describeError(e))
    }
  }, [id])
  useEffect(() => {
    // oxlint-disable-next-line react/set-state-in-effect
    void load()
  }, [load])

  const act = async (action: () => Promise<unknown>) => {
    setError(null)
    try {
      await action()
      await load()
      onChanged()
    } catch (e) {
      setError(describeError(e))
    }
  }

  if (!detail) {
    return error ? (
      <p role="alert" className="p-4 text-sm text-destructive">
        {error}
      </p>
    ) : (
      <p className="p-4 text-sm text-muted-foreground">Loading…</p>
    )
  }
  const { handoff, transcript } = detail

  return (
    <div className="space-y-5 p-5">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge className={cn('capitalize', PRIORITY_STYLE[handoff.priority])} variant="secondary">
            {handoff.priority}
          </Badge>
          <h2 className="text-lg font-semibold capitalize">{label(handoff.reason)}</h2>
          <Badge variant="outline" className="capitalize">
            {handoff.status}
          </Badge>
        </div>
        <p className="text-sm">{handoff.summary}</p>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-muted-foreground">Topic</dt>
          <dd className="capitalize">{label(handoff.intent)}</dd>
          <dt className="text-muted-foreground">Customer</dt>
          <dd>{handoff.customer_id ?? 'Anonymous visitor'}</dd>
          <dt className="text-muted-foreground">Contact</dt>
          <dd>{handoff.contact_email ?? 'None left'}</dd>
          {handoff.tried.length > 0 && (
            <>
              <dt className="text-muted-foreground">Already tried</dt>
              <dd>{handoff.tried.join(' · ')}</dd>
            </>
          )}
          {handoff.sources.length > 0 && (
            <>
              <dt className="text-muted-foreground">Sources cited</dt>
              <dd>{handoff.sources.join(', ')}</dd>
            </>
          )}
          {handoff.resolution_note && (
            <>
              <dt className="text-muted-foreground">Resolution</dt>
              <dd>{handoff.resolution_note}</dd>
            </>
          )}
        </dl>
      </header>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {handoff.status === 'open' && (
        <Button onClick={() => void act(() => api.claim(id))}>Claim this handoff</Button>
      )}
      {handoff.status === 'claimed' && (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault()
            void act(() => api.resolve(id, note)).then(() => setNote(''))
          }}
        >
          <label htmlFor="resolution" className="text-sm font-medium">
            Resolution note
          </label>
          <Textarea
            id="resolution"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="What was done for the customer?"
            maxLength={1000}
            required
          />
          <Button type="submit" disabled={note.trim() === ''}>
            <Check className="size-4" /> Resolve
          </Button>
        </form>
      )}

      <section aria-label="Transcript" className="space-y-3 border-t pt-4">
        <h3 className="text-sm font-medium">Transcript</h3>
        {transcript.map((m) => (
          <div key={m.id} className={cn('flex gap-2', m.role === 'user' && 'justify-end')}>
            <div
              className={cn(
                'max-w-[85%] rounded-xl px-3 py-2 text-sm whitespace-pre-wrap',
                m.role === 'user' ? 'bg-primary text-primary-foreground' : 'bg-muted',
                m.shadow && 'border border-dashed border-primary/40 bg-primary/5',
              )}
            >
              {m.shadow && (
                <span className="mb-1 block text-xs font-medium text-primary">
                  AI draft, not sent to the customer
                </span>
              )}
              {m.content}
            </div>
            {m.role === 'assistant' && (
              <div className="flex items-start gap-0.5">
                {(['up', 'down'] as const).map((rating) => (
                  <Button
                    key={rating}
                    size="icon-sm"
                    variant={rated[m.id] === rating ? 'secondary' : 'ghost'}
                    aria-label={`Rate this answer ${rating === 'up' ? 'helpful' : 'unhelpful'}`}
                    aria-pressed={rated[m.id] === rating}
                    onClick={() =>
                      void api
                        .rate(m.id, rating)
                        .then(() => setRated((r) => ({ ...r, [m.id]: rating })))
                        .catch((e) => setError(describeError(e)))
                    }
                  >
                    {rating === 'up' ? <ThumbsUp className="size-3.5" /> : <ThumbsDown className="size-3.5" />}
                  </Button>
                ))}
              </div>
            )}
          </div>
        ))}
      </section>
    </div>
  )
}
