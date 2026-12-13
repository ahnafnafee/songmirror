// Accessibility themes: the grouped theme picker, the OS "more contrast"
// preference (prefers-contrast: more) with Match system contrast, Windows
// forced colors, dark-only Dimmed, and visible focus in each. The API is
// mocked; set A11Y_SHOTS=<dir> to also save screenshots.
const assert = require('node:assert/strict')
const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright')

const shots = process.env.A11Y_SHOTS
const account = (provider, name, state) => ({
  id: provider, provider, provider_name: name, name, label: name, auth_kind: 'token_paste', state, detail: state === 'connected' ? 'listener@example.com' : '',
  is_default: true, removable: false, show_in_accounts: true, preserves_order: true, transferable: true, fields: [],
})
const ACCOUNTS = [
  account('spotify', 'Spotify', 'connected'), account('tidal', 'TIDAL', 'connected'),
  account('apple', 'Apple Music', 'unconfigured'), account('jellyfin', 'Jellyfin', 'error'),
]
const NOW = Math.floor(Date.now() / 1000)
const RUNS = ['finished', 'issues', 'failed', 'paused', 'stopped'].map((status, i) => ({ id: i + 1, job: `Weekly mix ${i + 1}`, execute: true, started_at: NOW - i * 3600, status }))
const AUDIT = ['added', 'updated', 'removed', 'queued', 'disconnected'].map((action, i) => ({ id: i + 1, ts: NOW - i * 600, resource: 'playlist', action }))

function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}
function toHex(color) {
  const m = color.match(/\d+(\.\d+)?/g)
  if (color.startsWith('#')) return color.length === 4 ? '#' + [...color.slice(1)].map(c => c + c).join('') : color.slice(0, 7)
  return '#' + m.slice(0, 3).map(v => Math.round(Number(v)).toString(16).padStart(2, '0')).join('')
}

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
      if (url.pathname === '/api/sync-history') return send({ runs: RUNS, current: null, older: null, newer: null })
      if (url.pathname === '/api/audit-log') return send({ entries: AUDIT, older: null, newer: null })
      if (url.pathname.startsWith('/api/playlists') || ['/api/links', '/api/playlist-backups', '/api/transfers', '/api/syncs'].includes(url.pathname)) return send([])
      return send({})
    })
    await page.route('**/events*', route => route.fulfill({ contentType: 'text/event-stream', body: '' }))
    return { context, page }
  }

  const stored = page => page.evaluate(() => JSON.parse(localStorage.getItem('songmirror-appearance') || 'null'))
  const contrastAttr = page => page.evaluate(() => document.documentElement.dataset.contrast ?? null)
  const cssVar = (page, name) => page.evaluate(n => getComputedStyle(document.documentElement).getPropertyValue(n).trim(), name)
  async function textContrast(page) {
    const [text, bg] = await Promise.all([cssVar(page, '--color-text'), cssVar(page, '--color-bg')])
    return contrast(toHex(text), toHex(bg))
  }
  /** Tabs until a control has keyboard focus, then reports its ring. */
  async function focusRing(page) {
    await page.locator('body').click({ position: { x: 1, y: 1 } })
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press('Tab')
      const ring = await page.evaluate(() => {
        const el = document.activeElement
        if (!el || el === document.body || !el.matches(':focus-visible')) return null
        const style = getComputedStyle(el)
        return { tag: el.tagName, boxShadow: style.boxShadow, outlineStyle: style.outlineStyle, outlineWidth: style.outlineWidth }
      })
      if (ring && ring.tag === 'BUTTON') return ring
    }
    return null
  }
  async function shoot(page, name) {
    if (!shots) return
    fs.mkdirSync(shots, { recursive: true })
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(shots, `${name}.png`), fullPage: true })
  }

  try {
    // The OS asks for more contrast: the default theme switches to its high-contrast form.
    const more = await newPage({ contrast: 'more', colorScheme: 'light' })
    await more.context.addInitScript(() => {
      if (!localStorage.getItem('songmirror-appearance')) localStorage.setItem('songmirror-appearance', JSON.stringify({ mode: 'light' }))
    })
    await more.page.goto(base + '/settings?section=appearance')
    const radios = more.page.getByRole('radiogroup', { name: 'Theme', exact: true })
    await radios.waitFor()
    assert.equal(await contrastAttr(more.page), 'high')
    assert.ok(await textContrast(more.page) >= 7, 'body text reaches 7:1')
    assert.equal(await cssVar(more.page, '--focus-ring-width'), '4px')
    await more.page.getByText('Your device asks for more contrast', { exact: false }).waitFor()
    const ring = await focusRing(more.page)
    assert.ok(ring && /6px/.test(ring.boxShadow), `the focus ring is wider in high contrast (${ring && ring.boxShadow})`)

    // The cache lets the boot script pick the high-contrast form before React runs.
    const cache = await more.page.evaluate(() => JSON.parse(localStorage.getItem('songmirror-theme-vars')))
    assert.ok(cache['light-more'] && cache.high.includes('light-more'))
    await more.page.reload()
    assert.equal(await contrastAttr(more.page), 'high')

    // Turning Match system contrast off returns to the standard theme.
    const toggle = more.page.getByRole('switch', { name: /Match system contrast/ })
    await toggle.click()
    assert.equal(await contrastAttr(more.page), null)
    assert.equal((await stored(more.page)).matchContrast, false)
    assert.equal((await stored(more.page)).version, 2)
    assert.equal(await cssVar(more.page, '--focus-ring-width'), '')
    await toggle.click()
    assert.equal(await contrastAttr(more.page), 'high')

    // Groups: Themes and Accessibility, one radiogroup, arrows cross the groups.
    const accessibility = radios.getByRole('group', { name: 'Accessibility', exact: true })
    assert.deepEqual(await accessibility.getByRole('radio').evaluateAll(n => n.map(e => e.textContent.trim().split(/\s{0,}(Maximum|Protanopia|Tritanopia:|A softer)/)[0])),
      ['High contrast', 'Colorblind friendly', 'Tritanopia friendly', 'Dimmed'])
    await radios.getByRole('radio', { name: /^Ink/ }).click()
    await radios.getByRole('radio', { name: /^Ink/ }).press('ArrowRight')
    assert.equal(await radios.getByRole('radio', { name: /^High contrast/ }).getAttribute('aria-checked'), 'true')
    assert.ok(await radios.getByRole('radio', { name: /^High contrast/ }).evaluate(el => el === document.activeElement))
    await shoot(more.page, 'appearance-groups-light')
    await more.context.close()

    // Each accessibility theme on Dashboard and Activity, light and dark.
    const plain = await newPage()
    const { page } = plain
    for (const [id, label] of [['high-contrast', 'High contrast'], ['colorblind', 'Colorblind friendly'], ['tritanopia', 'Tritanopia friendly'], ['dimmed', 'Dimmed']]) {
      for (const mode of id === 'dimmed' ? ['dark', 'light'] : ['light', 'dark']) {
        await page.goto(base + '/settings?section=appearance')
        await page.getByRole('radio', { name: mode === 'light' ? 'Light' : 'Dark', exact: true }).click()
        await page.getByRole('radio', { name: new RegExp(`^${label}`) }).click()
        assert.equal((await stored(page)).themeId, id)
        const dark = await page.evaluate(() => document.documentElement.classList.contains('dark'))
        assert.equal(dark, id === 'dimmed' || mode === 'dark', `${id} ${mode} variant`)
        assert.equal(await contrastAttr(page), id === 'high-contrast' ? 'high' : null)
        assert.ok(await textContrast(page) >= (id === 'high-contrast' ? 7 : 4.5), `${id} ${mode} text contrast`)
        if (id === 'dimmed' && mode === 'light') continue // same as dark: Dimmed is dark-only
        await page.goto(base + '/')
        await page.getByText('LIVE FEED').waitFor()
        await shoot(page, `${id}-${mode}-dashboard`)
        await page.goto(base + '/activity')
        await page.getByText('Weekly mix 1').waitFor()
        await shoot(page, `${id}-${mode}-activity`)
      }
    }
    await page.goto(base + '/settings?section=appearance')
    await page.getByRole('radio', { name: 'Dark', exact: true }).click()
    await page.getByRole('radio', { name: /^Putty/ }).click()
    await shoot(page, 'appearance-groups-dark')
    await plain.context.close()

    // Windows High Contrast: system colors take over, focus and selection stay visible.
    const forced = await newPage({ forcedColors: 'active' })
    await forced.page.goto(base + '/settings?section=appearance')
    await forced.page.getByRole('radiogroup', { name: 'Theme', exact: true }).waitFor()
    assert.ok(await forced.page.evaluate(() => matchMedia('(forced-colors: active)').matches))
    const forcedRing = await focusRing(forced.page)
    assert.ok(forcedRing && forcedRing.outlineStyle === 'solid' && forcedRing.outlineWidth === '3px', `focus outline in forced colors (${JSON.stringify(forcedRing)})`)
    const selected = await forced.page.getByRole('radio', { name: /^Putty/ }).evaluate(el => {
      const style = getComputedStyle(el)
      return { style: style.outlineStyle, width: style.outlineWidth }
    })
    assert.deepEqual(selected, { style: 'solid', width: '2px' }, 'the selected theme is outlined')
    const sw = await forced.page.locator('.swatch').first().evaluate(el => getComputedStyle(el).forcedColorAdjust)
    assert.equal(sw, 'none', 'theme swatches keep their colors')
    const track = await forced.page.getByRole('switch', { name: /Match system contrast/ }).locator('span[aria-hidden="true"]').first()
      .evaluate(el => getComputedStyle(el).borderTopStyle)
    assert.equal(track, 'solid', 'the switch track has a visible edge')
    if (shots) await forced.page.screenshot({ path: path.join(shots, 'forced-colors-appearance.png'), fullPage: true })
    await forced.context.close()

    assert.deepEqual(errors, [])
    console.log('a11y themes: OK')
  } finally {
    await browser.close()
    server.close()
  }
}

main().catch(error => {
  console.error(error)
  process.exit(1)
})
