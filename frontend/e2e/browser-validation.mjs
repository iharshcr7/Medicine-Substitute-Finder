/**
 * Browser validation for the Medicine Finder frontend.
 *
 * Requires the backend and a frontend server to be running:
 *   backend:  uvicorn app.main:app --host 127.0.0.1 --port 8000
 *   frontend: npx vite preview --host 127.0.0.1 --port 5173
 *
 * Uses Playwright with the installed Microsoft Edge (channel "msedge"),
 * so no browser download is needed.
 *
 *   node e2e/browser-validation.mjs
 *
 * Writes screenshots and a JSON report under documentation/evidence/.
 */
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { chromium } from 'playwright'

const here = dirname(fileURLToPath(import.meta.url))
const evidenceDir = resolve(here, '../../documentation/evidence')
const screenshotsDir = resolve(evidenceDir, 'screenshots')
const baseUrl = process.env.E2E_BASE_URL || 'http://127.0.0.1:5173'

const results = {
  tooling: 'Playwright 1.x driving installed Microsoft Edge (channel msedge, headless)',
  baseUrl,
  generatedAt: new Date().toISOString(),
  checks: [],
  consoleErrors: [],
  pageErrors: [],
  failedRequests: [],
  apiRequests: [],
  viewports: [],
  accessibility: {},
  performance: {},
}

function check(name, passed, detail = '') {
  results.checks.push({ name, passed: Boolean(passed), detail: String(detail) })
  console.log(`${passed ? 'PASS' : 'FAIL'} ${name}${detail ? ` | ${detail}` : ''}`)
}

function apiDuplicateWithinOneSecond() {
  const byKey = new Map()
  for (const entry of results.apiRequests) {
    const key = `${entry.navigation}|${entry.url}`
    const previous = byKey.get(key)
    if (previous !== undefined && entry.time - previous < 1000) return entry.url
    byKey.set(key, entry.time)
  }
  return null
}

async function waitForCards(page) {
  await page.waitForSelector('.medicine-card', { timeout: 20000 })
}

/** Wait until the rendered cards actually reflect the latest request. */
async function waitForCardsMatching(page, predicate, argument = null) {
  await page.waitForFunction(
    ([source, value]) => {
      const cards = [...document.querySelectorAll('.medicine-card')]
      if (cards.length === 0) return false
      const texts = cards.map((card) => card.textContent.toLowerCase())
      const test = new Function('texts', 'value', `return (${source})(texts, value)`)
      return test(texts, value)
    },
    [`(${predicate.toString()})`, argument],
    { timeout: 20000 },
  )
}

async function submitSearch(page, value) {
  await page.locator('#medicine-search').fill(value)
  await Promise.all([
    page.waitForResponse(
      (response) => response.url().includes('/api/v1/medicines/search')
        && response.status() === 200,
    ),
    page.getByRole('button', { name: 'Search', exact: true }).click(),
  ])
}

async function main() {
  mkdirSync(screenshotsDir, { recursive: true })
  const browser = await chromium.launch({ channel: 'msedge', headless: true })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
  })
  const page = await context.newPage()

  let navigationId = 0
  let expecting404 = false
  async function navigate(target) {
    navigationId += 1
    await page.goto(target, { waitUntil: 'load' })
  }

  page.on('console', (message) => {
    if (message.type() === 'error') {
      results.consoleErrors.push({ text: message.text(), expected: expecting404 })
    }
  })
  page.on('pageerror', (error) => results.pageErrors.push(error.message))
  page.on('requestfailed', (request) => {
    results.failedRequests.push({
      url: request.url(),
      reason: request.failure()?.errorText ?? 'unknown',
    })
  })
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/')) {
      results.apiRequests.push({
        url: request.url(), time: Date.now(), navigation: navigationId,
      })
    }
  })

  // ---------------------------------------------------------------- workflow
  const started = Date.now()
  await navigate(`${baseUrl}/`)
  await waitForCards(page)
  results.performance.initialLoadMs = Date.now() - started
  check('homepage loads and renders results', true)

  await page.screenshot({ path: resolve(screenshotsDir, '01-home-1440.png') })

  // Brand search.
  await submitSearch(page, 'Augmentin')
  await waitForCardsMatching(page, (texts) => texts.every((text) => text.includes('augmentin')))
  const augmentinTitles = await page.locator('.medicine-card h3').allInnerTexts()
  check('brand search returns Augmentin products',
    augmentinTitles.length > 0
      && augmentinTitles.every((title) => title.toLowerCase().includes('augmentin')),
    `${augmentinTitles.length} results`)
  await page.screenshot({ path: resolve(screenshotsDir, '02-search-augmentin-1440.png') })

  // Generic ingredient search.
  const genericStarted = Date.now()
  await submitSearch(page, 'Azithromycin')
  await waitForCardsMatching(page, (texts) => texts.some((text) => text.includes('azithromycin')))
  results.performance.searchRenderMs = Date.now() - genericStarted
  check('generic/ingredient search returns results',
    (await page.locator('.medicine-card').count()) > 0)

  // Manufacturer filter.
  await page.locator('#medicine-search').fill('')
  await page.locator('#filter-manufacturer').fill('Cipla Ltd')
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/v1/medicines/search')
      && r.url().includes('manufacturer=')),
    page.getByRole('button', { name: 'Search', exact: true }).click(),
  ])
  await waitForCardsMatching(page, (texts) => texts.every((text) => text.includes('cipla')))
  const manufacturerCount = await page.locator('.medicine-card').count()
  check('manufacturer filter applies', manufacturerCount > 0, `${manufacturerCount} results`)

  // Dosage-form filter.
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/v1/medicines/search')
      && r.url().includes('dosage_form=syrup')),
    page.selectOption('#filter-dosage', 'syrup'),
  ])
  await waitForCardsMatching(page, (texts) => texts.every((text) => text.includes('syrup')))
  const dosageCount = await page.locator('.medicine-card').count()
  check('dosage-form filter applies', dosageCount > 0, `${dosageCount} results`)

  // Pagination on an unfiltered query.
  await page.locator('#filter-manufacturer').fill('')
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/v1/medicines/search')
      && r.url().includes('page=2')),
    page.getByRole('button', { name: /Next/ }).click(),
  ])
  check('pagination loads page 2', page.url().includes('page=2'), page.url())

  // Details page, from a fresh search so no filter carries over.
  await navigate(`${baseUrl}/`)
  await waitForCards(page)
  await submitSearch(page, 'Augmentin 625 Duo Tablet')
  await waitForCardsMatching(page,
    (texts) => texts.some((text) => text.includes('augmentin 625 duo tablet')))
  const detailStarted = Date.now()
  await page.locator('.medicine-card', { hasText: 'Augmentin 625 Duo Tablet' })
    .first().click()
  await page.waitForSelector('.detail-panel')
  results.performance.detailRenderMs = Date.now() - detailStarted
  check('medicine details open', /\/medicines\/\d+$/.test(page.url()), page.url())

  const ingredientNames = await page.locator('.ingredient-name').allInnerTexts()
  check('both combination ingredients appear',
    ingredientNames.includes('Amoxycillin') && ingredientNames.includes('Clavulanic Acid'),
    ingredientNames.join(', '))
  const pageText = await page.locator('.detail-panel').innerText()
  check('package MRP and pack size are shown',
    pageText.includes('223.42') && pageText.includes('10.0 strip'))
  check('price date basis is shown', pageText.includes('ingestion date'))
  await page.screenshot({ path: resolve(screenshotsDir, '03-medicine-detail-1440.png') })

  // Verified substitutes tab.
  await page.getByRole('tab', { name: 'Verified substitutes' }).click()
  await page.waitForSelector('.empty-substitutes')
  const substituteText = await page.locator('.empty-substitutes').innerText()
  check('empty substitute explanation is shown',
    substituteText.includes('No verified substitute found in the current catalogue.')
      && substituteText.includes('Release-type information is currently unavailable'))

  // Price comparison tab.
  const comparisonStarted = Date.now()
  await page.getByRole('tab', { name: 'Catalogue price comparison' }).click()
  await page.waitForSelector('.compare-table')
  results.performance.priceComparisonRenderMs = Date.now() - comparisonStarted
  const warningText = await page.locator('.warning-box').innerText()
  check('release-type warning is visible',
    warningText.includes('Release-type equivalence is not verified.'))
  const rows = page.locator('.compare-table tbody tr')
  const rowCount = await rows.count()
  check('composition-matched results render', rowCount > 0, `${rowCount} rows`)
  const priceCellsOk = await page.evaluate(() =>
    [...document.querySelectorAll('.compare-table tbody tr')].every((row) => {
      const priceCell = row.querySelector('td:nth-child(3)')
      return priceCell && priceCell.querySelector('.package-price-pack')
    }))
  check('every package price row includes its pack size', priceCellsOk)
  await page.screenshot({ path: resolve(screenshotsDir, '04-price-comparison-1440.png') })

  // Back to search preserves state.
  await page.getByRole('button', { name: 'Back to search' }).click()
  await page.waitForURL(/\/$|\/\?/)
  await page.waitForFunction(
    () => document.querySelector('#medicine-search')?.value === 'Augmentin 625 Duo Tablet',
  )
  check('back to search preserves the query',
    (await page.locator('#medicine-search').inputValue()) === 'Augmentin 625 Duo Tablet')

  // Invalid and nonexistent IDs.
  expecting404 = true
  await navigate(`${baseUrl}/medicines/999999`)
  await page.waitForSelector('.state-error')
  check('nonexistent medicine ID shows 404 state',
    (await page.locator('.state-error').innerText()).includes('Medicine 999999 not found'))
  expecting404 = false
  await navigate(`${baseUrl}/medicines/abc`)
  await page.waitForSelector('.state-error')
  check('invalid medicine ID is rejected',
    (await page.locator('.state-error').innerText()).includes('Invalid medicine ID'))
  await navigate(`${baseUrl}/not-a-page`)
  await page.waitForSelector('.state-card')
  check('unknown route shows not-found page',
    (await page.locator('.state-card').innerText()).includes('Page not found'))

  // ---------------------------------------------------------------- viewports
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1280, height: 720 },
    { width: 768, height: 1024 },
    { width: 390, height: 844 },
    { width: 360, height: 800 },
  ]) {
    await page.setViewportSize(viewport)
    await navigate(`${baseUrl}/`)
    await waitForCards(page)
    const metrics = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      minControlHeight: Math.min(...[...document.querySelectorAll('button, input, select')]
        .filter((element) => element.offsetParent !== null)
        .map((element) => element.getBoundingClientRect().height)),
    }))
    const noOverflow = metrics.scrollWidth <= metrics.clientWidth + 1
    results.viewports.push({ ...viewport, ...metrics, noOverflow })
    check(`no horizontal overflow at ${viewport.width}x${viewport.height}`, noOverflow,
      `${metrics.scrollWidth}/${metrics.clientWidth}`)
    check(`touch-friendly controls at ${viewport.width}x${viewport.height}`,
      metrics.minControlHeight >= 24, `min height ${metrics.minControlHeight.toFixed(1)}px`)
    if ([1440, 390, 360].includes(viewport.width)) {
      await page.screenshot({
        path: resolve(screenshotsDir, `05-home-${viewport.width}.png`),
        fullPage: false,
      })
    }
    if (viewport.width === 390) {
      await navigate(`${baseUrl}/medicines/2`)
      await page.waitForSelector('.detail-panel')
      await page.getByRole('tab', { name: 'Catalogue price comparison' }).click()
      await page.waitForSelector('.compare-table')
      const mobileMetrics = await page.evaluate(() => {
        const table = document.querySelector('.table-scroll')
        return {
          scrollWidth: document.documentElement.scrollWidth,
          clientWidth: document.documentElement.clientWidth,
          tableScrollable: table.scrollWidth > table.clientWidth,
          warningVisible: Boolean(document.querySelector('.warning-box')),
        }
      })
      check('mobile detail page does not overflow',
        mobileMetrics.scrollWidth <= mobileMetrics.clientWidth + 1,
        `${mobileMetrics.scrollWidth}/${mobileMetrics.clientWidth}`)
      check('comparison table scrolls inside its container',
        mobileMetrics.tableScrollable)
      check('warning visible on mobile', mobileMetrics.warningVisible)
      await page.screenshot({ path: resolve(screenshotsDir, '06-mobile-price-comparison-390.png') })
    }
  }

  // ---------------------------------------------------------------- accessibility
  await page.setViewportSize({ width: 1440, height: 900 })
  await navigate(`${baseUrl}/`)
  await waitForCards(page)
  results.accessibility.searchPage = await page.evaluate(() => {
    const controls = [...document.querySelectorAll('input, select, textarea')]
      .filter((element) => element.type !== 'hidden')
    const unlabeled = controls.filter((element) => {
      if (element.getAttribute('aria-label') || element.getAttribute('aria-labelledby')) return false
      if (element.id && document.querySelector(`label[for="${element.id}"]`)) return false
      return !element.closest('label')
    }).map((element) => element.id || element.outerHTML.slice(0, 80))
    const namelessButtons = [...document.querySelectorAll('button')]
      .filter((button) => !button.textContent.trim() && !button.getAttribute('aria-label'))
      .length
    return {
      h1Count: document.querySelectorAll('h1').length,
      unlabeled,
      namelessButtons,
      landmarks: document.querySelectorAll('header, main, footer, nav').length,
    }
  })
  const a11y = results.accessibility.searchPage
  check('form controls are labelled', a11y.unlabeled.length === 0, a11y.unlabeled.join(', '))
  check('buttons have accessible names', a11y.namelessButtons === 0)
  check('exactly one h1 on the search page', a11y.h1Count === 1, String(a11y.h1Count))
  check('page uses header/main/footer landmarks', a11y.landmarks >= 3)

  await page.keyboard.press('Tab')
  const focusInfo = await page.evaluate(() => {
    const element = document.activeElement
    const style = getComputedStyle(element)
    return {
      tag: element.tagName,
      outlineWidth: style.outlineWidth,
      outlineStyle: style.outlineStyle,
    }
  })
  check('keyboard focus shows a visible outline',
    focusInfo.outlineStyle !== 'none' && parseFloat(focusInfo.outlineWidth) > 0,
    JSON.stringify(focusInfo))

  const contrast = await page.evaluate(() => {
    function channels(color) {
      const [r, g, b] = color.match(/\d+(\.\d+)?/g).slice(0, 3).map(Number)
      return [r, g, b]
    }
    function luminance(color) {
      return channels(color).map((value) => value / 255).map((value) =>
        value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
      ).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0)
    }
    function ratio(foreground, background) {
      const [light, dark] = [luminance(foreground), luminance(background)].sort((a, b) => b - a)
      return (light + 0.05) / (dark + 0.05)
    }
    const root = getComputedStyle(document.documentElement)
    const body = getComputedStyle(document.body)
    const muted = document.querySelector('.page-intro p')
    return {
      body: ratio(body.color, root.backgroundColor),
      muted: muted ? ratio(getComputedStyle(muted).color, root.backgroundColor) : null,
    }
  })
  results.accessibility.contrast = contrast
  check('body text contrast >= 4.5', contrast.body >= 4.5, contrast.body.toFixed(2))
  check('muted text contrast >= 4.5', contrast.muted >= 4.5, (contrast.muted ?? 0).toFixed(2))

  await navigate(`${baseUrl}/medicines/2`)
  await page.waitForSelector('.detail-panel')
  await page.getByRole('tab', { name: 'Catalogue price comparison' }).click()
  await page.waitForSelector('.compare-table')
  const tableA11y = await page.evaluate(() => ({
    captionsOrHead: document.querySelectorAll('.compare-table th').length,
    tabsWithControls: [...document.querySelectorAll('[role="tab"]')]
      .every((tab) => tab.hasAttribute('aria-controls') && tab.hasAttribute('aria-selected')),
  }))
  check('comparison table has header cells', tableA11y.captionsOrHead > 0)
  check('tabs expose aria-controls and aria-selected', tableA11y.tabsWithControls)

  // ---------------------------------------------------------------- integrity
  const duplicate = apiDuplicateWithinOneSecond()
  check('no duplicate API request within one second', duplicate === null, duplicate ?? '')
  const unexpectedConsole = results.consoleErrors.filter((entry) => !entry.expected)
  check('no browser console errors', unexpectedConsole.length === 0,
    unexpectedConsole.map((entry) => entry.text).join(' | '))
  check('no uncaught page errors', results.pageErrors.length === 0,
    results.pageErrors.join(' | '))
  const relevantFailures = results.failedRequests.filter(
    (failure) => !failure.reason.includes('ERR_ABORTED'),
  )
  check('no failed network requests (aborted requests excluded)',
    relevantFailures.length === 0,
    relevantFailures.map((failure) => failure.url).join(' | '))

  await browser.close()
  writeFileSync(resolve(evidenceDir, 'browser-validation.json'),
    JSON.stringify(results, null, 2))

  const failed = results.checks.filter((entry) => !entry.passed)
  console.log(`\n${results.checks.length - failed.length}/${results.checks.length} checks passed`)
  console.log(`Evidence: ${resolve(evidenceDir, 'browser-validation.json')}`)
  if (failed.length > 0) process.exitCode = 1
}

main().catch((error) => {
  console.error('VALIDATION ERROR', error)
  process.exit(1)
})
