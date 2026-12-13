import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

import { contrast, parseColor } from '../src/lib/color.ts'
import type { Rgb } from '../src/lib/color.ts'
import { BUILT_IN_THEMES, SEMANTIC_KEYS, themeVariants, variantVars } from '../src/lib/themes.ts'
import type { Palette, Theme, Variant } from '../src/lib/themes.ts'

/* The default (Putty) tokens live only in index.css; read them from there. */
const css = readFileSync(new URL('../src/index.css', import.meta.url), 'utf8')
function block(selector: RegExp): Record<string, string> {
  const body = selector.exec(css)?.[1] ?? ''
  return Object.fromEntries([...body.matchAll(/(--color-[a-z0-9-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]))
}
const BASE: Record<Variant, Record<string, string>> = { light: block(/@theme \{([\s\S]*?)\n\}/), dark: {} }
BASE.dark = { ...BASE.light, ...block(/\n\.dark \{([\s\S]*?)\n\}/) }
const SEMANTIC = (variant: Variant) =>
  Object.fromEntries(Object.entries(BASE[variant]).filter(([name]) => /^--color-(success|danger|warning|neutral|info|svc-[a-z]+)$/.test(name)))
const PUTTY: Theme = {
  id: 'putty', name: 'Putty', radius: 'default',
  light: Object.fromEntries(['bg', 'surface', 'text', 'border', 'accent'].map((k) => [k, BASE.light[`--color-${k}`]])) as Palette,
  dark: Object.fromEntries(['bg', 'surface', 'text', 'border', 'accent'].map((k) => [k, BASE.dark[`--color-${k}`]])) as Palette,
}

const c = (value: string): Rgb => parseColor(value)!

/** Resolved tokens for one built-in variant, as the app derives them. */
function resolve(theme: Theme, variant: Variant, high = false): Record<string, string> {
  const derived = theme.id !== 'putty'
  const { vars } = variantVars({
    palette: theme[variant], derive: derived || high, accent: null, semantic: SEMANTIC(variant), overrides: theme.semantic?.[variant],
    radius: theme.radius, contrast: high || theme.contrast === 'high' ? 'high' : 'standard',
  })
  const token = (name: string) => vars[name] ?? BASE[variant][name]
  return new Proxy({}, { get: (_, name: string) => token(name) }) as Record<string, string>
}

const ratios: string[] = []
const failures: string[] = []

function checkVariant(label: string, tokens: Record<string, string>, high: boolean) {
  const body = high ? 7 : 4.5
  const secondary = 4.5
  let min = Infinity
  const need = (what: string, fg: string, bg: string, target: number) => {
    const ratio = contrast(c(fg), c(bg))
    min = Math.min(min, ratio)
    if (ratio < target - 0.005) failures.push(`${label}: ${what} is ${ratio.toFixed(2)}:1, needs ${target}:1`)
  }
  for (const surface of ['--color-bg', '--color-surface']) {
    need(`text on ${surface}`, tokens['--color-text'], tokens[surface], body)
    need(`text-2 on ${surface}`, tokens['--color-text-2'], tokens[surface], high ? body : secondary)
    need(`text-3 on ${surface}`, tokens['--color-text-3'], tokens[surface], secondary)
    need(`accent on ${surface}`, tokens['--color-accent'], tokens[surface], body)
    for (const key of SEMANTIC_KEYS) need(`${key} on ${surface}`, tokens[`--color-${key}`], tokens[surface], high ? body : secondary)
  }
  need('on-accent', tokens['--color-on-accent'], tokens['--color-accent'], body)
  if (high) {
    // Non-text UI (borders around controls) must reach 3:1.
    need('border on surface', tokens['--color-border'], tokens['--color-surface'], 3)
    for (const key of [...SEMANTIC_KEYS, 'accent']) {
      if (!/^#[0-9a-f]{6}$/.test(tokens[`--color-${key}-soft`])) failures.push(`${label}: ${key}-soft is not a solid fill`)
    }
  }
  ratios.push(`${label}: min ${min.toFixed(2)}:1`)
}

test('every built-in theme variant meets its contrast target', () => {
  for (const theme of [PUTTY, ...BUILT_IN_THEMES]) {
    for (const variant of themeVariants(theme)) {
      checkVariant(`${theme.id}/${variant}`, resolve(theme, variant), theme.contrast === 'high')
      // Match system contrast: the same theme, derived at high contrast.
      checkVariant(`${theme.id}/${variant}+more`, resolve(theme, variant, true), true)
    }
  }
  if (process.env.A11Y_REPORT) console.log(ratios.join('\n'))
  assert.deepEqual(failures, [])
})

/* ---- color vision deficiency simulation ----
   Machado, Oliveira and Fernandes (2009), severity 1.0, applied in linear RGB,
   then compared as CIE76 delta E in CIELAB (D65). */
const MACHADO: Record<'protanopia' | 'deuteranopia' | 'tritanopia', number[][]> = {
  protanopia: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deuteranopia: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
  tritanopia: [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.3039]],
}
const lin = (v: number) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
function lab([r, g, b]: number[]): number[] {
  const x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
  const y = 0.2126 * r + 0.7152 * g + 0.0722 * b
  const z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
  const f = (t: number) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116)
  return [116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))]
}
function simulate(hex: string, kind: keyof typeof MACHADO): number[] {
  const { r, g, b } = c(hex)
  const v = [r, g, b].map((n) => lin(n / 255))
  return MACHADO[kind].map((row) => Math.min(1, Math.max(0, row[0] * v[0] + row[1] * v[1] + row[2] * v[2])))
}
const deltaE = (a: string, b: string, kind: keyof typeof MACHADO) => {
  const [l1, a1, b1] = lab(simulate(a, kind))
  const [l2, a2, b2] = lab(simulate(b, kind))
  return Math.hypot(l1 - l2, a1 - a2, b1 - b2)
}
/** A clearly visible difference between two small status marks. */
const DISTINCT = 20

test('colorblind themes keep success and danger apart under simulation', () => {
  const report: string[] = []
  const cases: [string, (keyof typeof MACHADO)[]][] = [['colorblind', ['protanopia', 'deuteranopia']], ['tritanopia', ['tritanopia']]]
  for (const [id, kinds] of cases) {
    const theme = BUILT_IN_THEMES.find((t) => t.id === id)!
    for (const variant of themeVariants(theme)) {
      const tokens = resolve(theme, variant)
      for (const kind of kinds) {
        for (const [a, b] of [['success', 'danger'], ['warning', 'danger'], ['success', 'warning']]) {
          const d = deltaE(tokens[`--color-${a}`], tokens[`--color-${b}`], kind)
          report.push(`${id}/${variant} ${kind} ${a}-${b}: dE ${d.toFixed(1)}`)
          assert.ok(d > DISTINCT, `${id}/${variant} under ${kind}: ${a} and ${b} differ by only ${d.toFixed(1)}`)
        }
      }
    }
  }
  // The default palette is the case these themes exist for.
  report.push(`putty/light deuteranopia success-danger: dE ${deltaE(BASE.light['--color-success'], BASE.light['--color-danger'], 'deuteranopia').toFixed(1)}`)
  if (process.env.A11Y_REPORT) console.log(report.join('\n'))
})
