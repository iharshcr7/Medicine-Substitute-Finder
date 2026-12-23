import { useState } from 'react'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import { useApiRequest } from '../hooks/useApiRequest'
import {
  generateEmbeddings,
  getEmbeddingStatus,
  reprocessFailedEmbeddings,
  validateEmbeddings,
} from './adminApi'

function Metric({ label, value }) {
  return (
    <div className="stat-card">
      <div className="stat-value">{value ?? '–'}</div>
      <div className="stat-label">{label}</div>
    </div>
  )
}

export default function EmbeddingManagementPanel({
  documentId, isAdmin, refreshToken = 0, onChanged,
}) {
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState(null)
  const [reason, setReason] = useState('')
  const [confirming, setConfirming] = useState(false)
  const [result, setResult] = useState(null)

  const status = useApiRequest(
    (signal) => getEmbeddingStatus(documentId, signal),
    `embedding-status-${documentId}-${refreshToken}-${refresh}`,
  )

  function reload() {
    if (onChanged) onChanged()
    else setRefresh((value) => value + 1)
  }

  async function run(action, successMessage) {
    setBusy(true)
    setFeedback(null)
    try {
      const value = await action()
      setFeedback({ type: 'success', text: successMessage })
      return value
    } catch (error) {
      setFeedback({ type: 'error', text: apiErrorMessage(error) })
      return null
    } finally {
      setBusy(false)
    }
  }

  async function handleGenerate() {
    const value = await run(
      () => generateEmbeddings(documentId, { reason, force: false }),
      'Embedding generation completed',
    )
    setConfirming(false)
    if (value) {
      setResult(value)
      reload()
    }
  }

  async function handleValidate() {
    const value = await run(
      () => validateEmbeddings(documentId, { reason }),
      'Embedding validation completed',
    )
    if (value) {
      setResult(value)
      reload()
    }
  }

  async function handleReprocess() {
    const value = await run(
      () => reprocessFailedEmbeddings({ reason, limit: 10 }),
      'Failed embedding jobs reprocessed',
    )
    if (value) {
      setResult(value)
      reload()
    }
  }

  if (status.error) return <ErrorState message={apiErrorMessage(status.error)} />
  if (!status.data) return <LoadingState label="Loading embedding status…" />
  const data = status.data

  return (
    <section className="panel" aria-labelledby="embedding-management-heading"
             aria-busy={busy}>
      <div className="panel-heading-row">
        <h2 id="embedding-management-heading">Embedding management</h2>
      </div>

      {feedback && (
        <p
          className={feedback.type === 'error' ? 'form-error' : 'form-success'}
          role="status" aria-live="polite"
        >
          {feedback.text}
        </p>
      )}
      {busy && <p className="muted" role="status">Working…</p>}

      <div className="stat-grid">
        <Metric label="Eligible chunks" value={data.eligible_chunks} />
        <Metric label="Embedded chunks" value={data.embedded_chunks} />
        <Metric label="Pending embeddings" value={data.pending_embeddings} />
        <Metric label="Failed embeddings" value={data.failed_embeddings} />
        <Metric label="Obsolete embeddings" value={data.obsolete_embeddings} />
        <Metric label="Current model" value={data.model.model_name} />
        <Metric label="Model version" value={data.model.model_version} />
        <Metric label="Vector dimension" value={data.model.dimension} />
        <Metric
          label="Last generation"
          value={data.last_generation
            ? new Date(data.last_generation).toLocaleString('en-IN')
            : '–'}
        />
        <Metric
          label="Embedding status"
          value={data.retrieval_ready ? 'Ready to embed' : data.readiness_state}
        />
      </div>

      {!data.retrieval_ready && (
        <div className="blocked-reasons">
          <strong>This document cannot be embedded yet</strong>
          <ul>
            {data.blocking_reasons.map((item) => <li key={item}>{item}</li>)}
          </ul>
        </div>
      )}
      {!data.model.available && (
        <p className="form-error">
          Embedding model unavailable: {data.model.error || 'check the embedding configuration.'}
        </p>
      )}

      {isAdmin && (
        <fieldset className="admin-note">
          <legend>Administrative actions</legend>
          <div className="form-grid">
            <div className="field field-wide">
              <label htmlFor="embedding-reason">Reason</label>
              <input
                id="embedding-reason" className="input" value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            </div>
          </div>
          <div className="form-actions">
            <button
              type="button" className="button primary"
              disabled={busy || !reason.trim() || !data.retrieval_ready}
              onClick={() => setConfirming(true)}
            >
              Generate embeddings
            </button>
            <button
              type="button" className="button"
              disabled={busy || !reason.trim()}
              onClick={handleValidate}
            >
              Validate embeddings
            </button>
            <button
              type="button" className="button"
              disabled={busy || !reason.trim() || data.failed_embeddings === 0}
              onClick={handleReprocess}
            >
              Reprocess failed jobs
            </button>
          </div>
          {confirming && (
            <div className="admin-note" role="group" aria-label="Confirm embedding generation">
              <p>
                This will generate embeddings for document{' '}
                <span className="mono small">{documentId}</span>:{' '}
                {data.eligible_chunks} eligible chunk(s),{' '}
                {data.pending_embeddings} pending. Unchanged chunks are skipped
                and previous embeddings are kept as superseded history.
              </p>
              <div className="form-actions">
                <button type="button" className="button primary" disabled={busy}
                        onClick={handleGenerate}>
                  Confirm generation
                </button>
                <button type="button" className="button" disabled={busy}
                        onClick={() => setConfirming(false)}>
                  Cancel
                </button>
              </div>
            </div>
          )}
          {result && 'chunks_embedded' in result && (
            <div className="form-success">
              Embedded {result.chunks_embedded}, skipped {result.chunks_skipped},
              failed {result.chunks_failed} · model {result.model_name}{' '}
              {result.model_version} · {result.dimension} dimensions.
            </div>
          )}
          {result && 'invalidated' in result && (
            <div className="form-success">
              Checked {result.checked} embedding(s), invalidated {result.invalidated}.
            </div>
          )}
          {result && 'documents_attempted' in result && (
            <div className="form-success">
              Reprocessed {result.documents_attempted} document(s):{' '}
              {result.succeeded} succeeded, {result.failed} failed.
            </div>
          )}
        </fieldset>
      )}

      {data.last_job && (
        <p className="muted small">
          Last job: {data.last_job.status} · {data.last_job.chunks_embedded} embedded /{' '}
          {data.last_job.chunks_skipped} skipped
          {data.last_job.error ? ` · ${data.last_job.error}` : ''}
        </p>
      )}
    </section>
  )
}
