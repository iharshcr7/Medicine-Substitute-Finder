import { Activity, FileText, LayoutDashboard, LogOut, Search, Users } from 'lucide-react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'

import { useAuth } from './AuthContext'

export default function AdminLayout() {
  const { user, hasRole, logout } = useAuth()
  const navigate = useNavigate()

  function handleLogout() {
    logout()
    navigate('/admin/login', { replace: true })
  }

  return (
    <div className="admin-shell">
      <header className="admin-header">
        <div className="admin-header-inner">
          <div className="admin-brand">
            <span className="brand-mark"><FileText size={18} aria-hidden="true" /></span>
            <span className="brand-text">
              <strong>Medicine Finder admin</strong>
              <small>Document review console</small>
            </span>
          </div>

          <nav className="admin-nav" aria-label="Administration">
            <NavLink to="/admin" end>
              <LayoutDashboard size={15} aria-hidden="true" /> Dashboard
            </NavLink>
            <NavLink to="/admin/documents">
              <FileText size={15} aria-hidden="true" /> Documents
            </NavLink>
            <NavLink to="/admin/evidence">
              <Search size={15} aria-hidden="true" /> Evidence answers
            </NavLink>
            <NavLink to="/admin/rag-evaluation">
              <Activity size={15} aria-hidden="true" /> RAG evaluation
            </NavLink>
            {hasRole('admin') && (
              <NavLink to="/admin/reviewers">
                <Users size={15} aria-hidden="true" /> Reviewers
              </NavLink>
            )}
          </nav>

          <div className="admin-user">
            <span className="admin-user-label">
              {user?.email}
              <span className="badge badge-info">{user?.role}</span>
            </span>
            <button type="button" className="button secondary" onClick={handleLogout}>
              <LogOut size={14} aria-hidden="true" /> Log out
            </button>
          </div>
        </div>
      </header>

      <main className="admin-main">
        <Outlet />
      </main>
    </div>
  )
}
