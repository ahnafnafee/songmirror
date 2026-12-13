import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

// Bundled fonts (no runtime CDN). Google Sans Flex is one variable file
// spanning the weight and width axes, so UI text and the stretched "display
// voice" (.text-display in index.css) come from the same face. Google Sans
// Code covers counts, codes and timestamps.
import '@fontsource-variable/google-sans-flex/standard.css'
import '@fontsource-variable/google-sans-code/wght.css'

import App from './App.tsx'
import { initializeI18n } from './i18n'
import './index.css'
import { initAppearance } from './lib/appearance'

initAppearance()

void initializeI18n().then(() => createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>,
))
