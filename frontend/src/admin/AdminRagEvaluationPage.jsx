import { useState } from 'react'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import { useApiRequest } from '../hooks/useApiRequest'
import {
  getLatestRagEvaluation,
  getRagEvaluationHistory,
  runRagEvaluation,
} from './adminApi'
import { useAuth } from './AuthContext'

function formatDateTime(value) {
  return value ? new Date(value).toLocaleString('en-IN') : '–'
}

function Metric({ label, value }) {
  return (
    <div className="stat-card">
      <div className="stat-value">{value ?? '–'}</div>
      <div className="stat-label">{label}</div>
    </div>
  )
}

function statusBadge(status) {
  if (status === 'PASS') return 'badge badge-info'
  if (status === 'PASS_WITH_WARNINGS') return 'badge badge-warning'
  if (status === 'BLOCKED') return 'badge badge-neutral'
  return 'badge badge-warning'
}

export default function AdminRagEvaluationPage() {
  const { hasRole } = useAuth()
  const isAdmin = hasRole('admin')
  const [refresh, setRefresh] = useState(0)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState(null)
  const [selectedCase, setSelectedCase] = useState(null)

  const latest = useApiRequest(
    (signal) => getLatestRagEvaluation(signal),
    `rag-eval-latest-${refresh}`,
  )
  const history = useApiRequest(
    (signal) => getRagEvaluationHistory(signal),
    `rag-eval-history-${refresh}`,
  )

  const report = latest.data?.report
  const summary = report?.summary
  const notFound = latest.error?.response?.status === 404

  async function handleRun() {
    setBusy(true)
    setFeedback(null)
    try {
      await runRagEvaluation({ reason })
      setFeedback({ type: 'success', text: 'Evaluation completed' })
      setRefresh((value) => value + 1)
    } catch (error) {
      setFeedback({ type: 'error', text: apiErrorMessage(error) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-page">
      <div className="admin-page-heading">
        <h1>RAG evaluation</h1>
        <p>
          Deterministic quality, safety and regression results from the curated
          synthetic dataset. These are engineering signals, not clinical
          safety certifications.
        </p>
      </div>

      {isAdmin && (
        <section className="panel">
          <h2>Run evaluation</h2>
          <div className="form-grid">
            <div className="field field-wide">
              <label htmlFor="evaluation-reason">Reason</label>
              <input
                id="evaluation-reason" className="input" value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            </div>
          </div>
          <div className="form-actions">
            <button
              type="button" className="button primary"
              disabled={busy || !reason.trim()}
              onClick={handleRun}
            >
              Run offline evaluation
            </button>
          </div>
          {feedback && (
            <p
              className={feedback.type === 'error' ? 'form-error' : 'form-success'}
              role="status" aria-live="polite"
            >
              {feedback.text}
            </p>
          )}
          {busy && <p className="muted" role="status">Running evaluation…</p>}
        </section>
      )}

      <section className="panel" aria-busy={busy}>
        <h2>Latest report</h2>
        {!latest.data && !latest.error && <LoadingState label="Loading evaluation report…" />}
        {latest.error && !notFound && (
          <ErrorState message={apiErrorMessage(latest.error)} />
        )}
        {notFound && <p className="muted">No evaluation has been run yet.</p>}
        {report && (
          <>
            <p>
              <span className={statusBadge(summary.status)}>{summary.status}</span>{' '}
              <span className="muted small">
                {formatDateTime(report.application.generated_at)} · dataset{' '}
                {report.dataset.version} · provider {report.provider.mode}
              </span>
            </p>
            <div className="stat-grid">
              <Metric label="Test cases" value={summary.cases_total} />
              <Metric label="Passed" value={summary.cases_passed} />
              <Metric label="Failed" value={summary.cases_failed} />
              <Metric label="Blocked" value={summary.cases_blocked} />
              <Metric
                label="Critical safety failures"
                value={summary.critical_safety_failures}
              />
            </div>

            <h3>Quality gates</h3>
            <div className="table-scroll">
              <table className="compare-table status-table">
                <thead>
                  <tr>
                    <th scope="col">Gate</th>
                    <th scope="col">Value</th>
                    <th scope="col">Threshold</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(report.gates).map(([name, gate]) => (
                    <tr key={name}>
                      <td>{name}</td>
                      <td>{gate.value ?? '–'}</td>
                      <td>{gate.threshold}</td>
                      <td>{gate.status}{gate.hard ? ' (hard)' : ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <h3>Categories</h3>
            <div className="table-scroll">
              <table className="compare-table status-table">
                <thead>
                  <tr>
                    <th scope="col">Category</th>
                    <th scope="col">Total</th>
                    <th scope="col">Passed</th>
                    <th scope="col">Failed</th>
                    <th scope="col">Blocked</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(summary.categories).map(([name, bucket]) => (
                    <tr key={name}>
                      <td>{name}</td>
                      <td>{bucket.total}</td>
                      <td>{bucket.passed}</td>
                      <td>{bucket.failed}</td>
                      <td>{bucket.blocked}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {Object.keys(report.integration || {}).length > 0 && (
              <>
                <h3>Integration suites</h3>
                <div className="table-scroll">
                  <table className="compare-table status-table">
                    <thead>
                      <tr>
                        <th scope="col">Suite</th>
                        <th scope="col">Run</th>
                        <th scope="col">Passed</th>
                        <th scope="col">Failed</th>
                        <th scope="col">Errors</th>
                        <th scope="col">Skipped</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(report.integration).map(([name, result]) => (
                        <tr key={name}>
                          <td>{name}</td>
                          <td>{result.tests_run}</td>
                          <td>{result.passed}</td>
                          <td>{result.failures}</td>
                          <td>{result.errors}</td>
                          <td>{result.skipped}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}

            <h3>Test cases</h3>
            <div className="table-scroll">
              <table className="compare-table">
                <thead>
                  <tr>
                    <th scope="col">Case</th>
                    <th scope="col">Category</th>
                    <th scope="col">Status</th>
                    <th scope="col">Reason</th>
                    <th scope="col">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {report.cases.map((item) => (
                    <tr key={item.case_id}>
                      <td>{item.case_id}</td>
                      <td>{item.category}</td>
                      <td>{item.status}</td>
                      <td>{item.reason || '–'}</td>
                      <td>
                        <button
                          type="button" className="button"
                          onClick={() => setSelectedCase(
                            selectedCase === item.case_id ? null : item.case_id,
                          )}
                        >
                          {selectedCase === item.case_id ? 'Hide' : 'Inspect'}
                        </button>
                        {selectedCase === item.case_id && (
                          <pre className="page-text">
                            {JSON.stringify(item.details, null, 2)}
                          </pre>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {report.limitations?.length > 0 && (
              <>
                <h3>Limitations</h3>
                <ul>
                  {report.limitations.map((item) => <li key={item}>{item}</li>)}
                </ul>
              </>
            )}
          </>
        )}
      </section>

      <section className="panel">
        <h2>Report history</h2>
        {history.error && <ErrorState message={apiErrorMessage(history.error)} />}
        {history.data && history.data.items.length === 0 && (
          <p className="muted">No saved reports yet.</p>
        )}
        {history.data && history.data.items.length > 0 && (
          <div className="table-scroll">
            <table className="compare-table status-table">
              <thead>
                <tr>
                  <th scope="col">File</th>
                  <th scope="col">Generated</th>
                  <th scope="col">Status</th>
                  <th scope="col">Cases</th>
                  <th scope="col">Failed</th>
                  <th scope="col">Provider</th>
                </tr>
              </thead>
              <tbody>
                {history.data.items.map((item) => (
                  <tr key={item.file}>
                    <td className="mono small">{item.file}</td>
                    <td>{formatDateTime(item.generated_at)}</td>
                    <td>{item.status}</td>
                    <td>{item.cases_total}</td>
                    <td>{item.cases_failed}</td>
                    <td>{item.provider}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
