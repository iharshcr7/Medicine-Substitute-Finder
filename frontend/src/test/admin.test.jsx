import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../admin/adminApi', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    login: vi.fn(),
    listUsers: vi.fn(),
    getDocumentStats: vi.fn(),
    listDocuments: vi.fn(),
    getDocument: vi.fn(),
    getDocumentPages: vi.fn(),
    getReview: vi.fn(),
    listMedicineLinks: vi.fn(),
    listChunks: vi.fn(),
    listChunkVersions: vi.fn(),
    getChunk: vi.fn(),
    generateChunks: vi.fn(),
    validateChunks: vi.fn(),
    getRetrievalReadiness: vi.fn(),
    getOcrStatus: vi.fn(),
    getPageOcr: vi.fn(),
    getPagePreview: vi.fn(),
    processOcr: vi.fn(),
    reprocessPageOcr: vi.fn(),
    reviewPageOcr: vi.fn(),
    getEmbeddingStatus: vi.fn(),
    generateEmbeddings: vi.fn(),
    validateEmbeddings: vi.fn(),
    getEmbeddingStats: vi.fn(),
    reprocessFailedEmbeddings: vi.fn(),
    getEligibility: vi.fn(),
    updateDocumentMetadata: vi.fn(),
    submitSourceEvidence: vi.fn(),
    submitLicenceEvidence: vi.fn(),
    reviewExternalProcessing: vi.fn(),
    attachLicenceEvidenceFile: vi.fn(),
    downloadLicenceEvidenceFile: vi.fn(),
    createMedicineLink: vi.fn(),
    decideMedicineLink: vi.fn(),
    searchMedicineCandidates: vi.fn(),
    getReadiness: vi.fn(),
    validateReadiness: vi.fn(),
    checkSourceUrl: vi.fn(),
    getExpiringLicences: vi.fn(),
    getExpiredLicences: vi.fn(),
    runLicenceMonitor: vi.fn(),
  }
})

vi.mock('../api/medicines', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    getHealth: vi.fn(),
    searchMedicines: vi.fn(),
    getFilters: vi.fn(),
  }
})

import App from '../App'
import * as adminApi from '../admin/adminApi'
import * as medicinesApi from '../api/medicines'

const ADMIN = {
  id: 1, email: 'admin@example.test', role: 'admin', is_active: true,
  created_at: '2026-12-21T10:00:00+00:00',
}
const STATS = {
  documents: 1, pending_review: 1, approved: 0, rejected: 0,
  permission_required: 0, ocr_required: 0, eligible: 0, with_chunks_generated: 0,
  ineligible: 1, extracted: 1, awaiting_source_verification: 1,
  awaiting_licence_approval: 1, awaiting_chunk_generation: 0,
  licence_approved: 0, licence_expiring_30: 0, licence_expiring_7: 0,
  licence_expired: 0, blocked_due_to_licensing: 1,
}
const DOCUMENT_ID = '11111111-1111-1111-1111-111111111111'
const DOCUMENT = {
  id: DOCUMENT_ID,
  document_hash: 'a'.repeat(64),
  original_filename: 'label.pdf',
  document_title: 'Synthetic label',
  file_type: 'pdf',
  file_size_bytes: 1000,
  source_name: 'Test Source',
  source_url: 'https://example.test/label',
  country: 'India',
  jurisdiction: 'India-CDSCO',
  licence_status: 'unreviewed',
  licence_evidence: null,
  licence_expires_at: null,
  verification_status: 'pending_review',
  source_verification_status: 'unreviewed',
  source_evidence: null,
  description: null,
  link_status: 'unlinked',
  extraction_status: 'completed',
  extraction_method: 'pymupdf',
  ocr_required: false,
  page_count: 2,
  retrieval_date: '2026-12-21T10:00:00+00:00',
  created_at: '2026-12-21T10:00:00+00:00',
  updated_at: '2026-12-21T10:00:00+00:00',
}

function seedSession({ role = 'admin', email = 'admin@example.test', expiresIn = 1800000 } = {}) {
  sessionStorage.setItem('medfinder_admin_token', 'test-token')
  sessionStorage.setItem('medfinder_admin_user', JSON.stringify({ ...ADMIN, email, role }))
  sessionStorage.setItem('medfinder_admin_expiry', String(Date.now() + expiresIn))
}

function renderAt(path) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
}

const LINK = {
  id: '22222222-2222-2222-2222-222222222222',
  document_id: DOCUMENT_ID,
  medicine: {
    id: 104,
    source_product_id: '103',
    brand_name: 'Augmentin 375 Tablet',
    generic_name: 'Amoxycillin + Clavulanic Acid',
    manufacturer: 'Glaxo SmithKline Pharmaceuticals Ltd',
    dosage_form: 'tablet',
    pack_size: '10.0 strip',
    ingredients: [{
      name: 'Amoxycillin', strength_value: '250.0000', strength_unit: 'mg',
      denominator_value: null, denominator_unit: null,
    }],
  },
  link_type: 'composition_group',
  match_basis: { comparisons: { strengths: true } },
  link_status: 'pending_review',
  reviewed_by: 'admin@example.test',
  review_reason: 'Exact composition',
  created_at: '2026-12-21T10:00:00+00:00',
  updated_at: '2026-12-21T10:00:00+00:00',
}

function mockDocumentPage({ links = [], chunks = [] } = {}) {
  adminApi.getDocument.mockResolvedValue(DOCUMENT)
  adminApi.getReview.mockResolvedValue({
    document: DOCUMENT,
    verification_status: 'pending_review',
    licence_status: 'unreviewed',
    source_verification_status: 'unreviewed',
    link_status: 'unlinked',
    reviews: [],
  })
  adminApi.getDocumentPages.mockResolvedValue({
    items: [], total: 0, page: 1, page_size: 10, total_pages: 0,
  })
  adminApi.listMedicineLinks.mockResolvedValue({
    document_id: DOCUMENT_ID, link_status: 'unlinked', items: links,
  })
  adminApi.listChunks.mockResolvedValue({
    items: chunks, total: chunks.length, page: 1, page_size: 10,
    total_pages: chunks.length ? 1 : 0,
  })
  adminApi.listChunkVersions.mockResolvedValue({
    document_id: DOCUMENT_ID, current_version: null, items: [],
  })
  adminApi.getRetrievalReadiness.mockResolvedValue({
    document_id: DOCUMENT_ID,
    state: 'governance_pending',
    retrieval_ready: false,
    chunk_version: null,
    blocking_reasons: ['eligibility:document_not_approved'],
    warnings: [],
    validation_timestamp: '2026-12-21T10:00:00+00:00',
    chunk_validation: {
      valid: false,
      document_id: DOCUMENT_ID,
      chunk_id: null,
      chunk_version: null,
      blocking_reasons: ['no_chunks'],
      warnings: [],
      validation_timestamp: '2026-12-21T10:00:00+00:00',
      validation_version: '1.0.0',
      chunks: [],
      chunk_integrity: { valid: false, blocking_reasons: ['no_chunks'] },
      medicine_metadata: {
        evidence_scopes: ['general'], approved_link_ids: [], approved_link_types: [],
      },
      generation_fingerprint: '0' * 64,
      normalization_version: '1.0.0',
      chunking_algorithm_version: '2.0.0',
      retrieval_state: 'governance_pending',
    },
  })
  adminApi.getOcrStatus.mockResolvedValue({
    document_id: DOCUMENT_ID,
    ocr_required_pages: 0,
    page: 1,
    page_size: 50,
    total_pages: 0,
    pages: [],
  })
  adminApi.getEmbeddingStatus.mockResolvedValue({
    document_id: DOCUMENT_ID,
    readiness_state: 'governance_pending',
    retrieval_ready: false,
    blocking_reasons: ['eligibility:document_not_approved'],
    warnings: [],
    eligible_chunks: 0,
    embedded_chunks: 0,
    pending_embeddings: 0,
    failed_embeddings: 0,
    obsolete_embeddings: 0,
    inactive_embeddings: 0,
    active_embeddings_all_models: 0,
    model: {
      enabled: true, provider: 'hashing', model_name: 'local-hashing-tf',
      model_version: '1.0', dimension: 384, batch_size: 16, device: 'cpu',
      available: true, error: null,
    },
    last_generation: null,
    last_job: null,
  })
  adminApi.getEligibility.mockResolvedValue({
    document_id: DOCUMENT_ID,
    eligible: false,
    reasons: ['document_not_approved', 'licence_not_approved'],
    evidence_scopes: [],
    approved_link_types: [],
    chunks: { total: 0, active: 0, eligible: 0, ineligible: 0, ineligibility_reasons: {} },
  })
  adminApi.getReadiness.mockResolvedValue({
    document_id: DOCUMENT_ID,
    document_status: {},
    eligible: false,
    blocking_reasons: ['licence:licence_not_approved'],
    warnings: [],
    validation_timestamp: '2026-12-21T10:00:00+00:00',
    sections: {
      licence: {
        passed: false,
        blocking_reasons: ['licence_not_approved'],
        warnings: [],
      },
    },
    evidence_scopes: [],
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  medicinesApi.getHealth.mockResolvedValue({
    status: 'ok', database: 'connected',
    counts: { medicines: 247255, ingredients: 355815, price_history: 247255 },
  })
  medicinesApi.searchMedicines.mockResolvedValue({
    items: [], total: 0, page: 1, page_size: 12, total_pages: 0,
  })
  medicinesApi.getFilters.mockResolvedValue({ manufacturers: [], dosage_forms: [] })
  adminApi.getDocumentStats.mockResolvedValue(STATS)
  adminApi.getExpiringLicences.mockResolvedValue({ items: [], last_run: null })
  adminApi.getExpiredLicences.mockResolvedValue({ items: [], last_run: null })
})

describe('admin authentication', () => {
  it('redirects unauthenticated users to the login page', async () => {
    renderAt('/admin')
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })

  it('logs in and opens the dashboard', async () => {
    adminApi.login.mockResolvedValue({
      access_token: 'issued-token', expires_in_minutes: 30, user: ADMIN,
    })
    const user = userEvent.setup()
    renderAt('/admin/login')
    await user.type(screen.getByLabelText('Email'), ADMIN.email)
    await user.type(screen.getByLabelText('Password'), 'TestPassword!234')
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument()
    expect(sessionStorage.getItem('medfinder_admin_token')).toBe('issued-token')
  })

  it('treats an expired session as logged out', async () => {
    seedSession({ expiresIn: -1000 })
    renderAt('/admin')
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(sessionStorage.getItem('medfinder_admin_token')).toBeNull()
  })

  it('logs out and clears the session', async () => {
    seedSession()
    const user = userEvent.setup()
    renderAt('/admin')
    await screen.findByRole('heading', { name: 'Dashboard' })
    await user.click(screen.getByRole('button', { name: 'Log out' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(sessionStorage.getItem('medfinder_admin_token')).toBeNull()
  })
})

describe('admin role restrictions', () => {
  it('blocks the reviewers page for non-admin roles', async () => {
    seedSession({ role: 'reviewer' })
    renderAt('/admin/reviewers')
    expect(await screen.findByText('Not authorized')).toBeInTheDocument()
  })

  it('hides write controls from read-only users on a document', async () => {
    mockDocumentPage()
    seedSession({ role: 'read_only' })
    renderAt(`/admin/documents/${DOCUMENT_ID}`)
    expect(await screen.findByRole('heading', { name: 'Synthetic label' }))
      .toBeInTheDocument()
    expect(screen.queryByText('Review decision')).not.toBeInTheDocument()
    expect(screen.queryByText('Licensing review')).not.toBeInTheDocument()
  })

  it('shows revoke only to administrators', async () => {
    mockDocumentPage()
    seedSession({ role: 'reviewer' })
    const { unmount } = renderAt(`/admin/documents/${DOCUMENT_ID}`)
    await screen.findByRole('heading', { name: 'Synthetic label' })
    expect(screen.queryByRole('option', { name: 'Revoke approval' })).not.toBeInTheDocument()
    unmount()

    sessionStorage.clear()
    seedSession({ role: 'admin' })
    renderAt(`/admin/documents/${DOCUMENT_ID}`)
    await screen.findByRole('heading', { name: 'Synthetic label' })
    expect(await screen.findByRole('option', { name: 'Revoke approval' })).toBeInTheDocument()
  })
})

describe('admin document workflow', () => {
  async function openDocument(options) {
    mockDocumentPage(options)
    seedSession({ role: 'admin' })
    renderAt(`/admin/documents/${DOCUMENT_ID}`)
    await screen.findByRole('heading', { name: 'Synthetic label' })
  }

  it('edits metadata after confirmation and reports success', async () => {
    adminApi.updateDocumentMetadata.mockResolvedValue({
      ...DOCUMENT, document_title: 'Edited label',
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const user = userEvent.setup()
    await openDocument()
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }))
    const title = screen.getByLabelText('Document title')
    await user.clear(title)
    await user.type(title, 'Edited label')
    await user.type(screen.getByLabelText('Reason for change'), 'Corrected title')
    await user.click(screen.getByRole('button', { name: 'Save metadata' }))
    await waitFor(() => expect(adminApi.updateDocumentMetadata).toHaveBeenCalledWith(
      DOCUMENT_ID,
      expect.objectContaining({ document_title: 'Edited label', reason: 'Corrected title' }),
    ))
    expect(await screen.findByText('Document metadata updated.')).toBeInTheDocument()
  })

  it('shows a backend error when metadata saving fails', async () => {
    adminApi.updateDocumentMetadata.mockRejectedValue({ message: 'metadata rejected' })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const user = userEvent.setup()
    await openDocument()
    await user.click(screen.getByRole('button', { name: 'Edit metadata' }))
    await user.type(screen.getByLabelText('Brand name'), 'Changed')
    await user.type(screen.getByLabelText('Reason for change'), 'Why not')
    await user.click(screen.getByRole('button', { name: 'Save metadata' }))
    expect(await screen.findByText('metadata rejected')).toBeInTheDocument()
  })

  it('submits source evidence without claiming verification', async () => {
    adminApi.submitSourceEvidence.mockResolvedValue({})
    const user = userEvent.setup()
    await openDocument()
    await user.clear(screen.getByLabelText('Official source URL'))
    await user.type(screen.getByLabelText('Official source URL'), 'https://example.test/label')
    await user.clear(screen.getByLabelText('Publisher / authority'))
    await user.type(screen.getByLabelText('Publisher / authority'), 'Example Publisher')
    await user.type(screen.getByLabelText('Source evidence reason'), 'Inspected the page')
    await user.click(screen.getByRole('button', { name: 'Submit source evidence' }))
    await waitFor(() => expect(adminApi.submitSourceEvidence).toHaveBeenCalledWith(
      DOCUMENT_ID,
      expect.objectContaining({
        official_source_url: 'https://example.test/label',
        publisher: 'Example Publisher',
      }),
    ))
    expect(await screen.findByText(/Source evidence submitted/)).toBeInTheDocument()
  })

  it('submits licence evidence', async () => {
    adminApi.submitLicenceEvidence.mockResolvedValue({})
    const user = userEvent.setup()
    await openDocument()
    await user.type(screen.getByLabelText('Licence name / type'), 'Reuse permission')
    await user.type(screen.getByLabelText('Permission granted by'), 'Publisher')
    await user.type(screen.getByLabelText('Permitted usage'), 'local processing')
    await user.type(screen.getByLabelText('Licence evidence reason'), 'Permission letter')
    await user.click(screen.getByRole('button', { name: 'Submit licence evidence' }))
    await waitFor(() => expect(adminApi.submitLicenceEvidence).toHaveBeenCalledWith(
      DOCUMENT_ID, expect.objectContaining({ licence_name: 'Reuse permission' }),
    ))
    expect(await screen.findByText(/Licence evidence submitted/)).toBeInTheDocument()
  })

  it('shows link composition and records a medicine-link decision', async () => {
    adminApi.decideMedicineLink.mockResolvedValue({ ...LINK, link_status: 'approved' })
    const user = userEvent.setup()
    await openDocument({ links: [LINK] })
    expect(screen.getByText('Augmentin 375 Tablet')).toBeInTheDocument()
    expect(screen.getByText(/250\.0000 mg/)).toBeInTheDocument()
    await user.type(
      screen.getByLabelText('Decision reason (for approve/reject/revoke)'),
      'Identity verified',
    )
    await user.click(screen.getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(adminApi.decideMedicineLink).toHaveBeenCalledWith(
      DOCUMENT_ID, LINK.id, 'approve', { reason: 'Identity verified' },
    ))
  })

  it('shows blocked approval and eligibility reasons', async () => {
    await openDocument()
    expect(screen.getByText('Ineligible')).toBeInTheDocument()
    expect(screen.getAllByText('document_not_approved').length).toBeGreaterThan(0)
    expect(screen.getAllByText('licence_not_approved').length).toBeGreaterThan(0)
  })
})

describe('admin governance and monitoring', () => {
  it('shows licence and readiness overview with expiry warnings', async () => {
    adminApi.getExpiringLicences.mockResolvedValue({
      items: [{
        document_id: DOCUMENT_ID,
        original_filename: 'augmentin-375.pdf',
        document_title: 'Augmentin insert',
        licence_status: 'approved',
        licence_expires_at: '2027-01-05',
        days_remaining: 12,
        bucket: 'within_30_days',
      }],
      last_run: {
        at: '2026-12-21T10:00:00+00:00',
        action: 'licence_monitor_completed',
        summary: {},
      },
    })
    seedSession({ role: 'admin' })
    renderAt('/admin')
    expect(await screen.findByText('Expiring within 30 days')).toBeInTheDocument()
    expect(screen.getByText('Augmentin insert')).toBeInTheDocument()
    expect(screen.getByText(/Last run:/)).toBeInTheDocument()
  })

  it('runs licence monitoring manually as admin', async () => {
    adminApi.runLicenceMonitor.mockResolvedValue({
      scanned: 3, expiring: 1, expired: 1, updated: 1, failed: 0, warnings: 1,
      already_processed: 0, trigger: 'manual', run_at: '2026-12-21T10:00:00+00:00',
      documents: [], errors: [],
    })
    const user = userEvent.setup()
    seedSession({ role: 'admin' })
    renderAt('/admin')
    await screen.findByRole('heading', { name: 'Dashboard' })
    await user.click(screen.getByRole('button', { name: 'Run licence monitoring' }))
    await waitFor(() => expect(adminApi.runLicenceMonitor).toHaveBeenCalled())
    expect(await screen.findByText(/Monitoring finished/)).toBeInTheDocument()
  })

  it('hides the manual monitor action from non-admin roles', async () => {
    seedSession({ role: 'reviewer' })
    renderAt('/admin')
    await screen.findByRole('heading', { name: 'Dashboard' })
    expect(screen.queryByRole('button', { name: 'Run licence monitoring' }))
      .not.toBeInTheDocument()
  })

  it('shows readiness validation results and blocking reasons', async () => {
    mockDocumentPage()
    seedSession({ role: 'admin' })
    renderAt(`/admin/documents/${DOCUMENT_ID}`)
    await screen.findByRole('heading', { name: 'Synthetic label' })
    expect(await screen.findByText('Not ready')).toBeInTheDocument()
    expect(screen.getAllByText(/licence_not_approved/).length).toBeGreaterThan(0)
  })

  it('checks source URL accessibility without verifying the source', async () => {
    mockDocumentPage()
    adminApi.getDocument.mockResolvedValue({
      ...DOCUMENT,
      source_evidence: {
        official_source_url: 'https://example.test/label',
        publisher: 'Test Source',
      },
    })
    adminApi.checkSourceUrl.mockResolvedValue({
      document_id: DOCUMENT_ID,
      source_verification_status: 'evidence_submitted',
      url_check: { accessible: true, outcome: 'accessible' },
    })
    const user = userEvent.setup()
    seedSession({ role: 'admin' })
    renderAt(`/admin/documents/${DOCUMENT_ID}`)
    await screen.findByRole('heading', { name: 'Synthetic label' })
    await user.click(screen.getByRole('button', { name: 'Check URL accessibility' }))
    await waitFor(() => expect(adminApi.checkSourceUrl).toHaveBeenCalledWith(
      DOCUMENT_ID, expect.objectContaining({ url: 'https://example.test/label' }),
    ))
    expect(await screen.findByText(/URL checked/)).toBeInTheDocument()
  })

  it('shows an API error on the dashboard', async () => {
    adminApi.getDocumentStats.mockRejectedValue(new Error('stats unavailable'))
    seedSession({ role: 'admin' })
    renderAt('/admin')
    expect(await screen.findByText('Could not load statistics')).toBeInTheDocument()
    expect(screen.getByText('stats unavailable')).toBeInTheDocument()
  })
})

describe('public catalogue', () => {
  it('keeps working without any admin session', async () => {
    renderAt('/')
    expect(await screen.findByRole('heading', { name: 'Medicine catalogue search' }))
      .toBeInTheDocument()
    expect(medicinesApi.searchMedicines).toHaveBeenCalled()
  })
})
