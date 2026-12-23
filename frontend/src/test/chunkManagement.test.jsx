import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../admin/adminApi', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    listChunks: vi.fn(),
    listChunkVersions: vi.fn(),
    getChunk: vi.fn(),
    generateChunks: vi.fn(),
    validateChunks: vi.fn(),
    getRetrievalReadiness: vi.fn(),
  }
})

import ChunkManagementPanel from '../admin/ChunkManagementPanel'
import * as adminApi from '../admin/adminApi'

const DOCUMENT_ID = '11111111-1111-1111-1111-111111111111'
const CHUNK_ID = '22222222-2222-2222-2222-222222222222'

const DOCUMENT = {
  verification_status: 'approved',
  licence_status: 'approved',
  source_verification_status: 'verified',
}

const CHUNK = {
  id: CHUNK_ID,
  document_id: DOCUMENT_ID,
  page_id: '33333333-3333-3333-3333-333333333333',
  chunk_index: 0,
  chunk_version: 2,
  is_active: true,
  page_number: 1,
  section: 'Indications',
  section_type: 'indications',
  section_hierarchy: ['2. Indications', '2.1 Adults'],
  page_references: [{ page_id: '33333333-3333-3333-3333-333333333333', page_number: 1 }],
  token_count: 8,
  char_count: 42,
  content_hash: 'a'.repeat(64),
  source_pdf_hash: 'b'.repeat(64),
  extraction_version: 'pymupdf-pdfplumber-1.0.0',
  normalization_version: '1.0.0',
  chunking_algorithm_version: '2.0.0',
  generation_fingerprint: 'c'.repeat(64),
  medicine_metadata: {
    evidence_scopes: ['product_specific'],
    links: [{ link_id: '44444444-4444-4444-4444-444444444444' }],
  },
  superseded_at: null,
  chunk_text: 'Indications: this medicine is used for pain and fever.',
}

const VERSIONS = {
  document_id: DOCUMENT_ID,
  current_version: 2,
  items: [
    {
      chunk_version: 2, total_chunks: 1, active_chunks: 1,
      created_at: '2026-12-22T09:00:00+00:00', superseded_at: null,
      generation_fingerprint: 'c'.repeat(64),
      chunking_algorithm_version: '2.0.0', normalization_version: '1.0.0',
      is_current: true,
    },
    {
      chunk_version: 1, total_chunks: 1, active_chunks: 0,
      created_at: '2026-12-21T09:00:00+00:00',
      superseded_at: '2026-12-22T09:00:00+00:00',
      generation_fingerprint: 'd'.repeat(64),
      chunking_algorithm_version: '2.0.0', normalization_version: '1.0.0',
      is_current: false,
    },
  ],
}

const READINESS = {
  document_id: DOCUMENT_ID,
  state: 'retrieval_ready',
  retrieval_ready: true,
  chunk_version: 2,
  blocking_reasons: [],
  warnings: ['metadata:dosage_form_missing'],
  validation_timestamp: '2026-12-22T10:00:00+00:00',
  chunk_validation: {
    valid: true,
    document_id: DOCUMENT_ID,
    chunk_id: null,
    chunk_version: 2,
    blocking_reasons: [],
    warnings: [],
    validation_timestamp: '2026-12-22T10:00:00+00:00',
    validation_version: '1.0.0',
    chunks: [{
      chunk_id: CHUNK_ID, chunk_version: 2, valid: true,
      blocking_reasons: [], warnings: [],
    }],
    chunk_integrity: { valid: true, blocking_reasons: [] },
    medicine_metadata: {
      evidence_scopes: ['product_specific'],
      approved_link_ids: ['44444444-4444-4444-4444-444444444444'],
      approved_link_types: ['product_level'],
    },
    generation_fingerprint: 'c'.repeat(64),
    normalization_version: '1.0.0',
    chunking_algorithm_version: '2.0.0',
    retrieval_state: 'retrieval_ready',
  },
}

function mockPanelData() {
  adminApi.listChunks.mockResolvedValue({
    items: [CHUNK], total: 2, page: 1, page_size: 10, total_pages: 1,
  })
  adminApi.listChunkVersions.mockResolvedValue(VERSIONS)
  adminApi.getRetrievalReadiness.mockResolvedValue(READINESS)
}

function renderPanel(props = {}) {
  return render(
    <ChunkManagementPanel
      documentId={DOCUMENT_ID}
      canWrite
      documentStatus={DOCUMENT}
      {...props}
    />,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  mockPanelData()
})

describe('chunk management panel', () => {
  it('shows the chunk overview from versions and readiness', async () => {
    renderPanel()
    await screen.findByText('Version history')
    const metric = (label) => screen.getByText(label).closest('.stat-card')
    expect(within(metric('Total chunks')).getByText('2')).toBeInTheDocument()
    expect(within(metric('Active chunks')).getByText('1')).toBeInTheDocument()
    expect(within(metric('Superseded chunks')).getByText('1')).toBeInTheDocument()
    expect(within(metric('Current version')).getByText('2')).toBeInTheDocument()
    expect(within(metric('Chunking algorithm')).getByText('2.0.0')).toBeInTheDocument()
    expect(within(metric('Normalization version')).getByText('1.0.0')).toBeInTheDocument()
  })

  it('inspects a chunk with hierarchy, pages, hash and medicine metadata', async () => {
    const user = userEvent.setup()
    renderPanel()
    await screen.findByText('Indications')
    await user.click(screen.getByText('Inspect'))
    expect(screen.getByText(CHUNK_ID)).toBeInTheDocument()
    expect(screen.getByText('2. Indications › 2.1 Adults')).toBeInTheDocument()
    expect(screen.getByText(CHUNK.content_hash)).toBeInTheDocument()
    expect(screen.getByText(/product_specific/)).toBeInTheDocument()
    expect(screen.getByText(CHUNK.chunk_text)).toBeInTheDocument()
  })

  it('requires confirmation before generating a new version', async () => {
    const user = userEvent.setup()
    adminApi.generateChunks.mockResolvedValue({
      document_id: DOCUMENT_ID, chunk_version: 3, chunks_created: 1,
      chunks_rejected: 0, chunks_deactivated: 1, pages_used: 1, pages_excluded: 0,
      normalization_version: '1.0.0', chunking_algorithm_version: '2.0.0',
      generation_fingerprint: 'e'.repeat(64), evidence_scopes: ['general'],
    })
    renderPanel()
    await screen.findByText('Indications')
    await user.type(screen.getByLabelText('Reason'), 'Regenerate after extraction change')
    await user.click(screen.getByRole('button', { name: 'Generate chunks' }))
    expect(adminApi.generateChunks).not.toHaveBeenCalled()
    expect(screen.getByRole('group', { name: 'Confirm chunk generation' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Confirm generation' }))
    await waitFor(() => expect(adminApi.generateChunks).toHaveBeenCalledTimes(1))
    expect(adminApi.generateChunks).toHaveBeenCalledWith(
      DOCUMENT_ID,
      expect.objectContaining({ reason: 'Regenerate after extraction change' }),
    )
    expect(await screen.findByText(/Version 3: 1 chunks/)).toBeInTheDocument()
    expect(screen.getByText(/0 rejected/)).toBeInTheDocument()
  })

  it('disables generation when governance is not satisfied', async () => {
    renderPanel({
      documentStatus: {
        verification_status: 'pending_review',
        licence_status: 'unreviewed',
        source_verification_status: 'unreviewed',
      },
    })
    await screen.findByText('Indications')
    expect(screen.getByRole('button', { name: 'Generate chunks' })).toBeDisabled()
    expect(screen.getByText(/generation is disabled/)).toBeInTheDocument()
  })

  it('shows a generation error without changing versions', async () => {
    const user = userEvent.setup()
    adminApi.generateChunks.mockRejectedValue({
      response: { data: { detail: 'Document is not eligible for chunk generation' } },
    })
    renderPanel()
    await screen.findByText('Indications')
    await user.type(screen.getByLabelText('Reason'), 'Try generation')
    await user.click(screen.getByRole('button', { name: 'Generate chunks' }))
    await user.click(screen.getByRole('button', { name: 'Confirm generation' }))
    expect(
      await screen.findByText('Document is not eligible for chunk generation'),
    ).toBeInTheDocument()
  })

  it('shows version history with the current version marked', async () => {
    renderPanel()
    const heading = await screen.findByText('Version history')
    const panel = heading.closest('section')
    const table = within(panel).getByText('Algorithm').closest('table')
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(3) // header + two versions
    expect(within(rows[1]).getByText('Yes')).toBeInTheDocument()
    expect(within(rows[2]).getByText('No')).toBeInTheDocument()
  })

  it('shows validation results and per-chunk reasons', async () => {
    const user = userEvent.setup()
    adminApi.validateChunks.mockResolvedValue({
      valid: false,
      document_id: DOCUMENT_ID,
      chunk_id: null,
      chunk_version: 2,
      blocking_reasons: ['chunk_hash_mismatch'],
      warnings: [],
      validation_timestamp: '2026-12-22T11:00:00+00:00',
      validation_version: '1.0.0',
      chunks: [{
        chunk_id: CHUNK_ID, chunk_version: 2, valid: false,
        blocking_reasons: ['chunk_hash_mismatch'], warnings: [],
      }],
      chunk_integrity: {
        valid: false, blocking_reasons: ['chunk_hash_mismatch'],
      },
      medicine_metadata: {
        evidence_scopes: ['general'], approved_link_ids: [], approved_link_types: [],
      },
      generation_fingerprint: 'c'.repeat(64),
      normalization_version: '1.0.0',
      chunking_algorithm_version: '2.0.0',
      retrieval_state: 'chunk_validation_failed',
    })
    renderPanel()
    await screen.findByText('Indications')
    await user.type(screen.getByLabelText('Validation reason'), 'Check integrity')
    await user.click(screen.getByRole('button', { name: 'Validate chunks' }))
    expect(await screen.findByText(/Validation failed for version 2/)).toBeInTheDocument()
    expect(screen.getAllByText('chunk_hash_mismatch').length).toBeGreaterThan(0)
  })

  it('shows retrieval readiness state, warnings and blocking reasons', async () => {
    adminApi.getRetrievalReadiness.mockResolvedValue({
      ...READINESS,
      state: 'not_retrieval_ready',
      retrieval_ready: false,
      blocking_reasons: ['licence:licence_expired'],
    })
    renderPanel()
    expect(await screen.findByText('not_retrieval_ready')).toBeInTheDocument()
    expect(screen.getByText('Not retrieval ready')).toBeInTheDocument()
    expect(screen.getByText('licence:licence_expired')).toBeInTheDocument()
    expect(screen.getByText('metadata:dosage_form_missing')).toBeInTheDocument()
  })

  it('hides write controls from read-only users', async () => {
    renderPanel({ canWrite: false })
    await screen.findByText('Indications')
    expect(screen.queryByRole('button', { name: 'Generate chunks' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Validate chunks' })).not.toBeInTheDocument()
  })
})
