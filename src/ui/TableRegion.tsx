import type { ReactNode } from 'react'

export function TableRegion({ label, children, className = '' }: { label: string; children: ReactNode; className?: string }) {
  return <div className={'table-scroll ' + className} role="region" aria-label={label} tabIndex={0}>{children}</div>
}
