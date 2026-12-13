import assert from 'node:assert/strict'
import { test } from 'node:test'

import { contrast, parseColor } from '../src/lib/color.ts'
import {
  ACCENT_PRESETS, BUILT_IN_THEMES, DEFAULT_APPEARANCE, MAX_THEME_JSON, accentTokens, newCustomId, parseAppearance,
  parseThemeJson, resolveAccent, themeToJson, themeVariants, variantVars,
} from '../src/lib/themes.ts'
import type { Palette, Theme } from '../src/lib/themes.ts'

const c = (value: string) => parseColor(value)!
const PUTTY_LIGHT: Palette = { bg: '#ede6d8', surface: '#f8f3e8', text: '#1b1610', border: '#cfc4ae', accent: '#ce4400' }
const PUTTY_DARK: Palette = { bg: '#121010', surface: '#1a1716', text: '#f1ede5', border: '#322b26', accent: '#ff6b2c' }
const SEMANTIC_LIGHT = { '--color-success': '#1b7f4c', '--color-warning': '#8a6a08', '--color-svc-tidal': '#171717' }
const SEMANTIC_DARK = { '--color-success': '#5fc985', '--color-warning': '#e9c43c', '--color-svc-tidal': '#f5f5f5' }

function assertReadable(vars: Record<string, string>, bg: string, surface: string) {
  for (const token of ['--color-text', '--color-text-2', '--color-text-3', '--color-accent']) {
    if (!vars[token]) continue
    assert.ok(contrast(c(vars[token]), c(bg)) >= 4.5, `${token} on bg`)
    assert.ok(contrast(c(vars[token]), c(surface)) >= 4.5, `${token} on surface`)
  }
  if (vars['--color-on-accent']) assert.ok(contrast(c(vars['--color-on-accent']), c(vars['--color-accent'])) >= 4.5, 'on-accent label')
}

test('the default theme sets no overrides unless an accent is chosen', () => {
  assert.deepEqual(variantVars({ palette: PUTTY_LIGHT, derive: false, accent: null, semantic: SEMANTIC_LIGHT, radius: 'default' }), { vars: {}, notes: [] })
  const blue = variantVars({ palette: PUTTY_DARK, derive: false, accent: '#7aa7ff', semantic: SEMANTIC_DARK, radius: 'default' })
  assert.deepEqual(Object.keys(blue.vars).sort(), ['--color-accent', '--color-accent-active', '--color-accent-hover', '--color-accent-soft', '--color-on-accent'])
  assert.deepEqual(blue.notes, [])
  assertReadable(blue.vars, PUTTY_DARK.bg, PUTTY_DARK.surface)
})

test('every built-in theme and accent preset is readable in both modes without adjustment', () => {
  for (const theme of BUILT_IN_THEMES) {
    for (const variant of themeVariants(theme)) {
      const palette = theme[variant]
      const semantic = variant === 'light' ? SEMANTIC_LIGHT : SEMANTIC_DARK
      const result = variantVars({ palette, derive: true, accent: null, semantic, overrides: theme.semantic?.[variant], radius: theme.radius, contrast: theme.contrast })
      assert.deepEqual(result.notes, [], `${theme.id} ${variant} needed adjustment`)
      assertReadable(result.vars, palette.bg, palette.surface)
      // High contrast deliberately pushes any accent to AAA, so presets move there.
      if (theme.contrast === 'high') continue
      for (const preset of ACCENT_PRESETS) {
        const withPreset = variantVars({ palette, derive: true, accent: preset[variant], semantic, radius: 'default' })
        assert.deepEqual(withPreset.notes, [], `${preset.id} on ${theme.id} ${variant}`)
      }
    }
  }
  for (const preset of ACCENT_PRESETS) {
    assert.deepEqual(variantVars({ palette: PUTTY_LIGHT, derive: false, accent: preset.light, semantic: {}, radius: 'default' }).notes, [], preset.id)
    assert.deepEqual(variantVars({ palette: PUTTY_DARK, derive: false, accent: preset.dark, semantic: {}, radius: 'default' }).notes, [], preset.id)
  }
})

test('low-contrast picks are adjusted and reported, never left unreadable', () => {
  const light = variantVars({ palette: PUTTY_LIGHT, derive: false, accent: '#ffe08a', semantic: {}, radius: 'default' })
  assert.equal(light.notes.length, 1)
  assert.equal(light.notes[0].key, 'accent')
  assert.equal(light.notes[0].from, '#ffe08a')
  assertReadable(light.vars, PUTTY_LIGHT.bg, PUTTY_LIGHT.surface)

  const dark = variantVars({ palette: PUTTY_DARK, derive: false, accent: '#401000', semantic: {}, radius: 'default' })
  assert.equal(dark.notes.length, 1)
  assertReadable(dark.vars, PUTTY_DARK.bg, PUTTY_DARK.surface)

  const murky: Palette = { bg: '#808080', surface: '#8a8a8a', text: '#999999', border: '#777777', accent: '#888888' }
  const result = variantVars({ palette: murky, derive: true, accent: null, semantic: SEMANTIC_LIGHT, radius: 'round' })
  assert.deepEqual(result.notes.map((n) => n.key).sort(), ['accent', 'text'])
  assertReadable(result.vars, murky.bg, murky.surface)
  assert.equal(result.vars['--radius-card'], '18px')
  for (const name of Object.keys(SEMANTIC_LIGHT)) {
    const value = result.vars[name] ?? SEMANTIC_LIGHT[name as keyof typeof SEMANTIC_LIGHT]
    assert.ok(contrast(c(value), c(murky.bg)) >= 4.5, `${name} stays readable`)
  }
})

test('accent tokens move hover and active away from the background', () => {
  const lightTokens = accentTokens('#1f5fbf', c('#ede6d8'), c('#f8f3e8')).vars
  assert.ok(contrast(c(lightTokens['--color-accent-hover']), c('#ede6d8')) > contrast(c(lightTokens['--color-accent']), c('#ede6d8')))
  assert.equal(lightTokens['--color-on-accent'], '#ffffff')
  const darkTokens = accentTokens('#7aa7ff', c('#121010'), c('#1a1716')).vars
  assert.ok(contrast(c(darkTokens['--color-accent-hover']), c('#121010')) > contrast(c(darkTokens['--color-accent']), c('#121010')))
  assert.ok(contrast(c(darkTokens['--color-on-accent']), c(darkTokens['--color-accent'])) >= 4.5)
})

test('resolves preset and custom accents per mode', () => {
  assert.equal(resolveAccent(null, 'light'), null)
  assert.equal(resolveAccent({ preset: 'blue' }, 'dark'), ACCENT_PRESETS[0].dark)
  assert.equal(resolveAccent({ preset: 'nope' }, 'dark'), null)
  assert.equal(resolveAccent({ color: '#123456' }, 'light'), '#123456')
})

const sample: Theme = { id: 'custom-abc', name: 'Night Shift', radius: 'round', light: PUTTY_LIGHT, dark: PUTTY_DARK }

test('exports and re-imports a theme losslessly', () => {
  const parsed = parseThemeJson(themeToJson(sample))
  assert.ok('theme' in parsed)
  assert.deepEqual(parsed.theme, { name: 'Night Shift', radius: 'round', light: PUTTY_LIGHT, dark: PUTTY_DARK })
})

test('imported JSON is validated and normalized, rejecting injection attempts', () => {
  const base = JSON.parse(themeToJson(sample))
  const attempt = (patch: Record<string, unknown>) => parseThemeJson(JSON.stringify({ ...base, ...patch }))
  assert.deepEqual(parseThemeJson('{not json'), { error: 'invalid-json' })
  assert.deepEqual(parseThemeJson('x'.repeat(MAX_THEME_JSON + 1)), { error: 'too-large' })
  assert.deepEqual(parseThemeJson('[]'), { error: 'not-a-theme' })
  assert.deepEqual(attempt({ songmirrorTheme: 3 }), { error: 'not-a-theme' })
  assert.ok('theme' in attempt({ songmirrorTheme: 1 }), 'format 1 files still import')
  // Format 2 fields: status colors, contrast level and dark-only are validated the same way.
  const v2 = attempt({
    semantic: { light: { success: '#0757c2', danger: 'url(x)', bogus: '#000000' }, dark: 'nope' },
    contrast: 'high', darkOnly: true, fonts: { ui: 'Verdana', mono: 'a;b' },
  })
  assert.ok('theme' in v2)
  assert.deepEqual(v2.theme.semantic, { light: { success: '#0757c2' } })
  assert.equal(v2.theme.contrast, 'high')
  assert.equal(v2.theme.darkOnly, true)
  assert.deepEqual(v2.theme.fonts, { ui: 'Verdana' })
  const plain = attempt({ contrast: 'ultra', darkOnly: 'yes' })
  assert.ok('theme' in plain && !('contrast' in plain.theme) && !('darkOnly' in plain.theme))
  assert.deepEqual(attempt({ name: '' }), { error: 'invalid-name' })
  assert.deepEqual(attempt({ name: 'x'.repeat(41) }), { error: 'invalid-name' })
  assert.deepEqual(attempt({ name: 'bad\u0000name' }), { error: 'invalid-name' })
  assert.deepEqual(attempt({ name: 42 }), { error: 'invalid-name' })
  for (const value of ['red', 'url(https://x)', '#fff;}body{display:none', 'var(--color-text)', 'rgb(0 0 0 / 0.5)', '#ffffff80', 7, null]) {
    assert.deepEqual(attempt({ light: { ...PUTTY_LIGHT, bg: value } }), { error: 'invalid-colors' }, String(value))
  }
  assert.deepEqual(attempt({ dark: { ...PUTTY_DARK, accent: undefined } }), { error: 'invalid-colors' })
  const normalized = attempt({ name: '  Spaced   out ', radius: 'huge', light: { ...PUTTY_LIGHT, bg: 'rgb(237 230 216)', text: 'oklch(0 0 0)' }, extra: '<script>' })
  assert.ok('theme' in normalized)
  assert.equal(normalized.theme.name, 'Spaced out')
  assert.equal(normalized.theme.radius, 'default')
  assert.equal(normalized.theme.light.bg, '#ede6d8')
  assert.equal(normalized.theme.light.text, '#000000')
  assert.ok(!('extra' in normalized.theme))
})

test('persisted appearance migrates the legacy key and drops invalid data', () => {
  assert.deepEqual(parseAppearance(null, null), DEFAULT_APPEARANCE)
  assert.equal(parseAppearance(null, 'light').mode, 'light')
  assert.equal(parseAppearance(null, 'dark').mode, 'dark')
  assert.equal(parseAppearance('{oops', 'light').mode, 'light')
  const stored = parseAppearance(JSON.stringify({
    mode: 'system', themeId: 'custom-abc', accent: { color: 'rgb(31 95 191)' }, font: 'system',
    customThemes: [
      { ...sample },
      { ...sample },
      { ...sample, id: 'custom-bad!', name: 'Bad id' },
      { ...sample, id: 'custom-x', light: { ...PUTTY_LIGHT, bg: 'expression(1)' } },
    ],
  }), 'light')
  assert.equal(stored.mode, 'system')
  assert.equal(stored.fonts.ui, 'system') // the old font toggle migrates to the picker
  assert.deepEqual(stored.accent, { color: '#1f5fbf' })
  assert.deepEqual(stored.customThemes.map((t) => t.id), ['custom-abc'])
  assert.equal(stored.themeId, 'custom-abc')
  const dangling = parseAppearance(JSON.stringify({ mode: 'sepia', themeId: 'custom-gone', accent: { preset: 'nope' } }), null)
  assert.equal(dangling.mode, 'dark')
  assert.equal(dangling.themeId, 'putty')
  assert.equal(dangling.accent, null)
  assert.match(newCustomId(() => 0.5), /^custom-[a-z0-9]{8}$/)
})
