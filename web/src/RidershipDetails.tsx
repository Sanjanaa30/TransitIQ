import { useState } from 'react'
import { Clock3, Search, TrainFront } from 'lucide-react'
import MonthPicker from './MonthPicker'

type Service = 'Subway' | 'SIR' | 'LIRR' | 'MNR'
type MonthTotal = { month: string; entries: number; observedHours: number }
type Profile = { hour: number; entries: number; observedHours: number }
type Period = { entries: number; hours: number }
type HourlyStation = {
  id: string
  name: string
  service: 'subway' | 'sir'
  months: MonthTotal[]
  latest: { profile: Profile[]; weekdayProfile?: Profile[]; weekendProfile?: Profile[]; weekdayPeriods: Record<string, Period> }
}
export type HourlyData = {
  status: 'approved'
  measure: string
  coverage: { startMonth: string; endMonth: string }
  sourceSets: Record<string, { sourceId: string; setId: string; revisionUtc: string }>
  stations: HourlyStation[]
}

type Stop = { name: string | null; order: number; passengers: number | null; occupancyPct: number | null; state: 'reported' | 'flagged_estimate' | 'unavailable' }
type Trip = { id: string; date: string; branch: string | null; origin: string | null; destination: string | null; scheduledStart: string | null; maxOccupancyPct: number; maxPassengers: number | null; maxStop: string | null; stops: Stop[] }
type OccupancyMonth = {
  status: 'approved'
  month: string
  tripTotals: { trip_rows: number; trips_with_published_maximum: number; trips_missing_maximum: number; trips_above_80_pct: number }
  stopTotals: { stop_rows: number; reported: number; flagged_estimate: number; unavailable: number }
  topMeasuredTripsWithStops: Trip[]
}
export type OccupancyData = { status: 'approved'; coverage: { startMonth: string; endMonth: string }; months: OccupancyMonth[] }

const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })

function stationSearchText(value: string) {
  return value.toLowerCase()
    .replace(/\b(\d+)(?:st|nd|rd|th)\b/g, '$1')
    .replace(/\bstreet\b/g, 'st')
    .replace(/\bavenue\b/g, 'av')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
}

function connection(icon: 'hour' | 'trip', title: string, questions: string[], requirement: string) {
  const Icon = icon === 'hour' ? Clock3 : TrainFront
  return <div className="ride-data-connection"><div className="ride-data-connection-icon"><Icon size={22} /></div><div><span className="ride-status-pill">Checked website data needed</span><h3>{title}</h3><ul>{questions.map(question => <li key={question}>{question}</li>)}</ul><p><strong>To show results:</strong> {requirement}</p></div></div>
}

export function HourlySection({ service, data }: { service: Service; data: HourlyData | null }) {
  const [query, setQuery] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [dayType, setDayType] = useState<'all' | 'weekday' | 'weekend'>('all')
  const [hoveredHour, setHoveredHour] = useState<number | null>(null)
  const [compareMonth, setCompareMonth] = useState('')
  if (service !== 'Subway' && service !== 'SIR') return null
  const sir = service === 'SIR'
  const mode = sir ? 'sir' : 'subway'
  const latestMonth = data?.coverage.endMonth ?? ''
  const candidates = data?.stations.filter(row => row.service === mode && row.months.at(-1)?.month === latestMonth) ?? []
  const latestRanked = [...candidates]
    .sort((a, b) => (b.months.at(-1)?.entries ?? 0) - (a.months.at(-1)?.entries ?? 0))
  const search = stationSearchText(query)
  const matches = search ? candidates.filter(row => stationSearchText(`${row.name} ${row.id}`).includes(search)) : []
  const visible = matches.slice(0, 12)
  const selected = candidates.find(row => row.id === selectedId) ?? latestRanked[0]
  const latest = selected?.months.find(row => row.month === latestMonth)
  const allProfile = selected?.latest.profile ?? []
  const hasDayProfiles = Boolean(selected?.latest.weekdayProfile?.length && selected?.latest.weekendProfile?.length)
  const profile = dayType === 'weekday' ? selected?.latest.weekdayProfile ?? [] : dayType === 'weekend' ? selected?.latest.weekendProfile ?? [] : allProfile
  const maxHour = Math.max(1, ...profile.map(row => row.observedHours ? row.entries / row.observedHours : 0))
  const busiest = [...profile].filter(row => row.observedHours > 0).sort((a, b) => b.entries / b.observedHours - a.entries / a.observedHours)[0]
  const highlightedHour = profile.find(row => row.hour === hoveredHour)
  const avg = (period: 'morning' | 'evening' | 'other') => {
    const rows = profile.filter(row => {
      const morning = row.hour >= 7 && row.hour <= 9
      const evening = row.hour >= 16 && row.hour <= 19
      return period === 'morning' ? morning : period === 'evening' ? evening : !morning && !evening
    })
    const observed = rows.reduce((total, row) => total + row.observedHours, 0)
    return observed ? rows.reduce((total, row) => total + row.entries, 0) / observed : null
  }
  const dayLabel = dayType === 'all' ? 'ALL DAYS' : dayType === 'weekday' ? 'WEEKDAY' : 'WEEKEND'
  const busiestLabel = dayType === 'all' ? 'BUSIEST OBSERVED CLOCK HOUR' : `BUSIEST ${dayLabel} CLOCK HOUR`
  const morningLabel = dayType === 'all' ? 'MORNING · 7–9 · ALL DAYS' : `${dayLabel} MORNING · 7–9`
  const eveningLabel = dayType === 'all' ? 'EVENING · 16–19 · ALL DAYS' : `${dayLabel} EVENING · 16–19`
  const otherLabel = dayType === 'all' ? 'OTHER HOURS · ALL DAYS' : `OTHER ${dayLabel} HOURS`
  const morningAverage = avg('morning')
  const eveningAverage = avg('evening')
  const otherAverage = avg('other')
  const trend = selected?.months ?? []
  const currentYear = Number(latestMonth.slice(0, 4))
  const priorYear = currentYear - 1
  const comparisons = trend.filter(row => row.month.startsWith(`${currentYear}-`)).map(current => {
    const previous = trend.find(row => row.month === `${priorYear}${current.month.slice(4)}`)
    const currentAverage = current.observedHours ? current.entries / current.observedHours : null
    const previousAverage = previous?.observedHours ? previous.entries / previous.observedHours : null
    const change = currentAverage !== null && previousAverage ? (currentAverage / previousAverage - 1) * 100 : null
    return { month: current.month, current, previous, currentAverage, previousAverage, change }
  })
  const activeComparison = comparisons.find(row => row.month === compareMonth && row.change !== null) ?? [...comparisons].reverse().find(row => row.change !== null)
  const maxChange = Math.max(1, ...comparisons.map(row => Math.abs(row.change ?? 0)))

  return <section className="ride-section" aria-labelledby="ride-hourly-title"><div className="ride-section-head"><div><span className="section-kicker">MEASURED LOCATIONS</span><h2 id="ride-hourly-title">{sir ? 'When was fare activity highest at the measured SIR locations?' : 'When was a Subway complex busiest?'}</h2><p>{sir ? 'The hourly source measures St George and Tompkinsville fare-control locations.' : 'Explore hourly entries, defined peak periods, and comparable complex rankings.'}</p></div></div><div className="ride-panel">
    {!data || !selected || !latest ? connection('hour', sir ? 'St George and Tompkinsville hourly view' : 'Subway complex-hour explorer', sir ? ['How did activity vary by hour?', 'Which measured location recorded more entries?'] : ['Which hours were busiest?', 'How did weekday peak periods compare?', 'Which measured complexes ranked highest?', 'How did usage change over supported months?'], sir ? 'Prepare checked hourly results for the two measured locations.' : 'Prepare checked hourly results and station names. Saved history has a 2022–2024 gap.') : <div className="ride-hourly-view">
      <div className="ride-detail-top"><div><span className="ride-status-pill ride-status-approved">Checked hourly history</span><h3>{selected.name}</h3><p>Complex {selected.id} · {latestMonth} · Estimated fare entries</p></div><strong>{whole.format(latest.entries)}</strong></div>
      {!sir && <div className="ride-hourly-search"><label><Search size={17} /><input value={query} onChange={event => setQuery(event.target.value)} placeholder={`Search ${candidates.length} Subway complexes`} aria-label="Find a Subway complex by name or ID" /></label>{search && <div className="ride-hourly-search-results"><p className="ride-hourly-search-count">{matches.length ? `${matches.length} match${matches.length === 1 ? '' : 'es'}${matches.length > visible.length ? ` · showing first ${visible.length}` : ''}` : 'No matching measured complex'}</p>{visible.map(row => <button type="button" key={row.id} onClick={() => { setSelectedId(row.id); setQuery('') }}>{row.name} <small>#{row.id}</small></button>)}</div>}</div>}
      <div className="ride-hourly-stats"><div><small>{busiestLabel}</small><strong>{busiest ? `${String(busiest.hour).padStart(2, '0')}:00` : '—'}</strong><span>{busiest ? `${whole.format(Math.round(busiest.entries / busiest.observedHours))} average entries per observed hour` : 'Unavailable'}</span></div><div><small>{morningLabel}</small><strong>{morningAverage === null ? '—' : whole.format(Math.round(morningAverage!))}</strong><span>Average entries per observed hour</span></div><div><small>{eveningLabel}</small><strong>{eveningAverage === null ? '—' : whole.format(Math.round(eveningAverage!))}</strong><span>Average entries per observed hour</span></div><div><small>{otherLabel}</small><strong>{otherAverage === null ? '—' : whole.format(Math.round(otherAverage!))}</strong><span>Average entries per observed hour</span></div></div>
      <div className="ride-hourly-columns"><div className="ride-hourly-chart">
        <div className="ride-hourly-chart-head"><h4>Typical observed hour in {latestMonth}</h4>{hasDayProfiles && <div className="ride-hourly-day-switch" role="group" aria-label="Choose days for hourly chart">{(['all', 'weekday', 'weekend'] as const).map(value => <button key={value} type="button" className={dayType === value ? 'is-active' : ''} onClick={() => { setDayType(value); setHoveredHour(null) }} aria-pressed={dayType === value}>{value === 'all' ? 'All days' : value === 'weekday' ? 'Weekdays' : 'Weekends'}</button>)}</div>}</div>
        <div className="ride-hourly-bars">{profile.map(row => { const value = row.entries / (row.observedHours || 1); const label = `${String(row.hour).padStart(2, '0')}:00 · ${whole.format(Math.round(value))} average entries across ${row.observedHours} observed ${dayType === 'all' ? 'days' : dayType === 'weekday' ? 'weekdays' : 'weekend days'}`; return <button type="button" key={row.hour} title={label} aria-label={label} onMouseEnter={() => setHoveredHour(row.hour)} onMouseLeave={() => setHoveredHour(null)} onFocus={() => setHoveredHour(row.hour)} onBlur={() => setHoveredHour(null)} onClick={() => setHoveredHour(row.hour)}><span style={{ height: `${Math.max(2, value / maxHour * 100)}%` }} /><small>{row.hour % 3 === 0 ? row.hour : ''}</small></button> })}</div>
        <div className="ride-hourly-hover" aria-live="polite">{highlightedHour ? <><strong>{String(highlightedHour.hour).padStart(2, '0')}:00</strong><span>{whole.format(Math.round(highlightedHour.entries / Math.max(1, highlightedHour.observedHours)))} average entries · {highlightedHour.observedHours} observed {dayType === 'all' ? 'days' : dayType === 'weekday' ? 'weekdays' : 'weekend days'}</span></> : <span>Hover, tap, or focus on a bar to inspect its hour.</span>}</div>
        <p>Each bar averages the same clock hour over observed {dayType === 'all' ? 'days' : dayType === 'weekday' ? 'weekdays' : 'weekend days'}. Missing hours are not treated as zero.</p>
      </div><div className="ride-hourly-rank"><h4>{sir ? 'Measured SIR locations · all days' : 'Most monthly entries · all days'}</h4>{latestRanked.slice(0, 5).map((row, i) => <button type="button" key={row.id} onClick={() => setSelectedId(row.id)}><span>{i + 1}. {row.name}<small>{whole.format(row.months.at(-1)!.observedHours)} observed hours</small></span><strong>{compact.format(row.months.at(-1)!.entries)}</strong></button>)}</div></div>
      <div className="ride-hourly-trend"><div className="ride-hourly-trend-head"><div><h4>How has {selected.name} changed from {priorYear}?</h4><p>Same calendar month in {priorYear} and {currentYear} · average entries per observed hour</p></div><span className="ride-compare-year">{priorYear} <span>vs</span> {currentYear}</span></div>
        {activeComparison ? <div className="ride-hourly-compare-layout"><div className="ride-hourly-compare-list">{comparisons.map(row => { const monthLabel = new Intl.DateTimeFormat('en-US', { month: 'short', timeZone: 'UTC' }).format(new Date(`${row.month}-01T00:00:00Z`)); const positive = (row.change ?? 0) >= 0; return <button type="button" key={row.month} className={`ride-hourly-compare-row ${row.month === activeComparison.month ? 'is-selected' : ''}`} onClick={() => setCompareMonth(row.month)} disabled={row.change === null} aria-pressed={row.month === activeComparison.month} aria-label={`${monthLabel} ${currentYear}: ${row.change === null ? 'comparison unavailable' : `${Math.abs(row.change).toFixed(1)}% ${positive ? 'above' : 'below'} ${priorYear}`}`}><span className="ride-hourly-compare-month">{monthLabel}</span><span className="ride-hourly-compare-track"><i className="ride-hourly-compare-zero" /><i className={`ride-hourly-compare-bar ${positive ? 'is-up' : 'is-down'}`} style={{ width: `${Math.max(2, Math.abs(row.change ?? 0) / maxChange * 50)}%`, [positive ? 'left' : 'right']: '50%' }} /></span><strong className={row.change === null ? '' : positive ? 'is-up' : 'is-down'}>{row.change === null ? '—' : `${positive ? '+' : '−'}${Math.abs(row.change).toFixed(1)}%`}</strong></button> })}</div><div className="ride-hourly-compare-detail"><small>SELECTED MONTH · {activeComparison.month}</small><strong className={activeComparison.change! >= 0 ? 'is-up' : 'is-down'}>{activeComparison.change! >= 0 ? '+' : '−'}{Math.abs(activeComparison.change!).toFixed(1)}%</strong><span>average entries per observed hour versus {priorYear}</span><p className="ride-hourly-compare-explain">About {whole.format(Math.round(Math.abs(activeComparison.currentAverage! - activeComparison.previousAverage!)))} {activeComparison.change! >= 0 ? 'more' : 'fewer'} entries per observed hour than the same month last year.</p><div><p><b>{priorYear}</b><strong>{whole.format(Math.round(activeComparison.previousAverage!))}</strong><small>{whole.format(activeComparison.previous!.observedHours)} observed hours</small></p><p><b>{currentYear}</b><strong>{whole.format(Math.round(activeComparison.currentAverage!))}</strong><small>{whole.format(activeComparison.current.observedHours)} observed hours</small></p></div></div></div> : <p>Matching months are unavailable for this complex.</p>}
        <p className="ride-hourly-trend-note">Only months with values in both years are compared. A bar shows the change in average activity, not a forecast.</p>
      </div>
      <p className="ride-chart-note">Source revised {data.sourceSets[latestMonth]?.revisionUtc.slice(0, 10) ?? 'date unavailable'}. Subway and SIR are measured fare-control entries, not unique riders. Station complexes can serve several lines; counts are not divided among those lines.</p>
    </div>}
  </div></section>
}

export function OccupancySection({ service, data }: { service: Service; data: OccupancyData | null }) {
  const [selectedId, setSelectedId] = useState('')
  const [monthSelected, setMonthSelected] = useState('')
  if (service !== 'LIRR') return null
  const current = data?.months.find(row => row.month === monthSelected) ?? data?.months.at(-1)
  const trips = current?.topMeasuredTripsWithStops ?? []
  const selected = trips.find(row => row.id === selectedId) ?? trips[0]
  const max = Math.max(100, ...(selected?.stops.map(row => row.occupancyPct ?? 0) ?? []))
  return <section className="ride-section" aria-labelledby="ride-occupancy-title"><div className="ride-section-head"><div><span className="section-kicker">ONBOARD LOAD</span><h2 id="ride-occupancy-title">Which supported LIRR trips were most occupied?</h2><p>Trip maxima and stop loads describe passengers onboard a train, not boardings at a station.</p></div></div><div className="ride-panel">
    {!current || !selected ? connection('trip', 'Measured trip and stop explorer', ['Which measured trips had the highest occupancy?', 'How many exceeded the project’s 80% threshold?', 'Where was onboard load highest along a supported trip?', 'Which stop values were estimated or unavailable?'], 'Prepare checked trip and stop results for this page. Trip history starts July 2022; measured stop history starts January 2024.') : <div className="ride-occupancy-view"><div className="ride-detail-top"><div><span className="ride-status-pill ride-status-approved">Checked LIRR trip and stop results</span><h3>{current.month} measured trains</h3><p>Supported load measurements; unavailable values stay separate.</p></div><MonthPicker label="View month" value={current.month} months={data!.months.map(row => row.month)} onChange={month => { setMonthSelected(month); setSelectedId('') }} /></div><div className="ride-hourly-stats"><div><small>SUPPORTED TRIPS</small><strong>{whole.format(current.tripTotals.trip_rows)}</strong></div><div><small>WITH MAXIMUM LOAD</small><strong>{whole.format(current.tripTotals.trips_with_published_maximum)}</strong></div><div><small>ABOVE 80% CAPACITY</small><strong>{whole.format(current.tripTotals.trips_above_80_pct)}</strong></div><div><small>MAXIMUM UNAVAILABLE</small><strong>{whole.format(current.tripTotals.trips_missing_maximum)}</strong></div></div><p className="ride-occupancy-note">Among {whole.format(current.stopTotals.stop_rows)} stop records, {whole.format(current.stopTotals.flagged_estimate)} have source-flagged estimated loads and {whole.format(current.stopTotals.unavailable)} have no load value.</p><div className="ride-occupancy-grid"><div className="ride-occupancy-trips"><h4>Highest measured trips with stop detail</h4>{trips.map(row => <button type="button" key={row.id} className={row.id === selected.id ? 'is-selected' : ''} onClick={() => setSelectedId(row.id)}><span><strong>{row.origin || 'Origin unavailable'} → {row.destination || 'Destination unavailable'}</strong><small>{row.date} · {row.branch || 'LIRR'} · {row.scheduledStart || 'Time unavailable'}</small></span><em>{row.maxOccupancyPct.toFixed(0)}%</em></button>)}</div><div className="ride-occupancy-stops"><h4>Onboard load after each stop</h4><p>{selected.origin} → {selected.destination} · {selected.date}</p>{selected.stops.map(row => <div className="ride-stop-row" key={`${row.order}-${row.name}`}><span>{row.name || `Stop ${row.order}`}</span><div className="ride-stop-track">{row.occupancyPct !== null && <span style={{ width: `${Math.min(100, row.occupancyPct / max * 100)}%` }} className={row.state === 'flagged_estimate' ? 'is-estimated' : ''} />}</div><strong>{row.occupancyPct === null ? 'Unavailable' : `${row.occupancyPct.toFixed(0)}%${row.state === 'flagged_estimate' ? ' est.' : ''}`}</strong></div>)}<p className="ride-chart-note">“Est.” means the source flagged that stop load as estimated. Percentages can exceed 100% if published load exceeds stated capacity. Onboard counts must not be added across stops.</p></div></div></div>}
  </div></section>
}
