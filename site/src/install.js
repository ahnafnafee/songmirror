const controls = document.querySelector('#command-controls')
const action = document.querySelector('#install-action')
const shell = document.querySelector('#install-shell')
const version = document.querySelector('#install-version')
const help = document.querySelector('#install-help')
const copy = document.querySelector('#copy-command')
const status = document.querySelector('#copy-status')
const commands = [...document.querySelectorAll('#install pre code')]
const templates = new Map(commands.map(command => [command.id, command.textContent]))
const installHelp = help.textContent
let selected
let resetLabel

function renderCommand() {
  const updating = action.value === 'update'
  const release = version.value.trim()
  const valid = updating || /^(latest|v?[0-9]+\.[0-9]+\.[0-9]+)$/.test(release)
  selected = document.getElementById(updating ? 'update-command' : shell.value)
  for (const command of commands) {
    command.closest('pre').parentElement.hidden = command !== selected || !valid
  }
  shell.parentElement.hidden = updating
  version.parentElement.hidden = updating
  version.setAttribute('aria-invalid', String(!valid))
  help.textContent = updating
    ? 'Run this in the existing SongMirror installation directory that tracks latest.'
    : valid ? installHelp : 'Enter latest or a release number such as 0.2.9.'
  if (valid) selected.textContent = templates.get(selected.id).replace(/ latest$/, ' ' + release)
  clearTimeout(resetLabel)
  copy.disabled = !valid
  copy.textContent = 'Copy command'
  status.textContent = ''
}

if (/windows/i.test(navigator.userAgent)) shell.value = 'powershell-command'
for (const label of document.querySelectorAll('.shell-label')) label.hidden = true
action.addEventListener('change', renderCommand)
shell.addEventListener('change', renderCommand)
version.addEventListener('input', renderCommand)
renderCommand()
controls.hidden = false
copy.hidden = !navigator.clipboard

copy.addEventListener('click', async () => {
  clearTimeout(resetLabel)
  try {
    await navigator.clipboard.writeText(selected.textContent)
    copy.textContent = 'Copied'
    status.textContent = 'Command copied.'
  } catch {
    const selection = window.getSelection()
    const range = document.createRange()
    range.selectNodeContents(selected)
    selection.removeAllRanges()
    selection.addRange(range)
    copy.textContent = 'Command selected'
    status.textContent = 'Use your browser’s copy command to copy the selection.'
  }
  resetLabel = setTimeout(() => {
    copy.textContent = 'Copy command'
    status.textContent = ''
  }, 2500)
})
