/** Browser side of the font picker: uploaded font files in IndexedDB, FontFace
 * registration, and discovery of installed families. */
import { COMMON_FAMILIES, PROBE, detectFont, groupFamilies, isMonospace, uploadFamily } from './fonts.ts'
import type { FontFormat } from './fonts.ts'

const DB = 'songmirror-fonts'
const STORE = 'files'

interface StoredFont {
  id: string
  format: FontFormat
  data: ArrayBuffer
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1)
    request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: 'id' })
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

async function run<T>(mode: IDBTransactionMode, body: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDb()
  try {
    return await new Promise<T>((resolve, reject) => {
      const request = body(db.transaction(STORE, mode).objectStore(STORE))
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(request.error)
    })
  } finally {
    db.close()
  }
}

export const saveFontFile = (font: StoredFont) => run('readwrite', (store) => store.put(font))
export const deleteFontFile = (id: string) => run('readwrite', (store) => store.delete(id))
const readFontFile = (id: string) => run<StoredFont | undefined>('readonly', (store) => store.get(id))

const loaded = new Map<string, FontFace>()

/** Registers an uploaded font under its private family name. Text renders in
 * the fallback stack first and swaps once the face is ready. */
export async function loadUploadedFont(id: string, data?: ArrayBuffer): Promise<boolean> {
  if (loaded.has(id)) return true
  try {
    const bytes = data ?? (await readFontFile(id))?.data
    if (!bytes) return false
    const face = new FontFace(uploadFamily(id), bytes, { display: 'swap' })
    await face.load()
    document.fonts.add(face)
    loaded.set(id, face)
    return true
  } catch {
    return false
  }
}

export function unloadUploadedFont(id: string) {
  const face = loaded.get(id)
  if (face) document.fonts.delete(face)
  loaded.delete(id)
}

let context: CanvasRenderingContext2D | null = null
function measureText(font: string, text: string): number {
  context ??= document.createElement('canvas').getContext('2d')
  if (!context) return 0
  context.font = font
  return context.measureText(text).width
}

/** Canvas width comparison against the generic families; document.fonts.check
 * cannot answer this, because it reports true for any family it cannot find. */
export const isInstalled = (family: string) => detectFont(family, (font) => measureText(font, PROBE))
export const isMonospaced = (family: string) => isMonospace(family, measureText)

type LocalFontWindow = Window & { queryLocalFonts?: () => Promise<{ family: string }[]> }

export const canQueryLocalFonts = () => typeof (window as LocalFontWindow).queryLocalFonts === 'function'

/** Every installed family via the Local Font Access API (needs a user gesture
 * and a secure context), or null when it is missing or permission is denied. */
export async function queryInstalledFamilies(): Promise<string[] | null> {
  const query = (window as LocalFontWindow).queryLocalFonts
  if (typeof query !== 'function') return null
  try {
    return groupFamilies(await query.call(window))
  } catch {
    return null
  }
}

/** The curated list, reduced to families this device actually has. */
export function detectCommonFamilies(): string[] {
  return COMMON_FAMILIES.filter(isInstalled)
}
