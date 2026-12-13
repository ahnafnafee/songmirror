// Apple Music connect dialog: pasting a cURL command (bash or cmd) or a raw
// header block fills the token fields. All tokens are fake and the API is mocked.
const assert = require('node:assert/strict')
const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright')

const FIELDS = [
  { key: 'APPLE_BEARER_TOKEN', label: 'Bearer token', required: true, secret: true },
  { key: 'APPLE_USER_TOKEN', label: 'Media-User-Token', required: true, secret: true },
  { key: 'APPLE_STOREFRONT', label: 'Storefront', required: false, secret: false },
]
const ACCOUNT = {
  id: 'apple', provider: 'apple', provider_name: 'Apple Music', name: 'Apple Music', label: 'Apple Music',
  auth_kind: 'token_paste', state: 'unconfigured', detail: '', is_default: true, removable: false,
  show_in_accounts: true, preserves_order: true, transferable: true,
  fields: FIELDS.map(field => ({ value: '', configured: false, ...field })),
}

const FIREFOX_BASH = `curl 'https://amp-api.music.apple.com/v1/me/social/profile?l=en-US&platform=web' \\
  --compressed \\
  -H 'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) Gecko/20100101 Firefox/162.0' \\
  -H 'authorization: Bearer eyJFAKE.eyJFAKE.SIGFAKE' \\
  -H 'media-user-token: 0.AFAKE+abc/def==' \\
  -H 'Cookie: dssid2=x; media-user-token=0.ACOOKIEFAKE==; itua=US' \\
  -H 'If-None-Match: "b4c9--gzip"' \\
  -H 'TE: trailers'`

const CHROME_BASH = `curl 'https://amp-api.music.apple.com/v1/catalog/gb/songs/1?l=en-GB' \\
  -H 'accept: */*' \\
  -H $'Authorization: Bearer FAKE-BASH\\'QUOTED' \\
  --header "Media-User-Token: FAKE+bash/\\"user==" \\
  -b 'media-user-token=FAKE-COOKIE'`

const CHROME_CMD = `curl ^"https://amp-api.music.apple.com/v1/catalog/us/songs/1^" ^
  -H ^"authorization: Bearer FAKE-CMD^" ^
  -H ^"media-user-token: FAKE+cmd/user^=^=^" ^
  -b ^"media-user-token=FAKE-COOKIE^"`

async function main() {
  const dist = path.resolve(__dirname, '../dist')
  const server = http.createServer((req, res) => {
    const asset = path.resolve(dist, '.' + new URL(req.url, 'http://localhost').pathname)
    const file = asset.startsWith(dist + path.sep) && fs.existsSync(asset) && fs.statSync(asset).isFile()
      ? asset : path.join(dist, 'index.html')
    res.setHeader('Content-Type', { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html', '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png' }[path.extname(file)] || 'application/octet-stream')
    fs.createReadStream(file).pipe(res)
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${server.address().port}`
  const browser = await chromium.launch({ headless: true })
  const page = await browser.newPage({ viewport: { width: 1280, height: 1000 } })
  const errors = [], connections = []
  page.setDefaultTimeout(10_000)
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/api/**', async route => {
    const request = route.request(), url = new URL(request.url())
    const send = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) })
    if (url.pathname === '/api/accounts') return send([ACCOUNT])
    if (url.pathname === '/api/accounts/apple/connect') {
      connections.push(request.postDataJSON())
      return send({ kind: 'token_paste', state: 'connected', detail: 'Apple Music' })
    }
    if (url.pathname === '/api/sync/status') return send({ jobs: [], running: false })
    if (url.pathname.startsWith('/api/playlists')) return send([])
    if (['/api/links', '/api/playlist-backups', '/api/transfers', '/api/syncs'].includes(url.pathname)) return send([])
    return send({})
  })
  await page.route('**/events*', route => route.fulfill({ contentType: 'text/event-stream', body: '' }))

  try {
    async function openDialog() {
      await page.goto(base + '/accounts')
      const card = page.locator('[data-tour="account-card"]').filter({ has: page.getByRole('heading', { name: 'Apple Music', exact: true }) })
      await card.getByRole('button', { name: 'Connect', exact: true }).click()
      const dialog = page.getByRole('dialog', { name: 'Connect Apple Music', exact: true })
      await dialog.waitFor()
      return dialog
    }
    async function paste(dialog, text) {
      const box = dialog.getByRole('textbox', { name: 'Request headers or cURL', exact: true })
      assert.equal(await box.isVisible(), true, 'the paste box is open by default')
      await box.fill(text)
    }
    async function fieldValues(dialog) {
      return {
        bearer: await dialog.getByLabel(/^Bearer token/).inputValue(),
        user: await dialog.getByLabel(/^Media-User-Token/).inputValue(),
        storefront: await dialog.getByLabel('Storefront', { exact: true }).inputValue(),
      }
    }

    let dialog = await openDialog()
    await dialog.getByText('Paste request headers or cURL', { exact: true }).waitFor()
    await paste(dialog, FIREFOX_BASH)
    await dialog.getByText(/^Filled .* from your paste\.$/).waitFor()
    assert.deepEqual(await fieldValues(dialog), { bearer: 'eyJFAKE.eyJFAKE.SIGFAKE', user: '0.AFAKE+abc/def==', storefront: '' },
      'Firefox cURL: Bearer stripped, header beats cookie, no storefront invented from l=')
    await dialog.getByRole('button', { name: 'Connect', exact: true }).click()
    for (let i = 0; i < 50 && connections.length === 0; i++) await page.waitForTimeout(100)
    assert.equal(connections.length, 1)
    assert.equal(connections[0].APPLE_BEARER_TOKEN, 'eyJFAKE.eyJFAKE.SIGFAKE')
    assert.equal(connections[0].APPLE_USER_TOKEN, '0.AFAKE+abc/def==')
    console.log('PASS: Firefox Copy as cURL fills and submits both Apple tokens exactly')

    dialog = await openDialog()
    await paste(dialog, CHROME_BASH)
    assert.deepEqual(await fieldValues(dialog), { bearer: "FAKE-BASH'QUOTED", user: 'FAKE+bash/"user==', storefront: 'gb' })
    console.log('PASS: Chrome bash cURL with $\'...\' and --header "..." quoting, storefront from /catalog/gb/')

    dialog = await openDialog()
    await paste(dialog, CHROME_CMD)
    assert.deepEqual(await fieldValues(dialog), { bearer: 'FAKE-CMD', user: 'FAKE+cmd/user==', storefront: 'us' })
    console.log('PASS: Chrome cmd cURL with ^" quoting and ^ escapes')

    dialog = await openDialog()
    await paste(dialog, 'Authorization: Bearer FAKE-RAW\nMedia-User-Token: FAKE-RAW-USER\naccept: */*')
    assert.deepEqual(await fieldValues(dialog), { bearer: 'FAKE-RAW', user: 'FAKE-RAW-USER', storefront: '' })
    console.log('PASS: raw request header block still fills both fields')

    dialog = await openDialog()
    await paste(dialog, 'this is not a request at all')
    await dialog.getByText("Couldn't find those headers in the paste.", { exact: true }).waitFor()
    assert.deepEqual(await fieldValues(dialog), { bearer: '', user: '', storefront: '' })
    console.log('PASS: unrecognized paste reports missing headers and fills nothing')

    assert.deepEqual(errors, [])
  } finally {
    await page.close()
    await browser.close()
    await new Promise(resolve => server.close(resolve))
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
