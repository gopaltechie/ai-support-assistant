import { describe, expect, it } from 'vitest'
import { chatReducer, initialState, type Action, type ChatState } from './chat'

const run = (actions: Action[], from: ChatState = initialState) => actions.reduce(chatReducer, from)
const final = { answer: 'Done.', citations: [], grounded: true, abstained: false, failed: false }

describe('chatReducer', () => {
  it('adds the user message and an empty streaming reply when sending', () => {
    const state = run([{ type: 'sent', id: 'm1', text: 'Hello' }])
    expect(state.busy).toBe(true)
    expect(state.messages.map((m) => [m.role, m.content])).toEqual([
      ['user', 'Hello'],
      ['assistant', ''],
    ])
  })

  it('appends tokens and replaces the text with the final answer', () => {
    const state = run([
      { type: 'sent', id: 'm1', text: 'Hi' },
      { type: 'token', text: 'Do' },
      { type: 'token', text: 'ne' },
    ])
    expect(state.messages[1].content).toBe('Done')
    const finished = chatReducer(state, { type: 'final', payload: { ...final, answer: 'Done.' } })
    expect(finished.busy).toBe(false)
    expect(finished.messages[1]).toMatchObject({ content: 'Done.', streaming: false })
  })

  it('clears streamed text on reset', () => {
    const state = run([
      { type: 'sent', id: 'm1', text: 'Hi' },
      { type: 'token', text: 'Let me check' },
      { type: 'reset' },
    ])
    expect(state.messages[1].content).toBe('')
  })

  it('removes an empty placeholder on failure but keeps partial text', () => {
    const empty = run([
      { type: 'sent', id: 'm1', text: 'Hi' },
      { type: 'failed', message: 'Boom' },
    ])
    expect(empty.messages).toHaveLength(1)
    expect(empty).toMatchObject({ busy: false, error: 'Boom' })

    const partial = run([
      { type: 'sent', id: 'm1', text: 'Hi' },
      { type: 'token', text: 'Half an ans' },
      { type: 'failed', message: 'Boom' },
    ])
    expect(partial.messages[1]).toMatchObject({ content: 'Half an ans', streaming: false })
  })

  it('stopping keeps the partial answer without an error', () => {
    const state = run([
      { type: 'sent', id: 'm1', text: 'Hi' },
      { type: 'token', text: 'Part' },
      { type: 'stopped' },
    ])
    expect(state.error).toBeNull()
    expect(state.messages[1].content).toBe('Part')
  })

  it('records escalation and loads stored history', () => {
    const info = { handoff_id: 'h', reason: 'security', needs_contact: true, expected_response: 'Soon' }
    expect(run([{ type: 'escalation', info }]).escalation).toEqual(info)
    const loaded = run([
      {
        type: 'loaded',
        conversationId: 'c1',
        messages: [{ id: 'a', role: 'user', content: 'Hi', citations: [], created_at: 'x' }],
      },
    ])
    expect(loaded.conversationId).toBe('c1')
    expect(loaded.messages).toHaveLength(1)
  })
})
