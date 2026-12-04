import './workflow.css'

const tones: Record<string, string> = {
  critical: 'negative', high: 'negative', rejected: 'negative', failed: 'negative',
  medium: 'warning', partial: 'warning', pending: 'warning', acknowledged: 'warning',
  approved: 'positive', resolved: 'positive', observed: 'positive', succeeded: 'positive',
}

export function StatusTag({ value, tone }: { value: string; tone?: 'positive' | 'warning' | 'negative' | 'neutral' }) {
  return <span className="workflow-status" data-tone={tone ?? tones[value] ?? 'neutral'}>{value.replaceAll('_', ' ')}</span>
}

export function WorkflowNav({ sections, label = 'Workflow sections' }: {
  sections: readonly (readonly [id: string, label: string])[]; label?: string
}) {
  return <nav className="panel workflow-nav" aria-label={label}>
    {sections.map(([id, title]) => <a key={id} href={'#' + id}>{title}</a>)}
  </nav>
}
