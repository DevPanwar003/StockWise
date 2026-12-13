import type { PlanningScope } from './planningContext'

export function PlanningContextNote({ scope, warning }: { scope?: PlanningScope; warning?: string }) {
  if (warning) return <p role="status">{warning}</p>
  if (!scope) return null
  return <p className="da-panel-note">From your previous screen · {scope.product} / {scope.store ?? 'No store'} · Dataset v{scope.version}
    {scope.origin && ' · Linked forecast date ' + scope.origin}. Review current evidence before acting.</p>
}
