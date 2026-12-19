import { Headset } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import type { EscalationInfo } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { describeError } from '@/hooks/useChat'

export function EscalationBanner({
  info,
  onLeaveContact,
}: {
  info: EscalationInfo
  onLeaveContact: (email: string) => Promise<void>
}) {
  const [email, setEmail] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setSaving(true)
    setError(null)
    try {
      await onLeaveContact(email)
    } catch (e) {
      setError(describeError(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <section
      aria-label="Human handoff"
      className="rounded-xl border border-primary/20 bg-primary/5 p-4 text-sm"
    >
      <div className="flex gap-3">
        <Headset className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden />
        <div className="min-w-0 flex-1 space-y-2">
          <p className="font-medium">A human agent has been asked to help</p>
          <p className="text-muted-foreground">
            {info.expected_response} They can see this conversation, so you will not need to repeat
            yourself.
          </p>
          {info.needs_contact && (
            <form onSubmit={submit} className="flex flex-col gap-2 pt-1 sm:flex-row">
              <label htmlFor="contact-email" className="sr-only">
                Your email address
              </label>
              <Input
                id="contact-email"
                type="email"
                required
                autoComplete="email"
                placeholder="you@example.com"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                className="sm:max-w-xs"
              />
              <Button type="submit" disabled={saving || email.trim() === ''}>
                {saving ? 'Saving…' : 'Let them reach me here'}
              </Button>
            </form>
          )}
          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}
        </div>
      </div>
    </section>
  )
}
