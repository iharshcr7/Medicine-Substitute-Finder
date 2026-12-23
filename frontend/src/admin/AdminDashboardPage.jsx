import { useState } from 'react'
import { Link } from 'react-router-dom'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import { useApiRequest } from '../hooks/useApiRequest'
import {
  getDocumentStats,
  getExpiredLicences,
  getExpiringLicences,
  runLicenceMonitor,
} from './adminApi'
import { useAuth } from './AuthContext'

const GROUPS = [
  {
    title: 'Licence monitoring',
    cards: [
      ['licence_approved', 'Approved licences'],
      ['licence_expiring_30', 'Expiring within 30 days'],
      ['licence_expiring_7', 'Expiring within 7 days'],
      ['licence_expired', 'Expired licences'],
      ['blocked_due_to_licensing', 'Documents blocked by licensing'],
    ],
  },
  {
    title: 'Document readiness',
    cards: [
      ['documents', 'Registered documents'],
      ['extracted', 'Extracted'],
      ['awaiting_source_verification', 'Awaiting source verification'],
      ['awaiting_licence_approval', 'Awaiting licence approval'],
      ['approved', 'Approved'],
      ['awaiting_chunk_generation', 'Awaiting chunk generation'],
      ['eligible', 'RAG-eligible (document level)'],
      ['ineligible', 'Ineligible'],
      ['with_chunks_generated', 'With chunks generated'],
    ],
  },
]

export default function AdminDashboardPage() {
  const { user, hasRole } = useAuth()
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [monitorResult, setMonitorResult] = useState(null)

  const stats = useApiRequest(
    (signal) => getDocumentStats(signal), `stats-${refresh}`,
  )
  const expiring = useApiRequest(
    (signal) => getExpiringLicences(signal), `expiring-${refresh}`,
  )
  const expired = useApiRequest(
    (signal) => getExpiredLicences(signal), `expired-${refresh}`,
  )

  const lastRun = expiring.data?.last_run || expired.data?.last_run || null

  async function runMonitor() {
    setBusy(true)
    setMonitorResult(null)
    try {
      const result = await runLicenceMonitor()
      setMonitorResult(result)
      setRefresh((value) => value + 1)
    } catch (error) {
      setMonitorResult({ error: apiErrorMessage(error) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-page">
      <div className="admin-page-heading">
        <div>
          <h1>Dashboard</h1>
          <p className="muted">Signed in as {user.email} ({user.role}).</p>
        </div>
        <Link className="button secondary" to="/admin/documents">Open documents</Link>
      </div>

      {!stats.data && !stats.error && <LoadingState label="Loading registry statistics…" />}
      {stats.error && <ErrorState title="Could not load statistics"
                                  message={apiErrorMessage(stats.error)} />}
      {stats.data && GROUPS.map((group) => (
        <section key={group.title} className="panel">
          <h2>{group.title}</h2>
          <div className="stat-grid">
            {group.cards.map(([key, label]) => (
              <div className="stat-card" key={key}>
                <span className="stat-value">{stats.data[key] ?? 0}</span>
                <span className="stat-label">{label}</span>
              </div>
            ))}
          </div>
        </section>
      ))}

      <section className="panel">
        <div className="panel-heading-row">
          <div>
            <h2>Licence expiry</h2>
            <p className="muted small">
              {lastRun
                ? `Last run: ${lastRun.at} (${lastRun.action})`
                : 'Licence monitoring has not run yet.'}
            </p>
          </div>
          {hasRole('admin') && (
            <button type="button" className="button primary" onClick={runMonitor}
                    disabled={busy}>
              {busy ? 'Running…' : 'Run licence monitoring'}
            </button>
          )}
        </div>

        {monitorResult && !monitorResult.error && (
          <p className="form-success" role="status">
            Monitoring finished: {monitorResult.scanned} scanned,{' '}
            {monitorResult.expiring} expiring, {monitorResult.expired} expired,{' '}
            {monitorResult.updated} updated, {monitorResult.failed} failed.
          </p>
        )}
        {monitorResult?.error && (
          <p className="form-error" role="alert">{monitorResult.error}</p>
        )}

        {expiring.data?.items?.length > 0 && (
          <>
            <h3>Expiring soon</h3>
            <ul className="compact-list">
              {expiring.data.items.slice(0, 5).map((item) => (
                <li key={item.document_id}>
                  <Link to={`/admin/documents/${item.document_id}`}>
                    {item.document_title || item.original_filename}
                  </Link>
                  {' '}· expires {item.licence_expires_at}
                  {' '}({item.days_remaining} days, {item.bucket.replaceAll('_', ' ')})
                </li>
              ))}
            </ul>
          </>
        )}
        {expired.data?.items?.length > 0 && (
          <>
            <h3>Expired</h3>
            <ul className="compact-list">
              {expired.data.items.slice(0, 5).map((item) => (
                <li key={item.document_id}>
                  <Link to={`/admin/documents/${item.document_id}`}>
                    {item.document_title || item.original_filename}
                  </Link>
                  {' '}· expired {item.licence_expires_at}
                </li>
              ))}
            </ul>
          </>
        )}
      </section>

      <div className="panel admin-note">
        <h2>Review policy</h2>
        <p className="muted">
          Uploading or extracting a document never makes it trustworthy. Source
          authenticity, jurisdiction and licensing must be explicitly verified,
          and document approval is separate from medicine linking.
        </p>
      </div>
    </div>
  )
}
