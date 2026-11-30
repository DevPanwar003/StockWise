import { useState } from 'react'
import { type Report } from './api'

const issueNames: Record<string, string> = {
  missing: 'Missing values',
  duplicate: 'Duplicate records',
  invalid_date: 'Invalid date values',
  negative_sales: 'Negative sales',
  non_numeric: 'Non-numeric values',
  invalid_discount: 'Invalid discount values',
  invalid_price: 'Invalid price values',
  date_gap: 'Date gaps',
  outlier: 'Outliers',
  identifier_variant: 'Inconsistent identifiers',
  negative_inventory: 'Negative inventory',
  invalid_inventory: 'Invalid inventory values',
  conflicting_inventory: 'Conflicting inventory snapshots',
  invalid_promotion: 'Invalid promotion values',
}

export const number = (value: number) => value.toLocaleString()

export function QualityReport({ report }: { report: Report }) {
  const [selected, setSelected] = useState(report.distributions[0]?.column ?? '')
  const distribution = report.distributions.find(item => item.column === selected)
  const metrics = [
    ['Rows', number(report.row_count)], ['Columns', number(report.column_count)],
    ['Products', number(report.products)], ['Stores', report.stores === null ? 'Unmapped' : number(report.stores)],
    ['Exact duplicates', number(report.duplicates)], ['Missing calendar days', number(report.gap_days)],
  ]

  return <>
    <div className="dc-section-title">
      <h2>Validation and quality report</h2>
      <p>{report.date_min ? `Observed date range · ${report.date_min} to ${report.date_max}` : 'No valid dates found.'}</p>
    </div>
    <div className="dc-metrics">{metrics.map(([label, value]) => <div key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>
    <p className={`dc-notice ${report.usable_rows === report.row_count ? 'dc-positive' : ''}`} role="status">
      {number(report.usable_rows)} of {number(report.row_count)} records meet the required field rules.
      {report.issues.length === 0 ? ' No quality issues were found.' : ' Review the findings before confirming.'}
    </p>
    <section className="dc-report-section" aria-labelledby="issues-heading">
      <h3 id="issues-heading">Quality findings</h3>
      {report.issues.length === 0 ? <p>No findings for the checks run.</p> : <>
        <p>Counts are per check. One record can appear under several findings. Date gaps count calendar days.</p>
        <div className="table-scroll dc-table" tabIndex={0} role="region" aria-label="Quality findings table">
          <table><thead><tr><th scope="col">Finding</th><th scope="col">Column</th><th scope="col">Level</th><th scope="col">Count</th><th scope="col">Record examples</th></tr></thead>
            <tbody>{report.issues.map(issue => <tr key={JSON.stringify([issue.code, issue.column])}>
              <th scope="row">{issueNames[issue.code] ?? issue.code}</th><td>{issue.column ?? 'Across columns'}</td>
              <td><span className={`severity ${issue.severity === 'error' ? 'high' : 'warning'}`}>{issue.severity === 'error' ? 'Error' : 'Review'}</span></td>
              <td>{number(issue.count)}</td>
              <td><details><summary>View {issue.examples.length} {issue.examples.length === 1 ? 'example' : 'examples'}</summary>
                <ul>{issue.examples.map((example, index) => <li key={index}>
                  <strong>{example.record === null ? 'Date span' : `Record ${example.record}`}</strong>
                  {example.value && <code>{example.value}</code>}<span>{example.detail}</span>
                </li>)}</ul>
              </details></td>
            </tr>)}</tbody>
          </table>
        </div>
      </>}
    </section>
    <div className="dc-profile-detail">
      <section className="dc-report-section" aria-labelledby="missing-heading">
        <h3 id="missing-heading">Missing values</h3>
        <p>Blank or whitespace-only cells by source column.</p>
        <dl className="dc-missing">{report.missing.map(item => <div key={item.column}><dt>{item.column}</dt><dd>{number(item.count)}</dd></div>)}</dl>
      </section>
      <section className="dc-report-section" aria-labelledby="distribution-heading">
        <h3 id="distribution-heading">Column distribution</h3>
        <label className="dc-distribution-select"><span>Source column</span>
          <select value={selected} onChange={event => setSelected(event.target.value)}>
            {report.distributions.map(item => <option value={item.column} key={item.column}>{item.column}</option>)}
          </select>
        </label>
        {distribution && <div className="dc-distribution">
          <p>{distribution.kind === 'numeric' ? 'Valid values in numeric bins' : distribution.kind === 'date' ? 'Valid dates by month' : 'Most frequent nonempty values'}
            {distribution.partial && ' · Showing a subset'}</p>
          {distribution.values.length === 0 ? <p>No values to chart.</p> : <ul>
            {distribution.values.map((item, index) => <li key={index}>
              <div><span>{item.label}</span><strong>{number(item.count)}</strong></div>
              <meter aria-label={`${item.label} count`} min={0} max={Math.max(1, ...distribution.values.map(value => value.count))} value={item.count} />
            </li>)}
          </ul>}
        </div>}
      </section>
    </div>
  </>
}


