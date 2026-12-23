const SORT_FIELDS = [
  { value: 'relevance', label: 'Relevance' },
  { value: 'brand_name', label: 'Brand name' },
  { value: 'price', label: 'Package price' },
]

export default function MedicineFilters({
  manufacturer,
  dosageForm,
  ingredient,
  sortBy,
  sortOrder,
  manufacturers = [],
  dosageForms = [],
  onChange,
}) {
  return (
    <div className="filters-row">
      <div className="field">
        <label htmlFor="filter-manufacturer">Manufacturer</label>
        <input
          id="filter-manufacturer"
          className="input"
          type="text"
          value={manufacturer}
          list="manufacturer-options"
          placeholder="e.g. Cipla"
          onChange={(event) => onChange('manufacturer', event.target.value)}
        />
        <datalist id="manufacturer-options">
          {manufacturers.map((name) => <option key={name} value={name} />)}
        </datalist>
      </div>

      <div className="field">
        <label htmlFor="filter-dosage">Dosage form</label>
        <select
          id="filter-dosage"
          className="input"
          value={dosageForm}
          onChange={(event) => onChange('dosage_form', event.target.value)}
        >
          <option value="">All dosage forms</option>
          {dosageForms.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
      </div>

      <div className="field">
        <label htmlFor="filter-ingredient">Ingredient</label>
        <input
          id="filter-ingredient"
          className="input"
          type="text"
          value={ingredient}
          placeholder="e.g. Paracetamol"
          onChange={(event) => onChange('ingredient', event.target.value)}
        />
      </div>

      <div className="field">
        <label htmlFor="filter-sort">Sort by</label>
        <select
          id="filter-sort"
          className="input"
          value={sortBy}
          onChange={(event) => onChange('sort_by', event.target.value)}
        >
          {SORT_FIELDS.map((field) => (
            <option key={field.value} value={field.value}>{field.label}</option>
          ))}
        </select>
      </div>

      <div className="field">
        <label htmlFor="filter-order">Order</label>
        <select
          id="filter-order"
          className="input"
          value={sortOrder}
          onChange={(event) => onChange('sort_order', event.target.value)}
        >
          <option value="desc">Descending</option>
          <option value="asc">Ascending</option>
        </select>
      </div>
    </div>
  )
}
