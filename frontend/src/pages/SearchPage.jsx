import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import { apiErrorMessage } from '../api/client'
import { getFilters, searchMedicines } from '../api/medicines'
import EmptyState from '../components/EmptyState'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import MedicineFilters from '../components/MedicineFilters'
import MedicineResultCard from '../components/MedicineResultCard'
import MedicineSearchBar from '../components/MedicineSearchBar'
import Pagination from '../components/Pagination'
import { useApiRequest } from '../hooks/useApiRequest'
import { formatCount } from '../utils/format'

const PAGE_SIZE = 12

export default function SearchPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const query = useMemo(() => ({
    q: searchParams.get('q') ?? '',
    manufacturer: searchParams.get('manufacturer') ?? '',
    dosage_form: searchParams.get('dosage_form') ?? '',
    ingredient: searchParams.get('ingredient') ?? '',
    page: Math.max(1, Number(searchParams.get('page')) || 1),
    sort_by: searchParams.get('sort_by') ?? 'relevance',
    sort_order: searchParams.get('sort_order') ?? 'desc',
  }), [searchParams])

  const [draftQuery, setDraftQuery] = useState(query.q)
  const [drafts, setDrafts] = useState({
    manufacturer: query.manufacturer,
    ingredient: query.ingredient,
  })
  const [retry, setRetry] = useState(0)

  // Sync the text inputs when the URL changes (browser back/forward).
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => setDraftQuery(query.q), [query.q])
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setDrafts({ manufacturer: query.manufacturer, ingredient: query.ingredient })
  }, [query.manufacturer, query.ingredient])

  const filters = useApiRequest((signal) => getFilters(signal), 'filters')
  const search = useApiRequest(
    (signal) => searchMedicines({ ...query, page_size: PAGE_SIZE }, signal),
    `${JSON.stringify(query)}-${retry}`,
  )

  function updateParams(changes) {
    const next = new URLSearchParams(searchParams)
    Object.entries(changes).forEach(([key, value]) => {
      if (value === '' || value === null || value === undefined) next.delete(key)
      else next.set(key, String(value))
    })
    if (!('page' in changes)) next.delete('page')
    setSearchParams(next)
  }

  function submitSearch() {
    updateParams({
      q: draftQuery.trim(),
      manufacturer: drafts.manufacturer.trim(),
      ingredient: drafts.ingredient.trim(),
    })
  }

  function clearAll() {
    setDraftQuery('')
    setDrafts({ manufacturer: '', ingredient: '' })
    setSearchParams(new URLSearchParams())
  }

  function handleFilterChange(field, value) {
    if (field === 'manufacturer' || field === 'ingredient') {
      setDrafts((previous) => ({ ...previous, [field]: value }))
    } else {
      updateParams({ [field]: value })
    }
  }

  const hasQuery = Boolean(
    query.q || query.manufacturer || query.dosage_form || query.ingredient,
  )

  return (
    <div className="page search-page">
      <section className="page-intro">
        <h1>Medicine catalogue search</h1>
        <p>
          Find medicines by brand, generic name or active ingredient. Search
          covers the full catalogue; results are catalogue entries, not medical
          advice.
        </p>
      </section>

      <section className="search-card" aria-label="Search and filters">
        <MedicineSearchBar
          value={draftQuery}
          onChange={setDraftQuery}
          onSubmit={submitSearch}
          onClear={clearAll}
        />
        <MedicineFilters
          manufacturer={drafts.manufacturer}
          dosageForm={query.dosage_form}
          ingredient={drafts.ingredient}
          sortBy={query.sort_by}
          sortOrder={query.sort_order}
          manufacturers={filters.data?.manufacturers ?? []}
          dosageForms={filters.data?.dosage_forms ?? []}
          onChange={handleFilterChange}
        />
        {filters.error && (
          <p className="muted small">
            Filters could not be loaded: {apiErrorMessage(filters.error)}
          </p>
        )}
      </section>

      <section className="results-section" aria-live="polite">
        <div className="results-header">
          <h2>Results</h2>
          {search.data && (
            <p className="muted">
              {formatCount(search.data.total)} medicines
              {search.data.total_pages > 1
                && ` · page ${search.data.page} of ${search.data.total_pages}`}
            </p>
          )}
        </div>

        {search.loading && <LoadingState label="Searching the catalogue…" />}

        {search.error && (
          <ErrorState
            title="Search failed"
            message={apiErrorMessage(search.error)}
            onRetry={() => setRetry((value) => value + 1)}
          />
        )}

        {search.data && search.data.items.length === 0 && (
          <EmptyState
            title={hasQuery ? 'No medicines matched your search.' : 'No medicines found.'}
          >
            <p>
              Try a shorter brand name, a generic name, an ingredient, or remove
              a filter.
            </p>
          </EmptyState>
        )}

        {search.data && search.data.items.length > 0 && (
          <div className="result-grid">
            {search.data.items.map((medicine) => (
              <MedicineResultCard key={medicine.id} medicine={medicine} />
            ))}
          </div>
        )}

        {search.data && (
          <Pagination
            page={search.data.page}
            totalPages={search.data.total_pages}
            onChange={(page) => updateParams({ page })}
            label="Search result pages"
          />
        )}
      </section>
    </div>
  )
}
