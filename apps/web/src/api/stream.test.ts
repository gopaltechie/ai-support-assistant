import { afterEach, describe, expect, it, vi } from 'vitest'
import { parseFrame, splitFrames, streamChat } from './stream'

function sseResponse(chunks: string[], status = 200): Response {
  const encoder = new TextEncoder()
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
  return new Response(body, { status, headers: { 'Content-Type': 'text/event-stream' } })
}

describe('splitFrames', () => {
  it('keeps an incomplete frame as the remainder', () => {
    const { frames, rest } = splitFrames('event: token\ndata: {"text":"a"}\n\nevent: tok')
    expect(frames).toHaveLength(1)
    expect(rest).toBe('event: tok')
  })

  it('accepts CRLF line endings', () => {
    expect(splitFrames('event: reset\r\ndata: {}\r\n\r\n').frames).toHaveLength(1)
  })
})

describe('parseFrame', () => {
  it('parses every event the API emits', () => {
    expect(parseFrame('event: conversation\ndata: {"conversation_id":"c1"}')).toEqual({
      type: 'conversation',
      conversation_id: 'c1',
    })
    expect(parseFrame('event: token\ndata: {"text":"Hi"}')).toEqual({ type: 'token', text: 'Hi' })
    expect(parseFrame('event: status\ndata: {"text":"Searching"}')).toEqual({
      type: 'status',
      text: 'Searching',
    })
    expect(parseFrame('event: reset\ndata: {}')).toEqual({ type: 'reset' })
    expect(parseFrame('event: error\ndata: {"code":"upstream_unavailable"}')).toEqual({
      type: 'error',
      code: 'upstream_unavailable',
    })
    const escalation = { handoff_id: 'h', reason: 'security', needs_contact: true, expected_response: 'Soon.' }
    expect(parseFrame(`event: escalation\ndata: ${JSON.stringify(escalation)}`)).toEqual({
      type: 'escalation',
      data: escalation,
    })
  })

  it('ignores comments, unknown events and malformed data instead of throwing', () => {
    expect(parseFrame(': keep-alive')).toBeNull()
    expect(parseFrame('event: surprise\ndata: {"x":1}')).toBeNull()
    expect(parseFrame('event: token\ndata: not json')).toBeNull()
    expect(parseFrame('event: token\ndata: {"text":5}')).toBeNull()
  })
})

describe('streamChat', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('reassembles events split across arbitrary chunk boundaries', async () => {
    const wire =
      'event: conversation\ndata: {"conversation_id":"c1"}\n\n' +
      'event: token\ndata: {"text":"Hel"}\n\n' +
      'event: token\ndata: {"text":"lo"}\n\n' +
      'event: final\ndata: {"answer":"Hello","citations":[],"grounded":false,"abstained":false,"failed":false}\n\n'
    // One byte at a time is the worst case for a parser.
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(sseResponse([...wire])))
    const events = []
    for await (const event of streamChat('hi', null, new AbortController().signal)) events.push(event)
    expect(events.map((e) => e.type)).toEqual(['conversation', 'token', 'token', 'final'])
  })

  it('turns an HTTP error into an ApiError with the problem code', async () => {
    const problem = new Response(JSON.stringify({ code: 'rate_limited', detail: 'Slow down.' }), {
      status: 429,
      headers: { 'Content-Type': 'application/problem+json' },
    })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(problem))
    const run = async () => {
      for await (const _ of streamChat('hi', null, new AbortController().signal)) void _
    }
    await expect(run()).rejects.toMatchObject({ status: 429, code: 'rate_limited' })
  })

  it('reports a network failure as a friendly ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    const run = async () => {
      for await (const _ of streamChat('hi', null, new AbortController().signal)) void _
    }
    await expect(run()).rejects.toMatchObject({ code: 'network' })
  })
})
