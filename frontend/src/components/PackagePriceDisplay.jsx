import { formatMoney } from '../utils/format'

/**
 * Package price always travels with its pack size. It is never a per-unit price.
 */
export default function PackagePriceDisplay({
  mrp,
  currency,
  packSize,
  effectiveDate,
  basis,
  availabilityStatus,
  showMeta = true,
}) {
  const price = formatMoney(mrp, currency)
  return (
    <div className="package-price">
      <div className="package-price-main">
        <span className="package-price-value">
          {price ?? 'No package price'}
        </span>
        {price && currency && <span className="package-price-currency">{currency}</span>}
      </div>
      <p className="package-price-pack">Pack size: {packSize || 'Not specified'}</p>
      {availabilityStatus === 'missing' && (
        <p className="package-price-missing">
          No price record is available for this medicine.
        </p>
      )}
      {showMeta && (effectiveDate || basis) && (
        <p className="package-price-meta">
          {effectiveDate && <span>Price date: {effectiveDate}</span>}
          {effectiveDate && basis && <span aria-hidden="true"> · </span>}
          {basis && (
            <span>
              Basis: {basis === 'ingestion_date'
                ? 'ingestion date (a proxy, not a price-effective date)'
                : basis}
            </span>
          )}
        </p>
      )}
    </div>
  )
}
