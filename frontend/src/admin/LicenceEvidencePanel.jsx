import { useState } from 'react'

import { apiErrorMessage } from '../api/client'
import { PERMISSION_SCOPES } from './permissionScopes'
import {
  attachLicenceEvidenceFile,
  downloadLicenceEvidenceFile,
  submitLicenceEvidence,
} from './adminApi'

const TONES = {
  unreviewed: 'badge-warning',
  permission_required: 'badge-warning',
  evidence_submitted: 'badge-info',
  approved: 'badge-info',
  restricted: 'badge-warning',
  rejected: 'badge-warning',
  expired: 'badge-warning',
  revoked: 'badge-warning',
}

const TEXT_FIELDS = [
  ['licence_name', 'Licence name / type'],
  ['licence_url', 'Licence URL'],
  ['permission_document_reference', 'Permission document reference'],
  ['permission_granted_by', 'Permission granted by'],
  ['permitted_usage', 'Permitted usage'],
  ['jurisdiction', 'Licence jurisdiction'],
  ['permitted_user_groups', 'Permitted user groups'],
  ['commercial_restrictions', 'Commercial / non-commercial restrictions'],
  ['reviewer_notes', 'Reviewer notes'],
]
const DATE_FIELDS = [
  ['permission_start_date', 'Permission start date'],
  ['permission_date', 'Permission date'],
  ['expiration_date', 'Expiration date'],
]

const EMPTY_FORM = {
  licence_name: '', licence_url: '', permission_document_reference: '',
  permission_granted_by: '', permission_date: '', permission_start_date: '',
  permitted_usage: '', jurisdiction: '', permitted_user_groups: '',
  commercial_restrictions: '', expiration_date: '', reviewer_notes: '', reason: '',
  permission_scopes: Object.fromEntries(PERMISSION_SCOPES.map(([name]) => [name, ''])),
}

export default function LicenceEvidencePanel({ document, canWrite, onSaved, onError }) {
  const evidence = document.licence_evidence || {}
  const [form, setForm] = useState(EMPTY_FORM)
  const [busy, setBusy] = useState(false)

  function change(field, value) {
    setForm((previous) => ({ ...previous, [field]: value }))
  }

  function changeScope(name, value) {
    setForm((previous) => ({
      ...previous,
      permission_scopes: { ...previous.permission_scopes, [name]: value },
    }))
  }

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    try {
      const scopes = Object.fromEntries(
        Object.entries(form.permission_scopes).map(([name, value]) => [
          name, value === '' ? null : value === 'true',
        ]),
      )
      await submitLicenceEvidence(document.id, {
        ...form,
        permission_scopes: scopes,
        permission_start_date: form.permission_start_date || null,
        permission_date: form.permission_date || null,
        expiration_date: form.expiration_date || null,
      })
      setForm(EMPTY_FORM)
      onSaved('Licence evidence submitted. Approval is still required.')
    } catch (error) {
      onError(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function attachFile(event) {
    const file = event.target.files?.[0]
    if (!file) return
    setBusy(true)
    try {
      await attachLicenceEvidenceFile(document.id, file, 'Permission document uploaded')
      event.target.value = ''
      onSaved('Permission document attached to the licence evidence.')
    } catch (error) {
      onError(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function downloadEvidence() {
    try {
      const response = await downloadLicenceEvidenceFile(document.id)
      const url = window.URL.createObjectURL(response.data)
      const anchor = window.document.createElement('a')
      anchor.href = url
      anchor.download = evidence.evidence_file?.original_filename || 'licence-evidence.pdf'
      anchor.click()
      window.URL.revokeObjectURL(url)
    } catch (error) {
      onError(apiErrorMessage(error))
    }
  }

  const evidenceRows = [
    ['licence_name', 'Licence name'],
    ['licence_url', 'Licence URL'],
    ['permission_granted_by', 'Granted by'],
    ['permission_date', 'Permission date'],
    ['permission_start_date', 'Permission start'],
    ['permitted_usage', 'Permitted usage'],
    ['jurisdiction', 'Jurisdiction'],
    ['permitted_user_groups', 'Permitted user groups'],
    ['commercial_restrictions', 'Restrictions'],
    ['expiration_date', 'Expiration date'],
    ['permission_document_reference', 'Document reference'],
    ['reviewer_notes', 'Reviewer notes'],
    ['submitted_by', 'Submitted by'],
    ['submitted_at', 'Submitted at'],
  ]
  const scopeValues = evidence.permission_scopes || {}

  return (
    <section className="panel">
      <div className="panel-heading-row">
        <h2>Licence and permission</h2>
        <span className={`badge ${TONES[document.licence_status] || 'badge-neutral'}`}>
          {document.licence_status.replaceAll('_', ' ')}
        </span>
      </div>
      <p className="muted small">
        Public availability is not permission. Licence approval is an explicit
        reviewer decision, and new evidence requires a new decision.
      </p>

      {Object.keys(evidence).length > 0 && (
        <dl className="info-grid">
          {evidenceRows.filter(([field]) => evidence[field]).map(([field, label]) => (
            <div className="info-item" key={field}>
              <dt>{label}</dt>
              <dd>{evidence[field]}</dd>
            </div>
          ))}
          {evidence.evidence_file && (
            <div className="info-item">
              <dt>Permission document</dt>
              <dd>
                {evidence.evidence_file.original_filename}{' '}
                <button type="button" className="button ghost" onClick={downloadEvidence}>
                  Download
                </button>
              </dd>
            </div>
          )}
        </dl>
      )}

      {document.licence_expires_at && (
        <p className="muted small">Licence expiry: {document.licence_expires_at}</p>
      )}

      {Object.keys(scopeValues).length > 0 && (
        <div className="scope-status">
          {PERMISSION_SCOPES.map(([name, label]) => {
            const value = scopeValues[name]
            const status = value === true ? 'Permitted'
              : value === false ? 'Not permitted' : 'Not assessed'
            const tone = value === true ? 'badge-info'
              : value === false ? 'badge-warning' : 'badge-neutral'
            return (
              <span key={name} className={`badge ${tone}`}>{label}: {status}</span>
            )
          })}
        </div>
      )}

      {canWrite && (
        <form onSubmit={submit} className="metadata-form">
          <div className="form-grid">
            {TEXT_FIELDS.map(([field, label]) => (
              <div className="field" key={field}>
                <label htmlFor={`licence-${field}`}>{label}</label>
                <input id={`licence-${field}`} className="input" value={form[field]}
                       onChange={(event) => change(field, event.target.value)} />
              </div>
            ))}
            {DATE_FIELDS.map(([field, label]) => (
              <div className="field" key={field}>
                <label htmlFor={`licence-${field}`}>{label}</label>
                <input id={`licence-${field}`} className="input" type="date"
                       value={form[field]}
                       onChange={(event) => change(field, event.target.value)} />
              </div>
            ))}
            <div className="field field-wide">
              <span className="field-label">Permission scope assessment</span>
              <div className="scope-grid">
                {PERMISSION_SCOPES.map(([name, label]) => (
                  <label key={name} className="scope-row">
                    <span>{label}</span>
                    <select className="input input-compact"
                            aria-label={`Permission for ${label}`}
                            value={form.permission_scopes[name]}
                            onChange={(event) => changeScope(name, event.target.value)}>
                      <option value="">Not assessed</option>
                      <option value="true">Permitted</option>
                      <option value="false">Not permitted</option>
                    </select>
                  </label>
                ))}
              </div>
            </div>
            <div className="field field-wide">
              <label htmlFor="licence-evidence-reason">Licence evidence reason</label>
              <input id="licence-evidence-reason" className="input" value={form.reason}
                     onChange={(event) => change('reason', event.target.value)} />
            </div>
          </div>
          <div className="form-actions">
            <button type="submit" className="button primary" disabled={busy}>
              {busy ? 'Submitting…' : 'Submit licence evidence'}
            </button>
          </div>
        </form>
      )}

      {canWrite && Object.keys(evidence).length > 0 && (
        <div className="field licence-file-field">
          <label htmlFor="licence-file">Attach written permission (PDF)</label>
          <input id="licence-file" className="input" type="file"
                 accept="application/pdf" onChange={attachFile} disabled={busy} />
        </div>
      )}
    </section>
  )
}
