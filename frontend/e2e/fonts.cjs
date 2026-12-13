// Appearance > Font: curated fallback when the Local Font Access API is
// missing, a stubbed API result, search and keyboard selection, typed family
// names with detection, uploading an OFL font from node_modules, persistence
// after reload, and reset. The API is mocked; set FONT_SHOTS=<dir> for screenshots.
const assert = require('node:assert/strict')
const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright')

const shots = process.env.FONT_SHOTS
const ACCOUNTS = []

async function main() {
  const dist = path.resolve(__dirname, '../dist')
  const server = http.createServer((req, res) => {
    const asset = path.resolve(dist, '.' + new URL(req.url, 'http://localhost').pathname)
    const file = asset.startsWith(dist + path.sep) && fs.existsSync(asset) && fs.statSync(asset).isFile()
      ? asset : path.join(dist, 'index.html')
    res.setHeader('Content-Type', { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2' }[path.extname(file)] || 'application/octet-stream')
    fs.createReadStream(file).pipe(res)
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${server.address().port}`
  const browser = await chromium.launch({ headless: true })
  const errors = []

  async function newPage(options = {}) {
    const context = await browser.newContext({ viewport: { width: 1280, height: 1000 }, acceptDownloads: true, ...options })
    const page = await context.newPage()
    page.setDefaultTimeout(10_000)
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/api/**', async route => {
      const url = new URL(route.request().url())
      const send = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) })
      if (url.pathname === '/api/accounts') return send(ACCOUNTS)
      if (url.pathname === '/api/sync/status') return send({ jobs: [], running: false })
      if (url.pathname === '/api/settings') return send({ DISPLAY_NAME: 'Maya' })
      if (url.pathname.startsWith('/api/playlists') || ['/api/links', '/api/playlist-backups', '/api/transfers', '/api/syncs'].includes(url.pathname)) return send([])
      return send({})
    })
    await page.route('**/events*', route => route.fulfill({ contentType: 'text/event-stream', body: '' }))
    return { context, page }
  }

  const stored = page => page.evaluate(() => JSON.parse(localStorage.getItem('songmirror-appearance') || 'null'))
  const inlineVar = (page, name) => page.evaluate(n => document.documentElement.style.getPropertyValue(n).trim(), name)
  async function shoot(target, name) {
    if (!shots) return
    fs.mkdirSync(shots, { recursive: true })
    await target.page().waitForTimeout?.(300)
    await target.screenshot({ path: path.join(shots, `${name}.png`) })
  }
  const fixture = require.resolve('@fontsource-variable/google-sans-code/files/google-sans-code-latin-wght-normal.woff2')

  try {
    // Without the Local Font Access API: the curated list, filtered to installed families.
    const { context, page } = await newPage()
    await context.addInitScript(() => { delete window.queryLocalFonts })
    await page.goto(base + '/settings?section=appearance')
    const search = page.getByRole('combobox', { name: 'Search interface fonts', exact: true })
    const list = page.getByRole('listbox', { name: 'Interface fonts', exact: true })
    await list.waitFor()
    await page.waitForFunction(() => document.querySelectorAll('[role="option"]').length > 2)
    assert.equal(await page.getByRole('button', { name: 'Show fonts installed on this device' }).count(), 0, 'no device button without the API')
    await page.getByText('Browsers only list installed fonts with your permission', { exact: false }).waitFor()
    const curated = await list.locator('[role="option"][data-pick^="family:"]').evaluateAll(nodes => nodes.map(n => n.dataset.pick.slice(7)))
    assert.ok(curated.length > 0, 'at least one common family is detected')
    const detectedOk = await page.evaluate(families => families.every(f => {
      const ctx = document.createElement('canvas').getContext('2d')
      const w = font => { ctx.font = font; return ctx.measureText('mmmmmmmmmmlli WwQq 0123456789').width }
      return ['monospace', 'sans-serif', 'serif'].some(g => w(`72px "${f}", ${g}`) !== w(`72px ${g}`))
    }), curated)
    assert.ok(detectedOk, 'every listed family is actually installed')
    // Each option previews itself in its own font.
    const optionFont = await list.locator('[role="option"][data-pick^="family:"]').first().locator('span').first().evaluate(n => n.style.fontFamily)
    assert.match(optionFont, /^"/)
    await shoot(page.locator('main'), 'picker-open-desktop')
    await shoot(page.getByTestId('font-preview'), 'preview-panel')

    // Search and keyboard selection.
    await search.fill('system')
    assert.equal(await list.getByRole('option').count(), 1)
    await search.fill('')
    await search.press('ArrowDown')
    const activeId = await search.getAttribute('aria-activedescendant')
    assert.equal(await page.locator(`[id="${activeId}"]`).getAttribute('data-pick'), 'system')
    await search.press('Enter')
    assert.equal((await stored(page)).fonts.ui, 'system')
    assert.equal(await inlineVar(page, '--font-sans'), 'var(--font-system)')
    assert.equal(await page.locator('[role="option"][aria-selected="true"]').getAttribute('data-pick'), 'system')

    // A typed family: live detection status, and CSS syntax is refused.
    const family = page.getByRole('textbox', { name: 'Font family name', exact: true })
    await family.fill('Arial"; color: red')
    assert.ok(await page.getByRole('button', { name: 'Use this font', exact: true }).isDisabled())
    await family.fill('Definitely Not A Font 42')
    await page.getByTestId('custom-font-status').getByText('Not found on this device', { exact: false }).waitFor()
    await page.getByRole('button', { name: 'Use this font', exact: true }).click()
    assert.equal((await stored(page)).fonts.ui, 'family:Definitely Not A Font 42')
    assert.equal(await inlineVar(page, '--font-sans'), '"Definitely Not A Font 42", var(--font-system)')
    assert.equal(await list.getByRole('option', { name: /Definitely Not A Font 42/ }).getAttribute('aria-selected'), 'true')

    // Upload: a bad file is refused, a real OFL font is stored, applied and persists.
    const input = page.getByTestId('font-upload-input')
    await input.setInputFiles({ name: 'fake.woff2', mimeType: 'font/woff2', buffer: Buffer.from('<html>not a font</html>') })
    await page.getByText('That file is not a valid font', { exact: false }).waitFor()
    await input.setInputFiles(fixture)
    await page.getByText('Uploaded “google-sans-code-latin-wght-normal”.').waitFor()
    const uploaded = (await stored(page)).fonts
    assert.equal(uploaded.uploads.length, 1)
    const id = uploaded.uploads[0].id
    assert.equal(uploaded.ui, `upload:${id}`)
    assert.ok(await page.evaluate(n => document.fonts.check(`16px "${n}"`), `SongMirror Upload ${id}`))
    await page.getByRole('button', { name: 'Rename google-sans-code-latin-wght-normal' }).click()
    await page.getByRole('textbox', { name: 'Font name', exact: true }).fill('My Code Face')
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    assert.equal((await stored(page)).fonts.uploads[0].name, 'My Code Face')
    await shoot(page.locator('main'), 'custom-upload-state')

    await page.reload()
    assert.equal(await inlineVar(page, '--font-sans'), `"SongMirror Upload ${id}", var(--font-system)`, 'boot script applies the family before the face loads')
    await page.waitForFunction(n => [...document.fonts].some(f => f.family.replace(/"/g, '') === n && f.status === 'loaded'), `SongMirror Upload ${id}`)
    assert.equal(await page.getByRole('option', { name: /My Code Face/ }).getAttribute('aria-selected'), 'true')

    // Monospace slot has its own list, and Recent remembers earlier picks.
    await page.getByRole('radio', { name: 'Monospace', exact: true }).click()
    await page.getByRole('listbox', { name: 'Monospace fonts', exact: true }).waitFor()
    await page.getByRole('radio', { name: 'Interface', exact: true }).click()
    await page.getByText('Recent', { exact: true }).first().waitFor()

    // Remove the upload, then reset.
    await page.getByRole('button', { name: 'Remove My Code Face' }).click()
    assert.equal((await stored(page)).fonts.uploads.length, 0)
    await page.getByRole('radio', { name: 'Interface', exact: true }).click()
    await search.fill('verdana')
    await search.fill('')
    await page.getByRole('option').filter({ hasText: 'System font' }).click()
    await page.getByRole('button', { name: 'Reset to default', exact: true }).last().click()
    assert.equal((await stored(page)).fonts.ui, '')
    assert.equal(await inlineVar(page, '--font-sans'), '')
    assert.match(await page.evaluate(() => getComputedStyle(document.body).fontFamily), /^"Google Sans Flex Variable"/)
    await context.close()

    // A stubbed Local Font Access result is grouped by family and de-duplicated.
    const stub = await newPage()
    await stub.context.addInitScript(() => {
      window.queryLocalFonts = async () => [
        { family: 'Zeta Sans', fullName: 'Zeta Sans Bold' }, { family: 'Zeta Sans', fullName: 'Zeta Sans' },
        { family: 'Alpha Grotesk', fullName: 'Alpha Grotesk' }, { family: 'Bad";x', fullName: 'Bad' },
      ]
    })
    await stub.page.goto(base + '/settings?section=appearance')
    await stub.page.getByRole('button', { name: 'Show fonts installed on this device' }).click()
    await stub.page.getByText('Found 2 font families on this device.').waitFor()
    const picks = await stub.page.locator('[role="option"][data-pick^="family:"]').evaluateAll(nodes => nodes.map(n => n.dataset.pick))
    assert.deepEqual(picks, ['family:Alpha Grotesk', 'family:Zeta Sans'])
    await stub.context.close()

    // 375 px, Arabic: the picker fits without sideways scrolling.
    const mobile = await newPage({ viewport: { width: 375, height: 900 } })
    await mobile.context.addInitScript(() => localStorage.setItem('songmirror.language', 'ar'))
    await mobile.page.goto(base + '/settings?section=appearance')
    await mobile.page.getByRole('listbox').first().waitFor()
    await mobile.page.waitForFunction(() => document.querySelectorAll('[role="option"]').length > 2)
    assert.ok(await mobile.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'no horizontal overflow at 375px')
    await mobile.page.getByRole('listbox').first().scrollIntoViewIfNeeded()
    if (shots) await mobile.page.screenshot({ path: path.join(shots, 'mobile-arabic-375.png') })
    await mobile.context.close()

    assert.deepEqual(errors, [])
    console.log('fonts: OK')
  } finally {
    await browser.close()
    server.close()
  }
}

main().catch(error => {
  console.error(error)
  process.exit(1)
})
