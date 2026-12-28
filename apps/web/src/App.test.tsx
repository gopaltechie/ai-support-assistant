import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

function sse(events: [string, unknown][]): Response {
  const text = events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join('')
  return new Response(text, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

const citation = {
  index: 1,
  document_title: 'Returns Policy',
  source_path: 'returns-policy.md',
  location: 'Returns > Window',
  snippet: 'Items can be returned within 30 days.',
}

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>
function mockApi(handler: Handler) {
  const fn = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(handler(String(input), init)),
  )
  vi.stubGlobal('fetch', fn)
  return fn
}

describe('App', () => {
  beforeEach(() => sessionStorage.clear())
  afterEach(() => vi.unstubAllGlobals())

  it('streams an answer and opens its citation', async () => {
    mockApi((url) => {
      if (url.endsWith('/v1/auth/me')) return json(null)
      if (url.endsWith('/v1/chat/stream'))
        return sse([
          ['conversation', { conversation_id: 'c1' }],
          ['token', { text: 'You have 30 days [1].' }],
          [
            'final',
            { answer: 'You have 30 days [1].', citations: [citation], grounded: true, abstained: false, failed: false },
          ],
        ])
      return json({ code: 'not_found', detail: 'no' }, 404)
    })
    render(<App />)
    await userEvent.type(screen.getByLabelText('Message'), 'How long to return?{Enter}')
    expect(await screen.findByText(/You have 30 days/)).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 50)) // let any late error state land
    expect(screen.queryByText(/connection was interrupted/)).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /Returns Policy/ }))
    expect(await screen.findByText('Items can be returned within 30 days.')).toBeInTheDocument()
  })

  it('shows the handoff banner and asks anonymous visitors for an email', async () => {
    const calls: string[] = []
    mockApi((url) => {
      calls.push(url)
      if (url.endsWith('/v1/auth/me')) return json(null)
      if (url.endsWith('/v1/chat/stream'))
        return sse([
          ['conversation', { conversation_id: 'c1' }],
          ['escalation', { handoff_id: 'h1', reason: 'user_requested', needs_contact: true, expected_response: 'Our team replies tomorrow from 8 am.' }],
          ['token', { text: 'Of course.' }],
          ['final', { answer: 'Of course.', citations: [], grounded: false, abstained: false, failed: false }],
        ])
      if (url.endsWith('/handoff/contact'))
        return json({ handoff_id: 'h1', status: 'open', reason: 'user_requested', needs_contact: false, expected_response: 'Our team replies tomorrow from 8 am.', created: false })
      return json({ code: 'not_found', detail: 'no' }, 404)
    })
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Talk to a human/ }))
    expect(await screen.findByText(/A human agent has been asked to help/)).toBeInTheDocument()
    expect(screen.getByText(/replies tomorrow from 8 am/)).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Your email address'), 'pat@example.com')
    await userEvent.click(screen.getByRole('button', { name: /Let them reach me/ }))
    await waitFor(() => expect(screen.queryByLabelText('Your email address')).toBeNull())
    expect(calls.some((u) => u.endsWith('/handoff/contact'))).toBe(true)
  })

  it('signs in through the dialog and shows the account name', async () => {
    let signedIn = false
    mockApi((url) => {
      if (url.endsWith('/v1/auth/me'))
        return json(signedIn ? { username: 'alice', display_name: 'Alice', role: 'customer', verified_customer: true } : null)
      if (url.endsWith('/v1/auth/login')) {
        signedIn = true
        return json({ username: 'alice', display_name: 'Alice', role: 'customer', verified_customer: true })
      }
      return json({ code: 'not_found', detail: 'no' }, 404)
    })
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Sign in/ }))
    await userEvent.type(screen.getByLabelText('Username'), 'alice')
    await userEvent.type(screen.getByLabelText('Password'), 'not-a-real-password')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('Alice')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Where is my order?' })).toBeInTheDocument()
  })

  it('shows the server message on a failed sign-in and never echoes the password', async () => {
    mockApi((url) => {
      if (url.endsWith('/v1/auth/me')) return json(null)
      if (url.endsWith('/v1/auth/login'))
        return json({ code: 'authentication_failed', detail: 'Invalid username or password.' }, 401)
      return json({}, 404)
    })
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Sign in/ }))
    await userEvent.type(screen.getByLabelText('Username'), 'alice')
    await userEvent.type(screen.getByLabelText('Password'), 'wrong-password-here')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid username or password.')
    expect(document.body.textContent).not.toContain('wrong-password-here')
  })

  it('shows a friendly error when the assistant is unavailable', async () => {
    mockApi((url) => {
      if (url.endsWith('/v1/auth/me')) return json(null)
      if (url.endsWith('/v1/chat/stream'))
        return json({ code: 'upstream_unavailable', detail: 'down' }, 503)
      return json({}, 404)
    })
    render(<App />)
    await userEvent.type(await screen.findByLabelText('Message'), 'Hello{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent(/unavailable right now/)
  })

  it('hides the agent desk from customers', async () => {
    mockApi((url) =>
      url.endsWith('/v1/auth/me')
        ? json({ username: 'alice', display_name: 'Alice', role: 'customer', verified_customer: true })
        : json({}, 404),
    )
    render(<App />)
    await screen.findByText('Alice')
    expect(screen.queryByRole('link', { name: /Agent desk/ })).toBeNull()
  })
})
