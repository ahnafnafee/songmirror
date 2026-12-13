/** Pure color math for theming: parsing, WCAG contrast, and OKLCH lightness
 * adjustment. No DOM access, so it runs in the Node unit tests unchanged. */

export interface Rgb {
  r: number // 0-255
  g: number
  b: number
  a: number // 0-1
}

const MAX_INPUT = 64
const NUMBER = /^[-+]?(?:\d+(?:\.\d*)?|\.\d+)(%|deg)?$/

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/** Splits `name(a b c / d)` or `name(a, b, c, d)` into numeric tokens, or null. */
function functionArgs(input: string, names: string[]): string[] | null {
  const match = /^([a-z]+)\((.*)\)$/i.exec(input)
  if (!match || !names.includes(match[1].toLowerCase())) return null
  const parts = match[2].trim().split(/\s*[,/]\s*|\s+/)
  return parts.every((part) => NUMBER.test(part)) ? parts : null
}

function alphaOf(token: string | undefined): number | null {
  if (token === undefined) return 1
  const value = parseFloat(token)
  return clamp(token.endsWith('%') ? value / 100 : value, 0, 1)
}

/** Accepts only well-formed hex (#rgb, #rgba, #rrggbb, #rrggbbaa), rgb()/rgba()
 * and oklch() values. Anything else, including named colors, returns null. */
export function parseColor(raw: string): Rgb | null {
  if (typeof raw !== 'string' || raw.length > MAX_INPUT) return null
  const input = raw.trim()
  const hex = /^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i.exec(input)
  if (hex) {
    let digits = hex[1]
    if (digits.length <= 4) digits = [...digits].map((d) => d + d).join('')
    const n = (i: number) => parseInt(digits.slice(i, i + 2), 16)
    return { r: n(0), g: n(2), b: n(4), a: digits.length === 8 ? n(6) / 255 : 1 }
  }
  const rgb = functionArgs(input, ['rgb', 'rgba'])
  if (rgb && (rgb.length === 3 || rgb.length === 4) && rgb.slice(0, 3).every((p) => !p.endsWith('deg'))) {
    const channel = (p: string) => clamp(p.endsWith('%') ? (parseFloat(p) / 100) * 255 : parseFloat(p), 0, 255)
    const a = alphaOf(rgb[3])
    return a === null ? null : { r: channel(rgb[0]), g: channel(rgb[1]), b: channel(rgb[2]), a }
  }
  const lch = functionArgs(input, ['oklch'])
  if (lch && (lch.length === 3 || lch.length === 4)) {
    const l = lch[0].endsWith('%') ? parseFloat(lch[0]) / 100 : parseFloat(lch[0])
    const c = lch[1].endsWith('%') ? (parseFloat(lch[1]) / 100) * 0.4 : parseFloat(lch[1])
    const a = alphaOf(lch[3])
    if (a === null || lch[0].endsWith('deg') || lch[1].endsWith('deg') || lch[2].endsWith('%')) return null
    return { ...fromOklch(clamp(l, 0, 1), Math.max(0, c), parseFloat(lch[2])), a }
  }
  return null
}

export function toHex({ r, g, b }: Rgb): string {
  return '#' + [r, g, b].map((v) => Math.round(clamp(v, 0, 255)).toString(16).padStart(2, '0')).join('')
}

export function withAlpha({ r, g, b }: Rgb, alpha: number): string {
  return `rgb(${Math.round(r)} ${Math.round(g)} ${Math.round(b)} / ${alpha})`
}

const toLinear = (v: number) => {
  const c = v / 255
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}
const fromLinear = (v: number) => 255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055)

/** WCAG 2 relative luminance. */
export function luminance(color: Rgb): number {
  return 0.2126 * toLinear(color.r) + 0.7152 * toLinear(color.g) + 0.0722 * toLinear(color.b)
}

export function contrast(a: Rgb, b: Rgb): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

export function isDark(color: Rgb): boolean {
  return luminance(color) < 0.18
}

/** Linear sRGB interpolation: t=0 is `a`, t=1 is `b`. */
export function mix(a: Rgb, b: Rgb, t: number): Rgb {
  return { r: a.r + (b.r - a.r) * t, g: a.g + (b.g - a.g) * t, b: a.b + (b.b - a.b) * t, a: 1 }
}

export function toOklch(color: Rgb): { l: number; c: number; h: number } {
  const [r, g, b] = [color.r, color.g, color.b].map(toLinear)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s
  return { l: L, c: Math.hypot(A, B), h: (Math.atan2(B, A) * 180) / Math.PI }
}

function oklchToLinear(l: number, c: number, h: number): [number, number, number] {
  const rad = (h * Math.PI) / 180
  const A = c * Math.cos(rad)
  const B = c * Math.sin(rad)
  const l3 = (l + 0.3963377774 * A + 0.2158037573 * B) ** 3
  const m3 = (l - 0.1055613458 * A - 0.0638541728 * B) ** 3
  const s3 = (l - 0.0894841775 * A - 1.291485548 * B) ** 3
  return [
    4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3,
    -1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3,
    -0.0041960863 * l3 - 0.7034186147 * m3 + 1.707614701 * s3,
  ]
}

/** OKLCH to sRGB, reducing chroma (not clipping channels) to stay in gamut so
 * the hue survives. */
export function fromOklch(l: number, c: number, h: number): Rgb {
  const inGamut = (rgb: number[]) => rgb.every((v) => v >= -0.0001 && v <= 1.0001)
  let linear = oklchToLinear(l, c, h)
  if (!inGamut(linear)) {
    let lo = 0
    let hi = c
    for (let i = 0; i < 24; i++) {
      const mid = (lo + hi) / 2
      if (inGamut(oklchToLinear(l, mid, h))) lo = mid
      else hi = mid
    }
    linear = oklchToLinear(l, lo, h)
  }
  const [r, g, b] = linear.map((v) => clamp(fromLinear(clamp(v, 0, 1)), 0, 255))
  return { r, g, b, a: 1 }
}

/** Moves OKLCH lightness by `delta` (positive = lighter), keeping hue. */
export function shiftLightness(color: Rgb, delta: number): Rgb {
  const { l, c, h } = toOklch(color)
  return fromOklch(clamp(l + delta, 0, 1), c, h)
}

const minContrast = (color: Rgb, against: Rgb[]) => Math.min(...against.map((other) => contrast(color, other)))

/** Returns `color` unchanged when it already reaches `ratio` against every
 * color in `against`; otherwise the nearest color of the same hue (by OKLCH
 * lightness) that does. When no lightness reaches the ratio, returns the
 * best extreme and `ok: false`. */
export function ensureContrast(color: Rgb, against: Rgb[], ratio: number): { color: Rgb; adjusted: boolean; ok: boolean } {
  // Compare 8-bit values so a later hex serialization cannot dip below the ratio.
  const round = ({ r, g, b }: Rgb): Rgb => ({ r: Math.round(r), g: Math.round(g), b: Math.round(b), a: 1 })
  const opaque = round(color)
  if (minContrast(opaque, against) >= ratio) return { color: opaque, adjusted: false, ok: true }
  const { l, c, h } = toOklch(opaque)
  const goal = ratio
  const candidates: Rgb[] = []
  for (const target of [0, 1]) {
    if (minContrast(fromOklch(target, c, h), against) < goal) continue
    // Bisect between the original lightness (fails) and the extreme (passes).
    let fail = l
    let pass = target
    for (let i = 0; i < 30; i++) {
      const mid = (fail + pass) / 2
      if (minContrast(fromOklch(mid, c, h), against) >= goal) pass = mid
      else fail = mid
    }
    // Rounding to 8-bit channels can still dip below; step further until it holds.
    let best = round(fromOklch(pass, c, h))
    for (let step = 0; step < 50 && minContrast(best, against) < ratio; step++) {
      pass += (target - pass) * 0.1
      best = round(fromOklch(pass, c, h))
    }
    candidates.push(best)
  }
  if (!candidates.length) {
    const extremes = [fromOklch(0, 0, 0), fromOklch(1, 0, 0)]
    const best = extremes.sort((x, y) => minContrast(y, against) - minContrast(x, against))[0]
    return { color: best, adjusted: true, ok: false }
  }
  const distance = (candidate: Rgb) => Math.abs(toOklch(candidate).l - l)
  candidates.sort((x, y) => distance(x) - distance(y))
  return { color: candidates[0], adjusted: true, ok: true }
}
