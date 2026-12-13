// Parses what a user copies from a browser's Network panel: either a raw
// "Copy request headers" block or a "Copy as cURL" command (bash or cmd), and
// maps the headers it finds onto account fields.

// Which request header fills which field, and how to clean the value (e.g.
// stripping a "Bearer " prefix). Nothing here hardcodes a provider id, so any
// token_paste provider that reuses these field keys gets the paste box.
export const HEADER_PASTE_SOURCES: Record<string, { headerName: string; clean?: (value: string) => string }> = {
  APPLE_BEARER_TOKEN: { headerName: 'authorization', clean: (v) => v.replace(/^bearer\s+/i, '').trim() },
  APPLE_USER_TOKEN: { headerName: 'media-user-token' },
}

// Fields read from the request URL of a cURL paste. Only the explicit
// /catalog/<cc>/ path segment counts; the `l=` language hint is not a storefront.
const URL_PASTE_SOURCES: Record<string, (url: string) => string | undefined> = {
  APPLE_STOREFRONT: (url) => /\/catalog\/([a-z]{2})(?:\/|$|\?)/i.exec(url)?.[1].toLowerCase(),
}

export function hasHeaderPasteFields(keys: string[]): boolean {
  return keys.some((key) => HEADER_PASTE_SOURCES[key])
}

/** Splits a shell command into words, honoring bash quoting: '...', "...",
 * $'...' and backslash escapes. Line continuations must already be removed. */
function shellWords(command: string): string[] {
  const words: string[] = []
  let word = ''
  let inWord = false
  let i = 0
  const ansiEscapes: Record<string, string> = { n: '\n', t: '\t', r: '\r', '\\': '\\', "'": "'", '"': '"' }
  while (i < command.length) {
    const c = command[i]
    if (/\s/.test(c)) {
      if (inWord) words.push(word)
      word = ''
      inWord = false
      i++
      continue
    }
    inWord = true
    if (c === '$' && command[i + 1] === "'") {
      i += 2
      while (i < command.length && command[i] !== "'") {
        if (command[i] === '\\' && i + 1 < command.length) {
          const next = command[i + 1]
          const hex = next === 'x' ? /^[0-9a-f]{1,2}/i.exec(command.slice(i + 2)) : null
          if (hex) {
            word += String.fromCharCode(parseInt(hex[0], 16))
            i += 2 + hex[0].length
          } else {
            word += ansiEscapes[next] ?? '\\' + next
            i += 2
          }
        } else word += command[i++]
      }
      i++
    } else if (c === "'") {
      const end = command.indexOf("'", i + 1)
      const stop = end === -1 ? command.length : end
      word += command.slice(i + 1, stop)
      i = stop + 1
    } else if (c === '"') {
      i++
      while (i < command.length && command[i] !== '"') {
        if (command[i] === '\\' && '"\\$`'.includes(command[i + 1] ?? '')) {
          word += command[i + 1]
          i += 2
        } else word += command[i++]
      }
      i++
    } else if (c === '\\' && i + 1 < command.length) {
      word += command[i + 1]
      i += 2
    } else {
      word += c
      i++
    }
  }
  if (inWord) words.push(word)
  return words
}

/** Turns a "Copy as cURL (cmd)" command into bash syntax: drop `^` line
 * continuations, then unescape `^x` to `x`. What remains uses "..." quoting
 * with backslash escapes, which shellWords understands. */
function cmdToBash(command: string): string {
  return command.replace(/\^\r?\n/g, ' ').replace(/\^([\s\S])/g, '$1')
}

function parseCurl(raw: string): { headers: Map<string, string>; url?: string } {
  const isCmd = /\^"/.test(raw) || /\s\^\r?\n/.test(raw)
  const command = isCmd ? cmdToBash(raw) : raw.replace(/\\\r?\n/g, ' ')
  const words = shellWords(command)
  const headers = new Map<string, string>()
  let url: string | undefined
  for (let i = 1; i < words.length; i++) {
    const word = words[i]
    let header: string | undefined
    if (word === '-H' || word === '--header') header = words[++i]
    else if (word.startsWith('--header=')) header = word.slice('--header='.length)
    else if (word === '-b' || word === '--cookie' || word === '-d' || word.startsWith('--data') || word === '-X' || word === '--request') i++
    else if (word === '--url') url ??= words[++i]
    else if (!url && /^https?:\/\//i.test(word)) url = word
    if (header === undefined) continue
    const colon = header.indexOf(':')
    if (colon <= 0) continue
    const name = header.slice(0, colon).trim().toLowerCase()
    if (!headers.has(name)) headers.set(name, header.slice(colon + 1).trim())
  }
  return { headers, url }
}

function parseHeaderBlock(raw: string): Map<string, string> {
  const headers = new Map<string, string>()
  for (const line of raw.split(/\r?\n/)) {
    const m = /^\s*([^:]+):\s*(.+?)\s*$/.exec(line)
    if (!m) continue
    headers.set(m[1].trim().toLowerCase(), m[2].trim())
  }
  return headers
}

/** Parses a pasted header block or cURL command for whichever field keys
 * `fieldKeys` lists. Returns the values to fill and which keys matched, so
 * the caller can confirm either way. */
export function parseHeaderPaste(raw: string, fieldKeys: string[]): { values: Record<string, string>; matchedKeys: string[] } {
  if (!hasHeaderPasteFields(fieldKeys)) return { values: {}, matchedKeys: [] }

  const { headers, url } = /^\s*curl(?:\.exe)?\s/i.test(raw) ? parseCurl(raw) : { headers: parseHeaderBlock(raw), url: undefined }

  const values: Record<string, string> = {}
  const matchedKeys: string[] = []
  for (const key of fieldKeys) {
    const source = HEADER_PASTE_SOURCES[key]
    const headerValue = source && headers.get(source.headerName)
    const value = headerValue !== undefined && headerValue !== ''
      ? (source.clean ? source.clean(headerValue) : headerValue)
      : url && URL_PASTE_SOURCES[key]?.(url)
    if (!value) continue
    values[key] = value
    matchedKeys.push(key)
  }
  return { values, matchedKeys }
}
