import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../admin/adminApi', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    getOcrStatus: vi.fn(),
    getPageOcr: vi.fn(),
    getPagePreview: vi.fn(),
    processOcr: vi.fn(),
    reprocessPageOcr: vi.fn(),
    reviewPageOcr: vi.fn(),
  }
})

import OcrReviewPanel from '../admin/OcrReviewPanel'
import * as adminApi from '../admin/adminApi'

const DOCUMENT_ID = '11111111-1111-1111-1111-111111111111'
const PAGE_ID = '22222222-2222-2222-2222-222222222222'

const STATUS = {
  document_id: DOCUMENT_ID,
  ocr_required_pages: 1,
  page: 1,
  page_size: 50,
  total_pages: 1,
  engine: {
    name: 'tesseract', version: 'tesseract v5.4.0', available: true, error: null,
  },
  thresholds: { high_confidence: 85, medium_confidence: 65 },
  status_counts: { completed: 1 },
  review_counts: { pending_review: 1 },
  pages: [{
    page_id: PAGE_ID,
    page_number: 1,
    ocr_status: 'completed',
    ocr_review_status: 'pending_review',
    confidence: 92.5,
    confidence_tier: 'high',
    engine: 'tesseract',
    engine_version: 'tesseract v5.4.0',
    language: 'eng',
    processed_at: '2026-12-22T10:00:00+00:00',
    ocr_version: 1,
    warnings: 1,
    critical_warnings: 0,
    usable: false,
  }],
}

const DETAIL = {
  document_id: DOCUMENT_ID,
  page_id: PAGE_ID,
  page_number: 1,
  ocr_required: true,
  native_extraction_status: 'ocr_required',
  native_extraction_method: 'pymupdf',
  native_extracted_text: '',
  ocr_status: 'completed',
  ocr_review_status: 'pending_review',
  ocr_engine: 'tesseract',
  ocr_engine_version: 'tesseract v5.4.0',
  ocr_confidence: 92.5,
  ocr_language: 'eng',
  ocr_processed_at: '2026-12-22T10:00:00+00:00',
  ocr_version: 1,
  ocr_text: 'Paracetamol 500 mg\nTake one tablet daily.',
  corrected_text: null,
  effective_text: '',
  usable: false,
  preprocessing: ['grayscale', 'autocontrast'],
  validation_warnings: [{
    code: 'ocr_possible_missing_slash',
    severity: 'warning',
    message: 'Two numbers before a unit without a slash may be a lost combination separator.',
    line: 1,
    token: '125 31.25 mg',
    section: null,
  }],
  last_failure: null,
  review: { reviewed_by: null, reviewed_at: null, notes: null },
  previous_runs: [],
  corrections: [],
  normalization: { version: null, normalized_at: null },
}

function renderPanel(props = {}) {
  return render(
    <OcrReviewPanel documentId={DOCUMENT_ID} canWrite {...props} />,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:preview')
  globalThis.URL.revokeObjectURL = vi.fn()
  adminApi.getOcrStatus.mockResolvedValue(STATUS)
  adminApi.getPageOcr.mockResolvedValue(DETAIL)
  adminApi.getPagePreview.mockResolvedValue({
    data: new Blob(['png'], { type: 'image/png' }),
  })
  adminApi.processOcr.mockResolvedValue({
    document_id: DOCUMENT_ID, engine: 'tesseract',
    engine_version: 'tesseract v5.4.0', pages_targeted: 1,
    pages_processed: 1, pages_failed: 0, pages_low_confidence: 0,
    pages_remaining: 0, chunks_invalidated: 0, pages: [], failures: [],
  })
  adminApi.reviewPageOcr.mockResolvedValue(DETAIL)
  adminApi.reprocessPageOcr.mockResolvedValue({
    document_id: DOCUMENT_ID, engine: 'tesseract',
    engine_version: 'tesseract v5.4.0', pages_targeted: 1,
    pages_processed: 1, pages_failed: 0, pages_low_confidence: 0,
    pages_remaining: 0, chunks_invalidated: 0, pages: [], failures: [],
  })
})

describe('OCR review panel', () => {
  it('shows OCR summary and the scanned page row', async () => {
    renderPanel()
    expect(await screen.findByText('OCR pages')).toBeInTheDocument()
    expect(screen.getByText('92.5 (high)')).toBeInTheDocument()
    expect(screen.getByText(/tesseract v5.4.0/)).toBeInTheDocument()
  })

  it('renders nothing when the document has no OCR pages', async () => {
    adminApi.getOcrStatus.mockResolvedValue({ ...STATUS, ocr_required_pages: 0, pages: [] })
    const { container } = renderPanel()
    await waitFor(() => expect(adminApi.getOcrStatus).toHaveBeenCalled())
    expect(container.querySelector('#ocr-review-heading')).toBeNull()
  })

  it('opens a page and shows OCR text plus validation warnings', async () => {
    const user = userEvent.setup()
    const { container } = renderPanel()
    await user.click(await screen.findByRole('button', { name: 'Open' }))
    await waitFor(() =>
      expect(container.textContent).toContain('Paracetamol 500 mg'))
    expect(screen.getByText(/lost combination separator/)).toBeInTheDocument()
    expect(await screen.findByAltText('Rendered source page 1')).toBeInTheDocument()
  })

  it('approves OCR text with a reason', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(await screen.findByRole('button', { name: 'Open' }))
    await screen.findByText('Review this page')
    await user.type(screen.getByLabelText('Review reason'), 'Checked against source')
    await user.click(screen.getByRole('button', { name: 'Approve OCR text' }))
    await waitFor(() => expect(adminApi.reviewPageOcr).toHaveBeenCalledWith(
      DOCUMENT_ID, PAGE_ID,
      expect.objectContaining({ decision: 'approve', reason: 'Checked against source' }),
    ))
  })

  it('rejects OCR text with a reason', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(await screen.findByRole('button', { name: 'Open' }))
    await screen.findByText('Review this page')
    await user.type(screen.getByLabelText('Review reason'), 'Illegible strength')
    await user.click(screen.getByRole('button', { name: 'Reject OCR text' }))
    await waitFor(() => expect(adminApi.reviewPageOcr).toHaveBeenCalledWith(
      DOCUMENT_ID, PAGE_ID,
      expect.objectContaining({ decision: 'reject', reason: 'Illegible strength' }),
    ))
  })

  it('saves a manual correction', async () => {
    const user = userEvent.setup()
    renderPanel()
    await user.click(await screen.findByRole('button', { name: 'Open' }))
    await screen.findByText('Review this page')
    const textarea = screen.getByLabelText('Corrected text')
    await waitFor(() => expect(textarea).toHaveValue(DETAIL.ocr_text))
    await user.clear(textarea)
    await user.type(textarea, 'Paracetamol 500 mg. Take one tablet daily after food.')
    await user.type(screen.getByLabelText('Review reason'), 'Fixed dosing line')
    await user.click(screen.getByRole('button', { name: 'Save correction' }))
    await waitFor(() => expect(adminApi.reviewPageOcr).toHaveBeenCalledWith(
      DOCUMENT_ID, PAGE_ID,
      expect.objectContaining({
        decision: 'correct',
        corrected_text: 'Paracetamol 500 mg. Take one tablet daily after food.',
      }),
    ))
  })

  it('processes OCR only with a reason and shows the result', async () => {
    const user = userEvent.setup()
    renderPanel()
    await screen.findByText('OCR pages')
    const button = screen.getByRole('button', { name: 'Process OCR' })
    expect(button).toBeDisabled()
    await user.type(screen.getByLabelText('Reason'), 'Run OCR on scanned pages')
    await user.click(button)
    await waitFor(() => expect(adminApi.processOcr).toHaveBeenCalledWith(
      DOCUMENT_ID, { reason: 'Run OCR on scanned pages' },
    ))
    expect(await screen.findByText(/Pages targeted 1, processed 1/)).toBeInTheDocument()
  })

  it('disables processing when the engine is unavailable', async () => {
    adminApi.getOcrStatus.mockResolvedValue({
      ...STATUS,
      engine: { name: 'tesseract', version: null, available: false, error: 'Tesseract missing' },
    })
    renderPanel()
    expect(await screen.findByText(/OCR engine unavailable/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Process OCR' })).toBeDisabled()
  })

  it('hides write controls from read-only users', async () => {
    renderPanel({ canWrite: false })
    await screen.findByText('OCR pages')
    expect(screen.queryByRole('button', { name: 'Process OCR' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve OCR text' })).not.toBeInTheDocument()
  })
})
