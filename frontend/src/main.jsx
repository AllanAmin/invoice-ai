import '@fontsource-variable/archivo/wdth.css'
import '@fontsource/kalam/400.css'
import '@fontsource/kalam/700.css'
import './style.css'

import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import App from './App.jsx'

createRoot(document.getElementById('root')).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
)
