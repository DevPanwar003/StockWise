import { Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { units } from '../demand-analytics/api'

export type Daily = { date: string; opening: number; confirmed: number; purchased: number; transfer_in: number;
  transfer_out: number; demand: number; fulfilled: number; unmet: number; closing: number }
type Rows = { daily?: Daily[] }[]

export function ScenarioChart({ baseline, modified, days }: { baseline: Rows; modified: Rows; days: number }) {
  if (!baseline.length || ![...baseline, ...modified].every(row => row.daily?.length === days)) return null
  const data = Array.from({ length: days }, (_, index) => ({
    day: index + 1,
    baselineStock: baseline.reduce((total, row) => total + row.daily![index].closing, 0),
    modifiedStock: modified.reduce((total, row) => total + row.daily![index].closing, 0),
    baselineUnmet: baseline.reduce((total, row) => total + row.daily![index].unmet, 0),
    modifiedUnmet: modified.reduce((total, row) => total + row.daily![index].unmet, 0),
  }))
  return <div aria-label="Daily scenario stock and unmet demand chart" role="region">
    <ResponsiveContainer width="100%" height={260}>
      <LineChart data={data} margin={{ right: 18, top: 10 }}>
        <XAxis dataKey="day" /><YAxis width={45} /><Tooltip formatter={value => units(Number(value))} /><Legend />
        <Line dataKey="baselineStock" name="Baseline closing" stroke="#5b8def" dot={false} />
        <Line dataKey="modifiedStock" name="Modified closing" stroke="#12a78b" dot={false} />
        <Line dataKey="baselineUnmet" name="Baseline unmet" stroke="#bf73de" strokeDasharray="4 3" dot={false} />
        <Line dataKey="modifiedUnmet" name="Modified unmet" stroke="#e3944b" strokeDasharray="4 3" dot={false} />
      </LineChart>
    </ResponsiveContainer>
  </div>
}

export function DailyProjection({ label, rows }: { label: string; rows?: Daily[] }) {
  return <details><summary>{label} daily projection</summary>
    {!rows?.length ? <p>Daily projection unavailable for this series.</p> :
      <div className="table-scroll da-table sc-table" role="region" aria-label={label + ' daily inventory'} tabIndex={0}>
        <table><thead><tr><th>Date</th><th>Opening</th><th>Confirmed receipts</th><th>New purchases</th>
          <th>Transfer in</th><th>Transfer out</th><th>Demand</th><th>Fulfilled</th><th>Unmet</th><th>Closing</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.date}><th scope="row">{row.date}</th>
            {[row.opening, row.confirmed, row.purchased, row.transfer_in, row.transfer_out,
              row.demand, row.fulfilled, row.unmet, row.closing].map((value, i) => <td key={i}>{units(value)}</td>)}</tr>)}</tbody></table>
      </div>}
  </details>
}
