// Focused regression: an editable playlist can be cleared in one step from the
// playlist inspector. The confirmation names the track count and takes focus,
// cancelling sends nothing, confirming sends one request with the confirmed
// track ids, Undo restores the tracks in order from a server-side token, a
// failed clear rereads the playlist, a 5,000-track clear keeps the page
// responsive, and the playlist stays. Every API response is local; no music
// service is contacted.
const assert = require('node:assert/strict')
const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright')

const CAPABILITIES = { library_read: true, library_write: true, public_playlist_read: true, favorites_write: true }
const ACCOUNTS = [
  { id: 'tidal', provider: 'tidal', provider_name: 'TIDAL', label: '', name: 'TIDAL', state: 'connected', fields: [],
    transferable: true, preserves_order: true, public_playlists: true, editable_details: [], capabilities: CAPABILITIES },
  { id: 'spotify', provider: 'spotify', provider_name: 'Spotify', label: '', name: 'Spotify', state: 'connected', fields: [],
    transferable: true, preserves_order: true, public_playlists: false, editable_details: [], capabilities: CAPABILITIES },
]

function tracks(prefix, count, offset = 0) {
  return Array.from({ length: count }, (_, index) => ({
    position: offset + index, id: `${prefix}${offset + index}`, isrc: '', occurrence_id: `${prefix}-entry-${offset + index}`,
    name: `Song ${offset + index + 1}`, artist: 'Artist', album: 'Album', duration_ms: 200000, image: '', added_at: '', external_url: '',
  }))
}

async function main() {
  const dist = path.resolve(__dirname, '../dist')
  const server = http.createServer((req, res) => {
    const pathname = new URL(req.url, 'http://localhost').pathname
    const asset = path.resolve(dist, '.' + pathname)
    const file = asset.startsWith(dist + path.sep) && fs.existsSync(asset) && fs.statSync(asset).isFile()
      ? asset : path.join(dist, 'index.html')
    const mime = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.json': 'application/json', '.woff2': 'font/woff2' }
    res.setHeader('Content-Type', mime[path.extname(file)] || 'application/octet-stream')
    fs.createReadStream(file).pipe(res)
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${server.address().port}`
  const browser = await chromium.launch({ headless: true })
  const errors = []
  const deletes = []
  const reads = []
  const restores = []
  const cleared = {}
  let failNextRead = null
  const ids = key => contents[key].map(track => track.id)
  const focused = () => page.evaluate(() => document.activeElement?.textContent?.trim())
  let page
  const contents = {
    'tidal/p1': tracks('t', 45),
    'tidal/p2': tracks('r', 3),
    'tidal/p3': tracks('f', 4),
    'tidal/p4': tracks('a', 5000),
    'spotify/s1': tracks('s', 25),
  }
  const rows = {
    tidal: [
      { id: 'p1', name: 'Road Trip', description: '', count: 45, image: '', external_url: '', owned: true, public: false },
      { id: 'p2', name: 'Shared Mix', description: '', count: 3, image: '', external_url: '', owned: false, public: true },
      { id: 'p3', name: 'Late Night', description: '', count: 4, image: '', external_url: '', owned: true, public: false },
      { id: 'p4', name: 'Archive', description: '', count: 5000, image: '', external_url: '', owned: true, public: false },
    ],
    spotify: [{ id: 's1', name: 'Night Drive', description: '', count: 25, image: '', external_url: '', owned: true, public: null }],
  }
  let releaseSecondPage
  const secondPage = new Promise(resolve => { releaseSecondPage = resolve })
  try {
    page = await browser.newPage({ viewport: { width: 1280, height: 1000 } })
    page.on('pageerror', error => errors.push(`${error.message} @ ${page.url()}`))
    await page.route('**/api/**', async route => {
      const req = route.request()
      const url = new URL(req.url())
      const send = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
      if (url.pathname === '/api/accounts') return send(ACCOUNTS)
      if (url.pathname === '/api/playlists') {
        const provider = url.searchParams.get('provider')
        return send((rows[provider] ?? []).map(row => ({ ...row, count: contents[`${provider}/${row.id}`].length })))
      }
      const trackRoute = url.pathname.match(/^\/api\/playlists\/(tidal|spotify)\/([^/]+)\/tracks$/)
      if (trackRoute && req.method() === 'DELETE') {
        const key = `${trackRoute[1]}/${trackRoute[2]}`
        deletes.push([key, req.postDataJSON()])
        if (key === 'tidal/p3') {
          contents[key] = contents[key].slice(2)
          failNextRead = key
          return send({ detail: 'Removed 2 of 4 selected tracks. Refresh the playlist before retrying.' }, 502)
        }
        if (key === 'tidal/p4') {
          await new Promise(resolve => setTimeout(resolve, 1500))
          failNextRead = key
        }
        const removed = contents[key].length
        cleared[key] = contents[key]
        contents[key] = []
        return send({ ok: true, removed, undo: `tok-${key}` })
      }
      const restoreRoute = url.pathname.match(/^\/api\/playlists\/(tidal|spotify)\/([^/]+)\/tracks\/restore$/)
      if (restoreRoute && req.method() === 'POST') {
        const key = `${restoreRoute[1]}/${restoreRoute[2]}`
        restores.push([key, req.postDataJSON()])
        const requested = cleared[key].length
        contents[key] = key === 'tidal/p4' ? cleared[key].slice(2) : cleared[key]
        return send({ ok: true, restored: contents[key].length, requested })
      }
      const single = url.pathname.match(/^\/api\/playlists\/(tidal|spotify)\/([^/]+)$/)
      if (single) {
        const [provider, id] = [single[1], single[2]]
        reads.push(`${provider}/${id}`)
        if (failNextRead === `${provider}/${id}`) {
          failNextRead = null
          return send({ detail: 'TIDAL is not responding. Try again.' }, 502)
        }
        const row = rows[provider].find(candidate => candidate.id === id)
        const all = contents[`${provider}/${id}`]
        const detail = { ...row, provider, count: all.length, editable: row.owned }
        if (provider === 'spotify' && all.length > 20) {
          if (url.searchParams.get('cursor') === 'c2') {
            await secondPage
            return send({ ...detail, tracks: all.slice(20), next_cursor: null, complete: true })
          }
          return send({ ...detail, tracks: all.slice(0, 20), next_cursor: 'c2', complete: false })
        }
        return send({ ...detail, tracks: all, next_cursor: null, complete: true })
      }
      if (url.pathname === '/api/sync/status') return send({ running: false, jobs: [], last: null })
      if (['/api/links', '/api/syncs', '/api/transfers'].includes(url.pathname)) return send([])
      return send({})
    })
    await page.route('**/events*', route => route.fulfill({ contentType: 'text/event-stream', body: '' }))

    await page.goto(base + '/playlists', { waitUntil: 'networkidle' })
    await page.getByRole('button', { name: 'Open Road Trip inside SongMirror' }).first().click()
    const dialog = page.getByRole('dialog')
    const clear = dialog.getByRole('button', { name: 'Clear playlist', exact: true })
    await clear.click()
    const confirm = dialog.getByRole('alertdialog', { name: 'Clear playlist' })
    await confirm.getByText('Remove all 45 tracks from this playlist on TIDAL? The playlist itself stays.').waitFor()
    assert.equal(await focused(), 'Keep tracks', 'Opening the confirmation focuses Keep tracks')
    await confirm.getByRole('button', { name: 'Keep tracks', exact: true }).click()
    await confirm.waitFor({ state: 'detached' })
    assert.equal(await focused(), 'Clear playlist', 'Cancelling returns focus to Clear playlist')
    assert.deepEqual(deletes, [], 'Cancelling sends nothing')
    console.log('PASS: the confirmation names the track count, moves focus, and cancelling sends nothing')

    await clear.click()
    const shots = path.join(__dirname, 'screenshots')
    fs.mkdirSync(shots, { recursive: true })
    await page.screenshot({ path: path.join(shots, 'playlist-clear-confirm.png'), animations: 'disabled' })
    const confirmedIds = ids('tidal/p1')
    await confirm.getByRole('button', { name: 'Remove 45 tracks', exact: true }).click()
    await dialog.getByText('This playlist is empty').waitFor()
    assert.deepEqual(deletes, [['tidal/p1', { all: true, expected_ids: confirmedIds }]], 'One request carries the confirmed tracks')
    await dialog.getByText('Road Trip', { exact: true }).first().waitFor()
    assert.equal(await focused(), 'Undo', 'A successful clear moves focus to Undo')
    await dialog.getByText('Removed 45 tracks from this playlist.').waitFor()
    assert.equal(await clear.count(), 0, 'An empty playlist offers no clear action')
    console.log('PASS: confirming clears every track in one request and keeps the playlist')

    const original = contents['tidal/p1'].length === 0 ? cleared['tidal/p1'] : null
    await dialog.getByRole('button', { name: 'Undo', exact: true }).click()
    await dialog.getByText('TIDAL · 45 tracks', { exact: false }).first().waitFor()
    assert.deepEqual(restores, [['tidal/p1', { undo: 'tok-tidal/p1' }]], 'Undo sends only the token from the clear')
    assert.deepEqual(contents['tidal/p1'], original, 'Undo restores the original tracks in their original order')
    assert.equal(await dialog.getByText('Removed 45 tracks from this playlist.').count(), 0, 'The undo banner closes after a restore')
    await page.waitForFunction(() => document.activeElement?.textContent?.trim() === 'Clear playlist')
    console.log('PASS: undo restores every track in order and returns focus to Clear playlist')

    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'detached' })
    await page.getByRole('button', { name: 'Open Shared Mix inside SongMirror' }).first().click()
    await dialog.getByText('This playlist is read-only on TIDAL.', { exact: false }).waitFor()
    assert.equal(await clear.count(), 0, 'A read-only playlist offers no clear action')
    console.log('PASS: a read-only playlist offers no clear action')

    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'detached' })
    await page.getByRole('button', { name: 'Open Late Night inside SongMirror' }).first().click()
    await clear.click()
    const readsBefore = reads.length
    await confirm.getByRole('button', { name: 'Remove 4 tracks', exact: true }).click()
    await dialog.getByText('Removed 2 of 4 selected tracks.', { exact: false }).waitFor()
    await confirm.waitFor({ state: 'detached' })
    await page.waitForFunction(() => document.activeElement?.textContent?.trim() === 'Refresh')
    assert.ok(reads.slice(readsBefore).includes('tidal/p3'), 'A failed clear rereads the playlist')
    assert.equal(await clear.isDisabled(), true, 'A stale view cannot be cleared until a reread succeeds')
    await dialog.getByRole('button', { name: 'Refresh', exact: true }).click()
    await dialog.getByText('TIDAL · 2 tracks', { exact: false }).first().waitFor()
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent.trim() === 'Clear playlist' && !b.disabled))
    await clear.click()
    await confirm.getByRole('button', { name: 'Remove 2 tracks', exact: true }).waitFor()
    await confirm.getByRole('button', { name: 'Keep tracks', exact: true }).click()
    assert.equal(await focused(), 'Clear playlist', 'Cancelling after a reread returns focus to Clear playlist')
    console.log('PASS: a failed clear rereads the playlist and blocks a retry until a reread succeeds')

    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'detached' })
    await page.getByRole('button', { name: 'Open Archive inside SongMirror' }).first().click()
    await clear.click()
    await confirm.getByText('Remove all 5,000 tracks from this playlist on TIDAL? The playlist itself stays.').waitFor()
    await page.evaluate(() => {
      window.__longTasks = []
      new PerformanceObserver(list => window.__longTasks.push(...list.getEntries().map(entry => entry.duration)))
        .observe({ type: 'longtask' })
    })
    const archiveIds = ids('tidal/p4')
    await confirm.getByRole('button', { name: 'Remove 5,000 tracks', exact: true }).click()
    await confirm.getByRole('button', { name: 'Removing…', exact: true }).waitFor()
    const started = Date.now()
    await page.evaluate(() => new Promise(requestAnimationFrame))
    assert.ok(Date.now() - started < 500, 'The page keeps painting while the clear runs')
    await dialog.getByText('Remove 5,000 tracks', { exact: false }).waitFor({ state: 'detached' })
    await page.waitForFunction(() => document.activeElement?.textContent?.trim() === 'Undo')
    assert.equal(await clear.isDisabled(), true, 'A failed reread after a clear keeps the old list from being cleared again')
    await dialog.getByRole('button', { name: 'Refresh', exact: true }).click()
    await dialog.getByText('This playlist is empty').waitFor()
    const longest = Math.max(0, ...await page.evaluate(() => window.__longTasks))
    assert.ok(longest < 500, `No main-thread task blocks for ${Math.round(longest)}ms while clearing`)
    assert.deepEqual(deletes.at(-1), ['tidal/p4', { all: true, expected_ids: archiveIds }], 'A large clear is still one request')
    console.log(`PASS: a 5,000-track clear stays responsive (longest task ${Math.round(longest)}ms)`)

    await dialog.getByRole('button', { name: 'Undo', exact: true }).click()
    await dialog.getByText('Restored 4,998 of 5,000 tracks. TIDAL refused the rest, such as duplicates or tracks it no longer offers.').waitFor()
    await dialog.getByText('TIDAL · 4,998 tracks', { exact: false }).first().waitFor()
    console.log('PASS: a partial undo says how many tracks came back')

    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'detached' })
    await page.getByRole('button', { name: 'Open Night Drive inside SongMirror' }).first().click()
    await dialog.getByText('Loaded 20 of 25 tracks', { exact: false }).waitFor()
    assert.equal(await clear.count(), 0, 'Clearing waits until every page is loaded')
    releaseSecondPage()
    await clear.waitFor()
    for (const width of [375, 1280]) {
      await page.setViewportSize({ width, height: 900 })
      await clear.click()
      await confirm.getByRole('button', { name: 'Remove 25 tracks', exact: true }).waitFor()
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `Confirmation must fit ${width}px`)
      if (width === 375) await page.screenshot({ path: path.join(shots, 'playlist-clear-mobile.png'), animations: 'disabled' })
      await confirm.getByRole('button', { name: 'Keep tracks', exact: true }).click()
    }
    assert.equal(deletes.length, 3, 'Opening the confirmation on mobile sends nothing')
    assert.equal(restores.length, 2, 'Each undo sends one request')
    console.log('PASS: clearing waits for every page and fits mobile and desktop widths')
    assert.deepEqual(errors, [], 'Browser runtime errors')
  } finally {
    await browser.close()
    await new Promise(resolve => server.close(resolve))
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
