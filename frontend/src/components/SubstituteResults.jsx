import { ShieldAlert } from 'lucide-react'

const NO_MATCH = 'No verified substitute found in the current catalogue.'

export default function SubstituteResults({ data, onViewComparison }) {
  if (!data) return null
  const empty = data.candidates.length === 0
  return (
    <section className="panel">
      <h2>Verified substitutes</h2>
      <p className="muted">
        Strict matching requires the same complete composition, strengths,
        concentration denominators, dosage form and a verified release type.
      </p>

      {empty ? (
        <div className="empty-substitutes">
          <ShieldAlert size={24} aria-hidden="true" />
          <p className="state-title">{data.message || NO_MATCH}</p>
          <p className="state-body">
            Release-type information is currently unavailable in the source
            catalogue, so strict release equivalence cannot be verified.
          </p>
          <button type="button" className="button secondary" onClick={onViewComparison}>
            View catalogue price comparison
          </button>
        </div>
      ) : (
        <ul className="substitute-list">
          {data.candidates.map((candidate) => (
            <li key={candidate.id} className="substitute-card">
              <div className="substitute-head">
                <strong>{candidate.brand_name}</strong>
                <span className="badge badge-neutral">
                  {candidate.release_type_verified ? 'Release verified' : 'Release unverified'}
                </span>
              </div>
              <p className="muted">
                {candidate.manufacturer} · {candidate.dosage_form} · {candidate.pack_size}
              </p>
              <p className="muted small">
                {candidate.package_mrp === null
                  ? 'No package price'
                  : `${candidate.package_mrp} ${candidate.currency || ''}`}
              </p>
            </li>
          ))}
        </ul>
      )}

      {data.limitations?.length > 0 && (
        <ul className="limitation-list">
          {data.limitations.map((limitation) => <li key={limitation}>{limitation}</li>)}
        </ul>
      )}
    </section>
  )
}
