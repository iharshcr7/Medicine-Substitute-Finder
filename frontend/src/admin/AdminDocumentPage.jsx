import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import Pagination from '../components/Pagination'
import { useApiRequest } from '../hooks/useApiRequest'
import {
  approveDocument,
  createMedicineLink,
  decideMedicineLink,
  getDocument,
  getDocumentPages,
  getEligibility,
  getReadiness,
  getReview,
  listMedicineLinks,
  rejectDocument,
  requestChanges,
  reviewLicensing,
  revokeDocument,
  searchMedicineCandidates,
  submitReview,
  verifySource,
} from './adminApi'
import { useAuth } from './AuthContext'
import ChunkManagementPanel from './ChunkManagementPanel'
import DocumentStatusOverview from './DocumentStatusOverview'
import EmbeddingManagementPanel from './EmbeddingManagementPanel'
import LicenceEvidencePanel from './LicenceEvidencePanel'
import MetadataEditor from './MetadataEditor'
import OcrReviewPanel from './OcrReviewPanel'
import { PERMISSION_SCOPES } from './permissionScopes'
import SourceEvidencePanel from './SourceEvidencePanel'

function formatDateTime(value) {
  return value ? new Date(value).toLocaleString('en-IN') : '–'
}

function Value({ label, value }) {
  return (
    <div className="info-item">
      <dt>{label}</dt>
      <dd>{value === null || value === undefined || value === '' ? 'Not specified' : value}</dd>
    </div>
  )
}

const REVIEW_ACTIONS = {
  submit: submitReview,
  approve: approveDocument,
  reject: rejectDocument,
  'request-changes': requestChanges,
  revoke: revokeDocument,
}

export default function AdminDocumentPage() {
  const { documentId } = useParams()
  const { hasRole } = useAuth()
  const canWrite = hasRole('admin', 'reviewer')
  const isAdmin = hasRole('admin')

  const [refresh, setRefresh] = useState(0)
  const [feedback, setFeedback] = useState(null)
  const [busy, setBusy] = useState(false)
  const [pagesPage, setPagesPage] = useState(1)

  const detail = useApiRequest(
    (signal) => getDocument(documentId, signal), `detail-${documentId}-${refresh}`,
  )
  const review = useApiRequest(
    (signal) => getReview(documentId, signal), `review-${documentId}-${refresh}`,
  )
  const pages = useApiRequest(
    (signal) => getDocumentPages(documentId, { page: pagesPage, page_size: 10 }, signal),
    `pages-${documentId}-${pagesPage}-${refresh}`,
  )
  const links = useApiRequest(
    (signal) => listMedicineLinks(documentId, signal), `links-${documentId}-${refresh}`,
  )
  const eligibility = useApiRequest(
    (signal) => getEligibility(documentId, signal), `eligibility-${documentId}-${refresh}`,
  )
  const readiness = useApiRequest(
    (signal) => getReadiness(documentId, signal), `readiness-${documentId}-${refresh}`,
  )

  const [reviewAction, setReviewAction] = useState('approve')
  const [reviewReason, setReviewReason] = useState('')
  const [acknowledge, setAcknowledge] = useState(false)
  const [licenceForm, setLicenceForm] = useState({
    licence_status: 'approved', evidence_reference: '', source_url: '', reason: '',
  })
  const [sourceForm, setSourceForm] = useState({
    source_authentic: true, source_category: 'A', country: 'India',
    jurisdiction: 'India-CDSCO', classification: 'product_specific', reason: '',
  })
  const [candidateQuery, setCandidateQuery] = useState('')
  const [candidates, setCandidates] = useState([])
  const [selectedCandidate, setSelectedCandidate] = useState('')
  const [linkType, setLinkType] = useState('product_level')
  const [linkReason, setLinkReason] = useState('')
  const [linkDecisionReason, setLinkDecisionReason] = useState('')

  async function perform(action, successMessage) {
    setBusy(true)
    setFeedback(null)
    try {
      await action()
      setFeedback({ type: 'success', text: successMessage })
      setRefresh((value) => value + 1)
    } catch (error) {
      setFeedback({ type: 'error', text: apiErrorMessage(error) })
    } finally {
      setBusy(false)
    }
  }

  function handleSaved(message) {
    setFeedback({ type: 'success', text: message })
    setRefresh((value) => value + 1)
  }

  function handleError(message) {
    setFeedback({ type: 'error', text: message })
  }

  async function searchCandidates(event) {
    event.preventDefault()
    try {
      const result = await searchMedicineCandidates(documentId,
        { q: candidateQuery, page_size: 10 })
      setCandidates(result.items)
    } catch (error) {
      setFeedback({ type: 'error', text: apiErrorMessage(error) })
    }
  }

  const document = detail.data
  const licenceScopes = (document?.licence_evidence || {}).permission_scopes || {}
  const unpermittedScopes = PERMISSION_SCOPES
    .filter(([name]) => licenceScopes[name] !== true)
    .map(([, label]) => label)
  const canApprove = canWrite && review.data &&
    review.data.verification_status === 'pending_review'

  return (
    <div className="admin-page">
      <div className="admin-page-heading">
        <div>
          <Link className="admin-back-link" to="/admin/documents">← Documents</Link>
          <h1>{document?.document_title || document?.original_filename || 'Document'}</h1>
          <p className="muted">{document?.original_filename}</p>
        </div>
      </div>

      {feedback && (
        <p className={feedback.type === 'error' ? 'form-error' : 'form-success'}
           role="status">
          {feedback.text}
        </p>
      )}

      {!document && !detail.error && <LoadingState label="Loading document…" />}
      {detail.error && <ErrorState title="Could not load the document"
                                   message={apiErrorMessage(detail.error)} />}

      {document && (
        <>
          <section className="panel">
            <div className="panel-heading-row">
              <h2>Document metadata</h2>
              <div className="badge-row">
                <span className="badge badge-info">{document.verification_status}</span>
                <span className="badge badge-neutral">Licence: {document.licence_status}</span>
                <span className="badge badge-neutral">Source: {document.source_verification_status}</span>
                <span className="badge badge-neutral">Link: {document.link_status}</span>
              </div>
            </div>
            <dl className="info-grid">
              <Value label="Original filename" value={document.original_filename} />
              <Value label="Source name" value={document.source_name} />
              <Value label="Source URL" value={document.source_url} />
              <Value label="Source category" value={document.source_category} />
              <Value label="Country" value={document.country} />
              <Value label="Jurisdiction" value={document.jurisdiction} />
              <Value label="Manufacturer" value={document.manufacturer} />
              <Value label="Brand name" value={document.brand_name} />
              <Value label="Document type" value={document.document_type} />
              <Value label="Language" value={document.language} />
              <Value label="Publication date" value={document.publication_date} />
              <Value label="Revision date" value={document.revision_date} />
              <Value label="Retrieval date" value={formatDateTime(document.retrieval_date)} />
              <Value label="Licence information" value={document.licence_information} />
              <Value label="Extraction" value={`${document.extraction_status} (${document.extraction_method || 'no method'})`} />
              <Value label="OCR required" value={document.ocr_required ? 'Yes' : 'No'} />
              <Value label="Page count" value={document.page_count} />
              <Value label="SHA-256" value={document.document_hash} />
              <Value label="Error message" value={document.error_message} />
              <Value label="Registered" value={formatDateTime(document.created_at)} />
            </dl>
            <MetadataEditor document={document} canWrite={canWrite}
                            onSaved={handleSaved} onError={handleError} />
          </section>

          <DocumentStatusOverview
            document={document}
            eligibility={eligibility.data}
            links={links.data}
            activeChunks={eligibility.data?.chunks?.active ?? 0}
          />

          <section className="panel">
            <h2>Retrieval eligibility</h2>
            {!eligibility.data && !eligibility.error && <LoadingState label="Checking eligibility…" />}
            {eligibility.error && <ErrorState message={apiErrorMessage(eligibility.error)} />}
            {eligibility.data && (
              <>
                <p>
                  <span className={`badge ${eligibility.data.eligible ? 'badge-info' : 'badge-warning'}`}>
                    {eligibility.data.eligible ? 'Eligible' : 'Not eligible'}
                  </span>
                  {' '}Evidence scopes: {eligibility.data.evidence_scopes.join(', ') || 'none'}
                </p>
                {eligibility.data.reasons.length > 0 && (
                  <ul className="limitation-list">
                    {eligibility.data.reasons.map((reason) => <li key={reason}>{reason}</li>)}
                  </ul>
                )}
                <p className="muted small">
                  Chunks: {eligibility.data.chunks.total} total,{' '}
                  {eligibility.data.chunks.active} active,{' '}
                  {eligibility.data.chunks.eligible} eligible.{' '}
                  {Object.entries(eligibility.data.chunks.ineligibility_reasons)
                    .map(([reason, count]) => `${reason} (${count})`).join(', ')}
                </p>
              </>
            )}
          </section>

          <section className="panel">
            <h2>Readiness validation</h2>
            {!readiness.data && !readiness.error && (
              <LoadingState label="Validating readiness…" />
            )}
            {readiness.error && <ErrorState message={apiErrorMessage(readiness.error)} />}
            {readiness.data && (
              <>
                <p>
                  <span className={`badge ${readiness.data.eligible ? 'badge-info' : 'badge-warning'}`}>
                    {readiness.data.eligible ? 'Ready for retrieval' : 'Not ready'}
                  </span>{' '}
                  <span className="muted small">
                    validated {formatDateTime(readiness.data.validation_timestamp)}
                  </span>
                </p>
                <div className="table-scroll">
                  <table className="compare-table status-table">
                    <caption className="sr-only">Readiness validation by area</caption>
                    <thead>
                      <tr>
                        <th scope="col">Area</th>
                        <th scope="col">Status</th>
                        <th scope="col">Blocking reasons</th>
                        <th scope="col">Warnings</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(readiness.data.sections).map(([name, section]) => (
                        <tr key={name}>
                          <td>{name}</td>
                          <td>
                            <span className={`badge ${section.passed ? 'badge-info' : 'badge-warning'}`}>
                              {section.passed ? 'Passed' : 'Blocked'}
                            </span>
                          </td>
                          <td className="small">
                            {section.blocking_reasons.join(', ') || '–'}
                          </td>
                          <td className="small">{section.warnings.join(', ') || '–'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {readiness.data.blocking_reasons.length > 0 && (
                  <ul className="limitation-list">
                    {readiness.data.blocking_reasons.map((reason) => (
                      <li key={reason}>{reason}</li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </section>

          {canWrite && (
            <section className="panel">
              <h2>Review decision</h2>
              <p className="muted small">
                Current status: {review.data?.verification_status || '…'}. Approval requires
                verified source/jurisdiction, an approved licence and complete metadata.
              </p>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="review-action">Action</label>
                  <select id="review-action" className="input" value={reviewAction}
                          onChange={(event) => setReviewAction(event.target.value)}>
                    <option value="submit">Submit for review</option>
                    <option value="approve">Approve</option>
                    <option value="reject">Reject</option>
                    <option value="request-changes">Request changes</option>
                    {isAdmin && <option value="revoke">Revoke approval</option>}
                  </select>
                </div>
                <div className="field field-wide">
                  <label htmlFor="review-reason">Review reason</label>
                  <input id="review-reason" className="input" value={reviewReason}
                         onChange={(event) => setReviewReason(event.target.value)} />
                </div>
                {reviewAction === 'approve' && (
                  <label className="checkbox-row field-wide">
                    <input type="checkbox" checked={acknowledge}
                           onChange={(event) => setAcknowledge(event.target.checked)} />
                    I acknowledge partial extraction / OCR-required page limitations.
                  </label>
                )}
              </div>
              <div className="form-actions">
                <button type="button" className="button primary" disabled={busy || !canApprove}
                        onClick={() => perform(
                          () => REVIEW_ACTIONS[reviewAction](documentId, reviewAction === 'approve'
                            ? { reason: reviewReason, extraction_limitations_acknowledged: acknowledge }
                            : { reason: reviewReason }),
                          `Review action recorded: ${reviewAction}`,
                        )}>
                  Record decision
                </button>
              </div>
            </section>
          )}

          <LicenceEvidencePanel document={document} canWrite={canWrite}
                                onSaved={handleSaved} onError={handleError} />

          {canWrite && (
            <section className="panel">
              <h2>Licensing review</h2>
              <p className="muted small">
                Licensing is never inferred from a domain, government branding,
                filename or PDF metadata.
              </p>
              {unpermittedScopes.length > 0 && (
                <p className="muted small">
                  Approval is blocked until these permission scopes are assessed as
                  permitted and recorded: {unpermittedScopes.join(', ')}.
                </p>
              )}
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="licence-status">Licence status</label>
                  <select id="licence-status" className="input"
                          value={licenceForm.licence_status}
                          onChange={(event) => setLicenceForm({ ...licenceForm, licence_status: event.target.value })}>
                    {['approved', 'restricted', 'rejected', 'permission_required'].map((value) => (
                      <option key={value} value={value}>{value}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="licence-evidence">Evidence reference</label>
                  <input id="licence-evidence" className="input"
                         value={licenceForm.evidence_reference}
                         onChange={(event) => setLicenceForm({ ...licenceForm, evidence_reference: event.target.value })} />
                </div>
                <div className="field">
                  <label htmlFor="licence-url">Supporting URL</label>
                  <input id="licence-url" className="input" value={licenceForm.source_url}
                         onChange={(event) => setLicenceForm({ ...licenceForm, source_url: event.target.value })} />
                </div>
                <div className="field field-wide">
                  <label htmlFor="licence-reason">Licensing decision reason</label>
                  <input id="licence-reason" className="input" value={licenceForm.reason}
                         onChange={(event) => setLicenceForm({ ...licenceForm, reason: event.target.value })} />
                </div>
              </div>
              <div className="form-actions">
                <button type="button" className="button primary" disabled={busy}
                        onClick={() => {
                          const decision = licenceForm.licence_status
                          if (['approved', 'rejected'].includes(decision)
                              && !window.confirm(
                                `Record licence decision "${decision}"? It is audited and cannot be silently overwritten.`,
                              )) return
                          perform(
                            () => reviewLicensing(documentId, licenceForm),
                            'Licensing decision recorded',
                          )
                        }}>
                  Record licensing decision
                </button>
              </div>
            </section>
          )}

          <SourceEvidencePanel document={document} canWrite={canWrite}
                               onSaved={handleSaved} onError={handleError} />

          {canWrite && (
            <section className="panel">
              <h2>Source and jurisdiction verification</h2>
              <div className="form-grid">
                <label className="checkbox-row">
                  <input type="checkbox" checked={sourceForm.source_authentic}
                         onChange={(event) => setSourceForm({ ...sourceForm, source_authentic: event.target.checked })} />
                  Source authenticity confirmed
                </label>
                <div className="field">
                  <label htmlFor="source-category">Source category</label>
                  <input id="source-category" className="input" value={sourceForm.source_category}
                         onChange={(event) => setSourceForm({ ...sourceForm, source_category: event.target.value })} />
                </div>
                <div className="field">
                  <label htmlFor="source-country">Country</label>
                  <input id="source-country" className="input" value={sourceForm.country}
                         onChange={(event) => setSourceForm({ ...sourceForm, country: event.target.value })} />
                </div>
                <div className="field">
                  <label htmlFor="source-jurisdiction">Jurisdiction</label>
                  <input id="source-jurisdiction" className="input" value={sourceForm.jurisdiction}
                         onChange={(event) => setSourceForm({ ...sourceForm, jurisdiction: event.target.value })} />
                </div>
                <div className="field">
                  <label htmlFor="source-classification">Classification</label>
                  <select id="source-classification" className="input"
                          value={sourceForm.classification}
                          onChange={(event) => setSourceForm({ ...sourceForm, classification: event.target.value })}>
                    <option value="product_specific">product_specific</option>
                    <option value="general_safety">general_safety</option>
                  </select>
                </div>
                <div className="field field-wide">
                  <label htmlFor="source-reason">Source verification reason</label>
                  <input id="source-reason" className="input" value={sourceForm.reason}
                         onChange={(event) => setSourceForm({ ...sourceForm, reason: event.target.value })} />
                </div>
              </div>
              <div className="form-actions">
                <button type="button" className="button primary" disabled={busy}
                        onClick={() => perform(
                          () => verifySource(documentId, sourceForm),
                          'Source verification recorded',
                        )}>
                  Record source verification
                </button>
              </div>
            </section>
          )}

          <section className="panel">
            <h2>Extracted pages</h2>
            {!pages.data && !pages.error && <LoadingState label="Loading pages…" />}
            {pages.error && <ErrorState message={apiErrorMessage(pages.error)} />}
            {pages.data && pages.data.items.length === 0 && <p className="muted">No pages.</p>}
            {pages.data && pages.data.items.map((page) => (
              <article key={page.id} className="page-entry">
                <div className="page-entry-head">
                  <strong>Page {page.page_number}</strong>
                  <span className="badge badge-neutral">{page.extraction_status}</span>
                  {page.ocr_required && <span className="badge badge-warning">OCR required</span>}
                  {page.is_scanned && <span className="badge badge-warning">Scanned</span>}
                  <span className="muted small">
                    {page.character_count} chars · {page.word_count} words
                  </span>
                </div>
                {page.extraction_warning && (
                  <p className="muted small">{page.extraction_warning}</p>
                )}
                <details>
                  <summary>Page text</summary>
                  <pre className="page-text">{page.extracted_text || '(no text)'}</pre>
                </details>
              </article>
            ))}
            {pages.data && (
              <Pagination page={pages.data.page} totalPages={pages.data.total_pages}
                          onChange={setPagesPage} label="Extracted page pages" />
            )}
          </section>

          <OcrReviewPanel
            documentId={documentId}
            canWrite={canWrite}
            refreshToken={refresh}
            onChanged={() => setRefresh((value) => value + 1)}
          />

          <section className="panel">
            <h2>Medicine links</h2>
            {links.data && links.data.items.length === 0 && (
              <p className="muted">No medicine links yet.</p>
            )}
            {links.data && links.data.items.length > 0 && (
              <ul className="substitute-list">
                {links.data.items.map((link) => (
                  <li key={link.id} className="substitute-card">
                    <div className="substitute-head">
                      <strong>{link.medicine.brand_name}</strong>
                      <span className="badge badge-neutral">{link.link_type}</span>
                      <span className="badge badge-info">{link.link_status}</span>
                    </div>
                    <p className="muted small">
                      Medicine ID {link.medicine.id}
                      {' · '}{link.medicine.generic_name || 'generic not specified'}
                      {' · '}{link.medicine.manufacturer}
                      {' · '}{link.medicine.dosage_form}
                      {' · pack '}{link.medicine.pack_size || 'not specified'}
                      {' · source product '}{link.medicine.source_product_id}
                    </p>
                    <ul className="compact-list">
                      {link.medicine.ingredients.map((ingredient, index) => (
                        <li key={`${ingredient.name}-${index}`}>
                          {ingredient.name} {ingredient.strength_value}
                          {' '}{ingredient.strength_unit}
                          {ingredient.denominator_value
                            ? ` / ${ingredient.denominator_value} ${ingredient.denominator_unit || ''}`
                            : ''}
                        </li>
                      ))}
                    </ul>
                    <p className="muted small">Reason: {link.review_reason}</p>
                    {canWrite && link.link_status !== 'rejected' && link.link_status !== 'revoked' && (
                      <div className="inline-controls">
                        {link.link_status === 'pending_review' && (
                          <>
                            <button type="button" className="button secondary"
                                    onClick={() => perform(
                                      () => decideMedicineLink(documentId, link.id, 'approve', { reason: linkDecisionReason }),
                                      'Medicine link approved')}>Approve</button>
                            <button type="button" className="button secondary"
                                    onClick={() => perform(
                                      () => decideMedicineLink(documentId, link.id, 'reject', { reason: linkDecisionReason }),
                                      'Medicine link rejected')}>Reject</button>
                          </>
                        )}
                        {link.link_status === 'approved' && (
                          <button type="button" className="button secondary"
                                  onClick={() => perform(
                                    () => decideMedicineLink(documentId, link.id, 'revoke', { reason: linkDecisionReason }),
                                    'Medicine link revoked')}>Revoke</button>
                        )}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {canWrite && (
              <>
                <div className="field">
                  <label htmlFor="link-decision-reason">Decision reason (for approve/reject/revoke)</label>
                  <input id="link-decision-reason" className="input" value={linkDecisionReason}
                         onChange={(event) => setLinkDecisionReason(event.target.value)} />
                </div>
                <form className="candidate-search" onSubmit={searchCandidates}>
                  <div className="field">
                    <label htmlFor="candidate-query">Search catalogue medicine</label>
                    <input id="candidate-query" className="input" value={candidateQuery}
                           onChange={(event) => setCandidateQuery(event.target.value)}
                           placeholder="Brand, generic or ingredient" />
                  </div>
                  <button type="submit" className="button secondary">Search</button>
                </form>
                {candidates.length > 0 && (
                  <div className="candidate-list">
                    {candidates.map((candidate) => (
                      <label key={candidate.id} className="candidate-row">
                        <input type="radio" name="candidate" value={candidate.id}
                               checked={selectedCandidate === String(candidate.id)}
                               onChange={() => setSelectedCandidate(String(candidate.id))} />
                        <span>
                          <strong>{candidate.brand_name}</strong>
                          <span className="muted small">
                            {' '}· {candidate.manufacturer} · {candidate.dosage_form} · {candidate.pack_size}
                          </span>
                        </span>
                      </label>
                    ))}
                  </div>
                )}
                <div className="form-grid">
                  <div className="field">
                    <label htmlFor="link-type">Link type</label>
                    <select id="link-type" className="input" value={linkType}
                            onChange={(event) => setLinkType(event.target.value)}>
                      <option value="product_level">product_level</option>
                      <option value="composition_group">composition_group</option>
                      <option value="ingredient_level">ingredient_level</option>
                    </select>
                  </div>
                  <div className="field field-wide">
                    <label htmlFor="link-reason">Proposal reason</label>
                    <input id="link-reason" className="input" value={linkReason}
                           onChange={(event) => setLinkReason(event.target.value)} />
                  </div>
                </div>
                <div className="form-actions">
                  <button type="button" className="button primary" disabled={busy || !selectedCandidate}
                          onClick={() => perform(
                            () => createMedicineLink(documentId, {
                              medicine_id: Number(selectedCandidate),
                              link_type: linkType,
                              reason: linkReason,
                            }),
                            'Medicine link proposed',
                          )}>
                    Propose link
                  </button>
                </div>
              </>
            )}
          </section>

          <ChunkManagementPanel
            documentId={documentId}
            canWrite={canWrite}
            documentStatus={detail.data}
            refreshToken={refresh}
            onChanged={() => setRefresh((value) => value + 1)}
          />

          <EmbeddingManagementPanel
            documentId={documentId}
            isAdmin={isAdmin}
            refreshToken={refresh}
            onChanged={() => setRefresh((value) => value + 1)}
          />

          <section className="panel">
            <h2>Audit history</h2>
            {!review.data && !review.error && <LoadingState label="Loading audit history…" />}
            {review.error && <ErrorState message={apiErrorMessage(review.error)} />}
            {review.data && review.data.reviews.length === 0 && (
              <p className="muted">No review events yet.</p>
            )}
            {review.data && review.data.reviews.length > 0 && (
              <ol className="audit-timeline">
                {[...review.data.reviews].reverse().map((event) => (
                  <li key={event.id}>
                    <div className="audit-head">
                      <strong>{event.review_action}</strong>
                      <span className="muted small">{formatDateTime(event.reviewed_at)}</span>
                    </div>
                    <p className="muted small">
                      {event.reviewer_identifier}
                      {event.actor_role ? ` · ${event.actor_role}` : ''}
                      {event.previous_status ? ` · ${event.previous_status} → ${event.new_status}` : ''}
                    </p>
                    <p>{event.review_reason}</p>
                    {event.metadata && (
                      <details>
                        <summary>Metadata</summary>
                        <pre className="page-text">{JSON.stringify(event.metadata, null, 2)}</pre>
                      </details>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </section>
        </>
      )}
    </div>
  )
}
