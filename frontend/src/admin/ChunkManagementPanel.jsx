import { useState } from 'react'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import Pagination from '../components/Pagination'
import { useApiRequest } from '../hooks/useApiRequest'
import {
  generateChunks,
  getRetrievalReadiness,
  listChunkVersions,
  listChunks,
  validateChunks,
} from './adminApi'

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

function ReasonList({ title, reasons }) {
  if (!reasons?.length) return null
  return (
    <div className="blocked-reasons">
      <strong>{title}</strong>
      <ul>
        {reasons.map((reason) => <li key={reason}>{reason}</li>)}
      </ul>
    </div>
  )
}

export default function ChunkManagementPanel({
  documentId, canWrite, documentStatus, refreshToken = 0, onChanged,
}) {
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState(null)
  const [form, setForm] = useState({ target_tokens: 600, overlap_tokens: 75, reason: '' })
  const [confirming, setConfirming] = useState(false)
  const [generation, setGeneration] = useState(null)
  const [validationReason, setValidationReason] = useState('')
  const [validation, setValidation] = useState(null)

  const cacheKey = `${documentId}-${refreshToken}-${refresh}`
  const chunks = useApiRequest(
    (signal) => listChunks(documentId, { page, page_size: 10 }, signal),
    `chunk-panel-list-${cacheKey}-${page}`,
  )
  const versions = useApiRequest(
    (signal) => listChunkVersions(documentId, signal),
    `chunk-panel-versions-${cacheKey}`,
  )
  const readiness = useApiRequest(
    (signal) => getRetrievalReadiness(documentId, signal),
    `chunk-panel-readiness-${cacheKey}`,
  )

  const governanceReady = Boolean(
    documentStatus?.verification_status === 'approved'
    && documentStatus?.licence_status === 'approved'
    && documentStatus?.source_verification_status === 'verified'
  )
  const currentVersion = versions.data?.items?.find((item) => item.is_current)
  const activeChunks = currentVersion?.active_chunks ?? 0
  const totalChunks = chunks.data?.total ?? 0
  const supersededChunks = Math.max(totalChunks - activeChunks, 0)
  const chunkValidationById = Object.fromEntries(
    (readiness.data?.chunk_validation?.chunks || []).map(
      (item) => [item.chunk_id, item],
    ),
  )

  function reload() {
    if (onChanged) onChanged()
    else setRefresh((value) => value + 1)
  }

  async function run(action, successMessage) {
    setBusy(true)
    setFeedback(null)
    try {
      const result = await action()
      setFeedback({ type: 'success', text: successMessage })
      return result
    } catch (error) {
      setFeedback({ type: 'error', text: apiErrorMessage(error) })
      return null
    } finally {
      setBusy(false)
    }
  }

  async function handleGenerate() {
    const result = await run(
      () => generateChunks(documentId, form),
      'Chunk version generated',
    )
    setConfirming(false)
    if (result) {
      setGeneration(result)
      reload()
    }
  }

  async function handleValidate() {
    const result = await run(
      () => validateChunks(documentId, { reason: validationReason }),
      'Chunk validation completed',
    )
    if (result) {
      setValidation(result)
      reload()
    }
  }

  return (
    <section className="panel" aria-labelledby="chunk-management-heading"
             aria-busy={busy}>
      <div className="panel-heading-row">
        <h2 id="chunk-management-heading">Chunk management</h2>
      </div>

      {busy && <p className="muted" role="status">Working…</p>}

      {feedback && (
        <p
          className={feedback.type === 'error' ? 'form-error' : 'form-success'}
          role="status"
          aria-live="polite"
        >
          {feedback.text}
        </p>
      )}

      {/* ---------------------------------------------------------- overview */}
      <div className="stat-grid">
        <Metric label="Total chunks" value={totalChunks} />
        <Metric label="Active chunks" value={activeChunks} />
        <Metric label="Superseded chunks" value={supersededChunks} />
        <Metric label="Current version" value={versions.data?.current_version} />
        <Metric
          label="Chunking algorithm"
          value={currentVersion?.chunking_algorithm_version}
        />
        <Metric
          label="Normalization version"
          value={currentVersion?.normalization_version}
        />
        <Metric label="Last generation" value={formatDateTime(currentVersion?.created_at)} />
        <Metric
          label="Last validation"
          value={formatDateTime(readiness.data?.validation_timestamp)}
        />
      </div>

      {/* -------------------------------------------------------- generation */}
      {canWrite && (
        <fieldset className="admin-note">
          <legend>Generate a new chunk version</legend>
          <p className="muted">
            Governance:{' '}
            {governanceReady
              ? 'approved document, approved licence, verified source.'
              : 'not satisfied – generation is disabled.'}
            {' '}Document: {documentStatus?.verification_status || '–'}, licence:{' '}
            {documentStatus?.licence_status || '–'}, source:{' '}
            {documentStatus?.source_verification_status || '–'}.
          </p>
          <div className="form-grid">
            <div className="field">
              <label htmlFor="chunk-target">Target tokens</label>
              <input
                id="chunk-target" className="input" type="number" min="100" max="2000"
                value={form.target_tokens}
                onChange={(event) => setForm({ ...form, target_tokens: Number(event.target.value) })}
              />
            </div>
            <div className="field">
              <label htmlFor="chunk-overlap">Overlap tokens</label>
              <input
                id="chunk-overlap" className="input" type="number" min="0" max="500"
                value={form.overlap_tokens}
                onChange={(event) => setForm({ ...form, overlap_tokens: Number(event.target.value) })}
              />
            </div>
            <div className="field field-wide">
              <label htmlFor="chunk-reason">Reason</label>
              <input
                id="chunk-reason" className="input" value={form.reason}
                onChange={(event) => setForm({ ...form, reason: event.target.value })}
              />
            </div>
          </div>
          {!confirming && (
            <div className="form-actions">
              <button
                type="button" className="button primary"
                disabled={busy || !governanceReady || !form.reason.trim()}
                onClick={() => setConfirming(true)}
              >
                Generate chunks
              </button>
            </div>
          )}
          {confirming && (
            <div className="admin-note" role="group" aria-label="Confirm chunk generation">
              <p>
                This creates a new chunk version. Previous chunks are kept for
                audit but deactivated, and only the new version can become
                retrieval-ready.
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
          {generation && (
            <div className="form-success">
              Version {generation.chunk_version}: {generation.chunks_created} chunks
              created, {generation.chunks_rejected} rejected,{' '}
              {generation.chunks_deactivated} superseded. Evidence:{' '}
              {(generation.evidence_scopes || []).join(', ')}.
            </div>
          )}
        </fieldset>
      )}

      {/* ------------------------------------------------ retrieval readiness */}
      <h3>Retrieval readiness</h3>
      {!readiness.data && !readiness.error && (
        <LoadingState label="Loading retrieval readiness…" />
      )}
      {readiness.error && <ErrorState message={apiErrorMessage(readiness.error)} />}
      {readiness.data && (
        <div className="admin-note">
          <p>
            State: <strong>{readiness.data.state}</strong>{' '}
            {readiness.data.retrieval_ready
              ? <span className="form-success">Retrieval ready</span>
              : <span className="muted">Not retrieval ready</span>}
          </p>
          <p className="muted small">
            Chunk version {readiness.data.chunk_version ?? '–'} · validated{' '}
            {formatDateTime(readiness.data.validation_timestamp)}
          </p>
          <ReasonList
            title="Blocking reasons"
            reasons={readiness.data.blocking_reasons}
          />
          <ReasonList title="Warnings" reasons={readiness.data.warnings} />
        </div>
      )}

      {canWrite && (
        <div className="form-grid">
          <div className="field field-wide">
            <label htmlFor="validation-reason">Validation reason</label>
            <input
              id="validation-reason" className="input" value={validationReason}
              onChange={(event) => setValidationReason(event.target.value)}
            />
          </div>
          <div className="form-actions">
            <button
              type="button" className="button"
              disabled={busy || !validationReason.trim()}
              onClick={handleValidate}
            >
              Validate chunks
            </button>
          </div>
        </div>
      )}
      {validation && (
        <div className="admin-note">
          <p>
            Validation {validation.valid ? 'passed' : 'failed'} for version{' '}
            {validation.chunk_version ?? '–'}:{' '}
            {validation.chunks.filter((item) => item.valid).length}/
            {validation.chunks.length} chunks valid.
          </p>
          <ReasonList title="Validation blocking reasons"
                      reasons={validation.blocking_reasons} />
          {validation.chunks.filter((item) => !item.valid).map((item) => (
            <ReasonList
              key={item.chunk_id}
              title={`Chunk ${item.chunk_id.slice(0, 8)}…`}
              reasons={item.blocking_reasons}
            />
          ))}
        </div>
      )}

      {/* ---------------------------------------------------------- versions */}
      <h3>Version history</h3>
      {!versions.data && !versions.error && <LoadingState label="Loading versions…" />}
      {versions.error && <ErrorState message={apiErrorMessage(versions.error)} />}
      {versions.data && versions.data.items.length === 0 && (
        <p className="muted">No chunk versions yet.</p>
      )}
      {versions.data && versions.data.items.length > 0 && (
        <div className="table-scroll">
          <table className="compare-table status-table">
            <thead>
              <tr>
                <th scope="col">Version</th>
                <th scope="col">Total</th>
                <th scope="col">Active</th>
                <th scope="col">Created</th>
                <th scope="col">Superseded</th>
                <th scope="col">Algorithm</th>
                <th scope="col">Current</th>
              </tr>
            </thead>
            <tbody>
              {versions.data.items.map((item) => (
                <tr key={item.chunk_version}>
                  <td>{item.chunk_version}</td>
                  <td>{item.total_chunks}</td>
                  <td>{item.active_chunks}</td>
                  <td>{formatDateTime(item.created_at)}</td>
                  <td>{formatDateTime(item.superseded_at)}</td>
                  <td>{item.chunking_algorithm_version || '–'}</td>
                  <td>{item.is_current ? 'Yes' : 'No'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* ------------------------------------------------------ chunk listing */}
      <h3>Chunks</h3>
      {!chunks.data && !chunks.error && <LoadingState label="Loading chunks…" />}
      {chunks.error && <ErrorState message={apiErrorMessage(chunks.error)} />}
      {chunks.data && chunks.data.items.length === 0 && (
        <p className="muted">No chunks generated yet.</p>
      )}
      {chunks.data && chunks.data.items.length > 0 && (
        <div className="table-scroll">
          <table className="compare-table">
            <thead>
              <tr>
                <th scope="col">Version</th>
                <th scope="col">Index</th>
                <th scope="col">Section</th>
                <th scope="col">Pages</th>
                <th scope="col">Active</th>
                <th scope="col">Hash</th>
                <th scope="col">Inspection</th>
              </tr>
            </thead>
            <tbody>
              {chunks.data.items.map((chunk) => {
                const chunkValidation = chunkValidationById[chunk.id]
                return (
                  <tr key={chunk.id}>
                    <td>{chunk.chunk_version}</td>
                    <td>{chunk.chunk_index}</td>
                    <td>
                      {chunk.section || '–'}
                      <div className="muted small">{chunk.section_type}</div>
                    </td>
                    <td>
                      {(chunk.page_references || []).map(
                        (reference) => reference.page_number,
                      ).join(', ') || chunk.page_number}
                    </td>
                    <td>{chunk.is_active ? 'Yes' : 'No'}</td>
                    <td className="mono small">{chunk.content_hash.slice(0, 12)}…</td>
                    <td>
                      <details>
                        <summary>Inspect</summary>
                        <dl className="info-grid">
                          <div className="info-item">
                            <dt>Chunk ID</dt>
                            <dd className="mono small">{chunk.id}</dd>
                          </div>
                          <div className="info-item">
                            <dt>Section hierarchy</dt>
                            <dd>{(chunk.section_hierarchy || []).join(' › ') || '–'}</dd>
                          </div>
                          <div className="info-item">
                            <dt>Page references</dt>
                            <dd>
                              {(chunk.page_references || []).map(
                                (reference) => reference.page_number,
                              ).join(', ') || chunk.page_number}
                            </dd>
                          </div>
                          <div className="info-item">
                            <dt>Characters / tokens</dt>
                            <dd>{chunk.char_count ?? '–'} / {chunk.token_count ?? '–'}</dd>
                          </div>
                          <div className="info-item">
                            <dt>Hash</dt>
                            <dd className="mono small">{chunk.content_hash}</dd>
                          </div>
                          <div className="info-item">
                            <dt>Medicine metadata</dt>
                            <dd>
                              {(chunk.medicine_metadata?.evidence_scopes || []).join(', ') || '–'}
                              {chunk.medicine_metadata?.links?.length
                                ? ` · ${chunk.medicine_metadata.links.length} approved link(s)`
                                : ''}
                            </dd>
                          </div>
                          <div className="info-item">
                            <dt>Validation</dt>
                            <dd>
                              {chunkValidation
                                ? (chunkValidation.valid ? 'Valid' : 'Invalid')
                                : 'Not validated in the current report'}
                            </dd>
                          </div>
                        </dl>
                        <pre className="page-text">{chunk.chunk_text}</pre>
                      </details>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {chunks.data && (
        <Pagination page={chunks.data.page} totalPages={chunks.data.total_pages}
                    onChange={setPage} label="Chunk pages" />
      )}
    </section>
  )
}
