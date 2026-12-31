import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './lib/motion'
import App from './App.tsx'
import { PageGuard } from './components/PageGuard'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <PageGuard><App /></PageGuard>
  </StrictMode>,
)
