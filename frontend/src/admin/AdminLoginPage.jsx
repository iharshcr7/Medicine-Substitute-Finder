import { useState } from 'react'
import { LockKeyhole } from 'lucide-react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'

import { apiErrorMessage } from '../api/client'
import { useAuth } from './AuthContext'

export default function AdminLoginPage() {
  const { user, login } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  if (user) return <Navigate to="/admin" replace />

  async function handleSubmit(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await login(email, password)
      navigate(location.state?.from || '/admin', { replace: true })
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-login">
      <form className="panel admin-login-card" onSubmit={handleSubmit}>
        <div className="admin-login-heading">
          <span className="brand-mark"><LockKeyhole size={18} aria-hidden="true" /></span>
          <div>
            <h1>Sign in</h1>
            <p className="muted">Document review console</p>
          </div>
        </div>

        <div className="field">
          <label htmlFor="admin-email">Email</label>
          <input
            id="admin-email" className="input" type="email"
            autoComplete="username" required
            value={email} onChange={(event) => setEmail(event.target.value)}
          />
        </div>

        <div className="field">
          <label htmlFor="admin-password">Password</label>
          <input
            id="admin-password" className="input" type="password"
            autoComplete="current-password" required
            value={password} onChange={(event) => setPassword(event.target.value)}
          />
        </div>

        {error && <p className="form-error" role="alert">{error}</p>}

        <button type="submit" className="button primary" disabled={busy}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>

        <p className="muted small">
          Local development/admin prototype. Reviewer identity comes from a
          short-lived bearer token; the backend enforces every role check.
        </p>
      </form>
    </div>
  )
}
