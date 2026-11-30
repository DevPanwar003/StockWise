import { fields, type Mapping, type Preview } from './api'

export function MappingPanel({ mapping, preview, disabled, onChange }: {
  mapping: Mapping; preview: Preview; disabled: boolean; onChange: (mapping: Mapping) => void
}) {
  return <>
    <div className="dc-section-title">
      <h2>Map your columns</h2>
      <p>Check the suggested matches and assign any remaining required fields.</p>
    </div>
    <div className="dc-mapping">
      {fields.map(field => <label key={field.key} htmlFor={`map-${field.key}`}>
        <span>{field.name} <small>{field.required ? 'Required' : 'Optional'}</small></span>
        <select id={`map-${field.key}`} value={mapping[field.key] ?? ''} disabled={disabled}
          onChange={event => {
            const next = { ...mapping }
            if (event.target.value) next[field.key] = event.target.value
            else delete next[field.key]
            onChange(next)
          }}>
          <option value="">{field.required ? 'Choose a column' : 'Leave unmapped'}</option>
          {preview.columns.map(column => <option key={column} value={column}>{column}</option>)}
        </select>
        {field.key === 'inventory' && <small>{mapping.inventory
          ? `${mapping.inventory} selected as on-hand stock. Validation checks its values and conflicting counts.`
          : 'Inventory unmapped. Select an on-hand count if available.'}
          {!!preview.inventory_candidates?.length && ` Header matches: ${preview.inventory_candidates.map(
            item => `${item.column} (${Math.round(item.confidence * 100)}% name match)`).join(', ')}.`}</small>}
      </label>)}
    </div>
    <section className="dc-preview" aria-labelledby="preview-heading">
      <h3 id="preview-heading">CSV preview</h3>
      <p>First {preview.rows.length} records. Long values are shortened for display.</p>
      <div className="table-scroll dc-table" tabIndex={0} role="region" aria-label="CSV preview table">
        <table>
          <thead><tr><th scope="col">Record</th>{preview.columns.map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>
          <tbody>{preview.rows.map(row => <tr key={row.record}>
            <th scope="row">{row.record}</th>{row.values.map((value, index) => <td key={index}>{value || <span className="dc-muted">Empty</span>}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
    </section>
  </>
}

