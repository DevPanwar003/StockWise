import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { Capabilities } from './capabilities'
import { App } from './App'
import './styles.css'

createRoot(document.getElementById('root')!).render(<BrowserRouter><Capabilities><App /></Capabilities></BrowserRouter>)

