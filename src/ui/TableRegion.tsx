import { useRef, type ReactNode } from 'react'

export function TableRegion({ label, children, className = '', mobileScroll = false }: {
  label: string; children: ReactNode; className?: string; mobileScroll?: boolean
}) {
  const table = useRef<HTMLDivElement>(null)
  function move(direction: number) {
    const region = table.current
    if (region) region.scrollBy({ left: direction * Math.max(120, region.clientWidth - 96) })
  }
  return <>
    {mobileScroll && <div className="mobile-table-controls" aria-label={label + ' controls'}>
      <button className="button" type="button" onClick={() => move(-1)} aria-label={'Scroll ' + label + ' left'}>← Columns</button>
      <button className="button" type="button" onClick={() => move(1)} aria-label={'Scroll ' + label + ' right'}>Columns →</button>
    </div>}
    <div ref={table} className={'table-scroll ' + (mobileScroll ? 'mobile-table ' : '') + className}
      role="region" aria-label={label} tabIndex={0}>{children}</div>
  </>
}
