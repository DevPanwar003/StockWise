import { WorkspaceCurrencyProvider } from './ui/CurrencySelect'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { Capabilities } from './capabilities'
import { SessionGate } from './SessionGate'
import { App } from './App'
import './styles.css'

createRoot(document.getElementById('root')!).render(<BrowserRouter><SessionGate><Capabilities><WorkspaceCurrencyProvider><App /></WorkspaceCurrencyProvider></Capabilities></SessionGate></BrowserRouter>)
