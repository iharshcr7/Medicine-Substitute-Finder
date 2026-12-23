import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../admin/adminApi', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    getEmbeddingStatus: vi.fn(),
    generateEmbeddings: vi.fn(),
    validateEmbeddings: vi.fn(),
    getEmbeddingStats: vi.fn(),
    reprocessFailedEmbeddings: vi.fn(),
  }
})

import EmbeddingManagementPanel from '../admin/EmbeddingManagementPanel'
import * as adminApi from '../admin/adminApi'

const DOCUMENT_ID = '11111111-1111-1111-1111-111111111111'

const STATUS = {
  document_id: DOCUMENT_ID,
  readiness_state: 'retrieval_ready',
  retrieval_ready: true,
  blocking_reasons: [],
  warnings: [],
  eligible_chunks: 4,
  embedded_chunks: 4,
  pending_embeddings: 0,
  failed_embeddings: 1,
  obsolete_embeddings: 0,
  inactive_embeddings: 2,
  active_embeddings_all_models: 4,
  model: {
    enabled: true,
    provider: 'sentence_transformers',
    model_name: 'sentence-transformers/all-MiniLM-L6-v2',
    model_version: '1.0',
    dimension: 384,
    batch_size: 16,
    device: 'cpu',
    available: true,
    error: null,
  },
  last_generation: '2026-12-22T10:00:00+00:00',
  last_job: {
    id: 'job-1', status: 'completed', model_name: 'sentence-transformers/all-MiniLM-L6-v2',
    model_version: '1.0', dimension: 384, chunks_total: 4, chunks_embedded: 4,
    chunks_skipped: 0, chunks_failed: 0, error: null,
    actor_identifier: 'admin@example.test', started_at: '2026-12-22T10:00:00+00:00',
    finished_at: '2026-12-22T10:01:00+00:00',
  },
}

function renderPanel(props = {}) {
  return render(
    <EmbeddingManagementPanel documentId={DOCUMENT_ID} isAdmin {...props} />,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  adminApi.getEmbeddingStatus.mockResolvedValue(STATUS)
  adminApi.generateEmbeddings.mockResolvedValue({
    job_id: '22222222-2222-2222-2222-222222222222',
    document_id: DOCUMENT_ID,
    model_name: STATUS.model.model_name,
    model_version: '1.0',
    dimension: 384,
    chunks_total: 4,
    chunks_embedded: 4,
    chunks_skipped: 0,
    chunks_failed: 0,
  })
  adminApi.validateEmbeddings.mockResolvedValue({
    document_id: DOCUMENT_ID, valid: true, checked: 4, invalidated: 0,
    details: [], model_name: STATUS.model.model_name, model_version: '1.0',
    dimension: 384,
  })
  adminApi.reprocessFailedEmbeddings.mockResolvedValue({
    documents_attempted: 1, succeeded: 1, failed: 0, results: [],
  })
})

describe('embedding management panel', () => {
  it('shows embedding metrics and the current model', async () => {
    renderPanel()
    expect(await screen.findByText('Embedded chunks')).toBeInTheDocument()
    expect(screen.getByText('sentence-transformers/all-MiniLM-L6-v2')).toBeInTheDocument()
    expect(screen.getByText('384')).toBeInTheDocument()
    expect(screen.getByText(/Last job: completed/)).toBeInTheDocument()
  })

  it('explains why an ineligible document cannot be embedded', async () => {
    adminApi.getEmbeddingStatus.mockResolvedValue({
      ...STATUS,
      readiness_state: 'not_retrieval_ready',
      retrieval_ready: false,
      blocking_reasons: ['licence:licence_expired', 'ocr:page_1_ocr_review_required'],
      eligible_chunks: 0,
    })
    renderPanel()
    expect(await screen.findByText('This document cannot be embedded yet'))
      .toBeInTheDocument()
    expect(screen.getByText('licence:licence_expired')).toBeInTheDocument()
    expect(screen.getByText('ocr:page_1_ocr_review_required')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Generate embeddings' })).toBeDisabled()
  })

  it('requires confirmation with the eligible chunk count before generating', async () => {
    const user = userEvent.setup()
    renderPanel()
    await screen.findByText('Embedded chunks')
    await user.type(screen.getByLabelText('Reason'), 'Build embeddings')
    await user.click(screen.getByRole('button', { name: 'Generate embeddings' }))
    expect(adminApi.generateEmbeddings).not.toHaveBeenCalled()
    const group = screen.getByRole('group', { name: 'Confirm embedding generation' })
    expect(group).toHaveTextContent('4 eligible chunk(s)')
    await user.click(screen.getByRole('button', { name: 'Confirm generation' }))
    await waitFor(() => expect(adminApi.generateEmbeddings).toHaveBeenCalledWith(
      DOCUMENT_ID, { reason: 'Build embeddings', force: false },
    ))
    expect(await screen.findByText(/Embedded 4, skipped 0, failed 0/)).toBeInTheDocument()
  })

  it('shows generation errors', async () => {
    const user = userEvent.setup()
    adminApi.generateEmbeddings.mockRejectedValue({
      response: { data: { detail: 'Embedding provider is not available' } },
    })
    renderPanel()
    await screen.findByText('Embedded chunks')
    await user.type(screen.getByLabelText('Reason'), 'Build embeddings')
    await user.click(screen.getByRole('button', { name: 'Generate embeddings' }))
    await user.click(screen.getByRole('button', { name: 'Confirm generation' }))
    expect(await screen.findByText('Embedding provider is not available'))
      .toBeInTheDocument()
  })

  it('validates embeddings', async () => {
    const user = userEvent.setup()
    renderPanel()
    await screen.findByText('Embedded chunks')
    await user.type(screen.getByLabelText('Reason'), 'Check embeddings')
    await user.click(screen.getByRole('button', { name: 'Validate embeddings' }))
    await waitFor(() => expect(adminApi.validateEmbeddings).toHaveBeenCalledWith(
      DOCUMENT_ID, { reason: 'Check embeddings' },
    ))
    expect(await screen.findByText(/Checked 4 embedding\(s\), invalidated 0/))
      .toBeInTheDocument()
  })

  it('reprocesses failed jobs', async () => {
    const user = userEvent.setup()
    renderPanel()
    await screen.findByText('Embedded chunks')
    await user.type(screen.getByLabelText('Reason'), 'Retry failures')
    await user.click(screen.getByRole('button', { name: 'Reprocess failed jobs' }))
    await waitFor(() => expect(adminApi.reprocessFailedEmbeddings).toHaveBeenCalledWith(
      { reason: 'Retry failures', limit: 10 },
    ))
    expect(await screen.findByText(/Reprocessed 1 document\(s\): 1 succeeded/))
      .toBeInTheDocument()
  })

  it('hides administrative controls from non-admin users', async () => {
    renderPanel({ isAdmin: false })
    await screen.findByText('Embedded chunks')
    expect(screen.queryByRole('button', { name: 'Generate embeddings' }))
      .not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Validate embeddings' }))
      .not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reprocess failed jobs' }))
      .not.toBeInTheDocument()
  })

  it('reports an unavailable model', async () => {
    adminApi.getEmbeddingStatus.mockResolvedValue({
      ...STATUS,
      model: { ...STATUS.model, available: false, error: 'sentence-transformers missing' },
    })
    renderPanel()
    expect(await screen.findByText(/Embedding model unavailable/)).toBeInTheDocument()
  })
})
