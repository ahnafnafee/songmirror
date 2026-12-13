/** Theme model, token derivation, and validation of stored or imported theme
 * data. Pure: the DOM side lives in appearance.ts. */
import { contrast, ensureContrast, isDark, mix, parseColor, shiftLightness, toHex, withAlpha } from './color.ts'
import type { Rgb } from './color.ts'
import { DEFAULT_FONTS, parseFonts, sanitizeFamily } from './fonts.ts'
import type { FontSettings } from './fonts.ts'

export type Mode = 'light' | 'dark' | 'system'
export type Variant = 'light' | 'dark'

/** The tokens a theme author edits; every other surface token is derived. */
export const THEME_KEYS = ['bg', 'surface', 'text', 'border', 'accent'] as const
export type ThemeKey = (typeof THEME_KEYS)[number]
export type Palette = Record<ThemeKey, string>

export const RADII = ['sharp', 'default', 'round'] as const
export type Radius = (typeof RADII)[number]

export const SEMANTIC_KEYS = ['success', 'danger', 'warning', 'info', 'neutral'] as const
export type SemanticKey = (typeof SEMANTIC_KEYS)[number]
export type SemanticOverrides = Partial<Record<SemanticKey, string>>

/** 'high' targets WCAG AAA: 7:1 text, solid tints, 3:1 borders, a thicker focus ring. */
export type ContrastLevel = 'standard' | 'high'

export interface Theme {
  id: string
  name: string
  light: Palette
  dark: Palette
  radius: Radius
  /** Optional family names (never files) applied while the user keeps the default font. */
  fonts?: ThemeFonts
  /** Status colors that replace the defaults, per variant. */
  semantic?: Partial<Record<Variant, SemanticOverrides>>
  contrast?: ContrastLevel
  /** Shown dark whatever the color mode, for a dark-only design. */
  darkOnly?: boolean
}

export interface ThemeFonts {
  ui?: string
  mono?: string
}

export type AccentChoice = { preset: string } | { color: string } | null

export interface Appearance {
  mode: Mode
  themeId: string
  accent: AccentChoice
  fonts: FontSettings
  /** Use the high-contrast form of the theme when the OS asks for more contrast. */
  matchContrast: boolean
  customThemes: Theme[]
}

/** The original putty/tangerine palette. Its values live only in index.css,
 * so applying it sets no overrides at all. */
export const DEFAULT_THEME_ID = 'putty'

/** Stored appearance schema; bump when a field changes meaning. */
export const APPEARANCE_VERSION = 2

export const BUILT_IN_THEMES: Theme[] = [
  {
    id: 'slate',
    name: 'Slate',
    radius: 'default',
    light: { bg: '#e9edf1', surface: '#f7f9fb', text: '#121820', border: '#c9d1da', accent: '#2457c5' },
    dark: { bg: '#0e1116', surface: '#161a21', text: '#e7ebf0', border: '#2a313c', accent: '#7aa5ff' },
  },
  {
    id: 'fern',
    name: 'Fern',
    radius: 'default',
    light: { bg: '#e7ebe1', surface: '#f5f7f0', text: '#151a11', border: '#c3cbb6', accent: '#2c6b3a' },
    dark: { bg: '#0e110d', surface: '#151a13', text: '#e8eee2', border: '#2a3226', accent: '#72cf88' },
  },
  {
    id: 'ink',
    name: 'Ink',
    radius: 'sharp',
    light: { bg: '#f2f2f0', surface: '#ffffff', text: '#0b0b0b', border: '#bdbdb8', accent: '#006767' },
    dark: { bg: '#080808', surface: '#121212', text: '#f6f6f4', border: '#3a3a3a', accent: '#52d6d6' },
  },
  {
    id: 'high-contrast',
    name: 'High contrast',
    radius: 'default',
    contrast: 'high',
    light: { bg: '#ffffff', surface: '#ffffff', text: '#000000', border: '#3d3d3d', accent: '#0a3c9e' },
    dark: { bg: '#000000', surface: '#0b0b0b', text: '#ffffff', border: '#a8a8a8', accent: '#8cc4ff' },
    semantic: {
      light: { success: '#045a1f', danger: '#9e0c1c', warning: '#5c4300', info: '#0a3c9e', neutral: '#333333' },
      dark: { success: '#6fe39a', danger: '#ff9ea3', warning: '#ffd85c', info: '#9fcbff', neutral: '#cfcfcf' },
    },
  },
  {
    // Protanopia and deuteranopia: status never depends on telling red from green.
    id: 'colorblind',
    name: 'Colorblind friendly',
    radius: 'default',
    light: { bg: '#eceff3', surface: '#f9fafb', text: '#11161d', border: '#c8cfd8', accent: '#0757c2' },
    dark: { bg: '#0e1116', surface: '#161b22', text: '#e6edf3', border: '#30363d', accent: '#58a6ff' },
    semantic: {
      light: { success: '#0757c2', danger: '#b35200', warning: '#545430', info: '#3d4f8f', neutral: '#5a6270' },
      dark: { success: '#58a6ff', danger: '#ff8f3d', warning: '#f2eaa0', info: '#a5b4fc', neutral: '#9ba3ad' },
    },
  },
  {
    // Tritanopia: status never depends on telling blue from yellow.
    id: 'tritanopia',
    name: 'Tritanopia friendly',
    radius: 'default',
    light: { bg: '#eef0f2', surface: '#fafbfc', text: '#14181d', border: '#c9cfd6', accent: '#b3245c' },
    dark: { bg: '#0f1115', surface: '#171a1f', text: '#e8ecf0', border: '#32373f', accent: '#ff7eb0' },
    semantic: {
      light: { success: '#0969da', danger: '#cf222e', warning: '#7a5a00', info: '#57606a', neutral: '#5a6270' },
      dark: { success: '#58a6ff', danger: '#ff7b72', warning: '#d6c461', info: '#b8c0ca', neutral: '#9ba3ad' },
    },
  },
  {
    id: 'dimmed',
    name: 'Dimmed',
    radius: 'default',
    darkOnly: true,
    light: { bg: '#22272e', surface: '#2d333b', text: '#c5d1de', border: '#444c56', accent: '#6cb6ff' },
    dark: { bg: '#22272e', surface: '#2d333b', text: '#c5d1de', border: '#444c56', accent: '#6cb6ff' },
    semantic: {
      dark: { success: '#6bc46d', danger: '#f47067', warning: '#daaa3f', info: '#6cb6ff', neutral: '#909dab' },
    },
  },
]

/** Built-in themes listed under Accessibility rather than Themes. */
export const ACCESSIBILITY_THEME_IDS = ['high-contrast', 'colorblind', 'tritanopia', 'dimmed']

export const themeVariants = (theme: Theme | null): Variant[] => (theme?.darkOnly ? ['dark'] : ['light', 'dark'])

/** Curated accents, each tuned per mode so it passes AA on the built-in themes. */
export const ACCENT_PRESETS: { id: string; light: string; dark: string }[] = [
  { id: 'blue', light: '#1f5fbf', dark: '#7aa7ff' },
  { id: 'teal', light: '#00716b', dark: '#3fd0c4' },
  { id: 'green', light: '#226b33', dark: '#6bd384' },
  { id: 'rose', light: '#b3315a', dark: '#ff86a8' },
  { id: 'graphite', light: '#3d3a36', dark: '#d6d1c9' },
]

export const DEFAULT_APPEARANCE: Appearance = {
  mode: 'dark',
  themeId: DEFAULT_THEME_ID,
  accent: null,
  fonts: DEFAULT_FONTS,
  matchContrast: true,
  customThemes: [],
}

export const AA = 4.5
export const AAA = 7
/** WCAG 1.4.11: borders that identify controls. */
const NON_TEXT = 3
export const MAX_THEME_JSON = 8192
export const MAX_NAME = 40
export const MAX_CUSTOM_THEMES = 24
const CUSTOM_ID = /^custom-[a-z0-9]{1,24}$/

const RADIUS_VARS: Record<Exclude<Radius, 'default'>, Record<string, string>> = {
  sharp: { '--radius-chip': '3px', '--radius-control': '4px', '--radius-card': '6px', '--radius-modal': '8px' },
  round: { '--radius-chip': '8px', '--radius-control': '12px', '--radius-card': '18px', '--radius-modal': '24px' },
}

const WHITE: Rgb = { r: 255, g: 255, b: 255, a: 1 }
const BLACK: Rgb = { r: 0, g: 0, b: 0, a: 1 }

const rgb = (value: string): Rgb => parseColor(value) ?? BLACK

export interface ContrastNote {
  key: 'text' | 'accent'
  from: string
  to: string
}

/** Accent tokens for a surface pair: the accent is moved (same hue) until it
 * reads at AA as text on `bg` and `surface` and under its on-accent label. */
export function accentTokens(input: string, bg: Rgb, surface: Rgb, level: ContrastLevel = 'standard'): { vars: Record<string, string>; accent: string } {
  const darkUi = isDark(bg)
  const target = level === 'high' ? AAA : AA
  // High contrast adds a solid tint behind accent text (selected items), so the accent must clear it too.
  const tint = (color: Rgb) => mix(surface, color, darkUi ? 0.16 : 0.1)
  let accent = ensureContrast(rgb(input), [bg, surface], target).color
  if (level === 'high') accent = ensureContrast(accent, [bg, surface, tint(accent)], target).color
  let onAccent = darkUi ? mix(accent, BLACK, 0.86) : WHITE
  if (contrast(accent, onAccent) < target) {
    onAccent = contrast(accent, WHITE) >= contrast(accent, BLACK) ? WHITE : BLACK
    if (contrast(accent, onAccent) < target) accent = ensureContrast(accent, [bg, surface, onAccent], target).color
  }
  // Hover and active move away from the background, so they never lose contrast.
  const away = darkUi ? 1 : -1
  return {
    accent: toHex(accent),
    vars: {
      '--color-accent': toHex(accent),
      '--color-accent-hover': toHex(shiftLightness(accent, 0.05 * away)),
      '--color-accent-active': toHex(shiftLightness(accent, 0.09 * away)),
      '--color-accent-soft': level === 'high' ? toHex(tint(accent)) : withAlpha(accent, darkUi ? 0.14 : 0.11),
      '--color-on-accent': toHex(onAccent),
    },
  }
}

export interface VariantInput {
  palette: Palette
  /** False for the default theme: its surfaces come from index.css untouched. */
  derive: boolean
  /** Accent override, or null for the theme's own accent. */
  accent: string | null
  /** Base semantic and service colors (`--color-success`, `--color-svc-*`) for this variant. */
  semantic: Record<string, string>
  /** The theme's own status colors, which replace the base ones. */
  overrides?: SemanticOverrides
  radius: Radius
  contrast?: ContrastLevel
}

/** CSS custom properties for one variant of a theme, plus notes for any
 * user-chosen color that had to move to stay readable. */
export function variantVars({ palette, derive, accent, semantic, overrides = {}, radius, contrast: level = 'standard' }: VariantInput): { vars: Record<string, string>; notes: ContrastNote[] } {
  const high = level === 'high'
  const vars: Record<string, string> = { ...(radius === 'default' ? {} : RADIUS_VARS[radius]), ...(high ? { '--focus-ring-width': '4px' } : {}) }
  const notes: ContrastNote[] = []
  const bg = rgb(palette.bg)
  const surface = rgb(palette.surface)
  const accentInput = accent ?? palette.accent
  if (derive || accent) {
    const tokens = accentTokens(accentInput, bg, surface, level)
    Object.assign(vars, tokens.vars)
    if (tokens.accent !== toHex(rgb(accentInput))) notes.push({ key: 'accent', from: toHex(rgb(accentInput)), to: tokens.accent })
  }
  if (!derive) return { vars, notes }

  const darkUi = isDark(bg)
  const body = high ? AAA : AA
  const textFix = ensureContrast(rgb(palette.text), [bg, surface], body)
  const text = textFix.color
  if (textFix.adjusted && !high) notes.push({ key: 'text', from: toHex(rgb(palette.text)), to: toHex(text) })
  const surface2 = mix(surface, text, high ? 0.04 : 0.05)
  const readable = [bg, surface, surface2]
  const border = high ? ensureContrast(rgb(palette.border), [bg, surface, surface2], NON_TEXT).color : rgb(palette.border)
  const borderStrong = mix(border, text, 0.3)
  Object.assign(vars, {
    '--color-bg': toHex(bg),
    '--color-surface': toHex(surface),
    '--color-surface-2': toHex(surface2),
    '--color-inset': toHex(darkUi ? mix(bg, BLACK, 0.4) : mix(bg, text, 0.07)),
    '--color-field': toHex(darkUi ? mix(bg, surface, 0.5) : mix(surface, WHITE, 0.6)),
    '--color-border': toHex(border),
    '--color-border-strong': toHex(high ? ensureContrast(borderStrong, readable, AA).color : borderStrong),
    '--color-text': toHex(text),
    '--color-text-2': toHex(ensureContrast(mix(text, surface, 0.28), readable, body).color),
    '--color-text-3': toHex(ensureContrast(mix(text, surface, 0.45), readable, AA).color),
  })
  // Semantic and service colors keep their hue but must stay readable as text.
  // Status colors reach AAA in high contrast; brand colors stay recognizable at AA.
  const merged: Record<string, string> = { ...semantic }
  for (const key of SEMANTIC_KEYS) if (overrides[key]) merged[`--color-${key}`] = overrides[key]
  for (const [name, value] of Object.entries(merged)) {
    const base = parseColor(value)
    if (!base) continue
    const status = SEMANTIC_KEYS.some((key) => name === `--color-${key}`)
    const tint = (color: Rgb) => mix(surface, color, darkUi ? 0.18 : 0.1)
    let fixed = ensureContrast(base, [bg, surface], status && high ? AAA : AA)
    // A solid tint sits behind status text in high contrast, so the text must clear it too.
    if (high && status) fixed = { ...fixed, ...ensureContrast(fixed.color, [bg, surface, tint(fixed.color)], AAA), adjusted: true }
    if (!fixed.adjusted && !high && semantic[name] === value) continue
    vars[name] = toHex(fixed.color)
    vars[`${name}-soft`] = high ? toHex(tint(fixed.color)) : withAlpha(fixed.color, darkUi ? 0.13 : 0.11)
  }
  return { vars, notes }
}

export function resolveAccent(choice: AccentChoice, variant: Variant): string | null {
  if (!choice) return null
  if ('preset' in choice) return ACCENT_PRESETS.find((p) => p.id === choice.preset)?.[variant] ?? null
  return choice.color
}

/* ---- validation: stored state and imported JSON are untrusted ---- */

/** A well-formed opaque color, normalized to #rrggbb; anything else is null. */
export function normalizeColor(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const parsed = parseColor(value)
  return parsed && parsed.a === 1 ? toHex(parsed) : null
}

export function normalizeName(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > MAX_NAME * 4) return null
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f-\u009f]/.test(value)) return null
  const name = value.trim().replace(/\s+/g, ' ')
  return name && [...name].length <= MAX_NAME ? name : null
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function normalizePalette(value: unknown): Palette | null {
  if (!isRecord(value)) return null
  const palette: Partial<Palette> = {}
  for (const key of THEME_KEYS) {
    const color = normalizeColor(value[key])
    if (!color) return null
    palette[key] = color
  }
  return palette as Palette
}

function normalizeSemantic(value: unknown): Theme['semantic'] | null {
  if (!isRecord(value)) return null
  const result: NonNullable<Theme['semantic']> = {}
  for (const variant of ['light', 'dark'] as Variant[]) {
    const entry = value[variant]
    if (!isRecord(entry)) continue
    const colors: SemanticOverrides = {}
    for (const key of SEMANTIC_KEYS) {
      const color = normalizeColor(entry[key])
      if (color) colors[key] = color
    }
    if (Object.keys(colors).length) result[variant] = colors
  }
  return Object.keys(result).length ? result : null
}

export type ThemeImportError = 'too-large' | 'invalid-json' | 'not-a-theme' | 'invalid-name' | 'invalid-colors'

export function normalizeThemeData(value: unknown): { theme: Omit<Theme, 'id'> } | { error: ThemeImportError } {
  if (!isRecord(value) || (value.songmirrorTheme !== 1 && value.songmirrorTheme !== THEME_FORMAT)) return { error: 'not-a-theme' }
  const name = normalizeName(value.name)
  if (!name) return { error: 'invalid-name' }
  const light = normalizePalette(value.light)
  const dark = normalizePalette(value.dark)
  if (!light || !dark) return { error: 'invalid-colors' }
  const radius = RADII.includes(value.radius as Radius) ? (value.radius as Radius) : 'default'
  const fonts = normalizeThemeFonts(value.fonts)
  const semantic = normalizeSemantic(value.semantic)
  return {
    theme: {
      name, light, dark, radius,
      ...(fonts ? { fonts } : {}),
      ...(semantic ? { semantic } : {}),
      ...(value.contrast === 'high' ? { contrast: 'high' as const } : {}),
      ...(value.darkOnly === true ? { darkOnly: true } : {}),
    },
  }
}

function normalizeThemeFonts(value: unknown): ThemeFonts | null {
  if (!isRecord(value)) return null
  const fonts: ThemeFonts = {}
  for (const slot of ['ui', 'mono'] as const) {
    const family = sanitizeFamily(value[slot])
    if (family) fonts[slot] = family
  }
  return fonts.ui || fonts.mono ? fonts : null
}

export function parseThemeJson(text: string): { theme: Omit<Theme, 'id'> } | { error: ThemeImportError } {
  if (typeof text !== 'string' || text.length > MAX_THEME_JSON) return { error: 'too-large' }
  let value: unknown
  try {
    value = JSON.parse(text)
  } catch {
    return { error: 'invalid-json' }
  }
  return normalizeThemeData(value)
}

/** Theme file format: 1 had only the five colors and radius; 2 adds fonts,
 * status colors, contrast level and dark-only. Both are accepted. */
export const THEME_FORMAT = 2

export function themeToJson(theme: Theme): string {
  const { id: _id, name, ...rest } = theme
  return JSON.stringify({ songmirrorTheme: THEME_FORMAT, name, ...rest }, null, 2) + '\n'
}

function normalizeAccent(value: unknown): AccentChoice {
  if (!isRecord(value)) return null
  if (typeof value.preset === 'string' && ACCENT_PRESETS.some((p) => p.id === value.preset)) return { preset: value.preset }
  const color = normalizeColor(value.color)
  return color ? { color } : null
}

/** Reads persisted appearance, migrating the legacy light/dark key so existing
 * users keep their choice. Invalid fields fall back to defaults. */
export function parseAppearance(raw: string | null, legacyMode: string | null): Appearance {
  const migrated: Appearance = { ...DEFAULT_APPEARANCE, mode: legacyMode === 'light' ? 'light' : 'dark' }
  if (!raw || raw.length > MAX_THEME_JSON * (MAX_CUSTOM_THEMES + 2)) return migrated
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return migrated
  }
  if (!isRecord(value)) return migrated
  const customThemes: Theme[] = []
  for (const item of Array.isArray(value.customThemes) ? value.customThemes.slice(0, MAX_CUSTOM_THEMES) : []) {
    if (!isRecord(item) || typeof item.id !== 'string' || !CUSTOM_ID.test(item.id)) continue
    if (customThemes.some((t) => t.id === item.id)) continue
    const parsed = normalizeThemeData({ ...item, songmirrorTheme: THEME_FORMAT })
    if ('theme' in parsed) customThemes.push({ id: item.id, ...parsed.theme })
  }
  const known = [DEFAULT_THEME_ID, ...BUILT_IN_THEMES.map((t) => t.id), ...customThemes.map((t) => t.id)]
  return {
    mode: ['light', 'dark', 'system'].includes(value.mode as string) ? (value.mode as Mode) : migrated.mode,
    themeId: typeof value.themeId === 'string' && known.includes(value.themeId) ? value.themeId : DEFAULT_THEME_ID,
    accent: normalizeAccent(value.accent),
    fonts: parseFonts(value.fonts, value.font),
    // Version 1 had no such setting; matching the OS is the accessible default.
    matchContrast: value.matchContrast !== false,
    customThemes,
  }
}

export function newCustomId(random: () => number = Math.random): string {
  return 'custom-' + Math.floor(random() * 36 ** 8).toString(36).padStart(8, '0')
}
