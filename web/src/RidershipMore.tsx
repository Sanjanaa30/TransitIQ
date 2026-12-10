import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, CalendarDays, Clock3, Database, Info, Search, X } from 'lucide-react'
import { ForecastExplorer, isCurrentForecast, type ForecastData } from './ForecastExplorer'

type GroupName = 'Morning-entry pattern' | 'Evening-entry pattern'
type Station = { id: string; name: string; borough: string; routes: string; group: GroupName; completeDayPct: number }
export type RidershipMlData = {
  status: 'historical_results'
  groups: { status: 'approved_gold'; version: string; period: [string, string]; assignedCount: number; unassignedLowCoverageCount: number; profiles: Record<GroupName, { weekdayMorningPct: number; weekdayEveningPct: number }>; stations: Station[] }
  modelReview: { status: 'historical_local_evaluation'; testPeriod: string; availabilityGapAssumptionDays: number; baselineWapePct: number; catboostWapePct: number; scoredHours: number; laterReview: { testPeriod: string; stationsScored: number; stationsModelBetter: number; sevenDayTopThreePct: number; sevenDayExactPct: number } }
  forecastStatus: string
}

const number = new Intl.NumberFormat('en-US')
const boroughs: Record<string, string> = { M: 'Manhattan', Bk: 'Brooklyn', Bx: 'Bronx', Q: 'Queens', SI: 'Staten Island' }

export function ForecastReview({ data, forecast }: { data: RidershipMlData | null; forecast: ForecastData | null }) {
  const review = data?.modelReview
  const current = isCurrentForecast(forecast)
  const localPreview = forecast?.status === 'validated_local_catboost_preview'
  const showForecast = forecast && (localPreview || current)
  const [infoOpen, setInfoOpen] = useState(false)
  const infoButton = useRef<HTMLButtonElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const closeInfo = () => { setInfoOpen(false); requestAnimationFrame(() => infoButton.current?.focus()) }
  useEffect(() => {
    if (!infoOpen) return
    closeButton.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === 'Escape') closeInfo() }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [infoOpen])

  return <section className="ride-section" aria-labelledby="ride-forecast-title">
    <div className="ride-section-head"><div><span className="section-kicker">PREDICTION REVIEW</span><h2 id="ride-forecast-title">{localPreview && !current ? 'How did CatBoost estimate station activity?' : 'When might this station be more or less active?'}</h2><p>Explore a station’s predicted daily pattern, compare its mornings and evenings, and inspect any hour.</p></div><button ref={infoButton} className="ride-forecast-about" type="button" onClick={() => setInfoOpen(true)}><Info size={18} /> About this forecast</button></div>
    <div className="ride-panel">{showForecast ? <ForecastExplorer data={forecast} /> : <div className="ride-forecast-empty"><strong>No current station forecast is available.</strong><p>Open “About this forecast” to see the historical model check.</p></div>}</div>
    {infoOpen && <div className="dialog-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) closeInfo() }}><section className="source-dialog ride-forecast-dialog" role="dialog" aria-modal="true" aria-labelledby="ride-forecast-dialog-title"><button ref={closeButton} className="dialog-close" type="button" onClick={closeInfo} aria-label="Close forecast information"><X size={20} /></button><div className="section-kicker">ABOUT THE FORECAST</div><h2 id="ride-forecast-dialog-title">Know what you’re seeing.</h2><p>These are estimates of fare entries at a Subway station complex. They are not live crowd counts or counts of unique riders.</p>
      <div className="dialog-fact"><Database size={18} /><span><strong>Forecast shown</strong><br />{localPreview ? 'CatBoost · dated local preview' : current ? 'Eight-week historical baseline · checked Gold forecast' : 'No current forecast'}{forecast && <><br />{forecast.forecastStartLocal} to {forecast.forecastEndExclusiveLocal} (end exclusive)</>}</span></div>
      {forecast && <div className="dialog-fact"><CalendarDays size={18} /><span><strong>Source data used through</strong><br />{forecast.sourceThrough}{localPreview && <><br />The model and preview values were checked locally; this version was not published to Gold.</>}</span></div>}
      {review && <><div className="dialog-fact"><Clock3 size={18} /><span><strong>Historical CatBoost check · {review.testPeriod}</strong><br />CatBoost error: {review.catboostWapePct.toFixed(2)}% · baseline error: {review.baselineWapePct.toFixed(2)}%<br />{number.format(review.scoredHours)} tested station-hours</span></div><div className="dialog-fact"><Info size={18} /><span><strong>How to read the error</strong><br />These are weighted absolute percentage errors; lower is better. The test assumed a {review.availabilityGapAssumptionDays}-day data availability gap. Past results do not guarantee the error of a particular future hour.</span></div></>}
      <div className="dialog-note"><Info size={17} />{localPreview ? 'This is a dated demonstration based on saved data, not a refreshed or Gold-published forecast.' : 'Forecasts can differ from later published entries, especially during unusual service or weather.'}</div>
    </section></div>}
  </section>
}

export function GroupExplorer({ data }: { data: RidershipMlData | null }) {
  const [query, setQuery] = useState('')
  const [selectedId, setSelectedId] = useState('611')
  const groups = data?.groups
  const stations = groups?.stations ?? []
  const matches = useMemo(() => query.trim() ? stations.filter(row => `${row.name} ${row.id} ${row.borough} ${row.routes}`.toLowerCase().includes(query.trim().toLowerCase())).slice(0, 8) : [], [stations, query])
  const selected = stations.find(row => row.id === selectedId) ?? stations[0]
  const profile = selected && groups?.profiles[selected.group]
  const peers = selected ? stations.filter(row => row.group === selected.group && row.id !== selected.id).sort((a, b) => Number(b.borough === selected.borough) - Number(a.borough === selected.borough) || a.name.localeCompare(b.name)).slice(0, 5) : []
  return <section className="ride-section" aria-labelledby="ride-groups-title"><div className="ride-section-head"><div><span className="section-kicker">HISTORICAL USAGE PATTERNS · ML</span><h2 id="ride-groups-title">Which stations have a daily rhythm like mine?</h2><p>Choose a Subway complex to see its past entry pattern and other stations in the same group.</p></div></div><div className="ride-panel"><div className="ride-groups-wrap">
    {groups && selected && profile ? <><label className="ride-group-search"><Search size={17} /><span className="sr-only">Search station name or complex ID</span><input value={query} onChange={event => setQuery(event.target.value)} placeholder="Find a Subway complex" /></label>
      {query.trim() && <div className="ride-pattern-matches" aria-label="Matching grouped complexes">{matches.length ? matches.map(row => <button key={row.id} type="button" onClick={() => { setSelectedId(row.id); setQuery('') }}>{row.name}<small>#{row.id} · {boroughs[row.borough] ?? row.borough}</small></button>) : <p>No station with a checked pattern matches this search. Some complexes lack enough complete days.</p>}</div>}
      <div className="ride-pattern-grid"><div className="ride-pattern-feature" aria-live="polite"><span className="ride-status-pill ride-status-approved">Checked historical pattern</span><h3>{selected.name}</h3><p>{boroughs[selected.borough] ?? selected.borough} · Complex {selected.id} · {selected.completeDayPct.toFixed(1)}% complete days</p><strong>{selected.group.startsWith('Morning') ? 'Morning-oriented group' : 'Evening-oriented group'}</strong><p>This complex belongs to a group with a similar daily shape. This describes past timing, not the number of riders or a future prediction.</p></div><div className="ride-pattern-profile"><small>IF THIS GROUP HAD 100 WEEKDAY ENTRIES</small><div><span>7–9 am</span><strong>about {profile.weekdayMorningPct}</strong><i style={{ width: `${profile.weekdayMorningPct}%` }} /></div><div><span>4–7 pm</span><strong>about {profile.weekdayEveningPct}</strong><i style={{ width: `${profile.weekdayEveningPct}%` }} /></div><p>These are averages for the group, not exact shares for {selected.name}. The remaining entries happen at other hours.</p></div></div>
      <div className="ride-pattern-peers"><h3>Other stations with this pattern</h3><div>{peers.map(row => <button key={row.id} type="button" onClick={() => setSelectedId(row.id)}><strong>{row.name}</strong><span>{boroughs[row.borough] ?? row.borough} · #{row.id} <ArrowRight size={14} /></span></button>)}</div></div>
      <p className="ride-chart-note">January–October 2026 · {groups.assignedCount} complexes were grouped. {groups.unassignedLowCoverageCount} had too few complete days, and one had no complete-day profile. Stations in the same group have a similar timing pattern; the list is not a nearest-station ranking.</p>
    </> : <div className="ride-data-connection"><div className="ride-data-connection-icon"><Database size={22} /></div><div><span className="ride-status-pill">Website export needed</span><h3>Historical station groups</h3><p>The approved group export is not connected to this build.</p></div></div>}
  </div></div></section>
}
