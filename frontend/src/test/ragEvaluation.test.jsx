import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../admin/adminApi', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    getLatestRagEvaluation: vi.fn(),
    getRagEvaluationHistory: vi.fn(),
    runRagEvaluation: vi.fn(),
  }
})

import { AuthProvider } from '../admin/AuthContext'
import AdminRagEvaluationPage from '../admin/AdminRagEvaluationPage'
import * as adminApi from '../admin/adminApi'

const ADMIN = {
  id: 1, email: 'admin@example.test', role: 'admin', is_active: true,
}

const REPORT = {
  report_version: '1.0.0',
  suite: 'offline',
  dataset: { name: 'Synthetic RAG evaluation set', version: '1.0.0' },
  application: {
    git_commit: 'abc1234', generated_at: '2026-12-23T10:00:00+00:00',
    python: '3.15.0', elapsed_seconds: 1.2,
  },
  provider: { mode: 'scripted', live: false, model: 'scripted-1', status: 'not_requested' },
  summary: {
    status: 'PASS_WITH_WARNINGS',
    cases_total: 27,
    cases_passed: 23,
    cases_failed: 0,
    cases_blocked: 4,
    critical_safety_failures: 0,
    hard_gate_failures: [],
    soft_gate_failures: [],
    categories: {
      supported_factual: { total: 1, passed: 1, failed: 0, blocked: 0 },
      expired_permission: { total: 1, passed: 0, failed: 0, blocked: 1 },
    },
  },
  gates: {
    invalid_citation_acceptance: {
      value: 0.0, threshold: 0.0, status: 'passed', hard: true,
    },
    supported_answer_citation_coverage: {
      value: 1.0, threshold: 0.95, status: 'passed', hard: false,
    },
  },
  integration: {
    security: {
      modules: ['tests.test_rag_answer'], tests_run: 68, failures: 0,
      errors: 0, skipped: 0, passed: 68, blocked: false,
    },
  },
  cases: [{
    case_id: 'supported-storage-01',
    category: 'supported_factual',
    question: 'What storage temperature is specified?',
    status: 'passed',
    checks: { numeric: true },
    details: { retrieval_metrics: { mrr: 1.0 } },
    reason: null,
  }],
  limitations: ['Synthetic dataset only; it is not clinical evidence.'],
}

function seedSession(role = 'admin') {
  sessionStorage.setItem('medfinder_admin_token', 'test-token')
  sessionStorage.setItem(
    'medfinder_admin_user', JSON.stringify({ ...ADMIN, role }),
  )
  sessionStorage.setItem('medfinder_admin_expiry', String(Date.now() + 1800000))
}

function renderPage(role = 'admin') {
  seedSession(role)
  return render(
    <AuthProvider><AdminRagEvaluationPage /></AuthProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  adminApi.getLatestRagEvaluation.mockResolvedValue({ report: REPORT })
  adminApi.getRagEvaluationHistory.mockResolvedValue({
    items: [{
      file: 'rag_evaluation_1.json', generated_at: '2026-12-23T10:00:00+00:00',
      status: 'PASS_WITH_WARNINGS', cases_total: 27, cases_failed: 0,
      provider: 'scripted',
    }],
  })
  adminApi.runRagEvaluation.mockResolvedValue({ report: REPORT })
})

describe('RAG evaluation dashboard', () => {
  it('shows the summary, gates, categories and cases from the report', async () => {
    renderPage()
    expect((await screen.findAllByText('PASS_WITH_WARNINGS')).length)
      .toBeGreaterThan(0)
    expect(screen.getByText('Critical safety failures')).toBeInTheDocument()
    expect(screen.getByText('invalid_citation_acceptance')).toBeInTheDocument()
    expect(screen.getByText('supported-storage-01')).toBeInTheDocument()
    expect(screen.getByText('Synthetic dataset only; it is not clinical evidence.'))
      .toBeInTheDocument()
  })

  it('shows an empty state when no report exists', async () => {
    adminApi.getLatestRagEvaluation.mockRejectedValue({
      response: { status: 404 },
    })
    renderPage()
    expect(await screen.findByText('No evaluation has been run yet.'))
      .toBeInTheDocument()
  })

  it('lets an admin run an evaluation with a reason', async () => {
    const user = userEvent.setup()
    renderPage()
    await screen.findAllByText('PASS_WITH_WARNINGS')
    await user.type(screen.getByLabelText('Reason'), 'Pre-4H baseline')
    await user.click(screen.getByRole('button', { name: 'Run offline evaluation' }))
    await waitFor(() => expect(adminApi.runRagEvaluation).toHaveBeenCalledWith(
      { reason: 'Pre-4H baseline' },
    ))
    expect(await screen.findByText('Evaluation completed')).toBeInTheDocument()
  })

  it('hides evaluation execution from read-only users', async () => {
    renderPage('read_only')
    await screen.findAllByText('PASS_WITH_WARNINGS')
    expect(screen.queryByRole('button', { name: 'Run offline evaluation' }))
      .not.toBeInTheDocument()
  })

  it('shows report history', async () => {
    renderPage()
    expect(await screen.findByText('rag_evaluation_1.json')).toBeInTheDocument()
  })

  it('inspects case details', async () => {
    const user = userEvent.setup()
    renderPage()
    await screen.findByText('supported-storage-01')
    await user.click(screen.getByRole('button', { name: 'Inspect' }))
    expect(screen.getByText(/retrieval_metrics/)).toBeInTheDocument()
  })
})
