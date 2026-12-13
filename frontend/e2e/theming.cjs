// Appearance settings: color mode, accent presets and custom accents with
// contrast adjustment, custom theme create/rename/export/delete/import,
// pre-React theme replay on reload, System mode, and legacy migration.
// The API is mocked; set THEMING_SHOTS=<dir> to also save screenshots.
const assert = require('node:assert/strict')
const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright')

const shots = process.env.THEMING_SHOTS
const account = (provider, name, state) => ({
  id: provider, provider, provider_name: name, name, label: name, auth_kind: 'token_paste', state, detail: state === 'connected' ? 'listener@example.com' : '',
  is_default: true, removable: false, show_in_accounts: true, preserves_order: true, transferable: true, fields: [],
})
const ACCOUNTS = [
  account('spotify', 'Spotify', 'connected'), account('tidal', 'TIDAL', 'connected'),
  account('apple', 'Apple Music', 'unconfigured'), account('jellyfin', 'Jellyfin', 'error'),
]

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
      if (url.pathname.startsWith('/api/playlists') || ['/api/links', '/api/playlist-backups', '/api/transfers', '/api/syncs'].includes(url.pathname)) return send([])
      return send({})
    })
    await page.route('**/events*', route => route.fulfill({ contentType: 'text/event-stream', body: '' }))
    return { context, page }
  }

  const rootVar = (page, name) => page.evaluate(n => getComputedStyle(document.documentElement).getPropertyValue(n).trim(), name)
  const isDark = page => page.evaluate(() => document.documentElement.classList.contains('dark'))
  const stored = page => page.evaluate(() => JSON.parse(localStorage.getItem('songmirror-appearance') || 'null'))

  async function shoot(page, name) {
    if (!shots) return
    fs.mkdirSync(shots, { recursive: true })
    await page.waitForTimeout(400) // let color transitions finish
    await page.screenshot({ path: path.join(shots, `${name}.png`), fullPage: true })
  }

  try {
    const { context, page } = await newPage()
    await page.goto(base + '/settings?section=appearance')
    const modes = page.getByRole('radiogroup', { name: 'Color mode', exact: true })
    await modes.waitFor()
    assert.equal(await isDark(page), true, 'dark stays the first-visit default')
    assert.match(await page.evaluate(() => getComputedStyle(document.body).fontFamily), /^"Google Sans Flex Variable"/)
    await page.evaluate(() => document.fonts.ready)
    assert.ok(await page.evaluate(() => document.fonts.check('900 16px "Google Sans Flex Variable"')), 'Google Sans Flex is bundled and loads')

    // Mode, by click and by arrow keys.
    await modes.getByRole('radio', { name: 'Light', exact: true }).click()
    assert.equal(await isDark(page), false)
    assert.equal((await stored(page)).mode, 'light')
    await modes.getByRole('radio', { name: 'Light', exact: true }).press('ArrowRight')
    assert.equal(await isDark(page), true)
    assert.equal(await modes.getByRole('radio', { name: 'Dark', exact: true }).evaluate(el => el === document.activeElement), true)
    await page.keyboard.press('ArrowLeft')
    assert.equal(await isDark(page), false)
    await shoot(page, 'appearance-putty-light')

    // The quick toggle in the shell cycles Light -> Dark -> System.
    const quick = page.getByTestId('theme-quick-toggle').first()
    assert.match(await quick.getAttribute('aria-label'), /Color mode: Light\. Switch to Dark\./)
    await quick.click()
    assert.equal(await isDark(page), true)
    await shoot(page, 'appearance-putty-dark')
    await modes.getByRole('radio', { name: 'Light', exact: true }).click()

    // Preset accent.
    const accents = page.getByRole('radiogroup', { name: 'Accent color', exact: true })
    await accents.getByRole('radio', { name: 'Blue', exact: true }).click()
    assert.equal(await rootVar(page, '--color-accent'), '#1f5fbf')
    assert.equal(await rootVar(page, '--color-on-accent'), '#ffffff')

    // A pale custom accent is darkened for light mode, with a visible note.
    await page.getByLabel('Custom accent', { exact: true }).fill('#ffe08a')
    await page.getByRole('button', { name: 'Apply', exact: true }).click()
    const note = page.getByText(/#ffe08a was adjusted to #[0-9a-f]{6} so text stays readable\./).first()
    await note.waitFor()
    assert.equal(await note.evaluate(el => el.closest('[aria-live]') !== null), true, 'contrast notes are announced')
    const adjusted = await rootVar(page, '--color-accent')
    assert.notEqual(adjusted, '#ffe08a')
    assert.ok(contrast(adjusted, toHex(await rootVar(page, '--color-bg'))) >= 4.5, 'adjusted accent reads on the page background')
    assert.ok(contrast(adjusted, await rootVar(page, '--color-on-accent')) >= 4.5, 'label on the accent stays readable')
    await accents.getByRole('radio', { name: 'Theme default', exact: true }).click()
    assert.equal(await page.evaluate(() => document.documentElement.style.getPropertyValue('--color-accent')), '', 'default theme sets no overrides')

    // Built-in theme, then a custom copy of it.
    const themes = page.getByRole('radiogroup', { name: 'Theme', exact: true })
    await themes.getByRole('radio', { name: 'Slate', exact: true }).click()
    assert.equal(await rootVar(page, '--color-bg'), '#e9edf1')
    await shoot(page, 'appearance-slate-light')
    await page.getByRole('button', { name: 'Customize a copy', exact: true }).click()
    const editor = page.getByRole('region', { name: 'Edit theme', exact: true })
    await editor.waitFor()
    const nameField = editor.getByLabel('Theme name', { exact: true })
    assert.equal(await nameField.inputValue(), 'Slate copy')
    await nameField.fill('Night Shift')
    await themes.getByRole('radio', { name: /Night Shift/ }).waitFor()
    assert.equal(await themes.getByRole('radio', { name: /Night Shift/ }).getAttribute('aria-checked'), 'true')
    const background = editor.getByLabel('Background', { exact: true })
    await background.fill('rgb(224 240 232)')
    await background.press('Enter')
    assert.equal(await rootVar(page, '--color-bg'), '#e0f0e8', 'edits apply live')
    await editor.getByLabel('Text', { exact: true }).fill('#c0c0c0')
    await editor.getByLabel('Text', { exact: true }).press('Enter')
    await editor.getByText(/#c0c0c0 was adjusted to/).waitFor()
    assert.ok(contrast(await rootVar(page, '--color-text'), '#e0f0e8') >= 4.5)
    await editor.getByLabel('Text', { exact: true }).fill('not a color')
    await editor.getByLabel('Text', { exact: true }).press('Enter')
    await editor.getByText(/Enter a hex, rgb\(\) or oklch\(\) color\./).waitFor()
    await editor.getByLabel('Text', { exact: true }).fill('#121820')
    await editor.getByLabel('Text', { exact: true }).press('Enter')
    await shoot(page, 'appearance-editor-light')
    await editor.getByRole('button', { name: 'Done', exact: true }).click()

    // Export, delete, import.
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Export', exact: true }).click()])
    const exportPath = path.join(fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'theme-')), download.suggestedFilename())
    await download.saveAs(exportPath)
    assert.equal(download.suggestedFilename(), 'songmirror-theme-night-shift.json')
    const exported = JSON.parse(fs.readFileSync(exportPath, 'utf8'))
    assert.equal(exported.name, 'Night Shift')
    assert.equal(exported.light.bg, '#e0f0e8')

    await page.getByRole('button', { name: 'Delete', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: 'Delete theme?', exact: true })
    await dialog.getByRole('button', { name: 'Delete', exact: true }).click()
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(await themes.getByRole('radio', { name: /Night Shift/ }).count(), 0)
    assert.equal(await themes.getByRole('radio', { name: 'Putty', exact: true }).getAttribute('aria-checked'), 'true')

    const importInput = page.getByTestId('theme-import-input')
    await importInput.setInputFiles({ name: 'evil.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({ ...exported, light: { ...exported.light, bg: 'red;}body{display:none' } })) })
    await page.getByText('Every color must be a hex, rgb() or oklch() value.', { exact: true }).waitFor()
    await importInput.setInputFiles(exportPath)
    await page.getByText('Imported “Night Shift”.', { exact: true }).waitFor()
    assert.equal(await themes.getByRole('radio', { name: /Night Shift/ }).getAttribute('aria-checked'), 'true')
    assert.equal(await rootVar(page, '--color-bg'), '#e0f0e8')

    // Reload with the app bundle blocked: public/theme.js alone must apply the
    // theme, so there is no flash before React mounts.
    await page.route('**/assets/*.js', route => route.abort())
    await page.reload()
    await page.waitForLoadState('load')
    assert.equal(await page.locator('#root').evaluate(el => el.childElementCount), 0, 'React did not run')
    assert.equal(await isDark(page), false)
    assert.equal(await rootVar(page, '--color-bg'), '#e0f0e8')
    assert.equal(toHex(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)), '#e0f0e8')
    await page.unroute('**/assets/*.js')

    // Dark mode replays the dark variant before React as well.
    await page.reload()
    await modes.getByRole('radio', { name: 'Dark', exact: true }).click()
    const darkBg = exported.dark.bg
    await page.route('**/assets/*.js', route => route.abort())
    await page.reload()
    await page.waitForLoadState('load')
    assert.equal(await isDark(page), true)
    assert.equal(await rootVar(page, '--color-bg'), darkBg)
    await page.unroute('**/assets/*.js')
    await page.reload()
    await themes.getByRole('radio', { name: /Night Shift/ }).waitFor()
    assert.equal(await themes.getByRole('radio', { name: /Night Shift/ }).getAttribute('aria-checked'), 'true', 'the choice persists')

    // System follows prefers-color-scheme live.
    await page.emulateMedia({ colorScheme: 'light' })
    await modes.getByRole('radio', { name: 'System', exact: true }).click()
    assert.equal(await isDark(page), false)
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.waitForFunction(() => document.documentElement.classList.contains('dark'))
    assert.equal(await rootVar(page, '--color-bg'), darkBg)
    await page.emulateMedia({ colorScheme: 'light' })
    await page.waitForFunction(() => !document.documentElement.classList.contains('dark'))

    // Screenshots of key pages in two themes and both modes.
    if (shots) {
      for (const [theme, label] of [['Putty', 'putty'], ['Slate', 'slate']]) {
        await page.goto(base + '/settings?section=appearance')
        await themes.getByRole('radio', { name: theme, exact: true }).click()
        for (const mode of ['Light', 'Dark']) {
          await page.goto(base + '/settings?section=appearance')
          await modes.getByRole('radio', { name: mode, exact: true }).click()
          for (const [route, page_] of [['/', 'dashboard'], ['/accounts', 'accounts']]) {
            await page.goto(base + route)
            await page.waitForLoadState('networkidle')
            await shoot(page, `${page_}-${label}-${mode.toLowerCase()}`)
          }
        }
      }
    }
    await context.close()

    // Existing users keep their old light/dark choice.
    const legacy = await newPage()
    await legacy.context.addInitScript(() => {
      if (!localStorage.getItem('songmirror-appearance')) localStorage.setItem('songmirror-theme', 'light')
    })
    await legacy.page.goto(base + '/settings?section=appearance')
    await legacy.page.getByRole('radiogroup', { name: 'Color mode', exact: true }).waitFor()
    assert.equal(await isDark(legacy.page), false)
    assert.equal(await legacy.page.getByRole('radio', { name: 'Light', exact: true }).getAttribute('aria-checked'), 'true')
    await legacy.context.close()

    // 375px Arabic: no sideways overflow on the Appearance screen.
    const rtl = await newPage({ viewport: { width: 375, height: 900 } })
    await rtl.context.addInitScript(() => localStorage.setItem('songmirror.language', 'ar'))
    await rtl.page.goto(base + '/settings?section=appearance')
    await rtl.page.locator('html[dir="rtl"]').waitFor()
    await rtl.page.getByRole('radiogroup').first().waitFor()
    assert.ok(await rtl.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'no horizontal overflow at 375px in RTL')
    await shoot(rtl.page, 'appearance-arabic-375')
    await rtl.context.close()

    assert.deepEqual(errors, [])
    console.log('theming: OK')
  } finally {
    await browser.close()
    server.close()
  }
}

main().catch(error => {
  console.error(error)
  process.exit(1)
})
