// Production-bundle regressions for history recovery and the creation workspace.
// Every API response is local; no music service or real playlist is contacted.
const assert = require('node:assert/strict')
const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright')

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
  const job = {
    id: 'review', status: 'ready', source_kind: 'text', destination_account: 'spotify',
    destination_name: 'Weekend playlist', destination_description: '', destination_mode: 'create',
    created_at: '2026-09-14T00:00:00Z', updated_at: '2026-09-14T00:00:00Z', total_tracks: 1,
    matched_tracks: 1, unmatched_tracks: 0, needs_review: 0, tracks_added: 0, tracks_skipped: 0, tracks_failed: 0,
  }
  const track = { import_id: job.id, position: 0, title: 'One More Time', artist: 'Daft Punk',
    parse_status: 'parsed', decision: 'auto', resolved_target_id: 'track-1', score: 0.99, write_status: 'pending' }

  async function makePage(state = {}) {
    const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1440, height: 1000 } })
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/api/**', async route => {
      const req = route.request()
      const url = new URL(req.url())
      const send = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
      if (url.pathname === '/api/accounts') {
        if (state.accountsReady) await state.accountsReady
        if (state.accountList === 'failed') return send({ detail: 'Account list unavailable' }, 503)
        if (state.accountList === 'empty') return send([])
        const account = { id: 'spotify', provider: 'spotify', provider_name: 'Spotify',
          label: 'Spotify', name: 'Spotify', state: 'connected', fields: [], transferable: true,
          capabilities: { library_read: true, library_write: true, public_playlist_read: true } }
        return send(state.youtube ? [account, { ...account, id: 'profile-yt', provider: 'ytmusic',
          provider_name: 'YouTube Music', name: 'My YouTube account' }] : [account])
      }
      if (url.pathname === '/api/settings') return send({ create_playlist_default_source: 'text' })
      if (url.pathname === '/api/playlists' || url.pathname === '/api/links') return send([])
      if (url.pathname === '/api/imports') {
        state.historyRequests = (state.historyRequests || 0) + 1
        if (state.history === 'pending') return
        if (state.history === 'error') return send({ detail: 'History is temporarily unavailable' }, 503)
        return send({ jobs: state.jobs || [] })
      }
      if (url.pathname === '/api/imports/review/decisions') {
        const body = req.postDataJSON()
        state.bulk = [...(state.bulk || []), body]
        for (const item of body.decisions || body) {
          const row = state.tracks?.find(track => track.position === item.position)
          if (row) Object.assign(row, item)
        }
        return send({ updated: (body.decisions || body).length })
      }
      if (url.pathname === '/api/imports/review/create') {
        state.createBody = req.postData()
        return send({ ...(state.reviewJob || job), status: 'creating' }, 202)
      }
      if (url.pathname === '/api/imports/text') return send(job, 201)
      if (url.pathname === '/api/imports/review/match') return send({ ...job, status: 'matching', matched_tracks: 0 }, 202)
      if (url.pathname === '/api/imports/search-track') {
        assert.equal(url.searchParams.get('account'), (state.reviewJob || job).destination_account)
        if (state.youtube) {
          const mode = url.searchParams.get('mode')
          state.searches.push([url.searchParams.get('query'), mode])
          if (url.searchParams.get('query') === state.invalidLink && mode === 'link') {
            return send({ detail: 'Invalid video link' }, 422)
          }
          const direct = mode === 'link'
          return send({ results: [{ id: direct ? 'HtmX1gFinUA' : 'catalog-hit',
            name: direct ? 'Linked video' : 'Catalog title match', artist: 'Artist' }] })
        }
        if (url.searchParams.get('query') !== state.spotifyLink) return send({ results: [] })
        if (state.searchResults) return send({ results: state.searchResults })
        return send({ results: [{ id: '5gYvPf8SQBXm6ogGsyWhaG', name: 'Love of My Life - Live',
          artist: 'Scorpions', album: 'CAPITAL ROCK 100 X 100' }] })
      }
      const assigned = url.pathname.match(/^\/api\/imports\/review\/tracks\/(\d+)$/)
      if (assigned) {
        state.decision = req.postDataJSON()
        state.assigned = [...(state.assigned || []), Number(assigned[1])]
        const row = state.tracks?.find(item => item.position === Number(assigned[1]))
        if (row) Object.assign(row, state.decision, { score: 1 })
        return send({ ...state.track, ...state.decision, resolved_method: 'manual', score: 1 })
      }
      if (url.pathname === '/api/imports/review') {
        if (req.method() === 'DELETE') { state.jobs = []; return send({ ok: true }) }
        state.jobReads = (state.jobReads || 0) + 1
        state.onJobRead?.()
        if (url.search) await new Promise(resolve => setTimeout(resolve, state.jobDelay || 100))
        const all = state.tracks || [state.track || track]
        const offset = Number(url.searchParams.get('offset') || 0)
        const limit = Number(url.searchParams.get('limit') || all.length)
        return send({ job: state.reviewJob || job, tracks: all.slice(offset, offset + limit), candidates: state.candidates || {} })
      }
      return send({})
    })
    await page.route('**/events*', route => route.fulfill({ contentType: 'text/event-stream', body: '' }))
    return page
  }

  try {
    const page = await makePage()
    await page.goto(base + '/playlists')
    await page.getByRole('button', { name: 'Create Playlist', exact: true }).click()
    await page.getByLabel('Paste your tracks', { exact: true }).fill('Daft Punk - One More Time')
    await page.getByLabel('Playlist Name', { exact: true }).fill('My draft')
    await page.getByRole('link', { name: 'Import history', exact: true }).click()
    await page.waitForURL(base + '/playlists/create/history')
    await page.getByText('No imports yet', { exact: true }).waitFor()
    assert.equal(await page.getByRole('link', { name: 'Import history', exact: true }).getAttribute('aria-current'), 'page')
    assert.equal(await page.getByRole('navigation', { name: 'Primary', exact: true }).getByRole('link', { name: 'Imports', exact: true }).count(), 0)
    assert.equal(await page.getByRole('navigation', { name: 'Primary', exact: true }).getByRole('link', { name: 'Playlists', exact: true }).getAttribute('aria-current'), 'page')
    const shots = path.join(__dirname, 'screenshots')
    fs.mkdirSync(shots, { recursive: true })
    await page.screenshot({ path: path.join(shots, 'playlist-history-desktop.png'), fullPage: true, animations: 'disabled' })
    await page.getByRole('button', { name: 'Create Playlist', exact: true }).click()
    await page.waitForURL(base + '/playlists/create')
    await page.getByLabel('Paste your tracks', { exact: true }).waitFor({ state: 'visible' })
    assert.equal(await page.getByRole('link', { name: 'New playlist', exact: true }).getAttribute('aria-current'), 'page')
    assert.equal(await page.getByLabel('Paste your tracks', { exact: true }).inputValue(), 'Daft Punk - One More Time')
    assert.equal(await page.getByLabel('Playlist Name', { exact: true }).inputValue(), 'My draft')
    for (const width of [1440, 375]) {
      await page.setViewportSize({ width, height: 1000 })
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Creation must fit the viewport')
      await page.screenshot({ path: path.join(shots, `playlist-creation-${width}.png`), fullPage: true, animations: 'disabled' })
    }
    await page.getByRole('button', { name: 'Find matches', exact: true }).click()
    await page.getByRole('heading', { name: 'Review Matches', exact: true }).waitFor({ timeout: 8000 })
    console.log('PASS: creation entry, history navigation, draft preservation, mobile layout, delayed matching completion')
    await page.close()

    const timed = { history: 'pending' }
    const slow = await makePage(timed)
    await slow.clock.install()
    await slow.goto(base + '/imports')
    await slow.getByRole('status').filter({ hasText: 'Loading import history' }).waitFor()
    await slow.clock.fastForward(11000)
    await slow.getByRole('button', { name: 'Retry', exact: true }).waitFor()
    assert.equal(await slow.getByText('No imports yet', { exact: true }).count(), 0, 'A failed request must not appear as empty history')
    timed.history = 'ok'
    await slow.getByRole('button', { name: 'Retry', exact: true }).click()
    await slow.getByText('No imports yet', { exact: true }).waitFor()
    console.log('PASS: stalled history request times out and recovers through Retry')
    await slow.close()

    const state = { history: 'error', jobs: [job] }
    const history = await makePage(state)
    await history.goto(base + '/playlists/create/history')
    await history.getByRole('alert').filter({ hasText: 'History is temporarily unavailable' }).waitFor()
    assert.equal(await history.getByText('No imports yet', { exact: true }).count(), 0)
    state.history = 'ok'
    await history.getByRole('button', { name: 'Retry', exact: true }).click()
    await history.getByRole('link', { name: job.destination_name, exact: true }).waitFor()
    for (let attempt = 0; attempt < 2; attempt++) {
      const before = state.jobReads || 0
      await history.getByRole('link', { name: job.destination_name, exact: true }).click()
      await history.getByRole('heading', { name: 'Review Matches', exact: true }).waitFor()
      await history.waitForURL(base + '/playlists/create')
      assert.ok(state.jobReads > before, 'Opening the same saved import again must load its current state')
      await history.getByRole('link', { name: 'Import history', exact: true }).click()
    }
    state.history = 'error'
    await history.getByRole('button', { name: 'Refresh', exact: true }).click()
    await history.getByRole('alert').waitFor()
    assert.equal(await history.getByRole('link', { name: job.destination_name, exact: true }).isVisible(), true, 'Refresh failure must retain the last successful history')
    state.history = 'ok'
    await history.getByRole('button', { name: 'Retry', exact: true }).click()
    await history.getByRole('button', { name: 'Delete', exact: true }).click()
    await history.getByRole('dialog').getByRole('button', { name: 'Delete', exact: true }).click()
    await history.getByText('No imports yet', { exact: true }).waitFor()
    console.log('PASS: history failure recovery, repeated resume, cached rows on refresh failure, deletion')

    const shazam = {
      reviewJob: { ...job, source_kind: 'file', matched_tracks: 0, unmatched_tracks: 1, needs_review: 1 },
      track: { ...track, title: 'Love of My Life (Live)', artist: 'Scorpions',
        decision: 'unmatched', resolved_target_id: null, score: null },
      spotifyLink: 'https://open.spotify.com/track/5gYvPf8SQBXm6ogGsyWhaG?si=shared',
    }
    const review = await makePage(shazam)
    await review.goto(base + '/create-playlist?resume=review')
    await review.getByRole('button', { name: 'Search & Assign', exact: true }).click()
    const search = review.getByRole('dialog', { name: 'Search for Track' })
    await search.getByText('You can also paste a Spotify track link or ID.', { exact: true }).waitFor()
    await search.getByRole('button', { name: 'Search', exact: true }).click()
    await search.getByText('No matching tracks found', { exact: true }).waitFor()
    await search.getByRole('textbox', { name: 'Search', exact: true }).fill(shazam.spotifyLink)
    await search.getByRole('textbox', { name: 'Search', exact: true }).press('Enter')
    await search.getByRole('button', { name: /Love of My Life - Live.*CAPITAL ROCK 100 X 100/ }).click()
    await search.waitFor({ state: 'hidden' })
    assert.deepEqual(shazam.decision, { decision: 'selected', resolved_target_id: '5gYvPf8SQBXm6ogGsyWhaG' })
    console.log('PASS: unmatched Shazam row can be assigned by a Spotify track link')
    await review.close()

    const watchUrl = 'https://www.youtube.com/watch?v=HtmX1gFinUA'
    let releaseAccounts
    const youtube = { youtube: true, searches: [], invalidLink: watchUrl + ' bad',
      accountsReady: new Promise(resolve => { releaseAccounts = resolve }),
      reviewJob: { ...shazam.reviewJob, destination_account: 'profile-yt', destination_provider: 'ytmusic' },
      track: { ...shazam.track, title: watchUrl, artist: '' } }
    const ytReview = await makePage(youtube)
    await ytReview.goto(base + '/create-playlist?resume=review')
    await ytReview.getByRole('button', { name: 'Search & Assign', exact: true }).click()
    const ytPicker = ytReview.getByRole('dialog', { name: 'Search for Track' })
    const input = ytPicker.getByRole('textbox', { name: 'Search' })
    assert.equal(await input.inputValue(), watchUrl)
    await ytPicker.getByRole('radio', { name: 'Text', exact: true }).waitFor({ timeout: 5000 })
    await input.press('Enter')
    await ytPicker.getByRole('button', { name: /Catalog title match/ }).waitFor()
    await input.fill(youtube.invalidLink)
    await input.press('Enter')
    await ytPicker.getByText('Invalid video link').waitFor()
    await input.fill('https://youtu.be/HtmX1gFinUA')
    await input.press('Enter')
    await ytPicker.getByRole('button', { name: /Linked video/ }).waitFor()
    await ytPicker.getByRole('radio', { name: 'Text', exact: true }).click()
    await ytPicker.getByRole('button', { name: 'Search', exact: true }).click()
    await ytPicker.getByRole('button', { name: /Catalog title match/ }).waitFor()
    await input.fill(watchUrl)
    await ytPicker.getByRole('radio', { name: 'Paste a link' }).click()
    await input.press('Enter')
    await ytPicker.getByRole('button', { name: /Linked video/ }).click()
    assert.deepEqual(youtube.searches, [[watchUrl, 'text'], [youtube.invalidLink, 'link'], ['https://youtu.be/HtmX1gFinUA', 'link'],
      ['https://youtu.be/HtmX1gFinUA', 'text'], [watchUrl, 'link']])
    await ytPicker.waitFor({ state: 'hidden' })
    assert.deepEqual(youtube.decision, { decision: 'selected', resolved_target_id: 'HtmX1gFinUA' })
    releaseAccounts()
    await ytReview.close()
    console.log('PASS: URL-shaped titles and pasted YouTube links support both explicit search modes')

    for (const accountList of ['pending', 'failed', 'empty']) {
      let finishRequest
      const saved = { youtube: true, searches: [],
        reviewJob: { ...shazam.reviewJob, destination_account: 'profile-yt' }, track: youtube.track, accountList,
        accountsReady: accountList === 'pending' ? new Promise(resolve => { finishRequest = resolve }) : undefined }
      const page = await makePage(saved)
      await page.goto(base + '/create-playlist?resume=review')
      await page.getByRole('button', { name: 'Search & Assign', exact: true }).click()
      const dialog = page.getByRole('dialog', { name: 'Search for Track' })
      assert.equal(await dialog.getByRole('radio').count(), 0)
      await dialog.getByRole('button', { name: 'Search', exact: true }).click({ timeout: 5000 })
      await dialog.getByRole('button', { name: /Catalog title match/ }).click()
      await dialog.waitFor({ state: 'hidden' })
      assert.deepEqual(saved.searches, [[watchUrl, null]])
      assert.deepEqual(saved.decision, { decision: 'selected', resolved_target_id: 'catalog-hit' })
      finishRequest?.()
      await page.close()
    }
    console.log('PASS: resumed imports can search and assign with missing provider metadata and pending, failed, or empty accounts')

    const tied = {
      reviewJob: { ...job, matched_tracks: 0, needs_review: 1 },
      track: { ...track, title: 'Wish You Were Here (Live)', artist: 'Pink Floyd',
        resolved_target_id: null, score: 0.9 },
      candidates: { '0': [
        { target_id: 'pulse', title: 'Wish You Were Here - Live', artist: 'Pink Floyd',
          album: 'Pulse (Live)', duration_ms: 395920, score: 0.9, reason: 'spotify_unavailable' },
        { target_id: 'thunder', title: 'Wish You Were Here - Live', artist: 'Pink Floyd',
          album: 'Delicate Sound of Thunder (Live)', duration_ms: 289093, score: 0.9 },
      ] },
    }
    const tiedReview = await makePage(tied)
    await tiedReview.goto(base + '/create-playlist?resume=review')
    await tiedReview.getByRole('button', { name: 'Review Match', exact: true }).click()
    await tiedReview.getByText(/Pink Floyd · Pulse \(Live\).*Unavailable/).waitFor()
    await tiedReview.getByText(/Pink Floyd · Delicate Sound of Thunder \(Live\)/).waitFor()
    await tiedReview.close()
    console.log('PASS: tied high scores open review with album, duration and availability')

    const pending = { jobDelay: 1000 }
    const started = new Promise(resolve => { pending.onJobRead = resolve })
    const interrupted = await makePage(pending)
    const finished = interrupted.waitForResponse(response => new URL(response.url()).pathname === '/api/imports/review')
    await interrupted.goto(base + '/create-playlist?resume=review')
    await started
    await interrupted.getByRole('link', { name: 'Import history', exact: true }).click()
    await interrupted.waitForURL(base + '/playlists/create/history')
    await interrupted.getByRole('link', { name: 'New playlist', exact: true }).click()
    await interrupted.waitForURL(base + '/playlists/create')
    await finished
    await interrupted.getByLabel('Paste your tracks', { exact: true }).fill('Daft Punk - One More Time')
    assert.equal(await interrupted.getByRole('button', { name: 'Find matches', exact: true }).isEnabled(), true,
      'Leaving a pending resume must not keep the preserved editor busy forever')
    console.log('PASS: switching tabs during a pending resume keeps the editor usable')
    // 120 rows over three review pages: four unmatched rows (two with identical titles) and one
    // tie with no selected candidate all sit on the last unfiltered page.
    const bigTracks = Array.from({ length: 120 }, (_, position) => {
      const row = { import_id: job.id, position, parse_status: 'parsed', write_status: 'pending' }
      if (position >= 110 && position <= 113) {
        return { ...row, title: position === 111 || position === 112 ? 'Twin' : `Lost ${position}`,
          artist: position <= 112 ? 'Ghost' : 'Nobody', decision: 'unmatched', score: null }
      }
      if (position === 115) return { ...row, title: 'Tie', artist: 'Two Picks', decision: 'auto', score: 0.9 }
      return { ...row, title: `Song ${position}`, artist: `Band ${position % 5}`, decision: 'auto',
        resolved_target_id: `t${position}`, score: 0.95 }
    })
    const filters = {
      tracks: bigTracks,
      reviewJob: { ...job, total_tracks: 120, matched_tracks: 115, unmatched_tracks: 4, needs_review: 5 },
      spotifyLink: 'Ghost Twin',
      searchResults: [{ id: 'twin-1', name: 'Twin', artist: 'Ghost', album: 'Echoes' }],
      candidates: { '115': [{ target_id: 'tie-a', title: 'Tie', artist: 'Two Picks', score: 0.9 }] },
    }
    const listPage = await makePage(filters)
    await listPage.goto(base + '/create-playlist?resume=review')
    await listPage.getByRole('heading', { name: 'Review Matches', exact: true }).waitFor()
    const status = listPage.getByRole('status').filter({ hasText: 'Matching tracks:' })
    const rowPositions = () => listPage.locator('[data-review-row]').evaluateAll(rows => rows.map(row => Number(row.dataset.reviewRow)))
    const card = name => listPage.getByRole('button', { name })
    const chip = name => listPage.getByRole('group', { name: 'Filter by status' }).getByRole('button', { name })
    await status.filter({ hasText: 'Matching tracks: 120 of 120' }).waitFor()
    assert.equal(await card(/^120\s*Total$/).getAttribute('aria-pressed'), 'true')

    await card(/^4\s*Unmatched$/).click()
    await status.filter({ hasText: 'Matching tracks: 4 of 120' }).waitFor()
    assert.deepEqual(await rowPositions(), [110, 111, 112, 113])
    assert.equal(await card(/^4\s*Unmatched$/).getAttribute('aria-pressed'), 'true')
    assert.equal(await card(/^120\s*Total$/).getAttribute('aria-pressed'), 'false')
    await card(/^5\s*Needs Review$/).click()
    assert.deepEqual(await rowPositions(), [110, 111, 112, 113, 115])
    assert.equal(await chip(/^Unmatched\s*4$/).getAttribute('aria-pressed'), 'true')
    assert.equal(await chip(/^Other matches to review\s*1$/).getAttribute('aria-pressed'), 'true')
    await chip(/^Unmatched\s*4$/).click()
    assert.deepEqual(await rowPositions(), [115])
    assert.equal(await card(/^5\s*Needs Review$/).getAttribute('aria-pressed'), 'false')
    console.log('PASS: summary cards and review groups filter the whole import from page 1')

    await listPage.getByRole('button', { name: 'Clear filters', exact: true }).click()
    assert.deepEqual((await rowPositions()).slice(0, 3), [0, 1, 2])
    await listPage.getByRole('button', { name: 'Sort', exact: true }).click()
    await listPage.getByRole('option', { name: 'Lowest confidence first', exact: true }).click()
    assert.deepEqual((await rowPositions()).slice(0, 3), [115, 0, 1])
    await listPage.getByRole('searchbox', { name: 'Find in this import', exact: true }).fill('ghost')
    await status.filter({ hasText: 'Matching tracks: 3 of 120' }).waitFor()
    assert.deepEqual(await rowPositions(), [110, 111, 112])
    await listPage.getByRole('searchbox', { name: 'Find in this import', exact: true }).fill('zzz')
    await listPage.getByText('No tracks match these filters', { exact: true }).waitFor()
    await listPage.getByRole('button', { name: 'Clear filters', exact: true }).last().click()
    await status.filter({ hasText: 'Matching tracks: 120 of 120' }).waitFor()
    assert.deepEqual((await rowPositions()).slice(0, 3), [0, 1, 2])
    console.log('PASS: search, confidence sort, zero-result empty state and Clear filters')

    const findBox = listPage.getByRole('searchbox', { name: 'Find in this import', exact: true })
    const sortButton = listPage.getByRole('button', { name: 'Sort', exact: true })
    await card(/^5\s*Needs Review$/).click()
    await sortButton.click()
    await listPage.getByRole('option', { name: 'Title', exact: true }).click()
    assert.deepEqual(await rowPositions(), [110, 113, 115, 111, 112])
    await listPage.locator('[data-review-row="113"]').getByRole('button', { name: 'Search & Assign', exact: true }).click()
    const picker = listPage.getByRole('dialog', { name: 'Search for Track' })
    await picker.waitFor()
    await listPage.keyboard.press('Escape')
    await picker.waitFor({ state: 'hidden' })
    assert.deepEqual(await rowPositions(), [110, 113, 115, 111, 112], 'Closing the picker keeps the filter and sort')
    assert.match(await sortButton.textContent(), /Title/)
    console.log('PASS: closing the picker keeps the status filter and sort')

    await listPage.locator('[data-review-row="111"]').getByRole('button', { name: 'Search & Assign', exact: true }).click()
    await picker.getByRole('button', { name: 'Search', exact: true }).click()
    await picker.getByRole('button', { name: /Twin.*Echoes/ }).click()
    await picker.waitFor({ state: 'hidden' })
    assert.deepEqual(filters.assigned, [111], 'Only the chosen duplicate row is assigned')
    await status.filter({ hasText: 'Matching tracks: 4 of 120' }).waitFor()
    assert.deepEqual(await rowPositions(), [110, 113, 115, 112], 'The other pending match stays in the combined view')
    await listPage.waitForFunction(() => document.activeElement?.getAttribute('data-review-row') === '112')
    await card(/^3\s*Unmatched$/).waitFor()
    assert.equal(await card(/^4\s*Needs Review$/).getAttribute('aria-pressed'), 'true')
    console.log('PASS: assigning a duplicate in Needs Review updates only that row, both counts drop and focus moves on')

    await chip(/^Unmatched\s*3$/).click()
    assert.deepEqual(await rowPositions(), [115])
    await listPage.locator('[data-review-row="115"]').getByRole('button', { name: 'Review Match', exact: true }).click()
    await listPage.getByRole('button', { name: 'Select', exact: true }).click()
    await listPage.getByText('No tracks match these filters', { exact: true }).waitFor()
    assert.deepEqual(filters.assigned, [111, 115])
    await listPage.getByRole('button', { name: 'Show unmatched tracks', exact: true }).click()
    assert.deepEqual(await rowPositions(), [110, 113, 112])
    assert.equal(await card(/^3\s*Unmatched$/).getAttribute('aria-pressed'), 'true')
    console.log('PASS: resolving the last other match shows the empty state and a way back to unmatched rows')

    await findBox.fill('lost')
    assert.deepEqual(await rowPositions(), [110, 113])
    await listPage.getByRole('button', { name: 'Skip All Unresolved', exact: true }).click()
    const skipConfirm = listPage.getByRole('dialog', { name: 'Skip All Unresolved' })
    await skipConfirm.getByText('Skip unresolved tracks in this import: 3. Rows hidden by the current search or filters are included.', { exact: true }).waitFor()
    await skipConfirm.getByRole('button', { name: 'Cancel', exact: true }).click()
    await listPage.getByRole('button', { name: 'Approve All Matched', exact: true }).click()
    const approveConfirm = listPage.getByRole('dialog', { name: 'Approve All Matched' })
    await approveConfirm.getByText('Approve matched tracks in this import: 115. Rows hidden by the current search or filters are included.', { exact: true }).waitFor()
    const reads = filters.jobReads
    await approveConfirm.getByRole('button', { name: 'Approve', exact: true }).click()
    await approveConfirm.waitFor({ state: 'hidden' })
    assert.ok(filters.jobReads > reads, 'Bulk approval refreshes the review data')
    assert.equal(await findBox.inputValue(), 'lost')
    assert.match(await sortButton.textContent(), /Title/)
    assert.equal(await card(/^3\s*Unmatched$/).getAttribute('aria-pressed'), 'true')
    assert.deepEqual(await rowPositions(), [110, 113])
    console.log('PASS: bulk confirmations state whole-import counts with a search active; the view survives the refresh')

    await listPage.getByRole('button', { name: 'Clear filters', exact: true }).click()
    await listPage.setViewportSize({ width: 375, height: 900 })
    assert.equal(await listPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Review must fit a phone viewport')
    assert.equal(await listPage.locator('table').evaluate(table => table.parentElement.scrollWidth <= table.parentElement.clientWidth), true,
      'The review table must not scroll sideways on a phone')
    await listPage.screenshot({ path: path.join(shots, 'playlist-review-375.png'), fullPage: true, animations: 'disabled' })
    console.log('PASS: review table fits a phone width without sideways scrolling')

    await listPage.setViewportSize({ width: 1440, height: 1000 })
    await chip(/^Approved\s*115$/).click()
    await sortButton.click()
    await listPage.getByRole('option', { name: 'Title', exact: true }).click()
    const scroller = listPage.locator('table').locator('..')
    await scroller.evaluate(element => { element.scrollTop = 800 })
    const header = await listPage.locator('thead').boundingBox()
    const viewport = await scroller.boundingBox()
    assert.ok(Math.abs(header.y - viewport.y) < 2, 'The header stays pinned while a filter is active')
    assert.equal(await listPage.locator('thead').getByText('Track', { exact: true }).isVisible(), true)
    console.log('PASS: desktop sticky header stays readable with a filter and sort active')

    const createButton = listPage.getByRole('button', { name: 'Create Playlist', exact: true }).last()
    assert.equal(await createButton.isDisabled(), true, 'Hidden unresolved rows still block creation')
    await listPage.getByRole('button', { name: 'Skip All Unresolved', exact: true }).click()
    await skipConfirm.getByRole('button', { name: 'Skip', exact: true }).click()
    await skipConfirm.waitFor({ state: 'hidden' })
    const skipped = filters.bulk.at(-1)
    assert.deepEqual((skipped.decisions || skipped).map(item => item.position), [110, 112, 113])
    assert.equal(await createButton.isEnabled(), true)
    await createButton.click()
    await listPage.waitForFunction(() => !document.querySelector('[data-review-row]'))
    assert.ok(!filters.createBody, 'Creation sends no client-side order; the server writes rows by source position')
    await listPage.close()
    console.log('PASS: filters never change creation eligibility, and creating with a filter and sort active sends no order')

    assert.deepEqual(errors, [], 'Browser runtime errors')
  } finally {
    await browser.close()
    await new Promise(resolve => server.close(resolve))
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
