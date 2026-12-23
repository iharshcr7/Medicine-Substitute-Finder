import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import MedicineDetailPage from '../pages/MedicineDetailPage'
import {
  detailFixture,
  priceComparisonFixture,
  priceComparisonWarning,
  substitutesEmptyFixture,
} from './fixtures'

vi.mock('../api/medicines', () => ({
  getMedicineDetail: vi.fn(),
  getSubstitutes: vi.fn(),
  getPriceComparison: vi.fn(),
}))

import {
  getMedicineDetail,
  getPriceComparison,
  getSubstitutes,
} from '../api/medicines'

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={['/medicines/2']}>
      <Routes>
        <Route path="/medicines/:medicineId" element={<MedicineDetailPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  getMedicineDetail.mockResolvedValue(detailFixture)
  getSubstitutes.mockResolvedValue(substitutesEmptyFixture)
  getPriceComparison.mockResolvedValue(priceComparisonFixture)
})

describe('MedicineDetailPage', () => {
  it('renders medicine details, combination ingredients and package price', async () => {
    renderDetail()
    expect(await screen.findByText('Augmentin 625 Duo Tablet')).toBeInTheDocument()
    expect(screen.getByText('Amoxycillin')).toBeInTheDocument()
    expect(screen.getByText('Clavulanic Acid')).toBeInTheDocument()
    expect(screen.getByText('500 mg')).toBeInTheDocument()
    expect(screen.getByText('125 mg')).toBeInTheDocument()
    expect(screen.getAllByText(/10\.0 strip/).length).toBeGreaterThan(0)
    expect(screen.getByText(/223\.42/)).toBeInTheDocument()
    expect(screen.getByText(/2026-12-20/)).toBeInTheDocument()
    expect(screen.getByText(/ingestion date/)).toBeInTheDocument()
  })

  it('keeps concentration denominators visible', async () => {
    getMedicineDetail.mockResolvedValue({
      ...detailFixture,
      ingredients: [{
        name: 'Ambroxol',
        strength_value: '30',
        strength_unit: 'mg',
        denominator_value: '5',
        denominator_unit: 'ml',
      }],
    })
    renderDetail()
    expect(await screen.findByText('30 mg / 5 ml')).toBeInTheDocument()
  })

  it('shows an explicit missing-price state', async () => {
    getMedicineDetail.mockResolvedValue({
      ...detailFixture, latest_package_price: null, currency: null,
    })
    renderDetail()
    expect(await screen.findByText('No package price')).toBeInTheDocument()
  })

  it('explains empty verified substitute results', async () => {
    renderDetail()
    expect(await screen.findByText(
      'No verified substitute found in the current catalogue.',
    )).toBeInTheDocument()
    expect(screen.getByText(/Release-type information is currently unavailable/))
      .toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'View catalogue price comparison' }))
      .toBeInTheDocument()
  })

  it('shows composition price comparison with pack size, warning and release status', async () => {
    const user = userEvent.setup()
    renderDetail()
    await screen.findByText('Augmentin 625 Duo Tablet')
    await user.click(screen.getByRole('tab', { name: /Catalogue price comparison/ }))

    expect(await screen.findByText('Apcil Tablet')).toBeInTheDocument()
    expect(screen.getByText(priceComparisonWarning)).toBeInTheDocument()
    expect(screen.getByText('Release-type equivalence is not verified.'))
      .toBeInTheDocument()
    expect(screen.getAllByText(/10\.0 strip/).length).toBeGreaterThan(0)
    expect(screen.getByText(/6\.98/)).toBeInTheDocument()
    expect(screen.getAllByText('Release unverified').length).toBeGreaterThan(0)
  })

  it('shows missing prices in the comparison instead of treating them as zero', async () => {
    const user = userEvent.setup()
    renderDetail()
    await screen.findByText('Augmentin 625 Duo Tablet')
    await user.click(screen.getByRole('tab', { name: /Catalogue price comparison/ }))

    expect(await screen.findByText('No Price Tablet')).toBeInTheDocument()
    expect(screen.getByText('No package price')).toBeInTheDocument()
    expect(screen.getByText('No price record is available for this medicine.'))
      .toBeInTheDocument()
  })

  it('shows an error state when details cannot be loaded', async () => {
    getMedicineDetail.mockRejectedValue(new Error('database unavailable'))
    renderDetail()
    expect(await screen.findByText('Could not load this medicine')).toBeInTheDocument()
    expect(screen.getByText('database unavailable')).toBeInTheDocument()
  })
})
