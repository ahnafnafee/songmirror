// Applies the saved appearance before React paints, under the app's script
// policy. src/lib/appearance.ts computes and caches the values; this file only
// replays them, accepting nothing but plain colors and pixel lengths.
;(function () {
  var root = document.documentElement
  var appearance = {}
  var vars = {}
  try {
    appearance = JSON.parse(localStorage.getItem('songmirror-appearance') || '{}') || {}
    vars = JSON.parse(localStorage.getItem('songmirror-theme-vars') || '{}') || {}
  } catch {}
  var mode = appearance.mode
  if (mode !== 'light' && mode !== 'dark' && mode !== 'system') {
    try {
      mode = localStorage.getItem('songmirror-theme') === 'light' ? 'light' : 'dark'
    } catch {
      mode = 'dark'
    }
  }
  if (mode === 'system') mode = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  if (vars && vars.force === 'dark') mode = 'dark'
  if (mode === 'dark') root.classList.add('dark')
  root.style.colorScheme = mode
  // The "-more" form exists only when the user lets the OS contrast setting apply.
  var key = mode
  if (vars && vars[mode + '-more'] && window.matchMedia('(prefers-contrast: more)').matches) key = mode + '-more'
  if (vars && Array.isArray(vars.high) && vars.high.indexOf(key) >= 0) root.setAttribute('data-contrast', 'high')
  var tokens = vars && typeof vars[key] === 'object' ? vars[key] : {}
  var name = /^--(color|radius|focus)-[a-z0-9-]{1,40}$/
  var value = /^(#[0-9a-f]{6}|rgb\(\d{1,3} \d{1,3} \d{1,3} \/ 0?\.\d{1,3}\)|\d{1,2}px)$/i
  // Font stacks: one quoted family without quote, escape or CSS syntax
  // characters, then the authored fallback stack. Uploaded faces load later.
  var fontName = /^--font-(sans|mono)$/
  var fontValue = /^("[^"\\;{}()<>\n]{1,64}", )?var\(--font-(system|mono-fallback)\)$/
  for (var key in tokens) {
    if (!Object.prototype.hasOwnProperty.call(tokens, key) || typeof tokens[key] !== 'string') continue
    if ((name.test(key) && value.test(tokens[key])) || (fontName.test(key) && fontValue.test(tokens[key]))) {
      root.style.setProperty(key, tokens[key])
      if (key === '--font-sans') root.setAttribute('data-font', 'custom')
    }
  }
})()
