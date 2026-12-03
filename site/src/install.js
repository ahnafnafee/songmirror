const status = document.querySelector('#copy-status')

for (const copyButton of document.querySelectorAll('button[data-copy]')) {
  const commands = document.getElementById(copyButton.dataset.copy)
  let resetLabel
  copyButton.hidden = !navigator.clipboard
  copyButton.addEventListener('click', async () => {
    clearTimeout(resetLabel)
    try {
      await navigator.clipboard.writeText(commands.textContent)
      copyButton.textContent = 'Copied'
      status.textContent = 'Installation command copied.'
    } catch {
      const selection = window.getSelection()
      const range = document.createRange()
      range.selectNodeContents(commands)
      selection.removeAllRanges()
      selection.addRange(range)
      copyButton.textContent = 'Command selected'
      status.textContent = 'Use your browser’s copy command to copy the selection.'
    }
    resetLabel = setTimeout(() => {
      copyButton.textContent = 'Copy command'
      status.textContent = ''
    }, 2500)
  })
}
