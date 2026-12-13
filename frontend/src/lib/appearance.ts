/** Applies the persisted appearance (mode, theme, accent, font) to <html> and
 * shares it across components. public/theme.js replays the cached result
 * before React loads, so there is no flash on reload. */
import { useSyncExternalStore } from 'react'

import { t } from '@/i18n'

import {
  APPEARANCE_VERSION, BUILT_IN_THEMES, DEFAULT_THEME_ID, THEME_KEYS, parseAppearance, resolveAccent, variantVars,
} from './themes.ts'
import type { Appearance, ContrastLevel, ContrastNote, Mode, Palette, Theme, Variant } from './themes.ts'
import { fontStack } from './fonts.ts'
import type { FontSlot } from './fonts.ts'
import { loadUploadedFont } from './fontStore.ts'

export function modeLabel(mode: Mode): string {
  return mode === 'light' ? t('Light') : mode === 'dark' ? t('Dark') : t('System')
}

export const APPEARANCE_KEY = 'songmirror-appearance'
/** Resolved custom properties per variant, read by public/theme.js. */
export const THEME_VARS_KEY = 'songmirror-theme-vars'
/** Pre-theming key holding 'light' or 'dark'; read once for migration. */
export const LEGACY_THEME_KEY = 'songmirror-theme'

const SEMANTIC = /^--color-(success|danger|warning|neutral|info|svc-[a-z]+)$/

type TokenMap = Record<string, string>

let baseTokens: Record<Variant, TokenMap> | null = null

/** The default light and dark tokens as authored in index.css, read from the
 * loaded stylesheet so they are never restated in code. */
export function readBaseTokens(): Record<Variant, TokenMap> {
  if (baseTokens) return baseTokens
  const found: Record<Variant, TokenMap> = { light: {}, dark: {} }
  const visit = (rules: CSSRuleList) => {
    for (const rule of Array.from(rules)) {
      if (rule instanceof CSSStyleRule) {
        const selector = rule.selectorText.replace(/\s+/g, '')
        const variant = selector === '.dark' ? 'dark' : selector === ':root,:host' || selector === ':root' ? 'light' : null
        if (!variant) continue
        for (const name of Array.from(rule.style)) {
          if (name.startsWith('--color-')) found[variant][name] = rule.style.getPropertyValue(name).trim()
        }
      } else if ('cssRules' in rule) {
        visit((rule as CSSGroupingRule).cssRules)
      }
    }
  }
  for (const sheet of Array.from(document.styleSheets)) {
    try {
      visit(sheet.cssRules)
    } catch {
      // A cross-origin sheet cannot be read; the app's own CSS always can.
    }
  }
  found.dark = { ...found.light, ...found.dark }
  if (Object.keys(found.light).length) baseTokens = found
  return found
}

export function defaultPalette(variant: Variant): Palette {
  const tokens = readBaseTokens()[variant]
  return Object.fromEntries(THEME_KEYS.map((key) => [key, tokens[`--color-${key}`] ?? '#000000'])) as Palette
}

export function findTheme(state: Appearance, id: string): Theme | null {
  return BUILT_IN_THEMES.find((t) => t.id === id) ?? state.customThemes.find((t) => t.id === id) ?? null
}

/** A theme's palette for one variant; the default theme reads index.css. */
export function themePalette(theme: Theme | null, variant: Variant): Palette {
  return theme ? theme[variant] : defaultPalette(variant)
}

/** `contrast` forces the high-contrast form (the OS asked for more contrast). */
export function computeVariant(state: Appearance, variant: Variant, override?: Theme, contrast?: ContrastLevel): { vars: TokenMap; notes: ContrastNote[] } {
  const theme = override ?? (state.themeId === DEFAULT_THEME_ID ? null : findTheme(state, state.themeId))
  const shown: Variant = theme?.darkOnly ? 'dark' : variant
  const base = readBaseTokens()[shown]
  const semantic = Object.fromEntries(Object.entries(base).filter(([name]) => SEMANTIC.test(name)))
  const level: ContrastLevel = contrast === 'high' || theme?.contrast === 'high' ? 'high' : 'standard'
  return variantVars({
    palette: themePalette(theme, shown),
    derive: theme !== null || level === 'high',
    accent: resolveAccent(state.accent, shown),
    semantic,
    overrides: theme?.semantic?.[shown],
    radius: theme?.radius ?? 'default',
    contrast: level,
  })
}

/* ---- store ---- */

function storage(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

let state: Appearance = parseAppearance(storage(APPEARANCE_KEY), storage(LEGACY_THEME_KEY))
const listeners = new Set<() => void>()
const systemQuery = window.matchMedia('(prefers-color-scheme: dark)')
const contrastQuery = window.matchMedia('(prefers-contrast: more)')
let applied: string[] = []

export function resolvedVariant(current: Appearance = state): Variant {
  if (findTheme(current, current.themeId)?.darkOnly) return 'dark'
  if (current.mode === 'system') return systemQuery.matches ? 'dark' : 'light'
  return current.mode
}

/** Whether the high-contrast form is showing, from the theme or the OS. */
export function resolvedContrast(current: Appearance = state): ContrastLevel {
  if (findTheme(current, current.themeId)?.contrast === 'high') return 'high'
  return current.matchContrast && contrastQuery.matches ? 'high' : 'standard'
}

/** --font-sans / --font-mono for the user's picks, falling back to the active
 * theme's family names while a slot is left at the default. */
export function fontVars(current: Appearance = state): TokenMap {
  const theme = findTheme(current, current.themeId)
  const vars: TokenMap = {}
  for (const [slot, name] of [['ui', '--font-sans'], ['mono', '--font-mono']] as [FontSlot, string][]) {
    const pick = current.fonts[slot] || (theme?.fonts?.[slot] ? `family:${theme.fonts[slot]}` : '')
    const stack = fontStack(pick, slot, current.fonts.uploads)
    if (stack) vars[name] = stack
    if (pick.startsWith('upload:')) void loadUploadedFont(pick.slice(7))
  }
  return vars
}

function apply() {
  const root = document.documentElement
  const variant = resolvedVariant()
  root.classList.toggle('dark', variant === 'dark')
  root.style.colorScheme = variant
  const fonts = fontVars()
  if (fonts['--font-sans']) root.dataset.font = 'custom'
  else delete root.dataset.font
  const level = resolvedContrast()
  if (level === 'high') root.dataset.contrast = 'high'
  else delete root.dataset.contrast
  for (const name of applied) root.style.removeProperty(name)
  // public/theme.js picks one of these before React loads: the variant, plus
  // a "-more" form used when the OS asks for more contrast.
  const themeHigh = findTheme(state, state.themeId)?.contrast === 'high'
  const cache: Record<string, unknown> = { high: [] as string[] }
  for (const v of ['light', 'dark'] as Variant[]) {
    cache[v] = { ...computeVariant(state, v).vars, ...fonts }
    if (themeHigh) (cache.high as string[]).push(v)
    else if (state.matchContrast) {
      cache[`${v}-more`] = { ...computeVariant(state, v, undefined, 'high').vars, ...fonts }
      ;(cache.high as string[]).push(`${v}-more`)
    }
  }
  if (findTheme(state, state.themeId)?.darkOnly) cache.force = 'dark'
  const key = level === 'high' && !themeHigh ? `${variant}-more` : variant
  const current = cache[key] as TokenMap
  for (const [name, value] of Object.entries(current)) root.style.setProperty(name, value)
  applied = Object.keys(current)
  try {
    window.localStorage.setItem(THEME_VARS_KEY, JSON.stringify(cache))
  } catch {
    // Storage can be full or blocked; the theme still applies for this visit.
  }
}

function onSystemChange() {
  state = { ...state } // a new snapshot so subscribers re-render with the new variant
  apply()
  listeners.forEach((listener) => listener())
}
systemQuery.addEventListener('change', () => state.mode === 'system' && onSystemChange())
contrastQuery.addEventListener('change', () => state.matchContrast && onSystemChange())

export function setAppearance(update: (current: Appearance) => Appearance) {
  state = update(state)
  try {
    window.localStorage.setItem(APPEARANCE_KEY, JSON.stringify({ version: APPEARANCE_VERSION, ...state }))
  } catch {
    // See apply(): persistence is best effort.
  }
  apply()
  listeners.forEach((listener) => listener())
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Current appearance plus the variant actually shown (System resolved). */
export function useAppearance(): { appearance: Appearance; variant: Variant; contrast: ContrastLevel } {
  const appearance = useSyncExternalStore(subscribe, () => state)
  return { appearance, variant: resolvedVariant(appearance), contrast: resolvedContrast(appearance) }
}

/** Called once at startup, after the stylesheet has loaded. */
export function initAppearance() {
  if (Object.keys(readBaseTokens().light).length) apply()
  else window.addEventListener('load', apply, { once: true })
}
