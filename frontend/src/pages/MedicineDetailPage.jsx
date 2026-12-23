import { useState } from 'react'
import { ArrowLeft, GitCompareArrows, ShieldCheck } from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'

import { apiErrorMessage } from '../api/client'
import {
  getMedicineDetail,
  getPriceComparison,
  getSubstitutes,
} from '../api/medicines'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import MedicineDetailPanel from '../components/MedicineDetailPanel'
import PriceComparisonTable from '../components/PriceComparisonTable'
import SubstituteResults from '../components/SubstituteResults'
import { useApiRequest } from '../hooks/useApiRequest'

const PRICE_PAGE_SIZE = 10

export default function MedicineDetailPage() {
  const { medicineId } = useParams()
  const navigate = useNavigate()
  const id = Number(medicineId)
  const validId = Number.isInteger(id) && id > 0

  const [tab, setTab] = useState('substitutes')
  const [pricePage, setPricePage] = useState(1)
  const [priceSortBy, setPriceSortBy] = useState('package_price')
  const [priceSortOrder, setPriceSortOrder] = useState('asc')
  const [detailRetry, setDetailRetry] = useState(0)

  const detail = useApiRequest(
    (signal) => getMedicineDetail(id, signal),
    validId ? `detail-${id}-${detailRetry}` : null,
  )
  const ready = Boolean(detail.data)

  const substitutes = useApiRequest(
    (signal) => getSubstitutes(id, { page: 1, page_size: 100 }, signal),
    ready && tab === 'substitutes' ? `substitutes-${id}` : null,
  )
  const priceComparison = useApiRequest(
    (signal) => getPriceComparison(id, {
      page: pricePage,
      page_size: PRICE_PAGE_SIZE,
      sort_by: priceSortBy,
      sort_order: priceSortOrder,
    }, signal),
    ready && tab === 'price'
      ? `price-${id}-${pricePage}-${priceSortBy}-${priceSortOrder}`
      : null,
  )

  function backToSearch() {
    navigate(-1)
  }

  if (!validId) {
    return (
      <div className="page">
        <ErrorState
          title="Invalid medicine ID"
          message="The medicine ID in the address is not a positive number."
        />
        <button type="button" className="button secondary" onClick={backToSearch}>
          <ArrowLeft size={16} aria-hidden="true" /> Back
        </button>
      </div>
    )
  }

  return (
    <div className="page detail-page">
      <button type="button" className="button ghost back-button" onClick={backToSearch}>
        <ArrowLeft size={16} aria-hidden="true" /> Back to search
      </button>

      {detail.loading && <LoadingState label="Loading medicine details…" />}

      {detail.error && (
        <ErrorState
          title="Could not load this medicine"
          message={apiErrorMessage(detail.error)}
          onRetry={() => setDetailRetry((value) => value + 1)}
        />
      )}

      {detail.data && (
        <>
          <MedicineDetailPanel medicine={detail.data} />

          <div className="tabs" role="tablist" aria-label="Medicine views">
            <button
              type="button"
              role="tab"
              id="tab-substitutes"
              aria-selected={tab === 'substitutes'}
              aria-controls="panel-substitutes"
              className={`tab ${tab === 'substitutes' ? 'tab-active' : ''}`}
              onClick={() => setTab('substitutes')}
            >
              <ShieldCheck size={16} aria-hidden="true" /> Verified substitutes
            </button>
            <button
              type="button"
              role="tab"
              id="tab-price"
              aria-selected={tab === 'price'}
              aria-controls="panel-price"
              className={`tab ${tab === 'price' ? 'tab-active' : ''}`}
              onClick={() => setTab('price')}
            >
              <GitCompareArrows size={16} aria-hidden="true" /> Catalogue price comparison
            </button>
          </div>

          {tab === 'substitutes' && (
            <div role="tabpanel" id="panel-substitutes" aria-labelledby="tab-substitutes">
              {substitutes.loading && <LoadingState label="Checking strict substitute matches…" />}
              {substitutes.error && (
                <ErrorState
                  title="Substitute matching failed"
                  message={apiErrorMessage(substitutes.error)}
                />
              )}
              {substitutes.data && (
                <SubstituteResults
                  data={substitutes.data}
                  onViewComparison={() => setTab('price')}
                />
              )}
            </div>
          )}

          {tab === 'price' && (
            <div role="tabpanel" id="panel-price" aria-labelledby="tab-price">
              {priceComparison.loading && <LoadingState label="Loading price comparison…" />}
              {priceComparison.error && (
                <ErrorState
                  title="Price comparison failed"
                  message={apiErrorMessage(priceComparison.error)}
                />
              )}
              {priceComparison.data && (
                <PriceComparisonTable
                  data={priceComparison.data}
                  sortBy={priceSortBy}
                  sortOrder={priceSortOrder}
                  onSortChange={(sortBy, sortOrder) => {
                    setPriceSortBy(sortBy)
                    setPriceSortOrder(sortOrder)
                    setPricePage(1)
                  }}
                  onPageChange={setPricePage}
                />
              )}
            </div>
          )}
        </>
      )}
    </div>
  )
}
