import { formatCount, formatStrength } from '../utils/format'
import ComparisonWarning from './ComparisonWarning'
import PackagePriceDisplay from './PackagePriceDisplay'
import Pagination from './Pagination'

const SORT_FIELDS = [
  { value: 'package_price', label: 'Package price' },
  { value: 'brand_name', label: 'Brand name' },
]

export default function PriceComparisonTable({
  data,
  sortBy,
  sortOrder,
  onSortChange,
  onPageChange,
}) {
  if (!data) return null
  return (
    <section className="panel">
      <div className="panel-heading-row">
        <div>
          <h2>Composition-matched catalogue products</h2>
          <p className="muted">
            {formatCount(data.total)} products share this complete ingredient
            composition, strengths and dosage form.
          </p>
        </div>
        <div className="inline-controls">
          <label className="sr-only" htmlFor="comparison-sort">Sort comparison by</label>
          <select
            id="comparison-sort"
            className="input input-compact"
            value={sortBy}
            onChange={(event) => onSortChange(event.target.value, sortOrder)}
          >
            {SORT_FIELDS.map((field) => (
              <option key={field.value} value={field.value}>{field.label}</option>
            ))}
          </select>
          <label className="sr-only" htmlFor="comparison-order">Sort order</label>
          <select
            id="comparison-order"
            className="input input-compact"
            value={sortOrder}
            onChange={(event) => onSortChange(sortBy, event.target.value)}
          >
            <option value="asc">Ascending</option>
            <option value="desc">Descending</option>
          </select>
        </div>
      </div>

      <ComparisonWarning
        title="Release-type equivalence is not verified."
        text={data.warning}
      />

      {!data.matching_available && <p className="muted">{data.message}</p>}

      {data.matching_available && data.candidates.length === 0 && (
        <p className="muted">{data.message}</p>
      )}

      {data.candidates.length > 0 && (
        <div className="table-scroll">
          <table className="compare-table">
            <caption className="sr-only">
              Composition-matched catalogue products with package prices
            </caption>
            <thead>
              <tr>
                <th scope="col">Product</th>
                <th scope="col">Composition</th>
                <th scope="col">Pack and package price</th>
                <th scope="col">Release</th>
              </tr>
            </thead>
            <tbody>
              {data.candidates.map((candidate) => (
                <tr key={candidate.id}>
                  <td>
                    <strong>{candidate.brand_name}</strong>
                    <div className="muted small">{candidate.manufacturer}</div>
                    <div className="muted small">{candidate.dosage_form}</div>
                  </td>
                  <td>
                    <ul className="compact-list">
                      {candidate.composition.map((entry) => (
                        <li key={entry.name}>
                          <span>{entry.name}</span>{' '}
                          <span className="muted">
                            {formatStrength(entry.candidate_entries[0])}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td>
                    <PackagePriceDisplay
                      mrp={candidate.package_mrp}
                      currency={candidate.currency}
                      packSize={candidate.pack_size}
                      effectiveDate={candidate.price_effective_date}
                      basis={candidate.price_effective_date_basis}
                      availabilityStatus={candidate.price_availability_status}
                    />
                  </td>
                  <td>
                    <span className="badge badge-neutral">
                      {candidate.release_type || 'unspecified'}
                    </span>
                    <div className="muted small">
                      {candidate.release_type_verified
                        ? 'Release verified'
                        : 'Release unverified'}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Pagination
        page={data.page}
        totalPages={data.total_pages}
        onChange={onPageChange}
        label="Price comparison pages"
      />

      {Object.keys(data.excluded_candidates || {}).length > 0 && (
        <p className="muted small">
          Excluded from comparison:{' '}
          {Object.entries(data.excluded_candidates)
            .map(([reason, count]) => `${reason.replaceAll('_', ' ')} (${count})`)
            .join(', ')}
          .
        </p>
      )}
    </section>
  )
}
