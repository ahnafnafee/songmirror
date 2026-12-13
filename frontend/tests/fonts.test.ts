import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  MAX_FONT_BYTES, detectFont, fontStack, groupFamilies, isMonospace, nameFromFile, parseFonts, sanitizeFamily,
  validateFontFile, withRecent,
} from '../src/lib/fonts.ts'

test('sanitizeFamily allows real family names and refuses CSS syntax', () => {
  assert.equal(sanitizeFamily('  Segoe   UI '), 'Segoe UI')
  assert.equal(sanitizeFamily('Noto Sans CJK JP'), 'Noto Sans CJK JP')
  assert.equal(sanitizeFamily('游ゴシック'), '游ゴシック')
  assert.equal(sanitizeFamily("Children's Font 2.0"), "Children's Font 2.0")
  for (const bad of ['Arial"; color: red', 'x\\"', 'a{b}', 'url(x)', 'a;b', '<b>', '', '   ', 'a\u0000b', 'x'.repeat(65), 42, null]) {
    assert.equal(sanitizeFamily(bad), null, String(bad))
  }
})

test('fontStack quotes the family and always keeps the international fallback', () => {
  assert.equal(fontStack('family:Verdana', 'ui', []), '"Verdana", var(--font-system)')
  assert.equal(fontStack('family:Consolas', 'mono', []), '"Consolas", var(--font-mono-fallback)')
  assert.equal(fontStack('system', 'ui', []), 'var(--font-system)')
  assert.equal(fontStack('', 'ui', []), null)
  assert.equal(fontStack('family:bad"name', 'ui', []), null)
  assert.equal(fontStack('upload:abc', 'ui', []), null)
  assert.equal(fontStack('upload:abc', 'ui', [{ id: 'abc', name: 'Mine' }]), '"SongMirror Upload abc", var(--font-system)')
})

test('parseFonts validates stored settings and migrates the old toggle', () => {
  assert.equal(parseFonts(undefined, 'system').ui, 'system')
  assert.equal(parseFonts(undefined, 'google-sans').ui, '')
  const parsed = parseFonts({
    ui: 'family:Georgia', mono: 'upload:zz', recent: { ui: ['family:A', 'family:A', 'family:"x', 7], mono: 'nope' },
    uploads: [{ id: 'ok1', name: 'Mine' }, { id: 'BAD ID', name: 'x' }, { id: 'ok2', name: 'a;b' }],
  })
  assert.deepEqual(parsed, { ui: 'family:Georgia', mono: '', recent: { ui: ['family:A'], mono: [] }, uploads: [{ id: 'ok1', name: 'Mine' }] })
  const next = withRecent(withRecent(parsed, 'ui', 'family:B'), 'ui', 'family:A')
  assert.deepEqual(next.recent.ui, ['family:A', 'family:B'])
  assert.equal(next.ui, 'family:A')
})

const head = (...bytes: number[]) => new Uint8Array([...bytes, 0, 0, 0, 0])
const ascii = (tag: string) => head(...[...tag].map((ch) => ch.charCodeAt(0)))

test('validateFontFile checks extension, MIME type, size and magic bytes together', () => {
  assert.deepEqual(validateFontFile('A.woff2', 'font/woff2', ascii('wOF2')), { format: 'woff2' })
  assert.deepEqual(validateFontFile('a.woff', '', ascii('wOFF')), { format: 'woff' })
  assert.deepEqual(validateFontFile('a.ttf', 'application/octet-stream', head(0, 1, 0, 0)), { format: 'truetype' })
  assert.deepEqual(validateFontFile('a.otf', 'font/otf', ascii('OTTO')), { format: 'opentype' })
  assert.deepEqual(validateFontFile('a.woff2', 'font/woff2', ascii('wOFF')), { error: 'content' })
  assert.deepEqual(validateFontFile('a.svg', 'image/svg+xml', ascii('<svg')), { error: 'extension' })
  assert.deepEqual(validateFontFile('woff2', '', ascii('wOF2')), { error: 'extension' })
  assert.deepEqual(validateFontFile('a.ttf', 'text/html', head(0, 1, 0, 0)), { error: 'type' })
  assert.deepEqual(validateFontFile('a.ttf', '', new Uint8Array()), { error: 'empty' })
  assert.deepEqual(validateFontFile('a.ttf', '', new Uint8Array(MAX_FONT_BYTES + 1)), { error: 'too-large' })
  assert.equal(nameFromFile('My-Font_Bold (1).woff2'), 'My-Font_Bold 1')
  assert.equal(nameFromFile('"";.ttf'), 'Uploaded font')
})

test('detectFont reports a family only when it changes the measured width', () => {
  const installed = new Set(['Verdana'])
  const measure = (font: string) => {
    const family = /"([^"]+)"/.exec(font)?.[1]
    if (family && installed.has(family)) return 500
    return font.includes('monospace') ? 600 : font.includes('sans-serif') ? 480 : 470
  }
  assert.equal(detectFont('Verdana', measure), true)
  assert.equal(detectFont('Missing Sans', measure), false)
  assert.equal(detectFont('bad"name', measure), false)
  assert.equal(isMonospace('X', (_font, text) => text.length * 10), true)
  assert.equal(isMonospace('X', (_font, text) => (text.startsWith('i') ? 30 : 90)), false)
  assert.deepEqual(groupFamilies([{ family: 'Arial' }, { family: 'arial' }, { family: 'Zed' }, { family: 'Bad"' }, { family: 'Aptos' }]), ['Aptos', 'Arial', 'Zed'])
})
