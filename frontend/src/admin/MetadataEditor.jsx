import { useState } from 'react'

import { apiErrorMessage } from '../api/client'
import { updateDocumentMetadata } from './adminApi'

const TEXT_FIELDS = [
  ['document_title', 'Document title'],
  ['brand_name', 'Brand name'],
  ['manufacturer', 'Manufacturer'],
  ['strength', 'Strength'],
  ['dosage_form', 'Dosage form'],
  ['document_type', 'Document type'],
  ['source_id', 'Source ID'],
  ['source_name', 'Source name'],
  ['source_url', 'Source URL'],
  ['country', 'Country'],
  ['jurisdiction', 'Jurisdiction'],
  ['language', 'Language'],
]
const DATE_FIELDS = [
  ['publication_date', 'Publication date'],
  ['revision_date', 'Revision date'],
]

function emptyToNull(value) {
  return value === '' ? null : value
}

export default function MetadataEditor({ document, canWrite, onSaved, onError }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [form, setForm] = useState(() => ({
    ...Object.fromEntries(TEXT_FIELDS.map(([field]) => [field, document[field] ?? ''])),
    ...Object.fromEntries(DATE_FIELDS.map(([field]) => [field, document[field] ?? ''])),
    description: document.description ?? '',
    active_ingredients: document.active_ingredients
      ? JSON.stringify(document.active_ingredients, null, 2) : '',
  }))

  if (!canWrite) return null

  function change(field, value) {
    setForm((previous) => ({ ...previous, [field]: value }))
  }

  async function submit(event) {
    event.preventDefault()
    const updates = {}
    for (const [field] of TEXT_FIELDS) {
      if (form[field] !== (document[field] ?? '')) updates[field] = form[field]
    }
    for (const [field] of DATE_FIELDS) {
      if (form[field] !== (document[field] ?? '')) updates[field] = emptyToNull(form[field])
    }
    if (form.description !== (document.description ?? '')) updates.description = form.description
    if (form.active_ingredients !== (document.active_ingredients
      ? JSON.stringify(document.active_ingredients, null, 2) : '')) {
      try {
        updates.active_ingredients = form.active_ingredients
          ? JSON.parse(form.active_ingredients) : null
      } catch {
        onError('Active ingredients must be valid JSON.')
        return
      }
    }
    if (Object.keys(updates).length === 0) {
      onError('No metadata values changed.')
      return
    }
    if (!window.confirm(
      'Save these metadata changes? The previous values remain in the audit history.',
    )) return
    setBusy(true)
    try {
      const updated = await updateDocumentMetadata(document.id, { reason, ...updates })
      setForm((previous) => ({
        ...previous,
        ...Object.fromEntries(TEXT_FIELDS.map(([field]) => [field, updated[field] ?? ''])),
        ...Object.fromEntries(DATE_FIELDS.map(([field]) => [field, updated[field] ?? ''])),
        description: updated.description ?? '',
        active_ingredients: updated.active_ingredients
          ? JSON.stringify(updated.active_ingredients, null, 2) : '',
      }))
      setReason('')
      setOpen(false)
      onSaved('Document metadata updated.')
    } catch (error) {
      onError(apiErrorMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="metadata-editor">
      <button type="button" className="button secondary"
              onClick={() => setOpen((value) => !value)}>
        {open ? 'Cancel editing' : 'Edit metadata'}
      </button>
      {open && (
        <form className="metadata-form" onSubmit={submit}>
          <div className="form-grid">
            {TEXT_FIELDS.map(([field, label]) => (
              <div className="field" key={field}>
                <label htmlFor={`metadata-${field}`}>{label}</label>
                <input id={`metadata-${field}`} className="input" value={form[field]}
                       onChange={(event) => change(field, event.target.value)} />
              </div>
            ))}
            {DATE_FIELDS.map(([field, label]) => (
              <div className="field" key={field}>
                <label htmlFor={`metadata-${field}`}>{label}</label>
                <input id={`metadata-${field}`} className="input" type="date"
                       value={form[field]}
                       onChange={(event) => change(field, event.target.value)} />
              </div>
            ))}
            <div className="field field-wide">
              <label htmlFor="metadata-description">Description</label>
              <textarea id="metadata-description" className="input" rows={2}
                        value={form.description}
                        onChange={(event) => change('description', event.target.value)} />
            </div>
            <div className="field field-wide">
              <label htmlFor="metadata-ingredients">Active ingredients (JSON)</label>
              <textarea id="metadata-ingredients" className="input" rows={4}
                        value={form.active_ingredients}
                        onChange={(event) => change('active_ingredients', event.target.value)} />
            </div>
            <div className="field field-wide">
              <label htmlFor="metadata-reason">Reason for change</label>
              <input id="metadata-reason" className="input" value={reason}
                     onChange={(event) => setReason(event.target.value)} />
            </div>
          </div>
          <div className="form-actions">
            <button type="submit" className="button primary" disabled={busy}>
              {busy ? 'Saving…' : 'Save metadata'}
            </button>
          </div>
          <p className="muted small">
            Document ID, hashes, stored PDF and extraction history cannot be edited.
            Every change is audited with its previous and new values.
          </p>
        </form>
      )}
    </div>
  )
}
