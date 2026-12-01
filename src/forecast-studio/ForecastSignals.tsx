import { units } from '../demand-analytics/api'
import type { Monitoring } from '../model-lab/api'

const labels: Record<string, string> = {
  demand: 'Demand level', intermittency: 'Zero-demand share', error: 'Forecast error', bias: 'Forecast bias',
}

export function ForecastSignals({ signals }: { signals: Monitoring }) {
  const entries = Object.entries(signals)
  return <div className="da-panel-note">
    <strong>Drift monitoring</strong>
    {entries.length ? <ul>{entries.map(([key, signal]) => <li key={key}>
      {labels[key] ?? key} · {signal.status.replaceAll('_', ' ')}
      {signal.status === 'detected' && signal.value !== null && (key === 'intermittency'
        ? ` (${units(signal.value * 100)} percentage points)` : ` (${units(signal.value)} units)`)}. {signal.reason}
    </li>)}</ul> : <p>Insufficient evidence. Train a new run to obtain monitoring results.</p>}
  </div>
}
