import { Search, X } from 'lucide-react'

export default function MedicineSearchBar({ value, onChange, onSubmit, onClear }) {
  function handleSubmit(event) {
    event.preventDefault()
    onSubmit()
  }

  return (
    <form className="search-form" role="search" onSubmit={handleSubmit}>
      <label className="sr-only" htmlFor="medicine-search">Search medicines</label>
      <div className="search-input-wrap">
        <Search size={18} aria-hidden="true" />
        <input
          id="medicine-search"
          className="input search-input"
          type="search"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder="Search by brand, generic name or ingredient"
          autoComplete="off"
        />
        {value && (
          <button
            type="button"
            className="icon-button"
            onClick={onClear}
            aria-label="Clear search"
          >
            <X size={16} aria-hidden="true" />
          </button>
        )}
      </div>
      <button type="submit" className="button primary">Search</button>
    </form>
  )
}
