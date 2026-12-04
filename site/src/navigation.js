const toggle = document.querySelector('.nav-toggle')
const navigation = document.getElementById(toggle.getAttribute('aria-controls'))

function setExpanded(expanded) {
  toggle.setAttribute('aria-expanded', String(expanded))
}

toggle.addEventListener('click', () => setExpanded(toggle.getAttribute('aria-expanded') === 'false'))
document.addEventListener('click', event => {
  if (!toggle.contains(event.target) && (!navigation.contains(event.target) || event.target.closest('a'))) {
    setExpanded(false)
  }
})
toggle.parentElement.addEventListener('keydown', event => {
  if (event.key === 'Escape' && toggle.getAttribute('aria-expanded') === 'true') {
    setExpanded(false)
    toggle.focus()
  }
})
matchMedia('(min-width: 46rem)').addEventListener('change', () => setExpanded(false))

toggle.hidden = false
