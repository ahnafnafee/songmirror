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
  if (mode === 'dark') root.classList.add('dark')
  root.style.colorScheme = mode
  if (appearance.font === 'system') root.setAttribute('data-font', 'system')
  var tokens = vars && typeof vars[mode] === 'object' ? vars[mode] : {}
  var name = /^--(color|radius)-[a-z0-9-]{1,40}$/
  var value = /^(#[0-9a-f]{6}|rgb\(\d{1,3} \d{1,3} \d{1,3} \/ 0?\.\d{1,3}\)|\d{1,2}px)$/i
  for (var key in tokens) {
    if (Object.prototype.hasOwnProperty.call(tokens, key) && name.test(key) && typeof tokens[key] === 'string' && value.test(tokens[key])) {
      root.style.setProperty(key, tokens[key])
    }
  }
})()
