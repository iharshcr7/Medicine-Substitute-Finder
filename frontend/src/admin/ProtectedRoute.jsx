import { Navigate, useLocation } from 'react-router-dom'

import { useAuth } from './AuthContext'

/** Client-side convenience gate; the backend authorization is authoritative. */
export default function ProtectedRoute({ roles, children }) {
  const { user } = useAuth()
  const location = useLocation()

  if (!user) {
    return (
      <Navigate
        to="/admin/login"
        state={{ from: location.pathname + location.search }}
        replace
      />
    )
  }

  if (roles && !roles.includes(user.role)) {
    return (
      <div className="panel">
        <h1>Not authorized</h1>
        <p className="muted">
          This area requires one of these roles: {roles.join(', ')}. Your role is
          {' '}{user.role}.
        </p>
      </div>
    )
  }

  return children
}
