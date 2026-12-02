import { Activity } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'

export const usageNumber = (value) => value == null || !Number.isFinite(Number(value))
  ? '—'
  : Number(value).toLocaleString('pt-BR', { maximumFractionDigits: 2 })

export default function UsageVolumeChart({ title, subtitle, entries = [], limit, limitDetail, loading, error, empty = 'Sem leituras elegíveis', toolbar, volumeLabel = 'Volume registrado', missing = 'Sem leitura válida registrada' }) {
  const plot = useRef(null)
  const [availableWidth, setAvailableWidth] = useState(0)
  const [hovered, setHovered] = useState(null)
  const [selected, setSelected] = useState(null)
  const tooltipId = useId()
  const hasValue = entries.some(({ value }) => value != null && Number.isFinite(Number(value)))
  useEffect(() => {
    if (!plot.current || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setAvailableWidth(Math.floor(entry.contentRect.width)))
    observer.observe(plot.current)
    return () => observer.disconnect()
  }, [hasValue, loading, error])
  useEffect(() => {
    setHovered(null)
    setSelected(null)
  }, [entries])
  const peak = Math.max(0, Number(limit) || 0, ...entries.map(({ value }) => Number(value) || 0))
  const order = 10 ** Math.floor(Math.log10((peak || 1) / 4))
  const step = Math.ceil((peak || 1) / (4 * order)) * order
  const ceiling = step * 4
  const width = Math.max(availableWidth, 320)
  const left = 64
  const right = width - 16
  const bottom = 174
  const y = (value) => bottom - Number(value) / ceiling * 152
  const column = (right - left) / (entries.length || 1)
  const barWidth = Math.min(32, column * .55)
  const exceeded = entries.some(({ over }) => over)
  const active = hovered ?? selected
  const activeEntry = active == null ? null : entries[active.index]
  function point(index, target) {
    const bounds = target.getBoundingClientRect()
    const frame = plot.current.getBoundingClientRect()
    const x = bounds.left + bounds.width / 2 - frame.left
    return { index, x: Math.max(90, Math.min(frame.width - 90, x)) }
  }

  return <article className="dashboard-section usage-volume-card">
    <header className="usage-volume-heading">
      <div><h4>{title}</h4><p>{subtitle}</p></div>
      <div className="usage-volume-controls">{toolbar}<span>m³</span></div>
    </header>
    {loading ? <p className="usage-volume-state" role="status">Carregando histórico…</p>
      : error ? <p className="usage-volume-state is-error" role="alert">{error}</p>
      : !hasValue ? <p className="usage-volume-state"><Activity size={18} aria-hidden="true" />{empty}</p>
      : <>
        <div className="usage-volume-plot">
        <div ref={plot} className="usage-volume-scroll" role="region" aria-label={`Gráfico de ${title.toLowerCase()}`}
          onScroll={() => { setHovered(null); setSelected(null) }}
          onKeyDown={(event) => { if (event.key === 'Escape') { setHovered(null); setSelected(null) } }}>
          <svg viewBox={`0 0 ${width} 203`} width={width} height={203} role="group" aria-label={title}>
            {[4, 3, 2, 1, 0].map((tick) => {
              const value = tick * step
              const position = y(value)
              return <g key={tick}>
                {limit == null || Math.abs(position - y(limit)) > 2
                  ? <line x1={left} x2={right} y1={position} y2={position} className="usage-gridline" /> : null}
                <text x={left - 9} y={position} textAnchor="end" dominantBaseline="middle">{usageNumber(value)}</text>
              </g>
            })}
            {entries.map(({ label, value, over }, index) => {
              const x = left + (index + .5) * column
              return <g key={label}>
                {value == null || Number(value) === 0
                  ? <text x={x} y={bottom - 6} textAnchor="middle">{value == null ? '·' : '0'}</text>
                  : <rect x={x - barWidth / 2} y={y(value)} width={barWidth} height={bottom - y(value)} rx={3} className={over ? 'usage-bar is-over' : 'usage-bar'} />}
                {(entries.length <= 12 || [0, 4, 9, 14, 19, 24, entries.length - 1].includes(index)) &&
                  <text x={x} y={194} textAnchor="middle">{label}</text>}
              </g>
            })}
            {limit != null && <line x1={left} x2={right} y1={y(limit)} y2={y(limit)} className="usage-limit" />}
            {entries.map(({ label, value, over, detail, date }, index) => <rect
              key={label} className="usage-volume-target" x={left + index * column} y={10} width={column} height={190}
              role="button" tabIndex={0} aria-pressed={selected?.index === index}
              aria-label={`${date ? `${date}, ` : ''}${label}: ${value == null ? missing.toLowerCase() : `${usageNumber(value)} m³${over ? ', com excesso diário' : ''}`}${detail ? `, ${detail}` : ''}`}
              aria-describedby={active?.index === index ? tooltipId : undefined}
              onPointerEnter={(event) => { if (event.pointerType !== 'touch') setHovered(point(index, event.currentTarget)) }}
              onPointerLeave={() => setHovered(null)}
              onFocus={(event) => { if (event.currentTarget.matches(':focus-visible')) setHovered(point(index, event.currentTarget)) }}
              onBlur={() => setHovered(null)}
              onClick={(event) => { const next = point(index, event.currentTarget); setSelected((current) => current?.index === index ? null : next) }}
              onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); const next = point(index, event.currentTarget); setSelected((current) => current?.index === index ? null : next) } }}
            />)}
          </svg>
        </div>
        {activeEntry && <div id={tooltipId} role="tooltip" className="usage-volume-tooltip" style={{ left: active.x }}>
          <strong>{activeEntry.label}</strong>
          <span>{activeEntry.value == null ? missing : `${usageNumber(activeEntry.value)} m³`}</span>
          {activeEntry.over && <small>Com excesso diário</small>}
          {activeEntry.detail && <span>{activeEntry.detail}</span>}
        </div>}
        </div>
        <ul className="usage-volume-legend">
          <li><i />{volumeLabel}</li>
          {exceeded && <li><i className="is-over" />Com excesso diário</li>}
          {limit != null && <li><i className="is-limit" />Limite diário · {usageNumber(limit)} m³{limitDetail ? ` · ${limitDetail}` : ''}</li>}
          {entries.some(({ value }) => value == null) && <li><b>·</b>{missing}</li>}
        </ul>
      </>}
  </article>
}
