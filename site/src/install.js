const controls = document.querySelector('#command-controls')
const action = document.querySelector('#install-action')
const shell = document.querySelector('#install-shell')
const version = document.querySelector('#install-version')
const help = document.querySelector('#install-help')
const copy = document.querySelector('#copy-command')
const status = document.querySelector('#copy-status')
const commands = [...document.querySelectorAll('#install pre code')]
const installHelp = help.textContent
const options = document.querySelector('#install-options')
const trigger = document.querySelector('#hero-install-trigger')
const panel = document.querySelector('#hero-install-panel')
const heroCommand = document.querySelector('#hero-command')
const heroCopy = document.querySelector('#hero-copy')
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
  shell.hidden = updating
  document.querySelector('#update-label').hidden = !updating
  version.parentElement.hidden = updating
  version.setAttribute('aria-invalid', String(!valid))
  help.textContent = updating
    ? 'Run this in the existing SongMirror installation directory that tracks latest.'
    : valid ? installHelp : 'Enter latest or a release number such as 0.2.9.'
  if (valid && !updating) selected.querySelector('.syntax-release').textContent = release
  clearTimeout(resetLabel)
  copy.disabled = !valid
  copy.textContent = 'Copy command'
  status.textContent = ''
}

if (/windows/i.test(navigator.userAgent)) shell.value = 'powershell-command'
heroCommand.replaceChildren(...Array.from(document.getElementById(shell.value).childNodes, node => node.cloneNode(true)))
document.querySelector('#hero-shell').textContent = shell.selectedOptions[0].textContent
trigger.setAttribute('role', 'button')
trigger.setAttribute('aria-controls', panel.id)
trigger.setAttribute('aria-expanded', 'false')
function showPanel(open) {
  panel.hidden = !open
  trigger.setAttribute('aria-expanded', String(open))
}
trigger.addEventListener('click', event => {
  event.preventDefault()
  showPanel(panel.hidden)
})
trigger.addEventListener('keydown', event => {
  if (event.key === ' ') {
    event.preventDefault()
    trigger.click()
  }
})
document.addEventListener('click', event => {
  if (!trigger.parentElement.contains(event.target)) showPanel(false)
})
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !panel.hidden) {
    showPanel(false)
    trigger.focus()
  }
})
panel.querySelector('a').addEventListener('click', () => {
  options.open = true
  showPanel(false)
  options.querySelector('summary').focus()
})
for (const label of document.querySelectorAll('.shell-label')) label.hidden = true
action.addEventListener('change', renderCommand)
shell.addEventListener('change', renderCommand)
version.addEventListener('input', renderCommand)
renderCommand()
controls.hidden = false
options.hidden = false
copy.hidden = !navigator.clipboard
heroCopy.hidden = !navigator.clipboard

async function copyCommand(button, code) {
  clearTimeout(resetLabel)
  try {
    await navigator.clipboard.writeText(code.textContent)
    button.textContent = 'Copied'
    status.textContent = 'Command copied.'
  } catch {
    const selection = window.getSelection()
    const range = document.createRange()
    range.selectNodeContents(code)
    selection.removeAllRanges()
    selection.addRange(range)
    button.textContent = 'Command selected'
    status.textContent = 'Use your browser’s copy command to copy the selection.'
  }
  resetLabel = setTimeout(() => {
    copy.textContent = 'Copy command'
    heroCopy.textContent = 'Copy command'
    status.textContent = ''
  }, 2500)
}
copy.addEventListener('click', () => copyCommand(copy, selected))
heroCopy.addEventListener('click', () => copyCommand(heroCopy, heroCommand))
