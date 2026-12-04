import type { ReactNode } from 'react'

type Props = { title: string; kind?: 'empty' | 'error' | 'loading' | 'unavailable'; children?: ReactNode; icon?: ReactNode }

export function EvidenceState({ kind, children }: { kind: NonNullable<Props['kind']>; children: ReactNode }) {
  return <div className="evidence-state" data-state={kind}
    role={kind === 'error' ? 'alert' : kind === 'loading' ? 'status' : undefined}>{children}</div>
}

export function PageState({ title, kind = 'empty', children, icon }: Props) {
  return <section className="panel empty page-state" data-state={kind}
    role={kind === 'error' ? 'alert' : kind === 'loading' ? 'status' : undefined}>
    {icon && <span className="empty-icon">{icon}</span>}
    <h2>{title}</h2>
    {children}
  </section>
}
