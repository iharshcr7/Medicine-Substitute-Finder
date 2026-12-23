import { useEffect, useState } from 'react'

import { apiErrorMessage } from '../api/client'
import { askRagQuestion, getPagePreview } from './adminApi'

const STATUS_LABELS = {
  answered: 'Answered',
  partially_answered: 'Partially answered',
  insufficient_evidence: 'Insufficient evidence',
  conflicting_evidence: 'Conflicting evidence',
  generation_unavailable: 'Generation unavailable',
  generation_failed: 'Generation failed',
  refused: 'Outside this system’s scope',
}

function statusClass(status) {
  if (status === 'answered') return 'badge badge-info'
  if (status === 'generation_failed' || status === 'generation_unavailable') {
    return 'badge badge-neutral'
  }
  return 'badge badge-warning'
}

function emptyFilters() {
  return {
    medicine_id: '', document_type: '', jurisdiction: '', top_k: 5,
  }
}

export default function AdminEvidenceAnswerPage() {
  const [query, setQuery] = useState('')
  const [filters, setFilters] = useState(emptyFilters)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [answer, setAnswer] = useState(null)
  const [expandedCitation, setExpandedCitation] = useState(null)
  const [preview, setPreview] = useState(null)
  const [previewError, setPreviewError] = useState(null)

  useEffect(() => () => {
    if (preview?.url) URL.revokeObjectURL(preview.url)
  }, [preview])

  async function handleSubmit(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setAnswer(null)
    setExpandedCitation(null)
    setPreview(null)
    const payload = { query, top_k: Number(filters.top_k) }
    if (filters.medicine_id) payload.medicine_id = Number(filters.medicine_id)
    for (const key of ['document_type', 'jurisdiction']) {
      if (filters[key].trim()) payload[key] = filters[key].trim()
    }
    try {
      setAnswer(await askRagQuestion(payload))
    } catch (requestError) {
      setError(apiErrorMessage(requestError))
    } finally {
      setBusy(false)
    }
  }

  async function showPreview(citation) {
    const reference = citation.page_references?.[0]
    if (!reference?.page_id) {
      setPreviewError('No stored page reference is available for this citation.')
      return
    }
    setPreviewError(null)
    try {
      const response = await getPagePreview(citation.document_id, reference.page_id)
      setPreview({
        citationId: citation.citation_id,
        page: reference.page_number,
        url: URL.createObjectURL(response.data),
      })
    } catch (requestError) {
      setPreviewError(apiErrorMessage(requestError))
    }
  }

  return (
    <div className="admin-page">
      <div className="admin-page-heading">
        <h1>Evidence answers</h1>
        <p>
          Answers are generated only from approved, licensed and currently
          eligible documents, with verified page-level citations.
        </p>
      </div>

      <section className="panel">
        <h2>Ask a question</h2>
        <form onSubmit={handleSubmit}>
          <div className="field field-wide">
            <label htmlFor="answer-query">Question</label>
            <textarea
              id="answer-query" className="input" rows="3" maxLength="500"
              value={query} required
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>
          <div className="form-grid">
            <div className="field">
              <label htmlFor="answer-medicine">Medicine ID (optional)</label>
              <input
                id="answer-medicine" className="input" type="number" min="1"
                value={filters.medicine_id}
                onChange={(event) => setFilters({ ...filters, medicine_id: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="answer-document-type">Document type (optional)</label>
              <input
                id="answer-document-type" className="input"
                value={filters.document_type}
                onChange={(event) => setFilters({ ...filters, document_type: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="answer-jurisdiction">Jurisdiction (optional)</label>
              <input
                id="answer-jurisdiction" className="input"
                value={filters.jurisdiction}
                onChange={(event) => setFilters({ ...filters, jurisdiction: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="answer-top-k">Evidence results</label>
              <input
                id="answer-top-k" className="input" type="number" min="1" max="50"
                value={filters.top_k}
                onChange={(event) => setFilters({ ...filters, top_k: event.target.value })}
              />
            </div>
          </div>
          <div className="form-actions">
            <button type="submit" className="button primary" disabled={busy || !query.trim()}>
              {busy ? 'Retrieving and generating…' : 'Get evidence-grounded answer'}
            </button>
          </div>
        </form>
        {error && <p className="form-error" role="alert">{error}</p>}
        {busy && <p className="muted" role="status">Working…</p>}
      </section>

      {answer && (
        <section className="panel" aria-live="polite" aria-busy={busy}>
          <h2>Answer</h2>
          <p>
            <span className={statusClass(answer.status)}>
              {STATUS_LABELS[answer.status] || answer.status}
            </span>{' '}
            {answer.confidence && (
              <span className="muted small">confidence: {answer.confidence}</span>
            )}
          </p>
          <p>{answer.answer}</p>
          {answer.insufficient_evidence && (
            <p className="muted">
              The available evidence was not sufficient for a complete answer.
            </p>
          )}

          {answer.claims.length > 0 && (
            <>
              <h3>Supported claims</h3>
              <ol className="audit-timeline">
                {answer.claims.map((claim, index) => (
                  <li key={`${index}-${claim.text}`}>
                    <p>{claim.text}</p>
                    <div className="admin-row-actions">
                      {claim.citations.map((citation) => (
                        <button
                          key={citation.citation_id}
                          type="button" className="badge badge-info"
                          aria-expanded={expandedCitation === citation.citation_id}
                          onClick={() => setExpandedCitation(
                            expandedCitation === citation.citation_id
                              ? null : citation.citation_id,
                          )}
                        >
                          {citation.citation_id}
                        </button>
                      ))}
                    </div>
                    {claim.citations
                      .filter((citation) => citation.citation_id === expandedCitation)
                      .map((citation) => (
                        <div key={citation.citation_id} className="admin-note">
                          <p>
                            <strong>{citation.document_title}</strong>
                            {' · '}pages {citation.pages.join(', ') || '–'}
                            {' · '}{citation.section || 'section unknown'}
                          </p>
                          <p className="muted small">
                            Evidence scope: {(citation.evidence_scopes || []).join(', ')}
                          </p>
                          <button
                            type="button" className="button"
                            onClick={() => showPreview(citation)}
                          >
                            Preview source page
                          </button>
                        </div>
                      ))}
                  </li>
                ))}
              </ol>
            </>
          )}
          {previewError && <p className="form-error" role="alert">{previewError}</p>}
          {preview && (
            <figure>
              <img
                src={preview.url}
                alt={`Source page ${preview.page} for citation ${preview.citationId}`}
                style={{ maxWidth: '100%', height: 'auto' }}
              />
              <figcaption className="muted small">
                Citation {preview.citationId} · page {preview.page}
              </figcaption>
            </figure>
          )}

          {answer.limitations.length > 0 && (
            <>
              <h3>Limitations</h3>
              <ul>{answer.limitations.map((item) => <li key={item}>{item}</li>)}</ul>
            </>
          )}

          {answer.conflicts.length > 0 && (
            <>
              <h3>Conflicting evidence</h3>
              {answer.conflicts.map((conflict) => (
                <div key={`${conflict.section_type}-${conflict.unit}`}
                     className="blocked-reasons">
                  <strong>{conflict.section_type} · {conflict.unit}</strong>
                  <ul>
                    {conflict.values.map((value) => (
                      <li key={`${value.citation_id}-${value.value}`}>
                        {value.value} {value.unit} [{value.citation_id}]
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </>
          )}

          {answer.rejected_claims.length > 0 && (
            <>
              <h3>Removed unsupported statements</h3>
              <ul>
                {answer.rejected_claims.map((claim, index) => (
                  <li key={`${index}-${claim.text}`}>
                    <span className="muted small">{claim.reasons.join(', ')}</span>
                    {' '}{claim.text}
                  </li>
                ))}
              </ul>
            </>
          )}

          <h3>Evidence metadata</h3>
          <dl className="info-grid">
            <div className="info-item">
              <dt>Evidence scopes</dt>
              <dd>{answer.evidence_scopes.join(', ') || '–'}</dd>
            </div>
            <div className="info-item">
              <dt>Verified citations</dt>
              <dd>{answer.citations.length}</dd>
            </div>
            <div className="info-item">
              <dt>Retrieved chunk candidates</dt>
              <dd>{answer.retrieval?.counts?.merged_candidates ?? '–'}</dd>
            </div>
            <div className="info-item">
              <dt>Provider / model</dt>
              <dd>
                {answer.generation.provider || 'unavailable'}
                {answer.generation.model ? ` / ${answer.generation.model}` : ''}
              </dd>
            </div>
            <div className="info-item">
              <dt>Prompt version</dt>
              <dd>{answer.generation.prompt_version}</dd>
            </div>
          </dl>
        </section>
      )}
    </div>
  )
}
