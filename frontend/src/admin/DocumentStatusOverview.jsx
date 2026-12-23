const REQUIRED_METADATA = [
  ['source_name', 'source name'],
  ['source_url', 'source URL'],
  ['country', 'country'],
  ['jurisdiction', 'jurisdiction'],
  ['document_type', 'document type'],
]

function tone(value, goodValues) {
  return goodValues.includes(value) ? 'badge-info' : 'badge-warning'
}

export default function DocumentStatusOverview({
  document, eligibility, links, activeChunks = 0,
}) {
  if (!document) return null
  const missing = REQUIRED_METADATA
    .filter(([field]) => !document[field])
    .map(([, label]) => label)
  const pendingLinks = (links?.items ?? [])
    .filter((link) => link.link_status === 'pending_review').length

  const rows = [
    ['Uploaded', 'Complete', 'badge-info'],
    ['Extracted', document.extraction_status,
      tone(document.extraction_status, ['completed', 'partial'])],
    ['Metadata', missing.length ? `Missing: ${missing.join(', ')}` : 'Complete',
      missing.length ? 'badge-warning' : 'badge-info'],
    ['Source', document.source_verification_status,
      tone(document.source_verification_status, ['verified'])],
    ['Licence', document.licence_status,
      tone(document.licence_status, ['approved'])],
    ['Medicine linking', pendingLinks
      ? `${document.link_status} (${pendingLinks} pending review)`
      : document.link_status, 'badge-neutral'],
    ['Approval', document.verification_status,
      tone(document.verification_status, ['approved'])],
    ['Chunks', activeChunks ? `${activeChunks} active on this page` : 'Not generated',
      activeChunks ? 'badge-info' : 'badge-neutral'],
    ['RAG eligibility', eligibility?.eligible ? 'Eligible' : 'Ineligible',
      eligibility?.eligible ? 'badge-info' : 'badge-warning'],
  ]

  return (
    <section className="panel">
      <h2>Workflow status</h2>
      <table className="compare-table status-table">
        <caption className="sr-only">Document workflow requirements and their status</caption>
        <thead>
          <tr><th scope="col">Requirement</th><th scope="col">Status</th></tr>
        </thead>
        <tbody>
          {rows.map(([label, value, badge]) => (
            <tr key={label}>
              <td>{label}</td>
              <td><span className={`badge ${badge}`}>{value}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
      {eligibility?.reasons?.length > 0 && (
        <div className="blocked-reasons">
          <p className="muted small">Reasons RAG eligibility is blocked:</p>
          <ul className="limitation-list">
            {eligibility.reasons.map((reason) => <li key={reason}>{reason}</li>)}
          </ul>
        </div>
      )}
    </section>
  )
}
