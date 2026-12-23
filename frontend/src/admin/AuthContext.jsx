import { createContext, useContext, useEffect, useMemo, useState } from 'react'

import { ADMIN_TOKEN_KEY } from '../api/client'
import * as adminApi from './adminApi'

const TOKEN_KEY = ADMIN_TOKEN_KEY
const USER_KEY = 'medfinder_admin_user'
const EXPIRY_KEY = 'medfinder_admin_expiry'
const AuthContext = createContext(null)

function clearStoredSession() {
  try {
    sessionStorage.removeItem(TOKEN_KEY)
    sessionStorage.removeItem(USER_KEY)
    sessionStorage.removeItem(EXPIRY_KEY)
  } catch {
    // storage unavailable: nothing to clear
  }
}

function readStoredSession() {
  try {
    const token = sessionStorage.getItem(TOKEN_KEY)
    const user = sessionStorage.getItem(USER_KEY)
    const expiresAt = Number(sessionStorage.getItem(EXPIRY_KEY) || 0)
    if (!token || !user || !expiresAt || expiresAt <= Date.now()) {
      clearStoredSession()
      return null
    }
    return { token, user: JSON.parse(user), expiresAt }
  } catch {
    return null
  }
}

function storeSession(session) {
  try {
    sessionStorage.setItem(TOKEN_KEY, session.token)
    sessionStorage.setItem(USER_KEY, JSON.stringify(session.user))
    sessionStorage.setItem(EXPIRY_KEY, String(session.expiresAt))
  } catch {
    // storage unavailable: the session lives in memory only
  }
}

export function AuthProvider({ children }) {
  const [session, setSession] = useState(readStoredSession)

  function logout() {
    clearStoredSession()
    setSession(null)
  }

  async function login(email, password) {
    const data = await adminApi.login(email, password)
    const next = {
      token: data.access_token,
      user: data.user,
      expiresAt: Date.now() + (data.expires_in_minutes || 30) * 60_000,
    }
    storeSession(next)
    setSession(next)
    return next
  }

  // Expire the session automatically, matching the short-lived token.
  useEffect(() => {
    if (!session) return undefined
    const timer = setTimeout(logout, Math.max(0, session.expiresAt - Date.now()))
    return () => clearTimeout(timer)
  }, [session])

  const value = useMemo(() => ({
    session,
    user: session?.user ?? null,
    token: session?.token ?? null,
    login,
    logout,
    hasRole: (...roles) => Boolean(session && roles.includes(session.user.role)),
  }), [session])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// Context modules intentionally export both the provider and its hook.
// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside AuthProvider')
  return context
}
