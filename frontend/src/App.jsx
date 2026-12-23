import { Pill } from 'lucide-react'
import { Link, Outlet, Route, Routes } from 'react-router-dom'

import AdminDashboardPage from './admin/AdminDashboardPage'
import AdminDocumentPage from './admin/AdminDocumentPage'
import AdminDocumentsPage from './admin/AdminDocumentsPage'
import AdminEvidenceAnswerPage from './admin/AdminEvidenceAnswerPage'
import AdminLayout from './admin/AdminLayout'
import AdminLoginPage from './admin/AdminLoginPage'
import AdminRagEvaluationPage from './admin/AdminRagEvaluationPage'
import AdminReviewersPage from './admin/AdminReviewersPage'
import { AuthProvider } from './admin/AuthContext'
import ProtectedRoute from './admin/ProtectedRoute'
import { getHealth } from './api/medicines'
import { useApiRequest } from './hooks/useApiRequest'
import MedicineDetailPage from './pages/MedicineDetailPage'
import SearchPage from './pages/SearchPage'
import { formatCount } from './utils/format'
import './App.css'
import './admin/admin.css'

function PublicLayout() {
  const health = useApiRequest((signal) => getHealth(signal), 'health')
  const status = health.loading
    ? 'Checking API…'
    : health.error
      ? 'API offline'
      : `API connected · ${formatCount(health.data?.counts?.medicines)} medicines`

  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="app-header-inner">
          <Link className="brand" to="/">
            <span className="brand-mark">
              <Pill size={18} aria-hidden="true" />
            </span>
            <span className="brand-text">
              <strong>Medicine Finder</strong>
              <small>Substitute and price catalogue</small>
            </span>
          </Link>
          <p className={`api-status ${health.error ? 'api-status-error' : ''}`}>
            <span className="status-dot" aria-hidden="true" />
            {status}
          </p>
        </div>
      </header>

      <main className="app-main">
        <Outlet />
      </main>

      <footer className="app-footer">
        <p>
          Catalogue information only. Not medical advice, and not a confirmation
          of clinical equivalence. Consult a registered doctor or pharmacist.
        </p>
      </footer>
    </div>
  )
}

function NotFoundPage() {
  return (
    <div className="page">
      <div className="state-card">
        <p className="state-title">Page not found</p>
        <p className="state-body">The page you asked for does not exist.</p>
        <Link className="button secondary" to="/">Back to search</Link>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route element={<PublicLayout />}>
          <Route path="/" element={<SearchPage />} />
          <Route path="/medicines/:medicineId" element={<MedicineDetailPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>

        <Route path="/admin/login" element={<AdminLoginPage />} />
        <Route path="/admin" element={
          <ProtectedRoute><AdminLayout /></ProtectedRoute>
        }>
          <Route index element={<AdminDashboardPage />} />
          <Route path="documents" element={<AdminDocumentsPage />} />
          <Route path="documents/:documentId" element={<AdminDocumentPage />} />
          <Route path="evidence" element={<AdminEvidenceAnswerPage />} />
          <Route path="rag-evaluation" element={<AdminRagEvaluationPage />} />
          <Route path="reviewers" element={
            <ProtectedRoute roles={['admin']}><AdminReviewersPage /></ProtectedRoute>
          } />
        </Route>
      </Routes>
    </AuthProvider>
  )
}
