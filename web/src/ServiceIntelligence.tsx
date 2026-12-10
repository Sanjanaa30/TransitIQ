import { useEffect, useMemo, useState } from 'react'
import { Activity, ArrowUpRight, Info, TrendingDown, TrendingUp } from 'lucide-react'
import './serviceIntelligence.css'

type Service = 'Subway' | 'SIR' | 'LIRR' | 'MNR'
type MetricRow = {
  month: string; line?: string; day_type?: string; time_group?: string; branch_line?: string
  published_on_time_pct?: string; published_on_time_pct_with_boat?: string; published_otp_pct?: string
  period?: string; published_customer_journey_pct?: string; service_territory?: string
  major_incidents?: number; trains_over_15_minutes_late?: number; short_trains?: number
  am_peak_pct?: string | null; pm_peak_pct?: string | null; off_peak_pct?: string | null
}
type Family = { rows: MetricRow[]; sourceUrl: string; coverage: { first_month: string; last_month: string } }
type Review = { status: 'historical_backtest'; sourceVersion: string; sourceThrough: string; target: string; assumption: string; validationPeriod: { first: string; last: string }; testPeriod: { first: string; last: string }; selection: string; models: { id: string; label: string; validation: { maePoints: number }; test: { maePoints: number; rmsePoints: number; months: number } }[]; heldOutPredictions: { month: string; actualPct: number; predictedPct: number }[]; publication: string }
type Future = { status: 'experimental_forecast'; generatedAtEt: string; sourceThrough: string; sourceRevisionUtc: string; sourceUrl: string; selectedModel: string; lastObservedPct: number; limits: string; models: { id: string; label: string; test: { maePoints: number }; testByHorizon: Record<string, { maePoints: number }> }[]; forecasts: { month: string; horizon: number; predictedPct: number }[] }
type Series = { id: string; label: string; color: string; values: Map<string, number> }
const monthName = (value: string) => new Intl.DateTimeFormat('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}-01T00:00:00Z`))
const value = (row: MetricRow, field = 'published_otp_pct') => {
  const raw = field === 'published_otp_pct' ? row.published_otp_pct ?? row.published_on_time_pct : row[field as keyof MetricRow]
  const parsed = Number(raw)
  return raw === undefined || raw === null || !Number.isFinite(parsed) ? null : parsed
}
const signed = (n: number) => `${n > 0 ? '+' : ''}${n.toFixed(1)} pp`

function metricSeries(rows: MetricRow[], service: Service, chosen: string): Series[] {
  const make = (id: string, label: string, color: string, predicate: (row: MetricRow) => boolean, field = 'published_otp_pct'): Series => ({
    id, label, color, values: new Map(rows.filter(predicate).map(row => [row.month, value(row, field)]).filter((pair): pair is [string, number] => typeof pair[1] === 'number')),
  })
  if (service === 'SIR') return [
    make('7day', '7-Day', '#f8c12c', row => row.time_group === '7-Day', 'published_on_time_pct'),
    make('weekday', 'Weekday', '#62b5e5', row => row.time_group === 'Weekday', 'published_on_time_pct'),
    make('weekend', 'Weekend', '#aa88eb', row => row.time_group === 'Weekend', 'published_on_time_pct'),
  ]
  if (service === 'Subway') return [
    make('weekday', `${chosen} · weekday`, '#6abaf1', row => row.line === chosen && row.day_type === 'weekday', 'published_on_time_pct'),
    make('weekend', `${chosen} · weekend`, '#f8c12c', row => row.line === chosen && row.day_type === 'weekend', 'published_on_time_pct'),
  ]
  if (service === 'LIRR') return [
    make('system', 'System Total', '#f8c12c', row => row.branch_line === 'System Total'),
    make('branch', chosen, '#66b8ed', row => row.branch_line === chosen),
  ]
  return [
    make('east', 'East of Hudson', '#74bff0', row => row.branch_line === 'East of Hudson'),
    make('west', 'West of Hudson', '#f8c12c', row => row.branch_line === 'West of Hudson'),
  ]
}

function linePath(series: Series, months: string[], yMin: number, yMax: number) {
  let open = false
  return months.map((month, index) => {
    const point = series.values.get(month)
    if (point === undefined) { open = false; return '' }
    const command = open ? 'L' : 'M'
    open = true
    return `${command}${54 + index * 850 / Math.max(months.length - 1, 1)},${256 - (point - yMin) / (yMax - yMin) * 214}`
  }).join(' ')
}

function TrendChart({ series, months, selected, onSelect }: { series: Series[]; months: string[]; selected: string; onSelect: (month: string) => void }) {
  const allValues = series.flatMap(item => months.map(month => item.values.get(month)).filter((n): n is number => n !== undefined))
  if (!allValues.length) return <p className="si-empty">No comparable measurements for this selection.</p>
  const low = Math.max(0, Math.floor((Math.min(...allValues) - 2) / 5) * 5)
  const high = Math.min(100, Math.ceil((Math.max(...allValues) + 2) / 5) * 5)
  const yMin = low === high ? Math.max(0, low - 5) : low
  const yMax = low === high ? Math.min(100, high + 5) : high
  const ticks = Array.from({ length: 5 }, (_, i) => yMin + (yMax - yMin) * i / 4)
  const selectedIndex = Math.max(0, months.indexOf(selected))
  return <div className="si-trend-chart"><svg viewBox="0 0 940 300" role="img" aria-label={`Published on-time trends, ${monthName(months[0])} to ${monthName(months.at(-1)!)}`}>
    {ticks.map(tick => <g key={tick}><line x1="54" x2="904" y1={256 - (tick - yMin) / (yMax - yMin) * 214} y2={256 - (tick - yMin) / (yMax - yMin) * 214} stroke="#32485a" strokeDasharray="3 6"/><text x="5" y={260 - (tick - yMin) / (yMax - yMin) * 214} fill="#adc2d1" fontSize="14">{tick.toFixed(0)}%</text></g>)}
    {series.map(item => <path key={item.id} d={linePath(item, months, yMin, yMax)} fill="none" stroke={item.color} strokeWidth="3" strokeLinejoin="round" strokeLinecap="round"/>)}
    <line x1={54 + selectedIndex * 850 / Math.max(months.length - 1, 1)} x2={54 + selectedIndex * 850 / Math.max(months.length - 1, 1)} y1="39" y2="257" stroke="#d8e5ef" strokeDasharray="4 5" opacity=".75"/>
    {series.map(item => { const point = item.values.get(selected); return point === undefined ? null : <circle key={item.id} cx={54 + selectedIndex * 850 / Math.max(months.length - 1, 1)} cy={256 - (point - yMin) / (yMax - yMin) * 214} r="6" fill={item.color} stroke="#0b1d2a" strokeWidth="2"/> })}
    {months.map((month, index) => <rect key={month} x={54 + index * 850 / Math.max(months.length - 1, 1) - 850 / Math.max(months.length - 1, 1) / 2} y="35" width={850 / Math.max(months.length - 1, 1)} height="224" fill="transparent" onMouseEnter={() => onSelect(month)} onClick={() => onSelect(month)}><title>{monthName(month)}: {series.map(item => `${item.label} ${item.values.get(month)?.toFixed(1) ?? 'unavailable'}%`).join(', ')}</title></rect>)}
    <text x="54" y="290" fill="#a9c3d2" fontSize="14">{monthName(months[0])}</text><text x="904" y="290" textAnchor="end" fill="#a9c3d2" fontSize="14">{monthName(months.at(-1)!)}</text>
  </svg><label className="si-scrub">Explore months <input type="range" min="0" max={months.length - 1} value={selectedIndex} onChange={event => onSelect(months[Number(event.target.value)])} /><span>{monthName(selected)}</span></label><div className="si-readout">{series.map(item => <div key={item.id}><i style={{ background: item.color }}/><span>{item.label}</span><strong>{item.values.get(selected)?.toFixed(1) ?? '—'}%</strong></div>)}</div></div>
}

function ChangeHeatmap({ rows, service, months, dayType }: { rows: MetricRow[]; service: Service; months: string[]; dayType: string }) {
  const labels = service === 'Subway' ? [...new Set(rows.filter(row => row.day_type === dayType).map(row => row.line ?? ''))].filter(Boolean).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }))
    : service === 'SIR' ? ['7-Day', 'Weekday', 'Weekend', 'AM Rush', 'PM Rush']
      : service === 'LIRR' ? ['System Total', ...[...new Set(rows.map(row => row.branch_line ?? ''))].filter(name => name && name !== 'System Total').sort()]
        : ['East of Hudson', 'West of Hudson']
  const key = (row: MetricRow) => service === 'Subway' ? row.line : service === 'SIR' ? row.time_group : row.branch_line
  const filtered = rows.filter(row => service !== 'Subway' || row.day_type === dayType)
  const byKey = new Map(filtered.map(row => [`${key(row)}|${row.month}`, value(row, service === 'SIR' || service === 'Subway' ? 'published_on_time_pct' : 'published_otp_pct')]))
  const prior = (month: string) => { const year = Number(month.slice(0, 4)); const number = Number(month.slice(5)); return number === 1 ? `${year - 1}-12` : `${year}-${String(number - 1).padStart(2, '0')}` }
  return <div className="si-heat-scroll"><div className="si-heat-grid" style={{ gridTemplateColumns: `132px repeat(${months.length}, minmax(43px, 1fr))` }}><div className="si-heat-corner">{service === 'Subway' ? 'Line' : service === 'SIR' ? 'Time group' : service === 'LIRR' ? 'Branch' : 'Territory'}</div>{months.map(month => <div className="si-heat-month" key={month}>{month.slice(5)}</div>)}{labels.map(label => <div className="si-heat-row" key={label}><strong>{label}</strong>{months.map(month => { const latest = byKey.get(`${label}|${month}`); const earlier = byKey.get(`${label}|${prior(month)}`); const delta = latest === null || latest === undefined || earlier === null || earlier === undefined ? null : latest - earlier; const strength = delta === null ? 0 : Math.min(Math.abs(delta) / 8, 1); return <span key={month} className={delta === null ? 'si-heat-cell missing' : 'si-heat-cell'} style={delta === null ? undefined : { background: delta >= 0 ? `rgba(40,171,159,${.15 + strength * .7})` : `rgba(235,111,104,${.15 + strength * .7})` }} title={`${monthName(month)} · ${label}: ${delta === null ? 'No comparable previous-month result' : signed(delta)}`}>{delta === null ? '—' : `${delta > 0 ? '+' : ''}${delta.toFixed(1)}`}</span> })}</div>)}</div></div>
}

function Distribution({ series, months }: { series: Series; months: string[] }) {
  const values = months.map(month => series.values.get(month)).filter((n): n is number => n !== undefined)
  if (values.length < 3) return null
  const min = Math.floor(Math.min(...values) / 2) * 2
  const max = Math.ceil(Math.max(...values) / 2) * 2
  const width = Math.max((max - min) / 8, .25)
  const counts = Array.from({ length: 8 }, (_, bin) => values.filter(item => Math.min(7, Math.floor((item - min) / width)) === bin).length)
  const top = Math.max(...counts, 1)
  const ordered = [...values].sort((a, b) => a - b)
  const middle = Math.floor(ordered.length / 2)
  const median = ordered.length % 2 ? ordered[middle] : (ordered[middle - 1] + ordered[middle]) / 2
  return <div className="si-distribution"><div className="si-histogram" role="img" aria-label={`Distribution of ${values.length} observed monthly ${series.label} percentages`}>
    {counts.map((count, index) => <div key={index} className="si-hist-bin" title={`${(min + width * index).toFixed(1)}–${(min + width * (index + 1)).toFixed(1)}%: ${count} months`}><span style={{ height: `${count / top * 100}%` }}/></div>)}
  </div><div className="si-hist-axis"><span>{min.toFixed(0)}%</span><span>{max.toFixed(0)}%</span></div><div className="si-dist-facts"><div><span>Median</span><strong>{median.toFixed(1)}%</strong></div><div><span>Observed months</span><strong>{values.length}</strong></div><div><span>Observed range</span><strong>{Math.min(...values).toFixed(1)}–{Math.max(...values).toFixed(1)}%</strong></div></div></div>
}

function ExtraMeasure({ service, month, chosen, extras, sirRows }: { service: Service; month: string; chosen: string; extras?: { subwayJourney?: Family; metroNorthService?: Family }; sirRows: MetricRow[] }) {
  if (service === 'SIR') {
    const row = sirRows.find(item => item.month === month && item.time_group === '7-Day')
    if (!row) return null
    return <div className="si-extra"><span>FERRY-RELATED HOLDS</span><h4>How does the published rate change when boat holds are included?</h4><div className="si-extra-pair"><div><small>7-Day OTP</small><strong>{row.published_on_time_pct}%</strong></div><div><small>Including boat holds</small><strong>{row.published_on_time_pct_with_boat}%</strong></div></div><p>These are two definitions for the same month. They are never added.</p></div>
  }
  if (service === 'LIRR') {
    const row = sirRows.find(item => item.month === month && item.branch_line === chosen)
    if (!row) return null
    return <div className="si-extra"><span>TIME OF DAY</span><h4>How did {chosen} perform by period?</h4><div className="si-extra-pair"><div><small>AM peak</small><strong>{row.am_peak_pct ?? '—'}{row.am_peak_pct ? '%' : ''}</strong></div><div><small>PM peak</small><strong>{row.pm_peak_pct ?? '—'}{row.pm_peak_pct ? '%' : ''}</strong></div><div><small>Off-peak</small><strong>{row.off_peak_pct ?? '—'}{row.off_peak_pct ? '%' : ''}</strong></div></div><p>Unavailable values remain blank; period rates are not combined.</p></div>
  }
  if (service === 'MNR') {
    const rows = extras?.metroNorthService?.rows.filter(item => item.month === month) ?? []
    return <div className="si-extra"><span>SERVICE RELIABILITY</span><h4>How many trains were over 15 minutes late?</h4><div className="si-extra-pair">{['East', 'West'].map(name => { const row = rows.find(item => item.service_territory === name); return <div key={name}><small>{name} of Hudson</small><strong>{row?.trains_over_15_minutes_late ?? '—'}</strong></div> })}</div><p>Published monthly counts, not real-time incidents or on-time percentages. <a href={extras?.metroNorthService?.sourceUrl} target="_blank" rel="noreferrer">Source <ArrowUpRight size={13}/></a></p></div>
  }
  const rows = extras?.subwayJourney?.rows.filter(item => item.month === month && item.line === chosen) ?? []
  return <div className="si-extra"><span>RIDER JOURNEY</span><h4>What share of trips on Subway line {chosen} finished within 5 minutes of schedule?</h4><div className="si-extra-pair">{['peak', 'offpeak'].map(name => { const row = rows.find(item => item.period === name); return <div key={name}><small>{name === 'peak' ? 'Peak' : 'Off-peak'}</small><strong>{row?.published_customer_journey_pct ?? '—'}{row ? '%' : ''}</strong></div> })}</div><p>Peak and off-peak are separate rider-trip estimates for this line and month. This measures the passenger journey, not whether a train reached its final stop on time. <a href={extras?.subwayJourney?.sourceUrl} target="_blank" rel="noreferrer">Source <ArrowUpRight size={13}/></a></p></div>
}

function ModelReview() {
  const [review, setReview] = useState<Review | null>(null)
  useEffect(() => { fetch('/data/sir-otp-review.json').then(response => response.json()).then((data: Review) => { if (data.status === 'historical_backtest') setReview(data) }).catch(() => setReview(null)) }, [])
  if (!review) return null
  const predictions = review.heldOutPredictions
  const upper = 100, lower = Math.floor(Math.min(...predictions.flatMap(row => [row.actualPct, row.predictedPct])) / 5) * 5
  const coords = (field: 'actualPct' | 'predictedPct') => predictions.map((row, index) => `${42 + index * 640 / Math.max(predictions.length - 1, 1)},${188 - (row[field] - lower) / (upper - lower) * 155}`).join(' ')
  const chosen = review.models.find(model => model.id === review.selection)!
  const errors = predictions.map(row => row.predictedPct - row.actualPct)
  const maxAbs = Math.max(5, Math.ceil(Math.max(...errors.map(Math.abs)) / 2) * 2)
  const bins = Array.from({ length: 11 }, (_, index) => errors.filter(error => Math.min(10, Math.floor((error + maxAbs) / (2 * maxAbs / 11))) === index).length)
  const top = Math.max(...bins, 1)
  return <section className="si-model"><div className="si-block-heading"><div><span>HISTORICAL MODEL CHECK · SIR ONLY</span><h3>Could earlier months predict the next one?</h3><p>We selected a method on 2024 validation months, then checked it on 21 later months. This is a historical test, not a current forecast.</p></div><strong>{chosen.test.maePoints.toFixed(3)} <small>percentage-point average miss</small></strong></div><div className="si-model-grid"><div className="si-model-card"><h4>Observed versus predicted</h4><svg viewBox="0 0 730 225" role="img" aria-label="Held-out observed and predicted SIR on-time percentages, January 2025 through September 2026"><line x1="42" x2="682" y1="188" y2="188" stroke="#3d5669"/><polyline points={coords('actualPct')} fill="none" stroke="#66b8ed" strokeWidth="2.5"/><polyline points={coords('predictedPct')} fill="none" stroke="#f8c12c" strokeWidth="2.5" strokeDasharray="6 5"/><text x="42" y="217" fill="#adc5d4" fontSize="13">Jan 2025</text><text x="682" y="217" textAnchor="end" fill="#adc5d4" fontSize="13">Sep 2026</text></svg><div className="si-legend"><span><i style={{background:'#66b8ed'}}/>Observed</span><span><i style={{background:'#f8c12c'}}/>Predicted</span></div></div><div className="si-model-card"><h4>Where did the predictions miss?</h4><div className="si-error-hist">{bins.map((count, index) => <div key={index} title={`${count} months in this error range`}><span style={{height:`${count / top * 100}%`}}/></div>)}</div><div className="si-hist-axis"><span>Predicted too low</span><span>0</span><span>Predicted too high</span></div><p>Errors are predicted minus observed, measured in percentage points.</p></div></div><div className="si-model-table-wrap"><table className="si-model-table"><thead><tr><th>Method</th><th>2024 validation MAE</th><th>2025–2026 test MAE</th><th>Test RMSE</th></tr></thead><tbody>{review.models.map(model => <tr key={model.id} className={model.id === review.selection ? 'chosen' : ''}><td>{model.label}{model.id === review.selection ? ' · selected on validation' : ''}</td><td>{model.validation.maePoints.toFixed(3)} pp</td><td>{model.test.maePoints.toFixed(3)} pp</td><td>{model.test.rmsePoints.toFixed(2)} pp</td></tr>)}</tbody></table></div><p className="si-model-note"><Info size={16}/>{review.assumption} Ridge, SARIMA, and the same-month-last-year method had very similar test errors; this test does not establish a clear winner. No future SIR on-time prediction has been published.</p></section>
}

function FuturePanel() {
  const [forecast, setForecast] = useState<Future | null>(null)
  useEffect(() => { fetch('/data/sir-otp-forecast.json', { cache: 'no-store' }).then(response => response.json()).then((data: Future) => { if (data.status === 'experimental_forecast') setForecast(data) }).catch(() => setForecast(null)) }, [])
  if (!forecast) return null
  const selected = forecast.models.find(model => model.id === forecast.selectedModel)
  if (!selected || forecast.forecasts.length !== 3) return null
  const values = [forecast.lastObservedPct, ...forecast.forecasts.map(row => row.predictedPct)]
  const low = Math.max(0, Math.floor(Math.min(...values) - 2))
  const high = Math.min(100, Math.ceil(Math.max(...values) + 2))
  const xs = [95, 345, 595, 845]
  const y = (number: number) => 215 - (number - low) / (high - low) * 155
  const generated = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'America/New_York' }).format(new Date(forecast.generatedAtEt))
  return <section className="si-future" aria-label="Dated SIR on-time forecast"><div className="si-block-heading"><div><span>EXPERIMENTAL FORECAST · SIR ONLY</span><h3>What might SIR on-time performance be next?</h3><p>Three unreported monthly estimates from the {selected.label} model. Generated {generated} ET using MTA results through {monthName(forecast.sourceThrough)}.</p></div><strong>{forecast.forecasts[0].predictedPct.toFixed(1)}%<small>{monthName(forecast.forecasts[0].month)} estimate</small></strong></div>
    <div className="si-future-grid"><div className="si-future-chart"><svg viewBox="0 0 940 280" role="img" aria-label={`Observed ${monthName(forecast.sourceThrough)} ${forecast.lastObservedPct.toFixed(1)} percent, followed by estimated ${forecast.forecasts.map(row => `${monthName(row.month)} ${row.predictedPct.toFixed(1)} percent`).join(', ')}`}>
      {[low, (low + high) / 2, high].map(tick => <g key={tick}><line x1="80" x2="870" y1={y(tick)} y2={y(tick)} stroke="#38566a" strokeDasharray="4 6"/><text x="24" y={y(tick) + 5} fill="#b4ceda" fontSize="14">{tick.toFixed(0)}%</text></g>)}
      <polyline points={values.map((number, index) => `${xs[index]},${y(number)}`).join(' ')} fill="none" stroke="#f8c12c" strokeWidth="3" strokeDasharray="7 6"/>
      {values.map((number, index) => <g key={index}><circle cx={xs[index]} cy={y(number)} r="7" fill={index === 0 ? '#65b9e9' : '#f8c12c'} stroke="#102533" strokeWidth="2"/><text x={xs[index]} y="255" textAnchor="middle" fill="#c0d5de" fontSize="15">{monthName(index === 0 ? forecast.sourceThrough : forecast.forecasts[index - 1].month)}</text></g>)}
    </svg><div className="si-future-legend"><span><i className="observed"/>Published</span><span><i className="predicted"/>Model estimate</span></div></div>
    <div className="si-future-list">{forecast.forecasts.map(row => <div key={row.month}><span>{monthName(row.month)} <small>{row.horizon}-month horizon</small></span><strong>{row.predictedPct.toFixed(1)}%</strong><small>Past {row.horizon}-month test: {selected.testByHorizon[String(row.horizon)].maePoints.toFixed(2)} pp average miss</small></div>)}</div></div>
    <p className="si-future-note"><Info size={17}/>These are estimates, not published results. November and December were unreported when generated; January 2027 is a future month. The historical test assumed each previous month was already available, so real publication delays may increase error. No uncertainty range has been validated. <a href={forecast.sourceUrl} target="_blank" rel="noreferrer">MTA source <ArrowUpRight size={14}/></a></p></section>
}

export default function ServiceIntelligence({ service, family, extras }: { service: Service; family: Family; extras?: { subwayJourney?: Family; metroNorthService?: Family } }) {
  const [range, setRange] = useState<'2Y' | '5Y' | 'ALL'>('2Y')
  const [choice, setChoice] = useState('')
  const [selectedMonth, setSelectedMonth] = useState('')
  const [dayType, setDayType] = useState('weekday')
  const options = useMemo(() => service === 'Subway' ? [...new Set(family.rows.map(row => row.line ?? ''))].filter(Boolean).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }))
    : service === 'LIRR' ? [...new Set(family.rows.map(row => row.branch_line ?? ''))].filter(name => name && name !== 'System Total').sort()
      : [], [family.rows, service])
  const chosen = options.includes(choice) ? choice : options[0] ?? ''
  const allMonths = useMemo(() => [...new Set(family.rows.map(row => row.month))].sort(), [family.rows])
  const months = range === '2Y' ? allMonths.slice(-24) : range === '5Y' ? allMonths.slice(-60) : allMonths
  const month = months.includes(selectedMonth) ? selectedMonth : months.at(-1) ?? ''
  const series = metricSeries(family.rows, service, chosen)
  const primary = series[0]
  const earliest = months[0]
  const latest = months.at(-1)!
  const first = primary.values.get(earliest), last = primary.values.get(latest)
  const change = first !== undefined && last !== undefined ? last - first : null
  const heatMonths = allMonths.slice(-12)
  return <section className="si-section" aria-label={`${service} reliability analysis`}><div className="si-heading"><div><span>DEEPER SERVICE ANALYSIS · {service.toUpperCase()}</span><h2>Read the patterns behind the percentage.</h2><p>Explore published history, compare like-for-like measures, and see what the data can support.</p></div><Activity size={34}/></div>
    <div className="si-controls"><div className="si-range" role="group" aria-label="Trend range">{(['2Y','5Y','ALL'] as const).map(item => <button key={item} className={range === item ? 'active' : ''} onClick={() => { setRange(item); setSelectedMonth('') }} aria-pressed={range === item}>{item === 'ALL' ? 'All loaded' : item === '2Y' ? '2 years' : '5 years'}</button>)}</div>{options.length > 0 && <label>{service === 'Subway' ? 'Subway line' : 'LIRR branch'}<select value={chosen} onChange={event => { setChoice(event.target.value); setSelectedMonth('') }}>{options.map(option => <option key={option} value={option}>{option}</option>)}</select></label>}{service === 'Subway' && <label>Month comparison day type<select value={dayType} onChange={event => setDayType(event.target.value)}><option value="weekday">Weekday</option><option value="weekend">Weekend</option></select></label>}</div>
    <div className="si-main-grid"><div className="si-card si-trend-card"><div className="si-card-title"><div><span>01 / HISTORICAL TREND</span><h3>How has on-time performance changed?</h3></div><span>{monthName(earliest)} – {monthName(latest)}</span></div><div className="si-legend">{series.map(item => <span key={item.id}><i style={{background:item.color}}/>{item.label}</span>)}</div><TrendChart series={series} months={months} selected={month} onSelect={setSelectedMonth}/><div className="si-trend-foot"><div>{change === null ? <Info size={18}/> : change >= 0 ? <TrendingUp size={18}/> : <TrendingDown size={18}/>}<span>{change === null ? 'Comparable end points unavailable' : `${primary.label}: ${signed(change)} across the selected range`}</span></div><a href={family.sourceUrl} target="_blank" rel="noreferrer">Source <ArrowUpRight size={14}/></a></div></div>
      <div className="si-card si-side-card"><div className="si-card-title"><div><span>02 / OBSERVED SPREAD</span><h3>How consistent was this measure?</h3></div></div><Distribution series={primary} months={months}/><ExtraMeasure service={service} month={month} chosen={chosen} extras={extras} sirRows={family.rows}/></div></div>
    <div className="si-card si-heat-card"><div className="si-card-title"><div><span>03 / MONTH-TO-MONTH CHANGE</span><h3>Which results improved or declined?</h3></div><span>Latest 12 reported months · percentage points</span></div><ChangeHeatmap rows={family.rows} service={service} months={heatMonths} dayType={dayType}/><div className="si-heat-legend"><span><i className="down"/>Lower than previous month</span><span><i className="up"/>Higher than previous month</span><span>— No comparable prior-month value</span></div></div>
    {service === 'SIR' && <><FuturePanel/><ModelReview/></>}
    <p className="si-footnote">On-time measures differ by service. These charts use approved historical values through {monthName(family.coverage.last_month)}. A monthly percentage is never added across lines, branches, territories, or overlapping time groups.</p>
  </section>
}
