import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'

const ReadOnlyContext = createContext(false)

export function Capabilities({ children }: { children: ReactNode }) {
  const [readOnly, setReadOnly] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    void fetch('/api/capabilities', { signal: controller.signal })
      .then(response => response.ok && response.headers.get('content-type')?.includes('application/json') ? response.json() : null)
      .then(payload => { if (!controller.signal.aborted) setReadOnly(payload?.read_only === true) })
      .catch(() => { /* Read-only mode is always enforced by the API. */ })
    return () => controller.abort()
  }, [])
  return <ReadOnlyContext.Provider value={readOnly}>{children}</ReadOnlyContext.Provider>
}

export const useReadOnly = () => useContext(ReadOnlyContext)

