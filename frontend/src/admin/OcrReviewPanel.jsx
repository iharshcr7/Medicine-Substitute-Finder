import { useEffect, useState } from 'react'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import { useApiRequest } from '../hooks/useApiRequest'
import {
  getOcrStatus,
  getPageOcr,
  getPagePreview,
  processOcr,
  reprocessPageOcr,
  reviewPageOcr,
} from './adminApi'

function Metric({ label, value }) {
  return (
    <div className="stat-card">
      <div className="stat-value">{value ?? '–'}</div>
      <div className="stat-label">{label}</div>
    </div>
  )
}

function WarningList({ warnings }) {  if (!warnings?.length) return null
  return (
    <div className="blocked-reasons">
      <strong>Pharmaceutical-content warnings</strong>
      <ul>
        {warnings.map((warning, index) => (
          <li key={`${warning.code}-${warning.line}-${index}`}>
            <span className="badge badge-warning">{warning.severity}</span>{' '}
            {warning.message}
            {warning.token ? <> (token: <span className="mono">{warning.token}</span>)</> : null}
            {warning.line ? <> · line {warning.line}</> : null}
          </li>
        ))}
      </ul>
    </div>
  )
}

function CorrectionEditor({ page, disabled, onSave }) {
  const [value, setValue] = useState(
    page.corrected_text ?? page.ocr_text ?? '',
  )
  return (
    <>
      <div className="field field-wide">
        <label htmlFor="ocr-corrected-text">Corrected text</label>
        <textarea
          id="ocr-corrected-text" className="input" rows="6"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </div>
      <div className="form-actions">
        <button
          type="button" className="button"
          disabled={disabled || !value.trim()}
          onClick={() => onSave(value)}
        >
          Save correction
        </button>
      </div>
    </>
  )
}

export default function OcrReviewPanel({
  documentId, canWrite, refreshToken = 0, onChanged,
}) {
  const [refresh, setRefresh] = useState(0)
  const [selectedPageId, setSelectedPageId] = useState(null)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState(null)
  const [processReason, setProcessReason] = useState('')
  const [processResult, setProcessResult] = useState(null)
  const [reviewReason, setReviewReason] = useState('')
  const [notes, setNotes] = useState('')
  const [previewUrl, setPreviewUrl] = useState(null)

  const cacheKey = `${documentId}-${refreshToken}-${refresh}`
  const status = useApiRequest(
    (signal) => getOcrStatus(documentId, {}, signal),
    `ocr-status-${cacheKey}`,
  )
  const activePageId = selectedPageId ?? status.data?.pages?.[0]?.page_id ?? null
  const detail = useApiRequest(
    (signal) => getPageOcr(documentId, activePageId, signal),
    activePageId ? `ocr-page-${activePageId}-${cacheKey}` : null,
  )

  useEffect(() => {
    if (!activePageId) return undefined
    let cancelled = false
    let url = null
    getPagePreview(documentId, activePageId)
      .then((response) => {
        if (cancelled) return
        url = URL.createObjectURL(response.data)
        setPreviewUrl(url)
      })
      .catch(() => {
        if (!cancelled) setPreviewUrl(null)
      })
    return () => {
      cancelled = true
      if (url) URL.revokeObjectURL(url)
    }
  }, [documentId, activePageId])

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

  async function handleProcess() {
    const result = await run(
      () => processOcr(documentId, { reason: processReason }),
      'OCR processing finished',
    )
    if (result) {
      setProcessResult(result)
      reload()
    }
  }

  async function handleReprocess() {
    const result = await run(
      () => reprocessPageOcr(documentId, selectedPageId, {
        reason: reviewReason || 'OCR page reprocess requested',
      }),
      'OCR page reprocessed',
    )
    if (result) {
      setProcessResult(result)
      reload()
    }
  }

  async function handleReview(decision, correctedText) {
    const result = await run(
      () => reviewPageOcr(documentId, selectedPageId, {
        decision,
        reason: reviewReason,
        notes: notes || undefined,
        corrected_text: correctedText,
      }),
      `OCR review recorded (${decision})`,
    )
    if (result) reload()
  }

  if (status.error) return <ErrorState message={apiErrorMessage(status.error)} />
  if (!status.data) return <LoadingState label="Loading OCR status…" />
  if (status.data.ocr_required_pages === 0) return null

  const engine = status.data.engine
  const page = detail.data

  return (
    <section className="panel" aria-labelledby="ocr-review-heading" aria-busy={busy}>
      <div className="panel-heading-row">
        <h2 id="ocr-review-heading">OCR review</h2>
      </div>

      {feedback && (
        <p
          className={feedback.type === 'error' ? 'form-error' : 'form-success'}
          role="status"
          aria-live="polite"
        >
          {feedback.text}
        </p>
      )}
      {busy && <p className="muted" role="status">Working…</p>}

      <div className="stat-grid">
        <Metric label="OCR pages" value={status.data.ocr_required_pages} />
        <Metric label="Completed" value={status.data.status_counts.completed ?? 0} />
        <Metric
          label="Low confidence"
          value={status.data.status_counts.low_confidence ?? 0}
        />
        <Metric label="Failed" value={status.data.status_counts.failed ?? 0} />
        <Metric label="Approved" value={status.data.review_counts.approved ?? 0} />
        <Metric
          label="Needs review"
          value={(status.data.review_counts.review_required ?? 0)
            + (status.data.review_counts.pending_review ?? 0)}
        />
      </div>

      <p className="muted small">
        Engine: {engine.name} {engine.version || ''} ·{' '}
        {engine.available ? 'available' : 'unavailable'} · thresholds{' '}
        {status.data.thresholds.high_confidence}/
        {status.data.thresholds.medium_confidence}
      </p>
      {!engine.available && (
        <p className="form-error">
          OCR engine unavailable: {engine.error
            || 'install Tesseract and the pytesseract package.'}
        </p>
      )}

      {canWrite && (
        <fieldset className="admin-note">
          <legend>Process scanned pages</legend>
          <div className="form-grid">
            <div className="field field-wide">
              <label htmlFor="ocr-process-reason">Reason</label>
              <input
                id="ocr-process-reason" className="input" value={processReason}
                onChange={(event) => setProcessReason(event.target.value)}
              />
            </div>
          </div>
          <div className="form-actions">
            <button
              type="button" className="button primary"
              disabled={busy || !engine.available || !processReason.trim()}
              onClick={handleProcess}
            >
              Process OCR
            </button>
          </div>
          {processResult && (
            <div className="form-success">
              Pages targeted {processResult.pages_targeted}, processed{' '}
              {processResult.pages_processed}, failed {processResult.pages_failed},
              low confidence {processResult.pages_low_confidence}, remaining{' '}
              {processResult.pages_remaining}. Chunks invalidated:{' '}
              {processResult.chunks_invalidated}.
            </div>
          )}
        </fieldset>
      )}

      <h3>Scanned pages</h3>
      <div className="table-scroll">
        <table className="compare-table status-table">
          <caption className="sr-only">Pages that require OCR and their state</caption>
          <thead>
            <tr>
              <th scope="col">Page</th>
              <th scope="col">OCR status</th>
              <th scope="col">Review</th>
              <th scope="col">Confidence</th>
              <th scope="col">Warnings</th>
              <th scope="col">Usable</th>
              <th scope="col">Open</th>
            </tr>
          </thead>
          <tbody>
            {status.data.pages.map((item) => (
              <tr key={item.page_id}>
                <td>{item.page_number}</td>
                <td>{item.ocr_status}</td>
                <td>{item.ocr_review_status}</td>
                <td>{item.confidence ?? '–'}
                  {item.confidence_tier ? ` (${item.confidence_tier})` : ''}</td>
                <td>{item.warnings}
                  {item.critical_warnings ? ` (${item.critical_warnings} critical)` : ''}</td>
                <td>{item.usable ? 'Yes' : 'No'}</td>
                <td>
                  <button
                    type="button" className="button"
                    onClick={() => setSelectedPageId(item.page_id)}
                  >
                    Open
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {activePageId && !page && !detail.error && (
        <LoadingState label="Loading page OCR…" />
      )}
      {detail.error && <ErrorState message={apiErrorMessage(detail.error)} />}
      {page && (
        <div className="admin-note">
          <div className="panel-heading-row">
            <h3>Page {page.page_number}</h3>
            <span className="badge badge-neutral">{page.ocr_status}</span>
            <span className="badge badge-info">{page.ocr_review_status}</span>
            {page.ocr_confidence !== null && (
              <span className="badge badge-neutral">
                confidence {page.ocr_confidence}
              </span>
            )}
            <span className="muted small">
              {page.ocr_engine} {page.ocr_engine_version || ''} · version{' '}
              {page.ocr_version}
            </span>
          </div>

          {previewUrl && (
            <img
              src={previewUrl}
              alt={`Rendered source page ${page.page_number}`}
              style={{ maxWidth: '100%', height: 'auto' }}
            />
          )}

          <WarningList warnings={page.validation_warnings} />
          {page.last_failure && (
            <p className="form-error">
              Last OCR failure: {page.last_failure.error}
            </p>
          )}

          <h4>Native extracted text</h4>
          <pre className="page-text">{page.native_extracted_text || '(no native text)'}</pre>
          <h4>OCR text</h4>
          <pre className="page-text">{page.ocr_text || '(no OCR text)'}</pre>
          {page.corrected_text && (
            <>
              <h4>Reviewer-corrected text</h4>
              <pre className="page-text">{page.corrected_text}</pre>
            </>
          )}
          <p className="muted small">
            Effective text used by chunking: {page.usable ? 'approved' : 'not approved'}
          </p>

          {canWrite && (
            <fieldset>
              <legend>Review this page</legend>
              <div className="form-grid">
                <div className="field field-wide">
                  <label htmlFor="ocr-review-reason">Review reason</label>
                  <input
                    id="ocr-review-reason" className="input" value={reviewReason}
                    onChange={(event) => setReviewReason(event.target.value)}
                  />
                </div>
                <div className="field field-wide">
                  <label htmlFor="ocr-review-notes">Notes (optional)</label>
                  <input
                    id="ocr-review-notes" className="input" value={notes}
                    onChange={(event) => setNotes(event.target.value)}
                  />
                </div>
              </div>
              <CorrectionEditor
                key={`${page.page_id}-${page.ocr_version}-${page.corrected_text ? 'corrected' : 'ocr'}`}
                page={page}
                disabled={busy || !reviewReason.trim()}
                onSave={(value) => handleReview('correct', value)}
              />
              <div className="form-actions">
                <button
                  type="button" className="button primary"
                  disabled={busy || !reviewReason.trim()}
                  onClick={() => handleReview('approve')}
                >
                  Approve OCR text
                </button>
                <button
                  type="button" className="button"
                  disabled={busy || !reviewReason.trim()}
                  onClick={() => handleReview('reject')}
                >
                  Reject OCR text
                </button>
                <button
                  type="button" className="button"
                  disabled={busy}
                  onClick={handleReprocess}
                >
                  Reprocess page
                </button>
              </div>
            </fieldset>
          )}

          {page.corrections.length > 0 && (
            <>
              <h4>Correction history</h4>
              <ul className="audit-timeline">
                {page.corrections.map((item) => (
                  <li key={`${item.at}-${item.corrected_hash}`}>
                    <div className="audit-head">
                      <strong>{item.reviewer}</strong>
                      <span className="muted small">{item.at}</span>
                    </div>
                    <p>{item.reason}</p>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </section>
  )
}
