import { Building2, Package, Pill } from 'lucide-react'
import { Link } from 'react-router-dom'

import { formatMoney, orNotSpecified } from '../utils/format'

export default function MedicineResultCard({ medicine }) {
  return (
    <Link className="medicine-card" to={`/medicines/${medicine.id}`}>
      <div className="medicine-card-head">
        <h3>{medicine.brand_name}</h3>
        {medicine.search_match_type && (
          <span className="badge badge-info">
            {medicine.search_match_type.replaceAll('_', ' ')}
          </span>
        )}
      </div>
      <p className="medicine-generic">{orNotSpecified(medicine.generic_name)}</p>

      <dl className="meta-grid">
        <div>
          <dt><Building2 size={14} aria-hidden="true" /> Manufacturer</dt>
          <dd>{orNotSpecified(medicine.manufacturer)}</dd>
        </div>
        <div>
          <dt><Pill size={14} aria-hidden="true" /> Dosage form</dt>
          <dd>{orNotSpecified(medicine.dosage_form)}</dd>
        </div>
        <div>
          <dt><Package size={14} aria-hidden="true" /> Pack size</dt>
          <dd>{orNotSpecified(medicine.pack_size)}</dd>
        </div>
      </dl>

      <div className="medicine-card-footer">
        <span className="price-tag">
          {formatMoney(medicine.latest_package_price, medicine.currency)
            ?? 'No package price'}
        </span>
        <span className="card-link">View details</span>
      </div>
    </Link>
  )
}
