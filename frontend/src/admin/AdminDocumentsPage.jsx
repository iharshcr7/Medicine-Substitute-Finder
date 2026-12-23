import { useState } from 'react'
import { Link } from 'react-router-dom'

import { apiErrorMessage } from '../api/client'
import ErrorState from '../components/ErrorState'
import LoadingState from '../components/LoadingState'
import Pagination from '../components/Pagination'
import { useApiRequest } from '../hooks/useApiRequest'
import { listDocuments } from './adminApi'

const EMPTY_FILTERS = {
  extraction_status: '',
  verification_status: '',
  link_status: '',
  country: '',
  source_category: '',
}

export default function AdminDocumentsPage() {
  const [filters, setFilters] = useState(EMPTY_FILTERS)
  const [applied, setApplied] = useState(EMPTY_FILTERS)
  const [page, setPage] = useState(1)

  const request = useApiRequest(
    (signal) => listDocuments({ ...applied, page, page_size: 20 }, signal),
    `documents-${JSON.stringify(applied)}-${page}`,
  )
  const data = request.data
  const error = request.error

  function applyFilters(event) {
    event.preventDefault()
    setPage(1)
    setApplied(filters)
  }

  return (
    <div className="admin-page">
      <div className="admin-page-heading">
        <div>
          <h1>Documents</h1>
          <p className="muted">Registered medicine-information documents.</p>
        </div>
      </div>

      <form className="panel filter-form" onSubmit={applyFilters}>
        <div className="filters-row">
          <div className="field">
            <label htmlFor="f-extraction">Extraction</label>
            <select id="f-extraction" className="input" value={filters.extraction_status}
                    onChange={(event) => setFilters({ ...filters, extraction_status: event.target.value })}>
              <option value="">All</option>
              {['pending', 'processing', 'completed', 'partial', 'failed'].map((value) => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-verification">Review status</label>
            <select id="f-verification" className="input" value={filters.verification_status}
                    onChange={(event) => setFilters({ ...filters, verification_status: event.target.value })}>
              <option value="">All</option>
              {['pending_review', 'approved', 'rejected', 'changes_requested', 'revoked'].map((value) => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-link">Link status</label>
            <select id="f-link" className="input" value={filters.link_status}
                    onChange={(event) => setFilters({ ...filters, link_status: event.target.value })}>
              <option value="">All</option>
              {['unlinked', 'ingredient_level', 'composition_group', 'product_level', 'manual_review'].map((value) => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-country">Country</label>
            <input id="f-country" className="input" value={filters.country}
                   onChange={(event) => setFilters({ ...filters, country: event.target.value })} />
          </div>
          <div className="field">
            <label htmlFor="f-category">Source category</label>
            <input id="f-category" className="input" value={filters.source_category}
                   onChange={(event) => setFilters({ ...filters, source_category: event.target.value })} />
          </div>
        </div>
        <div className="form-actions">
          <button type="submit" className="button primary">Apply filters</button>
          <button type="button" className="button secondary"
                  onClick={() => { setFilters(EMPTY_FILTERS); setApplied(EMPTY_FILTERS); setPage(1) }}>
            Reset
          </button>
        </div>
      </form>

      {!data && !error && <LoadingState label="Loading documents…" />}
      {error && <ErrorState title="Could not load documents"
                            message={apiErrorMessage(error)} />}
      {data && data.items.length === 0 && (
        <div className="state-card"><p className="state-title">No documents found.</p></div>
      )}
      {data && data.items.length > 0 && (
        <div className="panel">
          <div className="table-scroll">
            <table className="compare-table admin-documents-table">
              <thead>
                <tr>
                  <th scope="col">Document</th>
                  <th scope="col">Source</th>
                  <th scope="col">Jurisdiction</th>
                  <th scope="col">Extraction</th>
                  <th scope="col">Review</th>
                  <th scope="col">Licence</th>
                  <th scope="col">Link</th>
                  <th scope="col">Pages</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((document) => (
                  <tr key={document.id}>
                    <td>
                      <Link to={`/admin/documents/${document.id}`}>
                        {document.document_title || document.original_filename}
                      </Link>
                      <div className="muted small">{document.original_filename}</div>
                    </td>
                    <td>{document.source_name || 'Not specified'}</td>
                    <td>{document.jurisdiction || 'Not specified'}</td>
                    <td><span className="badge badge-neutral">{document.extraction_status}</span></td>
                    <td><span className="badge badge-info">{document.verification_status}</span></td>
                    <td><span className="badge badge-neutral">{document.licence_status}</span></td>
                    <td><span className="badge badge-neutral">{document.link_status}</span></td>
                    <td>{document.page_count ?? '–'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={data.page} totalPages={data.total_pages}
                      onChange={setPage} label="Document pages" />
        </div>
      )}
    </div>
  )
}
