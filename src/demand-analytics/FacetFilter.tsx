import { useEffect, useId, useRef, useState } from 'react'
import { ChevronDown, Search } from 'lucide-react'
import { loadOptions, type Dimension, type Filters, type Options } from './api'

export function FacetFilter({ dimension, label, version, filters, enabled, onChange }: {
  dimension: Dimension; label: string; version: number; filters: Filters; enabled: boolean;
  onChange: (value?: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [offset, setOffset] = useState(0)
  const [result, setResult] = useState<Options | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const id = useId()
  const wrapper = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const value = filters[dimension]
  const allLabel = dimension === 'category' ? 'All categories' : 'All ' + label.toLowerCase() + 's'

  useEffect(() => {
    if (!open || !enabled) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void loadOptions(filters, version, dimension, text, offset, controller.signal)
        .then(next => {
          if (!controller.signal.aborted) setResult(previous => offset && previous ? { ...next, values: [...previous.values, ...next.values] } : next)
        })
        .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 180)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [open, enabled, version, filters, dimension, text, offset, retry])

  useEffect(() => {
    if (!open) return
    search.current?.focus()
    function dismiss(event: PointerEvent) {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [open])

  function close() {
    setOpen(false)
    trigger.current?.focus()
  }

  function resetSearch(query: string) {
    setText(query)
    setOffset(0)
    setResult(null)
    setError('')
    setLoading(true)
  }

  function select(next?: string) {
    close()
    onChange(next)
  }

  return <div ref={wrapper} className="da-facet" onKeyDown={event => {
    if (event.key === 'Escape' && open) { event.stopPropagation(); close() }
  }}>
    <span id={`${id}-label`}>{label}</span>
    <button type="button" ref={trigger} aria-labelledby={`${id}-label ${id}-value`} aria-expanded={open && enabled}
      aria-controls={open && enabled ? id : undefined} disabled={!enabled}
      onClick={() => { if (open) close(); else { resetSearch(''); setOpen(true) } }}>
      <span id={`${id}-value`} title={value}>{enabled ? value ?? allLabel : 'Unmapped'}</span>
      <ChevronDown size={15} aria-hidden />
    </button>
    {open && enabled && <div className="da-facet-popover" id={id} role="group" aria-label={label + " options"}>
      <label className="da-option-search"><Search size={15} aria-hidden />
        <input ref={search} aria-label={`Search ${label.toLowerCase()} options`} maxLength={4096}
          value={text} onChange={event => resetSearch(event.target.value)} placeholder="Search values" />
      </label>
      <button type="button" className="da-option" onClick={() => select()}>{allLabel}</button>
      <div className="da-options">
        {result?.values.map(option => <button type="button" className="da-option" key={option}
          title={option} aria-pressed={option === value} onClick={() => select(option)}>{option}</button>)}
        {!loading && !error && result?.values.length === 0 && <p>No matching values.</p>}
      </div>
      {loading && <p role="status">Loading values…</p>}
      {error && <p role="alert">{error} <button type="button" className="da-text-button"
        onClick={() => { setError(''); setLoading(true); setRetry(attempt => attempt + 1) }}>Retry</button></p>}
      {result?.next_offset != null && !loading && !error && <button type="button" className="da-option"
        onClick={() => { setLoading(true); setOffset(result.next_offset!) }}>More values</button>}
    </div>}
  </div>
}



