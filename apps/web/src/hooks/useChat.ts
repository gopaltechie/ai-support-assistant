import { useCallback, useEffect, useReducer, useRef } from 'react'
import { api } from '@/api/client'
import { ApiError } from '@/api/http'
import { streamChat } from '@/api/stream'
import { chatReducer, initialState } from '@/state/chat'

const STORAGE_KEY = 'support.conversation'
export const MAX_MESSAGE_CHARS = 2000

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'rate_limited')
      return 'You are sending messages too quickly. Please wait a moment and try again.'
    if (error.code === 'upstream_unavailable' || error.status === 503)
      return 'The assistant is unavailable right now. Please try again shortly, or talk to a human.'
    if (error.status === 0) return error.message
    return error.message
  }
  return 'Something went wrong. Please try again.'
}

/** Chat state for one identity. `userKey` changes on sign-in/out and starts a fresh conversation. */
export function useChat(userKey: string) {
  const [state, dispatch] = useReducer(chatReducer, initialState)
  const stateRef = useRef(state)
  useEffect(() => {
    stateRef.current = state
  }, [state])
  const abortRef = useRef<AbortController | null>(null)

  // A conversation belongs to whoever started it, so identity changes never carry one over.
  useEffect(() => {
    abortRef.current?.abort()
    dispatch({ type: 'clear' })
    const saved = sessionStorage.getItem(`${STORAGE_KEY}.${userKey}`)
    if (!saved) return
    let live = true
    api
      .messages(saved)
      .then(async (messages) => {
        if (!live) return
        dispatch({ type: 'loaded', conversationId: saved, messages })
        try {
          const handoff = await api.handoff(saved)
          if (live) dispatch({ type: 'escalation', info: handoff })
        } catch {
          // No active handoff is the normal case.
        }
      })
      .catch(() => sessionStorage.removeItem(`${STORAGE_KEY}.${userKey}`))
    return () => {
      live = false
    }
  }, [userKey])

  useEffect(() => {
    if (state.conversationId)
      sessionStorage.setItem(`${STORAGE_KEY}.${userKey}`, state.conversationId)
  }, [state.conversationId, userKey])

  const send = useCallback(async (raw: string) => {
    const text = raw.trim()
    if (!text || stateRef.current.busy || text.length > MAX_MESSAGE_CHARS) return
    const controller = new AbortController()
    abortRef.current = controller
    dispatch({ type: 'sent', id: crypto.randomUUID(), text })
    let finished = false
    try {
      for await (const event of streamChat(text, stateRef.current.conversationId, controller.signal)) {
        switch (event.type) {
          case 'conversation':
            dispatch({ type: 'conversation', id: event.conversation_id })
            break
          case 'status':
            dispatch({ type: 'status', text: event.text })
            break
          case 'token':
            dispatch({ type: 'token', text: event.text })
            break
          case 'reset':
            dispatch({ type: 'reset' })
            break
          case 'escalation':
            dispatch({ type: 'escalation', info: event.data })
            break
          case 'final':
            finished = true
            dispatch({ type: 'final', payload: event.data })
            break
          case 'error':
            dispatch({
              type: 'failed',
              message: describeError(new ApiError(503, event.code, '')),
            })
            return
        }
      }
      // A stream that ends without a final event was cut off.
      if (!finished)
        dispatch({ type: 'failed', message: 'The connection was interrupted. Please try again.' })
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        dispatch({ type: 'stopped' })
        return
      }
      if (error instanceof ApiError && error.status === 404 && stateRef.current.conversationId) {
        sessionStorage.removeItem(`${STORAGE_KEY}.${userKey}`)
        dispatch({ type: 'clear' })
        dispatch({ type: 'failed', message: 'That conversation is no longer available. Please ask again.' })
        return
      }
      dispatch({ type: 'failed', message: describeError(error) })
    }
  }, [userKey])

  const stop = useCallback(() => abortRef.current?.abort(), [])

  const newConversation = useCallback(() => {
    abortRef.current?.abort()
    sessionStorage.removeItem(`${STORAGE_KEY}.${userKey}`)
    dispatch({ type: 'clear' })
  }, [userKey])

  const requestHuman = useCallback(async () => {
    const id = stateRef.current.conversationId
    if (!id) {
      // Nothing to hand over yet: asking in words goes through the same policy as typing it.
      await send("I'd like to talk to a human.")
      return
    }
    try {
      dispatch({ type: 'escalation', info: await api.escalate(id) })
    } catch (error) {
      dispatch({ type: 'failed', message: describeError(error) })
    }
  }, [send])

  const leaveContact = useCallback(async (email: string) => {
    const id = stateRef.current.conversationId
    if (!id) return
    dispatch({ type: 'escalation', info: await api.leaveContact(id, email) })
  }, [])

  return { state, send, stop, newConversation, requestHuman, leaveContact }
}
