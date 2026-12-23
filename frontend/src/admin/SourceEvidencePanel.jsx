import { useState } from 'react'

import { apiErrorMessage } from '../api/client'
import { checkSourceUrl, submitSourceEvidence } from './adminApi'

const TONES = {
  unreviewed: 'badge-warning',
  evidence_submitted: 'badge-info',
  verified: 'badge-info',
  rejected: 'badge-warning',
}

const EVIDENCE_FIELDS = [
  ['official_source_url', 'Official source URL'],
  ['publisher', 'Publisher'],
  ['source_document_reference', 'Source document reference'],
  ['publication_information', 'Publication information'],
  ['evidence_notes', 'Evidence notes'],
  ['submitted_by', 'Submitted by'],
  ['submitted_at', 'Submitted at'],
]

export default function SourceEvidencePanel({ document, canWrite, onSaved, onError }) {
  const evidence = document.source_evidence || {}
  const [form, setForm] = useState({
    official_source_url: document.source_url || '',
    publisher: document.source_name || '',
    source_document_reference: '',
    publication_information: '',
    evidence_notes: '',
    reason: '',
  })
  const [busy, setBusy] = useState(false)
  const [checkReason, setCheckReason] = useState('')
  const [checking, setChecking] = useState(false)

  function change(field, value) {
    setForm((previous) => ({ ...previous, [field]: value }))
  }

  async function checkUrl() {
    setChecking(true)
    try {
      await checkSourceUrl(document.id, {
        url: form.official_source_url || document.source_url,
        reason: checkReason || 'Technical URL accessibility check',
      })
      onSaved('URL checked. Accessibility is not source verification.')
    } catch (error) {
      onError(apiErrorMessage(error))
    } finally {
      setChecking(false)
    }
  }

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    try {
      await submitSourceEvidence(document.id, form)
      setForm((previous) => ({ ...previous, reason: '' }))
      onSaved('Source evidence submitted. The source is not verified yet.')
    } catch (error) {
      onError(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel">
      <div className="panel-heading-row">
        <h2>Source evidence</h2>
        <span className={`badge ${TONES[document.source_verification_status] || 'badge-neutral'}`}>
          {document.source_verification_status.replaceAll('_', ' ')}
        </span>
      </div>
      <p className="muted small">
        Evidence submission is separate from verification. A URL never verifies a
        source by itself; a reviewer must inspect it and record a decision.
      </p>

      {Object.keys(evidence).length > 0 && (
        <dl className="info-grid">
          {EVIDENCE_FIELDS.filter(([field]) => evidence[field]).map(([field, label]) => (
            <div className="info-item" key={field}>
              <dt>{label}</dt>
              <dd>{evidence[field]}</dd>
            </div>
          ))}
        </dl>
      )}

      {evidence.url_check && (
        <dl className="info-grid">
          <div className="info-item">
            <dt>URL check outcome</dt>
            <dd>{evidence.url_check.outcome}</dd>
          </div>
          <div className="info-item">
            <dt>HTTP status</dt>
            <dd>{evidence.url_check.http_status ?? 'n/a'}</dd>
          </div>
          <div className="info-item">
            <dt>Final URL</dt>
            <dd>{evidence.url_check.final_url || '–'}</dd>
          </div>
          <div className="info-item">
            <dt>Hostname</dt>
            <dd>{evidence.url_check.hostname || '–'}</dd>
          </div>
          <div className="info-item">
            <dt>Checked at</dt>
            <dd>{evidence.url_check.checked_at}</dd>
          </div>
          {evidence.url_check.error && (
            <div className="info-item">
              <dt>Error</dt>
              <dd>{evidence.url_check.error}</dd>
            </div>
          )}
        </dl>
      )}

      {canWrite && Object.keys(evidence).length > 0 && (
        <div className="metadata-form">
          <div className="field">
            <label htmlFor="source-url-check-reason">URL check reason</label>
            <input id="source-url-check-reason" className="input" value={checkReason}
                   onChange={(event) => setCheckReason(event.target.value)} />
          </div>
          <div className="form-actions">
            <button type="button" className="button secondary" onClick={checkUrl}
                    disabled={checking}>
              {checking ? 'Checking…' : 'Check URL accessibility'}
            </button>
          </div>
          <p className="muted small">
            A successful check only proves the URL is reachable. It never verifies
            authenticity or licensing.
          </p>
        </div>
      )}

      {canWrite && (
        <form onSubmit={submit} className="metadata-form">
          <div className="form-grid">
            <div className="field field-wide">
              <label htmlFor="source-evidence-url">Official source URL</label>
              <input id="source-evidence-url" className="input"
                     value={form.official_source_url}
                     onChange={(event) => change('official_source_url', event.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="source-evidence-publisher">Publisher / authority</label>
              <input id="source-evidence-publisher" className="input"
                     value={form.publisher}
                     onChange={(event) => change('publisher', event.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="source-evidence-reference">Source document reference</label>
              <input id="source-evidence-reference" className="input"
                     value={form.source_document_reference}
                     onChange={(event) => change('source_document_reference', event.target.value)} />
            </div>
            <div className="field field-wide">
              <label htmlFor="source-evidence-publication">Publication information</label>
              <input id="source-evidence-publication" className="input"
                     value={form.publication_information}
                     onChange={(event) => change('publication_information', event.target.value)} />
            </div>
            <div className="field field-wide">
              <label htmlFor="source-evidence-notes">Evidence notes</label>
              <textarea id="source-evidence-notes" className="input" rows={2}
                        value={form.evidence_notes}
                        onChange={(event) => change('evidence_notes', event.target.value)} />
            </div>
            <div className="field field-wide">
              <label htmlFor="source-evidence-reason">Source evidence reason</label>
              <input id="source-evidence-reason" className="input" value={form.reason}
                     onChange={(event) => change('reason', event.target.value)} />
            </div>
          </div>
          <div className="form-actions">
            <button type="submit" className="button primary" disabled={busy}>
              {busy ? 'Submitting…' : 'Submit source evidence'}
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
