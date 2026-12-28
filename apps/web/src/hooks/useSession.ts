import { useCallback, useEffect, useState } from 'react'
import { api } from '@/api/client'
import type { User } from '@/api/types'

export function useSession() {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let live = true
    api
      .me()
      .then((me) => live && setUser(me))
      .catch(() => live && setUser(null)) // an unreachable API just looks anonymous
      .finally(() => live && setLoading(false))
    return () => {
      live = false
    }
  }, [])

  const login = useCallback(async (username: string, password: string) => {
    setUser(await api.login(username, password))
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.logout()
    } finally {
      setUser(null)
    }
  }, [])

  return { user, loading, login, logout }
}
