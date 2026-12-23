import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import SearchPage from '../pages/SearchPage'

vi.mock('../api/medicines', () => ({
  getFilters: vi.fn(),
  searchMedicines: vi.fn(),
}))

import { getFilters, searchMedicines } from '../api/medicines'

const searchResult = {
  items: [
    {
      id: 2,
      brand_name: 'Augmentin 625 Duo Tablet',
      generic_name: 'Amoxycillin + Clavulanic Acid',
      manufacturer: 'Glaxo SmithKline Pharmaceuticals Ltd',
      dosage_form: 'tablet',
      release_type: 'unspecified',
      pack_size: '10.0 strip',
      latest_package_price: '223.42',
      currency: 'INR',
      search_match_type: 'exact_brand',
      relevance_score: 100,
    },
  ],
  total: 1,
  page: 1,
  page_size: 12,
  total_pages: 1,
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <SearchPage />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  getFilters.mockResolvedValue({
    manufacturers: ['Cipla Ltd', 'Micro Labs Ltd'],
    dosage_forms: ['tablet', 'syrup'],
  })
  searchMedicines.mockResolvedValue(searchResult)
})

describe('SearchPage', () => {
  it('renders medicines returned by the API', async () => {
    renderPage()
    expect(await screen.findByText('Augmentin 625 Duo Tablet')).toBeInTheDocument()
    expect(screen.getByText(/223\.42/)).toBeInTheDocument()
    expect(screen.getByText('Glaxo SmithKline Pharmaceuticals Ltd')).toBeInTheDocument()
    expect(screen.getByText('10.0 strip')).toBeInTheDocument()
  })

  it('submits the typed search query', async () => {
    const user = userEvent.setup()
    renderPage()
    await screen.findByText('Augmentin 625 Duo Tablet')
    await user.type(screen.getByLabelText('Search medicines'), 'paracetamol')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() =>
      expect(searchMedicines).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: 'paracetamol' }),
        expect.anything(),
      ),
    )
  })

  it('applies the manufacturer filter on submit', async () => {
    const user = userEvent.setup()
    renderPage()
    await screen.findByText('Augmentin 625 Duo Tablet')
    await user.type(screen.getByLabelText('Manufacturer'), 'Cipla')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await waitFor(() =>
      expect(searchMedicines).toHaveBeenLastCalledWith(
        expect.objectContaining({ manufacturer: 'Cipla' }),
        expect.anything(),
      ),
    )
  })

  it('applies the dosage-form filter immediately', async () => {
    const user = userEvent.setup()
    renderPage()
    await screen.findByText('Augmentin 625 Duo Tablet')
    await user.selectOptions(screen.getByLabelText('Dosage form'), 'syrup')
    await waitFor(() =>
      expect(searchMedicines).toHaveBeenLastCalledWith(
        expect.objectContaining({ dosage_form: 'syrup' }),
        expect.anything(),
      ),
    )
  })

  it('requests the next page', async () => {
    searchMedicines.mockResolvedValue({
      ...searchResult, total: 24, total_pages: 2,
    })
    const user = userEvent.setup()
    renderPage()
    await screen.findByText('Augmentin 625 Duo Tablet')
    await user.click(screen.getByRole('button', { name: /Next/ }))
    await waitFor(() =>
      expect(searchMedicines).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 2 }),
        expect.anything(),
      ),
    )
  })

  it('shows an empty state when nothing matches', async () => {
    searchMedicines.mockResolvedValue({
      items: [], total: 0, page: 1, page_size: 12, total_pages: 0,
    })
    const user = userEvent.setup()
    renderPage()
    await user.type(screen.getByLabelText('Search medicines'), 'zzz')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('No medicines matched your search.'))
      .toBeInTheDocument()
  })

  it('shows an error state when the API fails', async () => {
    searchMedicines.mockRejectedValue(new Error('backend unavailable'))
    renderPage()
    expect(await screen.findByText('Search failed')).toBeInTheDocument()
    expect(screen.getByText('backend unavailable')).toBeInTheDocument()
  })
})
