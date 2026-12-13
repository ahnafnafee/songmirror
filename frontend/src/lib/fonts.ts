/** Font choices: name sanitizing, stacks, file validation and detection.
 * Pure, so it is unit tested; the DOM and IndexedDB side lives in fontStore.ts. */

export type FontSlot = 'ui' | 'mono'

/** A stored font choice. '' is the bundled default, 'system' the platform
 * face, 'family:<name>' an installed or typed family, 'upload:<id>' a file the
 * user uploaded (kept in IndexedDB). */
export type FontPick = string

export interface UploadedFont {
  id: string
  name: string
}

export interface FontSettings {
  ui: FontPick
  mono: FontPick
  recent: Record<FontSlot, FontPick[]>
  uploads: UploadedFont[]
}

export const DEFAULT_FONTS: FontSettings = { ui: '', mono: '', recent: { ui: [], mono: [] }, uploads: [] }

export const MAX_FAMILY = 64
export const MAX_RECENT = 6
export const MAX_UPLOADS = 12
export const MAX_FONT_BYTES = 5 * 1024 * 1024
const UPLOAD_ID = /^[a-z0-9]{1,24}$/

/** What every chosen family falls back to, so scripts it lacks (CJK, Arabic,
 * Indic) still render. Both variables are authored in index.css. */
export const FALLBACK: Record<FontSlot, string> = { ui: 'var(--font-system)', mono: 'var(--font-mono-fallback)' }

/** A family name safe to quote inside a CSS value, or null. Letters, digits,
 * spaces and a few punctuation marks only: no quotes, backslashes, semicolons,
 * braces or parentheses can reach a custom property. */
export function sanitizeFamily(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > MAX_FAMILY * 4) return null
  const name = value.trim().replace(/\s+/g, ' ')
  if (!name || [...name].length > MAX_FAMILY) return null
  return /^[\p{L}\p{M}\p{N} ._'&+-]+$/u.test(name) ? name : null
}

/** The CSS family used for an uploaded font. */
export const uploadFamily = (id: string) => `SongMirror Upload ${id}`

export function familyOf(pick: FontPick, uploads: UploadedFont[]): string | null {
  if (pick.startsWith('family:')) return sanitizeFamily(pick.slice(7))
  if (pick.startsWith('upload:')) {
    const id = pick.slice(7)
    return uploads.some((u) => u.id === id) ? uploadFamily(id) : null
  }
  return null
}

/** The value for --font-sans or --font-mono, or null to keep the bundled default. */
export function fontStack(pick: FontPick, slot: FontSlot, uploads: UploadedFont[]): string | null {
  if (pick === 'system') return slot === 'ui' ? FALLBACK.ui : FALLBACK.mono
  const family = familyOf(pick, uploads)
  return family ? `"${family}", ${FALLBACK[slot]}` : null
}

export function normalizePick(value: unknown, uploads: UploadedFont[]): FontPick {
  if (value === 'system') return 'system'
  if (typeof value !== 'string') return ''
  if (value.startsWith('family:')) {
    const family = sanitizeFamily(value.slice(7))
    return family ? `family:${family}` : ''
  }
  if (value.startsWith('upload:') && uploads.some((u) => u.id === value.slice(7))) return value
  return ''
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Reads stored font settings; `legacy` is the pre-picker 'system' | 'google-sans' value. */
export function parseFonts(value: unknown, legacy?: unknown): FontSettings {
  if (!isRecord(value)) return { ...DEFAULT_FONTS, ui: legacy === 'system' ? 'system' : '' }
  const uploads: UploadedFont[] = []
  for (const item of Array.isArray(value.uploads) ? value.uploads.slice(0, MAX_UPLOADS) : []) {
    if (!isRecord(item) || typeof item.id !== 'string' || !UPLOAD_ID.test(item.id)) continue
    const name = sanitizeFamily(item.name)
    if (name && !uploads.some((u) => u.id === item.id)) uploads.push({ id: item.id, name })
  }
  const recent = isRecord(value.recent) ? value.recent : {}
  const recentFor = (slot: FontSlot) => [...new Set((Array.isArray(recent[slot]) ? recent[slot] : [])
    .map((pick: unknown) => normalizePick(pick, uploads)).filter(Boolean))].slice(0, MAX_RECENT)
  return {
    ui: normalizePick(value.ui, uploads),
    mono: normalizePick(value.mono, uploads),
    recent: { ui: recentFor('ui'), mono: recentFor('mono') },
    uploads,
  }
}

export function withRecent(fonts: FontSettings, slot: FontSlot, pick: FontPick): FontSettings {
  const recent = pick ? [pick, ...fonts.recent[slot].filter((p) => p !== pick)].slice(0, MAX_RECENT) : fonts.recent[slot]
  return { ...fonts, [slot]: pick, recent: { ...fonts.recent, [slot]: recent } }
}

/* ---- uploaded files ---- */

export type FontFormat = 'woff2' | 'woff' | 'truetype' | 'opentype'
export type FontFileError = 'too-large' | 'empty' | 'extension' | 'type' | 'content'

const EXTENSIONS: Record<string, FontFormat[]> = {
  woff2: ['woff2'], woff: ['woff'], ttf: ['truetype', 'opentype'], otf: ['opentype', 'truetype'],
}
const MIME = new Set([
  '', 'application/octet-stream', 'font/woff2', 'font/woff', 'font/ttf', 'font/otf', 'font/sfnt',
  'application/font-woff', 'application/font-woff2', 'application/x-font-woff', 'application/x-font-ttf',
  'application/x-font-otf', 'application/font-sfnt', 'application/vnd.ms-opentype', 'application/x-font-truetype',
])

/** The format named by a font file's first bytes, or null. */
export function sniffFont(bytes: Uint8Array): FontFormat | null {
  if (bytes.length < 4) return null
  const tag = String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3])
  if (tag === 'wOF2') return 'woff2'
  if (tag === 'wOFF') return 'woff'
  if (tag === 'OTTO') return 'opentype'
  if (tag === 'true' || (bytes[0] === 0 && bytes[1] === 1 && bytes[2] === 0 && bytes[3] === 0)) return 'truetype'
  return null
}

/** Checks size, extension, MIME type and magic bytes together, so a renamed
 * file of another kind is refused. */
export function validateFontFile(name: string, type: string, bytes: Uint8Array): { format: FontFormat } | { error: FontFileError } {
  if (bytes.length === 0) return { error: 'empty' }
  if (bytes.length > MAX_FONT_BYTES) return { error: 'too-large' }
  const allowed = EXTENSIONS[name.toLowerCase().split('.').pop() ?? '']
  if (!allowed || !name.includes('.')) return { error: 'extension' }
  if (!MIME.has(type.toLowerCase())) return { error: 'type' }
  const format = sniffFont(bytes)
  if (!format || !allowed.includes(format)) return { error: 'content' }
  return { format }
}

/** A display name for an uploaded file: its base name, sanitized. */
export function nameFromFile(fileName: string): string {
  const base = fileName.replace(/\.[^.]+$/, '').replace(/[^\p{L}\p{M}\p{N} ._'&+-]+/gu, ' ')
  return sanitizeFamily(base) ?? 'Uploaded font'
}

/* ---- detection ---- */

export const PROBE = 'mmmmmmmmmmlli WwQq 0123456789'
const GENERICS = ['monospace', 'sans-serif', 'serif'] as const

/** True when a family renders differently from every generic fallback, i.e.
 * the browser found a real face for it. `measure` returns the width of PROBE
 * for a CSS font shorthand (a canvas in the browser, a stub in tests). */
export function detectFont(family: string, measure: (font: string) => number): boolean {
  const safe = sanitizeFamily(family)
  if (!safe) return false
  return GENERICS.some((generic) => measure(`72px "${safe}", ${generic}`) !== measure(`72px ${generic}`))
}

/** True when narrow and wide glyphs have the same advance. */
export function isMonospace(family: string, measureText: (font: string, text: string) => number): boolean {
  const font = `40px "${sanitizeFamily(family) ?? ''}", serif`
  return Math.abs(measureText(font, 'iiiiiiiiii') - measureText(font, 'WWWWWWWWWW')) < 0.5
}

/** Families tried when the Local Font Access API is unavailable or denied. */
export const COMMON_FAMILIES = [
  'Segoe UI', 'Segoe UI Variable', 'Calibri', 'Candara', 'Arial', 'Helvetica Neue', 'Helvetica', 'SF Pro Text',
  'SF Pro Display', 'Roboto', 'Noto Sans', 'Ubuntu', 'Cantarell', 'DejaVu Sans', 'Liberation Sans', 'Verdana',
  'Tahoma', 'Trebuchet MS', 'Gill Sans', 'Avenir Next', 'Fira Sans', 'Source Sans 3', 'Source Sans Pro',
  'Open Sans', 'Lato', 'Inter', 'IBM Plex Sans', 'Atkinson Hyperlegible', 'Lexend', 'OpenDyslexic', 'Georgia',
  'Times New Roman', 'Cambria', 'Palatino Linotype', 'Book Antiqua', 'Charter', 'Noto Serif', 'Merriweather',
  'Consolas', 'Cascadia Code', 'Cascadia Mono', 'Courier New', 'Lucida Console', 'SF Mono', 'Menlo', 'Monaco',
  'DejaVu Sans Mono', 'Liberation Mono', 'Ubuntu Mono', 'Fira Code', 'Fira Mono', 'JetBrains Mono',
  'Source Code Pro', 'IBM Plex Mono', 'Noto Sans Mono', 'Roboto Mono',
]

/** Local Font Access results grouped by family, de-duplicated and sorted. */
export function groupFamilies(fonts: { family: string }[]): string[] {
  const seen = new Map<string, string>()
  for (const { family } of fonts) {
    const name = sanitizeFamily(family)
    if (name && !seen.has(name.toLowerCase())) seen.set(name.toLowerCase(), name)
  }
  return [...seen.values()].sort((a, b) => a.localeCompare(b))
}
