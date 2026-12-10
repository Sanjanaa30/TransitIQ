import { useState, type CSSProperties } from 'react'
import { ArrowDownRight, ArrowUpRight, CalendarDays, Database } from 'lucide-react'

export type Service = 'Subway' | 'SIR' | 'LIRR' | 'MNR'
export type MonthlyRow = { month: string; service: Service; estimate: number }
export type DailyRow = { date: string; service: Service; estimate: number | null }

export const SERVICES: { id: Service; label: string; color: string; badge: string }[] = [
  { id: 'Subway', label: 'Subway', color: '#0039a6', badge: 'S' },
  { id: 'SIR', label: 'Staten Island Railway', color: '#237c62', badge: 'SI' },
  { id: 'LIRR', label: 'Long Island Rail Road', color: '#a76816', badge: 'L' },
  { id: 'MNR', label: 'Metro-North Railroad', color: '#754aa0', badge: 'M' },
]

const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })
const detailedCompact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 })

function monthName(value: string) {
  if (!/^\d{4}-\d{2}$/.test(value)) return value
  return new Intl.DateTimeFormat('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}-01T00:00:00Z`))
}

function dateName(value: string) {
  return new Intl.DateTimeFormat('en-US', { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}T00:00:00Z`))
}

function EmptyChart({ title }: { title: string }) {
  return <div className="ride-empty" role="status"><Database size={25} /><strong>{title}</strong><span>The checked Gold data has not been connected to this website build.</span></div>
}

export function MonthlyChart({ rows, service, color }: { rows: MonthlyRow[]; service: Service; color: string }) {
  const [range, setRange] = useState<'1Y' | '3Y' | 'All'>('All')
  const [focusedMonth, setFocusedMonth] = useState<string | null>(null)
  const all = rows.filter(row => row.service === service).sort((a, b) => a.month.localeCompare(b.month))
  if (!all.length) return <EmptyChart title="Monthly chart awaiting export" />

  const values = range === 'All' ? all : all.slice(-(range === '1Y' ? 12 : 36))
  const active = Math.max(0, values.findIndex(row => row.month === focusedMonth))
  const index = focusedMonth && values.some(row => row.month === focusedMonth) ? active : values.length - 1
  const chosen = values[index]
  const previous = index > 0 ? values[index - 1] : null
  const change = previous && previous.estimate > 0 ? (chosen.estimate / previous.estimate - 1) * 100 : null
  const width = 900, height = 500, left = 62, right = 20, top = 24, bottom = 40
  const plotWidth = width - left - right, plotHeight = height - top - bottom
  const low = Math.min(...values.map(row => row.estimate))
  const high = Math.max(...values.map(row => row.estimate))
  const min = Math.max(0, low - (high - low || high) * .16)
  const max = high + (high - low || high) * .16
  const x = (i: number) => left + i / Math.max(values.length - 1, 1) * plotWidth
  const y = (n: number) => top + plotHeight - (n - min) / Math.max(max - min, 1) * plotHeight
  const points = values.map((row, i) => `${x(i).toFixed(1)} ${y(row.estimate).toFixed(1)}`)
  const line = points.map((point, i) => `${i ? 'L' : 'M'} ${point}`).join(' ')
  const area = `${line} L ${x(values.length - 1)} ${top + plotHeight} L ${x(0)} ${top + plotHeight} Z`
  const ticks = [0, .25, .5, .75, 1].map(t => min + (max - min) * t)
  const labels = [...new Set(values.map(row => row.month.slice(0, 4)))].map(year => ({ year, index: values.findIndex(row => row.month.startsWith(year)) }))
  const pickPoint = (clientX: number, rect: DOMRect) => {
    const svgX = (clientX - rect.left) / rect.width * width
    const next = Math.round((svgX - left) / plotWidth * (values.length - 1))
    setFocusedMonth(values[Math.max(0, Math.min(values.length - 1, next))].month)
  }

  return <div className="ride-chart-wrap" style={{ '--ride-color': color } as CSSProperties}>
    <div className="ride-trend-top">
      <div className="ride-chart-readout"><span className="ride-readout-label">SELECTED MONTH · {monthName(chosen.month)}</span><div><strong>{whole.format(Math.round(chosen.estimate))}</strong><small>estimated rides</small></div>{change !== null && <span className={`ride-trend-change ${change < 0 ? 'ride-trend-down' : ''}`}>{change >= 0 ? <ArrowUpRight size={15} /> : <ArrowDownRight size={15} />}{Math.abs(change).toFixed(1)}% from previous month</span>}</div>
      <div className="ride-range-control" role="group" aria-label="Monthly chart period">{(['1Y', '3Y', 'All'] as const).map(option => <button key={option} type="button" className={range === option ? 'is-active' : ''} onClick={() => { setRange(option); setFocusedMonth(null) }} aria-pressed={range === option}>{option}</button>)}</div>
    </div>
    <div className="ride-line-frame"><svg className="ride-line-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${service} monthly ridership estimates from ${monthName(values[0].month)} to ${monthName(values.at(-1)!.month)}. Selected ${monthName(chosen.month)}: ${whole.format(Math.round(chosen.estimate))} estimated rides.`}>
      <defs><linearGradient id="ride-area-fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={color} stopOpacity=".24" /><stop offset="1" stopColor={color} stopOpacity=".015" /></linearGradient></defs>
      {ticks.map((tick, i) => <g key={i}><line x1={left} x2={width - right} y1={y(tick)} y2={y(tick)} stroke="#dce7ef" strokeDasharray={i === 0 ? undefined : '4 6'} /><text x={left - 12} y={y(tick) + 6} textAnchor="end" fill="#718699" fontSize="18">{compact.format(tick)}</text></g>)}
      <path d={area} fill="url(#ride-area-fill)" />
      <path d={line} fill="none" stroke={color} strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" />
      <line x1={x(index)} x2={x(index)} y1={top} y2={top + plotHeight} stroke={color} strokeOpacity=".46" strokeDasharray="4 5" />
      <circle cx={x(index)} cy={y(chosen.estimate)} r="10" fill={color} fillOpacity=".16" /><circle cx={x(index)} cy={y(chosen.estimate)} r="5.5" fill={color} stroke="white" strokeWidth="2.5" />
      {labels.map(({ year, index: i }) => <text key={year} x={x(i)} y={height - 9} textAnchor={i === 0 ? 'start' : 'middle'} fill="#718699" fontSize="18" fontWeight="600">{year}</text>)}
      <rect x={left} y={top} width={plotWidth} height={plotHeight} fill="transparent" onPointerMove={event => { if (event.pointerType === 'mouse') pickPoint(event.clientX, event.currentTarget.ownerSVGElement!.getBoundingClientRect()) }} onPointerDown={event => pickPoint(event.clientX, event.currentTarget.ownerSVGElement!.getBoundingClientRect())} style={{ cursor: 'crosshair', touchAction: 'pan-y' }} />
    </svg></div>
    <label className="ride-month-scrubber"><span>Explore months</span><input type="range" min={0} max={values.length - 1} value={index} style={{ '--range-progress': `${index / Math.max(values.length - 1, 1) * 100}%` } as CSSProperties} onChange={event => setFocusedMonth(values[Number(event.target.value)].month)} aria-label="Choose a reporting month" /><span>{monthName(values.at(-1)!.month)}</span></label>
    <p className="ride-chart-note">Hover, tap, or use the slider to inspect a month. The vertical scale adjusts to the selected period; the latest year may be partial.</p>
  </div>
}

export function MatchedComparison({ rows }: { rows: MonthlyRow[] }) {
  const [selectedService, setSelectedService] = useState<Service | null>(null)
  if (!rows.length) return <EmptyChart title="Comparison awaiting export" />
  const lastMonth = rows.reduce((latest, row) => row.month > latest ? row.month : latest, '')
  const year = Number(lastMonth.slice(0, 4))
  const months = [...new Set(rows.filter(row => row.month.startsWith(String(year))).map(row => Number(row.month.slice(5))))].sort((a, b) => a - b)
  const lastLabel = new Intl.DateTimeFormat('en-US', { month: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(year, months.at(-1)! - 1, 1)))
  const results = SERVICES.map(service => {
    const sum = (targetYear: number) => months.reduce((total, month) => {
      const row = rows.find(item => item.service === service.id && item.month === `${targetYear}-${String(month).padStart(2, '0')}`)
      return row ? total + row.estimate : NaN
    }, 0)
    return { ...service, baseline: sum(2019), recent: sum(year) }
  })
  const current = results.find(row => row.id === selectedService)

  return <div className="ride-comparison">
    <div className="ride-compare-intro"><div><strong>Jan–{lastLabel}, side by side</strong><span>Same months in each year · select a service for more detail</span></div><span className="ride-compare-year">2019 <span>vs</span> {year}</span></div>
    <div className="ride-compare-cards">{results.map(row => {
      const ready = Number.isFinite(row.baseline) && Number.isFinite(row.recent)
      const scale = Math.max(row.baseline, row.recent, 1)
      const change = ready && row.baseline > 0 ? (row.recent / row.baseline - 1) * 100 : null
      return <button key={row.id} type="button" className={`ride-compare-card ${selectedService === row.id ? 'is-selected' : ''}`} onClick={() => setSelectedService(row.id)} aria-pressed={selectedService === row.id} style={{ '--ride-color': row.color } as CSSProperties}>
        <span className="ride-compare-card-head"><span className="ride-compare-badge">{row.badge}</span><span className="ride-compare-card-label"><strong>{row.label}</strong>{row.id === 'Subway' && <small>Includes SIR</small>}{row.id === 'SIR' && <small>Part of Subway total</small>}</span></span>
        <span className="ride-compare-bars"><span className="ride-compare-bar-row"><span>2019</span><i><b style={{ width: ready ? `${row.baseline / scale * 100}%` : '0%' }} /></i><em>{ready ? compact.format(row.baseline) : '—'}</em></span><span className="ride-compare-bar-row ride-compare-bar-current"><span>{year}</span><i><b style={{ width: ready ? `${row.recent / scale * 100}%` : '0%' }} /></i><em>{ready ? compact.format(row.recent) : '—'}</em></span></span>
        <span className="ride-compare-card-footer"><span>Change from 2019</span><strong>{change === null ? 'Unavailable' : `${change >= 0 ? '+' : ''}${change.toFixed(1)}%`}</strong></span>
      </button>
    })}</div>
    <div className="ride-compare-detail" aria-live="polite">{current ? <><span className="ride-compare-detail-mark" style={{ background: current.color }}>{current.badge}</span><p><strong>{current.label}</strong><br />{Number.isFinite(current.baseline) && Number.isFinite(current.recent) ? `${detailedCompact.format(current.baseline)} in 2019 → ${detailedCompact.format(current.recent)} in ${year} (Jan–${lastLabel} in both years).` : 'A matching source month is unavailable.'}</p></> : <p>Select a service card to compare the two years.</p>}</div>
    <p className="ride-chart-note">Each service uses its own bar scale.</p>
  </div>
}

export function DailyCalendar({ rows, month, service }: { rows: DailyRow[]; month: string; service: Service }) {
  const [selectedDate, setSelectedDate] = useState<string | null>(null)
  const published = rows.filter(row => row.service === service && row.date.startsWith(month))
  if (!published.length) return <EmptyChart title="Daily calendar awaiting export" />
  const byDate = new Map(published.map(row => [row.date, row]))
  const [year, monthNumber] = month.split('-').map(Number)
  const count = new Date(Date.UTC(year, monthNumber, 0)).getUTCDate()
  const leading = new Date(Date.UTC(year, monthNumber - 1, 1)).getUTCDay()
  const valid = published.filter(row => row.estimate !== null)
  const maximum = Math.max(1, ...valid.map(row => row.estimate!))
  const minimum = Math.min(...valid.map(row => row.estimate!))
  const mean = valid.length ? valid.reduce((sum, row) => sum + row.estimate!, 0) / valid.length : 0
  const aboveAverageDays = valid.filter(row => row.estimate! > mean).length
  const busiest = valid.reduce<DailyRow | null>((best, row) => !best || row.estimate! > best.estimate! ? row : best, null)
  const quietest = valid.reduce<DailyRow | null>((best, row) => !best || row.estimate! < best.estimate! ? row : best, null)
  const activeDate = selectedDate?.startsWith(month) ? selectedDate : busiest?.date
  const active = activeDate ? byDate.get(activeDate) : null
  const dayGroup = (weekend: boolean) => valid.filter(row => [0, 6].includes(new Date(`${row.date}T00:00:00Z`).getUTCDay()) === weekend)
  const weekdays = dayGroup(false), weekends = dayGroup(true)
  const average = (items: DailyRow[]) => items.length ? whole.format(Math.round(items.reduce((sum, row) => sum + row.estimate!, 0) / items.length)) : 'Unavailable'
  const difference = active?.estimate !== null && active?.estimate !== undefined && mean > 0 ? (active.estimate / mean - 1) * 100 : null

  return <div className="ride-calendar-wrap">
    <div className="ride-calendar-layout"><div className="ride-calendar-main">
      <div className="ride-calendar-header">{['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map(day => <span key={day}>{day}</span>)}</div>
      <div className="ride-calendar-grid">
        {Array.from({ length: leading }, (_, index) => <span key={`blank-${index}`} className="ride-calendar-spacer" />)}
        {Array.from({ length: count }, (_, index) => {
          const date = `${month}-${String(index + 1).padStart(2, '0')}`
          const row = byDate.get(date)
          const state = !row ? 'unpublished' : row.estimate === null ? 'missing' : 'valid'
          const strength = state === 'valid' ? .15 + (row!.estimate! - minimum) / Math.max(maximum - minimum, 1) * .85 : 0
          const isBusiest = date === busiest?.date
          return <button key={date} type="button" className={`ride-calendar-day ride-day-${state} ${activeDate === date ? 'is-selected' : ''} ${isBusiest ? 'is-busiest' : ''}`} style={state === 'valid' ? { '--heat': strength.toFixed(3) } as CSSProperties : undefined} onClick={() => setSelectedDate(date)} aria-pressed={activeDate === date} aria-label={`${dateName(date)}: ${state === 'valid' ? `${whole.format(Math.round(row!.estimate!))} estimated rides${isBusiest ? '; busiest observed day this month' : ''}` : state === 'missing' ? 'Published value missing' : 'Not published in this export'}`}><span>{index + 1}</span>{isBusiest ? <span className="ride-busiest-badge" aria-hidden="true">★</span> : state === 'valid' && <i aria-hidden="true" />}</button>
        })}
      </div>
      <div className="ride-calendar-legend"><span>Fewer rides</span><i /><i /><i /><i /><span>More rides</span><span className="ride-busiest-key"><b aria-hidden="true">★</b> Busiest day</span><span className="ride-missing-key">Striped = missing</span></div>
    </div><aside className="ride-day-insight" aria-live="polite"><div className="ride-day-insight-icon"><CalendarDays size={19} /></div><small>SELECTED DAY</small><h3>{activeDate ? dateName(activeDate) : 'Select a date'}</h3><strong>{active?.estimate !== null && active?.estimate !== undefined ? whole.format(Math.round(active.estimate)) : 'No value'}</strong><span className="ride-day-insight-unit">estimated rides</span>{difference !== null && <div className={`ride-day-delta ${difference >= 0 ? 'is-above' : ''}`}>{difference >= 0 ? <ArrowUpRight size={18} /> : <ArrowDownRight size={18} />} {Math.abs(difference).toFixed(1)}% {difference >= 0 ? 'above' : 'below'} this month’s valid-day average</div>}<p>{active ? active.estimate === null ? 'The publisher did not provide a value for this day.' : active.date === busiest?.date ? 'This was the busiest observed day in the selected month.' : 'Select any other day in the calendar to compare it.' : 'This day is outside the published export.'}</p></aside></div>
    <div className="ride-daily-facts"><div><small>QUIETEST OBSERVED DAY</small><strong>{quietest ? dateName(quietest.date) : 'Unavailable'}</strong><span>{quietest ? `${whole.format(Math.round(quietest.estimate!))} estimated rides` : 'No valid value'}</span></div><div><small>AVG VALID WEEKDAY</small><strong>{average(weekdays)}</strong><span>{weekdays.length} valid weekdays</span></div><div><small>AVG VALID WEEKEND DAY</small><strong>{average(weekends)}</strong><span>{weekends.length} valid weekend days</span></div><div><small>DAYS ABOVE MONTHLY AVERAGE</small><strong>{valid.length ? `${aboveAverageDays} of ${valid.length}` : 'Unavailable'}</strong><span>days with reported values</span></div></div>
    <p className="ride-chart-note">{valid.length} of {published.length} published service-days have values. Missing and unpublished days are never counted as zero.</p>
  </div>
}
