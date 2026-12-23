import { orNotSpecified } from '../utils/format'
import IngredientList from './IngredientList'
import PackagePriceDisplay from './PackagePriceDisplay'

export default function MedicineDetailPanel({ medicine }) {
  return (
    <article className="panel detail-panel">
      <header className="detail-header">
        <div>
          <h1>{medicine.brand_name}</h1>
          <p className="medicine-generic">{orNotSpecified(medicine.generic_name)}</p>
        </div>
        <div className="badge-row">
          <span className={`badge ${medicine.is_active ? 'badge-neutral' : 'badge-warning'}`}>
            {medicine.is_active ? 'Active' : 'Inactive / discontinued'}
          </span>
          <span className="badge badge-info">{orNotSpecified(medicine.dosage_form)}</span>
          <span className="badge badge-warning">
            Release type: {orNotSpecified(medicine.release_type)}
          </span>
        </div>
      </header>

      <dl className="info-grid">
        <div className="info-item">
          <dt>Manufacturer</dt>
          <dd>{orNotSpecified(medicine.manufacturer)}</dd>
        </div>
        <div className="info-item">
          <dt>Pack size</dt>
          <dd>{orNotSpecified(medicine.pack_size)}</dd>
        </div>
        <div className="info-item">
          <dt>Source product ID</dt>
          <dd>{orNotSpecified(medicine.source_product_id)}</dd>
        </div>
        <div className="info-item">
          <dt>Prescription required</dt>
          <dd>{medicine.prescription_required ? 'Yes' : 'No'}</dd>
        </div>
      </dl>

      <section className="detail-section">
        <h2>Active ingredients</h2>
        <IngredientList ingredients={medicine.ingredients} />
      </section>

      <section className="detail-section">
        <h2>Latest package price</h2>
        <PackagePriceDisplay
          mrp={medicine.latest_package_price}
          currency={medicine.currency}
          packSize={medicine.pack_size}
          effectiveDate={medicine.price_effective_date}
          basis={medicine.price_effective_date_basis}
        />
        {medicine.price_per_unit === null && (
          <p className="muted small">
            Per-unit price: not available (it is never calculated without
            validated pack information).
          </p>
        )}
      </section>
    </article>
  )
}
