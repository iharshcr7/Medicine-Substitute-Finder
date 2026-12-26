/**
 * RAG admin browser E2E + responsive checks.
 *
 * Requires a running isolated backend and frontend:
 *   backend:  DB_NAME=<scratch db> uvicorn app.main:app --port 8010
 *   frontend: VITE_API_BASE_URL=http://127.0.0.1:8010 npx vite --port 5180
 *
 * Credentials come from environment variables and are never written to disk:
 *   E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD
 *   E2E_REVIEWER_EMAIL / E2E_REVIEWER_PASSWORD
 *   E2E_READONLY_EMAIL / E2E_READONLY_PASSWORD
 *   E2E_SYNTHETIC_PDF (path to a synthetic PDF)
 *
 * Uses Playwright with the installed Microsoft Edge (channel "msedge").
 * Writes screenshots and a JSON report under documentation/evidence/rag_4h3/.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { chromium } from 'playwright'

const here = dirname(fileURLToPath(import.meta.url))
const evidenceDir = resolve(here, '../../documentation/evidence/rag_4h3')
const screenshotsDir = resolve(evidenceDir, 'screenshots')
const baseUrl = process.env.E2E_BASE_URL || 'http://127.0.0.1:5180'
const apiUrl = process.env.E2E_API_URL || 'http://127.0.0.1:8010'
const pdfPath = process.env.E2E_SYNTHETIC_PDF

const credentials = {
  admin: {
    email: process.env.E2E_ADMIN_EMAIL,
    password: process.env.E2E_ADMIN_PASSWORD,
  },
  reviewer: {
    email: process.env.E2E_REVIEWER_EMAIL,
    password: process.env.E2E_REVIEWER_PASSWORD,
  },
  read_only: {
    email: process.env.E2E_READONLY_EMAIL,
    password: process.env.E2E_READONLY_PASSWORD,
  },
}

const results = {
  generatedAt: new Date().toISOString(),
  baseUrl,
  apiUrl,
  checks: [],
  consoleErrors: [],
  pageErrors: [],
  failedRequests: [],
  viewports: [],
  screenshots: [],
}

function check(name, passed, detail = '') {
  results.checks.push({ name, passed, detail })
  console.log(`${passed ? 'PASS' : 'FAIL'} ${name}${detail ? ` - ${detail}` : ''}`)
}

async function newPage(browser, viewport = { width: 1366, height: 768 }) {
  const context = await browser.newContext({ viewport })
  const page = await context.newPage()
  page.on('console', (message) => {
    if (message.type() === 'error') results.consoleErrors.push(message.text())
  })
  page.on('pageerror', (error) => results.pageErrors.push(String(error)))
  page.on('requestfailed', (request) => results.failedRequests.push(
    `${request.method()} ${request.url()} - ${request.failure()?.errorText}`,
  ))
  return { context, page }
}

async function login(page, email, password) {
  await page.goto(`${baseUrl}/admin/login`)
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
}

async function screenshot(page, name) {
  const path = resolve(screenshotsDir, name)
  await page.screenshot({ path, fullPage: true })
  results.screenshots.push(path)
}

async function main() {
  for (const [role, values] of Object.entries(credentials)) {
    if (!values.email || !values.password) {
      throw new Error(`Missing E2E credentials for role ${role}`)
    }
  }
  mkdirSync(screenshotsDir, { recursive: true })
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  try {
    // -------------------------------------------------------------- auth
    const { context: authContext, page: authPage } = await newPage(browser)
    await authPage.goto(`${baseUrl}/admin/documents`)
    check(
      'unauthenticated admin route redirects to sign in',
      await authPage.getByRole('heading', { name: 'Sign in' }).isVisible(),
    )
    await authPage.getByLabel('Email').fill(credentials.admin.email)
    await authPage.getByLabel('Password').fill('definitely-wrong-password')
    await authPage.getByRole('button', { name: 'Sign in' }).click()
    let invalidPasswordError = false
    try {
      await authPage.locator('[role="alert"]').waitFor({ timeout: 10000 })
      invalidPasswordError = true
    } catch {
      invalidPasswordError = false
    }
    check('invalid password shows a safe error', invalidPasswordError)
    await authContext.close()

    // ------------------------------------------------- admin workflows
    const { context: adminContext, page } = await newPage(browser)
    await login(page, credentials.admin.email, credentials.admin.password)
    await page.getByRole('heading', { name: 'Dashboard' }).waitFor()
    check('admin login reaches the dashboard', true)
    await screenshot(page, 'admin-dashboard.png')

    const token = await page.evaluate(
      () => sessionStorage.getItem('medfinder_admin_token'),
    )
    check('JWT is in session storage only', Boolean(token))

    let documentId = null
    if (pdfPath) {
      const response = await adminContext.request.post(
        `${apiUrl}/api/v1/rag/documents`,
        {
          headers: { Authorization: `Bearer ${token}` },
          multipart: {
            file: {
              name: 'e2e-synthetic.pdf',
              mimeType: 'application/pdf',
              buffer: readFileSync(pdfPath),
            },
            source_name: 'Synthetic E2E Source',
            source_url: 'https://example.test/synthetic',
            country: 'India',
            jurisdiction: 'India-CDSCO',
            document_type: 'prescribing_information',
          },
        },
      )
      check('synthetic document uploads through the API', response.ok())
      if (response.ok()) {
        documentId = (await response.json()).document.id
        // Duplicate behavior: re-uploading identical bytes must be detected
        // by hash and return the same document, never a second copy.
        const dupResponse = await adminContext.request.post(
          `${apiUrl}/api/v1/rag/documents`,
          {
            headers: { Authorization: `Bearer ${token}` },
            multipart: {
              file: {
                name: 'e2e-synthetic.pdf',
                mimeType: 'application/pdf',
                buffer: readFileSync(pdfPath),
              },
              source_name: 'Synthetic E2E Source',
              source_url: 'https://example.test/synthetic',
              country: 'India',
              jurisdiction: 'India-CDSCO',
              document_type: 'prescribing_information',
            },
          },
        )
        const dupBody = dupResponse.ok() ? await dupResponse.json() : {}
        check(
          'duplicate upload returns the existing document',
          dupResponse.ok() && dupBody.duplicate === true
            && dupBody.document?.id === documentId,
          `duplicate=${dupBody.duplicate}`,
        )
      }
    }

    await page.goto(`${baseUrl}/admin/documents`)
    await page.getByRole('heading', { name: 'Documents' }).waitFor()
    check(
      'documents list renders',
      documentId
        ? await page.getByText('e2e-synthetic.pdf').first().isVisible()
        : true,
    )

    if (documentId) {
      // Capture the server-returned state before viewing; assert against the
      // actual state rather than assuming pending_review.
      const beforeResponse = await adminContext.request.get(
        `${apiUrl}/api/v1/rag/documents/${documentId}`,
        { headers: { Authorization: `Bearer ${token}` } },
      )
      const beforeBody = beforeResponse.ok() ? await beforeResponse.json() : {}
      await page.goto(`${baseUrl}/admin/documents/${documentId}`)
      await page.getByText('Workflow status').waitFor()
      check('document detail shows workflow panels', true)
      let managementPanels = false
      try {
        await page.getByRole('heading', { name: 'Chunk management' })
          .waitFor({ timeout: 15000 })
        await page.getByRole('heading', { name: 'Embedding management' })
          .waitFor({ timeout: 15000 })
        managementPanels = true
      } catch {
        managementPanels = false
      }
      check('document detail shows chunk and embedding management', managementPanels)
      const detail = await adminContext.request.get(
        `${apiUrl}/api/v1/rag/documents/${documentId}`,
        { headers: { Authorization: `Bearer ${token}` } },
      )
      const body = await detail.json()
      check(
        'viewing a document does not change its approval state',
        Boolean(beforeBody.verification_status)
          && body.verification_status === beforeBody.verification_status,
        `${beforeBody.verification_status} -> ${body.verification_status}`,
      )
      await screenshot(page, 'document-detail.png')
    }

    // Evidence answer page: no eligible evidence exists, so it must be honest.
    await page.goto(`${baseUrl}/admin/evidence`)
    await page.getByRole('heading', { name: 'Evidence answers' }).waitFor()
    check('question input is labelled', await page.getByLabel('Question').isVisible())
    await page.getByLabel('Question').fill(
      'What storage conditions are documented for this medicine?',
    )
    await page.getByRole('button', { name: 'Get evidence-grounded answer' }).click()
    let answerLoaded = false
    try {
      await page.getByRole('heading', { name: 'Answer', exact: true })
        .waitFor({ timeout: 30000 })
      answerLoaded = true
    } catch {
      answerLoaded = false
    }
    const badges = await page.locator('.badge').allTextContents()
    const knownState = badges.find((text) => [
      'Answered', 'Partially answered', 'Insufficient evidence',
      'Conflicting evidence', 'Generation unavailable', 'Generation failed',
      'Outside this system’s scope',
    ].includes(text.trim()))
    check(
      'evidence answer page reports a real result state',
      answerLoaded && Boolean(knownState),
      knownState || badges.join('|'),
    )
    await screenshot(page, 'evidence-answer.png')

    // Evaluation dashboard, run and report.
    await page.goto(`${baseUrl}/admin/rag-evaluation`)
    await page.getByRole('heading', { name: 'RAG evaluation' }).waitFor()
    await page.getByLabel('Reason').fill('E2E browser verification')
    await page.getByRole('button', { name: 'Run offline evaluation' }).click()
    await page.getByText('Evaluation completed').waitFor()
    let passBadge = false
    try {
      await page.locator('.badge').filter({ hasText: 'PASS' })
        .first().waitFor({ timeout: 15000 })
      passBadge = true
    } catch {
      passBadge = false
    }
    check('evaluation runs from the dashboard', passBadge)
    check(
      'evaluation shows real gates',
      await page.getByText('invalid_citation_acceptance').isVisible(),
    )
    await screenshot(page, 'rag-evaluation.png')

    // Expired token clears the session.
    await page.evaluate(
      () => sessionStorage.setItem('medfinder_admin_expiry', '1'),
    )
    await page.goto(`${baseUrl}/admin`)
    check(
      'expired token redirects to sign in',
      await page.getByRole('heading', { name: 'Sign in' }).isVisible(),
    )
    await adminContext.close()

    // ------------------------------------------------------ role rules
    for (const role of ['reviewer', 'read_only']) {
      const { context, page: rolePage } = await newPage(browser)
      await login(rolePage, credentials[role].email, credentials[role].password)
      await rolePage.getByRole('heading', { name: 'Dashboard' }).waitFor()
      const reviewerNav = await rolePage.getByRole('link', { name: 'Reviewers' })
        .count()
      check(`${role} does not see the admin-only reviewers nav`, reviewerNav === 0)
      await rolePage.goto(`${baseUrl}/admin/rag-evaluation`)
      await rolePage.getByRole('heading', { name: 'RAG evaluation' }).waitFor()
      const runButtons = await rolePage.getByRole(
        'button', { name: 'Run offline evaluation' },
      ).count()
      check(`${role} cannot run evaluations`, runButtons === 0)
      await context.close()
    }

    // ---------------------------------------------- responsive layouts
    const { context: responsiveContext, page: responsivePage } =
      await newPage(browser)
    await login(
      responsivePage, credentials.admin.email, credentials.admin.password,
    )
    await responsivePage.getByRole('heading', { name: 'Dashboard' }).waitFor()
    for (const viewport of [
      { width: 1920, height: 1080 },
      { width: 1366, height: 768 },
      { width: 768, height: 1024 },
      { width: 390, height: 844 },
      { width: 360, height: 800 },
    ]) {
      await responsivePage.setViewportSize(viewport)
      for (const [route, label] of [
        ['/admin/evidence', 'evidence'],
        ['/admin/rag-evaluation', 'evaluation'],
        ['/admin/documents', 'documents'],
      ]) {
        await responsivePage.goto(`${baseUrl}${route}`)
        await responsivePage.waitForLoadState('networkidle')
        const metrics = await responsivePage.evaluate(() => ({
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
        }))
        const noOverflow = metrics.scrollWidth <= metrics.innerWidth + 1
        check(
          `${label} has no horizontal overflow at ${viewport.width}x${viewport.height}`,
          noOverflow,
          `scrollWidth=${metrics.scrollWidth} innerWidth=${metrics.innerWidth}`,
        )
        results.viewports.push({ route, ...viewport, ...metrics, noOverflow })
      }
      await responsivePage.goto(`${baseUrl}/admin/evidence`)
      await responsivePage.waitForLoadState('networkidle')
      await screenshot(
        responsivePage, `evidence-${viewport.width}x${viewport.height}.png`,
      )
    }
    await responsiveContext.close()
  } finally {
    await browser.close()
  }

  mkdirSync(evidenceDir, { recursive: true })
  const failed = results.checks.filter((item) => !item.passed)
  results.summary = {
    checks: results.checks.length,
    passed: results.checks.length - failed.length,
    failed: failed.length,
    consoleErrors: results.consoleErrors.length,
    pageErrors: results.pageErrors.length,
    failedRequests: results.failedRequests.length,
  }
  writeFileSync(
    resolve(evidenceDir, 'rag-admin-e2e-report.json'),
    JSON.stringify(results, null, 2),
  )
  console.log(JSON.stringify(results.summary))
  console.log(`report: ${resolve(evidenceDir, 'rag-admin-e2e-report.json')}`)
  if (failed.length || results.pageErrors.length) process.exitCode = 1
}

main().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
