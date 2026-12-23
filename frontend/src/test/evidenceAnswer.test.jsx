import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../admin/adminApi', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    askRagQuestion: vi.fn(),
    getPagePreview: vi.fn(),
  }
})

import AdminEvidenceAnswerPage from '../admin/AdminEvidenceAnswerPage'
import * as adminApi from '../admin/adminApi'

const DOCUMENT_ID = '11111111-1111-1111-1111-111111111111'
const CHUNK_ID = '22222222-2222-2222-2222-222222222222'
const PAGE_ID = '33333333-3333-3333-3333-333333333333'

const CITATION = {
  citation_id: 'S1',
  document_id: DOCUMENT_ID,
  chunk_id: CHUNK_ID,
  document_title: 'Synthetic label',
  source_name: 'Test Source',
  pages: [1],
  page_references: [{ page_id: PAGE_ID, page_number: 1 }],
  section: 'Storage',
  section_type: 'storage',
  evidence_scopes: ['general'],
}

function answer(overrides = {}) {
  return {
    request_id: 'request-1',
    query: 'What are the storage conditions?',
    status: 'answered',
    confidence: 'high',
    answer: 'Store below 25 degrees in a dry place.',
    claims: [{
      text: 'Store below 25 degrees in a dry place.',
      citations: [CITATION],
    }],
    citations: [CITATION],
    source_document_titles: ['Synthetic label'],
    page_references: [{ page_id: PAGE_ID, page_number: 1 }],
    evidence_scopes: ['general'],
    limitations: [],
    insufficient_evidence: false,
    conflicts: [],
    rejected_claims: [],
    evidence: [],
    retrieval: { counts: { merged_candidates: 2 } },
    generation: {
      provider: 'gemini', model: 'gemini-2.0-flash',
      prompt_version: '1.0.0', usage: null, attempted: true, available: true,
    },
    retrieval_timestamp: '2026-12-23T10:00:00+00:00',
    answer_timestamp: '2026-12-23T10:00:01+00:00',
    ...overrides,
  }
}

async function ask(user, question = 'What are the storage conditions?') {
  await user.type(screen.getByLabelText('Question'), question)
  await user.click(screen.getByRole('button', {
    name: 'Get evidence-grounded answer',
  }))
}

beforeEach(() => {
  vi.clearAllMocks()
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:preview')
  globalThis.URL.revokeObjectURL = vi.fn()
  adminApi.askRagQuestion.mockResolvedValue(answer())
  adminApi.getPagePreview.mockResolvedValue({
    data: new Blob(['png'], { type: 'image/png' }),
  })
})

describe('evidence answer page', () => {
  it('shows an answered response with claim citations', async () => {
    const user = userEvent.setup()
    render(<AdminEvidenceAnswerPage />)
    await ask(user)
    expect((await screen.findAllByText('Answered')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('Store below 25 degrees in a dry place.').length)
      .toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'S1' })).toBeInTheDocument()
    expect(adminApi.askRagQuestion).toHaveBeenCalledWith({
      query: 'What are the storage conditions?', top_k: 5,
    })
  })

  it('expands a citation and previews its source page', async () => {
    const user = userEvent.setup()
    render(<AdminEvidenceAnswerPage />)
    await ask(user)
    await user.click(await screen.findByRole('button', { name: 'S1' }))
    expect(screen.getByText(/Synthetic label/)).toBeInTheDocument()
    expect(screen.getByText(/pages 1/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Preview source page' }))
    await waitFor(() => expect(adminApi.getPagePreview).toHaveBeenCalledWith(
      DOCUMENT_ID, PAGE_ID,
    ))
    expect(await screen.findByAltText('Source page 1 for citation S1'))
      .toBeInTheDocument()
  })

  it('shows insufficient evidence honestly', async () => {
    adminApi.askRagQuestion.mockResolvedValue(answer({
      status: 'insufficient_evidence',
      answer: 'The available evidence does not answer this question.',
      claims: [], citations: [], insufficient_evidence: true,
    }))
    const user = userEvent.setup()
    render(<AdminEvidenceAnswerPage />)
    await ask(user)
    expect(await screen.findByText('Insufficient evidence')).toBeInTheDocument()
    expect(screen.getByText(/not sufficient for a complete answer/))
      .toBeInTheDocument()
  })

  it('shows conflicting evidence with both values', async () => {
    adminApi.askRagQuestion.mockResolvedValue(answer({
      status: 'conflicting_evidence',
      conflicts: [{
        section_type: 'dosage_and_administration',
        unit: 'mg',
        values: [
          { value: '4000', unit: 'mg', citation_id: 'S1', chunk_id: 'c1', document_id: 'd1' },
          { value: '3000', unit: 'mg', citation_id: 'S2', chunk_id: 'c2', document_id: 'd2' },
        ],
      }],
    }))
    const user = userEvent.setup()
    render(<AdminEvidenceAnswerPage />)
    await ask(user)
    expect((await screen.findAllByText('Conflicting evidence')).length)
      .toBeGreaterThan(0)
    expect(screen.getByText('4000 mg [S1]')).toBeInTheDocument()
    expect(screen.getByText('3000 mg [S2]')).toBeInTheDocument()
  })

  it('shows generation unavailable without raw provider errors', async () => {
    adminApi.askRagQuestion.mockResolvedValue(answer({
      status: 'generation_unavailable',
      answer: 'Answer generation is unavailable. Retrieved evidence is preserved below.',
      claims: [], citations: [], insufficient_evidence: true,
      generation: {
        provider: null, model: null, prompt_version: '1.0.0',
        usage: null, attempted: false, available: false,
      },
    }))
    const user = userEvent.setup()
    render(<AdminEvidenceAnswerPage />)
    await ask(user)
    expect(await screen.findByText('Generation unavailable'))
      .toBeInTheDocument()
  })

  it('shows a refused out-of-scope request', async () => {
    adminApi.askRagQuestion.mockResolvedValue(answer({
      status: 'refused',
      answer: 'I cannot recommend a substitute medicine.',
      claims: [], citations: [], insufficient_evidence: false,
      limitations: ['This system does not choose substitutes.'],
    }))
    const user = userEvent.setup()
    render(<AdminEvidenceAnswerPage />)
    await ask(user, 'Can I replace paracetamol with ibuprofen?')
    expect(await screen.findByText('Outside this system’s scope'))
      .toBeInTheDocument()
  })

  it('shows a safe API error', async () => {
    adminApi.askRagQuestion.mockRejectedValue({
      response: { data: { detail: 'query must be at most 500 characters' } },
    })
    const user = userEvent.setup()
    render(<AdminEvidenceAnswerPage />)
    await ask(user)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'query must be at most 500 characters',
    )
  })
})
