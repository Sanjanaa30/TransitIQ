import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Clock3, RefreshCw, Search, TrainFront } from 'lucide-react'
import { loadArrivalBoard, type Arrival, type ArrivalBoard, type SubwayStation } from './subwayRealtime'
import './subwayArrivals.css'

const routeColors: Record<string, string> = {
  '1': '#ee352e', '2': '#ee352e', '3': '#ee352e', '4': '#00933c', '5': '#00933c', '6': '#00933c', '6X': '#00933c',
  '7': '#b933ad', A: '#0039a6', C: '#0039a6', E: '#0039a6', B: '#ff6319', D: '#ff6319', F: '#ff6319', M: '#ff6319',
  G: '#6cbe45', J: '#996633', Z: '#996633', L: '#a7a9ac', N: '#fccc0a', Q: '#fccc0a', R: '#fccc0a', W: '#fccc0a',
  GS: '#808183', FS: '#808183', H: '#808183',
}
const darkTextRoutes = new Set(['G', 'L', 'N', 'Q', 'R', 'W'])
const etTime = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' })

function ArrivalRow({ row, now }: { row: Arrival; now: number }) {
  const minutes = Math.max(0, Math.ceil((row.arrivalMs - now) / 60_000))
  return <li className="arrival-row">
    <span className="arrival-route" style={{ background: routeColors[row.route] ?? '#557285', color: darkTextRoutes.has(row.route) ? '#142f42' : '#fff' }}>{row.route}</span>
    <span className="arrival-detail"><strong>{row.destination ? `Toward ${row.destination}` : `${row.direction} train`}</strong><small>{etTime.format(new Date(row.arrivalMs))} ET · {row.movement === 'recent' ? 'Recent train update' : row.movement === 'check_train' ? 'Train update may be old' : 'Train movement unavailable'}</small></span>
    <strong className="arrival-minutes">{minutes === 0 ? 'Due' : `${minutes} min`}</strong>
  </li>
}

export default function SubwayArrivals({ stations, stationId, onStationChange }: { stations: SubwayStation[]; stationId: number; onStationChange: (id: number) => void }) {
  const [query, setQuery] = useState('')
  const [board, setBoard] = useState<ArrivalBoard | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [now, setNow] = useState(Date.now())
  const subwayStations = useMemo(() => stations.filter(row => row.borough !== 'SI'), [stations])
  const station = subwayStations.find(row => row.id === stationId) ?? subwayStations[0]
  const matches = query.trim() ? subwayStations.filter(row => `${row.name} ${row.routes} ${row.id}`.toLowerCase().includes(query.trim().toLowerCase())).slice(0, 8) : []

  useEffect(() => {
    if (!station) return
    let stopped = false
    let controller: AbortController | null = null
    async function refresh() {
      controller?.abort()
      controller = new AbortController()
      const current = controller
      const timeout = window.setTimeout(() => current.abort(), 15_000)
      try {
        const next = await loadArrivalBoard(station!, stations, current.signal)
        if (!stopped && current === controller) { setBoard(next); setError(''); setLoading(false) }
      } catch {
        if (!stopped && current === controller) { setBoard(null); setError('Live MTA arrivals could not be checked for this station.'); setLoading(false) }
      } finally { window.clearTimeout(timeout); if (!stopped) setNow(Date.now()) }
    }
    setBoard(null)
    setError('')
    setLoading(true)
    void refresh()
    const poll = window.setInterval(() => { void refresh() }, 30_000)
    const clock = window.setInterval(() => setNow(Date.now()), 10_000)
    const visible = () => { if (!document.hidden) void refresh() }
    document.addEventListener('visibilitychange', visible)
    return () => { stopped = true; controller?.abort(); window.clearInterval(poll); window.clearInterval(clock); document.removeEventListener('visibilitychange', visible) }
  }, [station?.id, station?.routes, stations])

  const current = board && now - board.capturedMs < 120_000 ? board : null
  const upcoming = current?.arrivals.filter(row => row.arrivalMs >= now - 15_000) ?? []
  const byDirection = (direction: Arrival['direction']) => upcoming.filter(row => row.direction === direction).slice(0, 5)

  return <section className="subway-arrivals" aria-labelledby="arrivals-title">
    <div className="arrival-heading"><div><span className="section-kicker">LIVE SUBWAY · GTFS REALTIME</span><h2 id="arrivals-title">When is the next train?</h2><p>MTA predicted arrivals for a selected station. The feed refreshes while this page is open.</p></div><span className="arrival-source"><RefreshCw size={16} /> About every 30 seconds</span></div>
    <div className="arrival-picker"><label><Search size={18} /><input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Find a Subway station" aria-label="Find a Subway station" /></label>{query.trim() && <div className="arrival-suggestions">{matches.length ? matches.map(row => <button type="button" key={row.id} onClick={() => { onStationChange(row.id); setQuery('') }}>{row.name}<small>#{row.id} · {row.routes}</small></button>) : <p>No station matches this search.</p>}</div>}</div>
    <div className="arrival-station"><TrainFront size={20} /><strong>{station?.name ?? 'Loading stations'}</strong><small>{station ? `Complex ${station.id} · MTA-listed routes ${station.routes}` : ''}</small></div>
    {loading && <div className="arrival-state" role="status">Checking MTA train feeds…</div>}
    {!loading && !current && <div className="arrival-state arrival-unavailable" role="status"><AlertTriangle size={19} /> {error || 'Arrival data is stale. Waiting for a fresh MTA feed.'}</div>}
    {current && <><div className="arrival-freshness"><Clock3 size={16} /> Feed updated {etTime.format(new Date(current.feedTimeMs))} ET · checked {etTime.format(new Date(current.capturedMs))} ET{current.missingFeeds.length ? <span> · Partial feed coverage: {current.missingFeeds.join(', ')} unavailable</span> : null}</div><div className="arrival-directions">{(['Northbound', 'Southbound'] as const).map(direction => <div className="arrival-direction" key={direction}><h3>{direction}</h3><ul>{byDirection(direction).length ? byDirection(direction).map(row => <ArrivalRow row={row} now={now} key={row.key} />) : <li className="arrival-none">No train prediction in the next hour from the checked feeds.</li>}</ul></div>)}</div></>}
    <p className="arrival-note">Times are MTA predictions and can change. This station selection also applies to the alert station filter. “Recent train update” describes feed movement timing, not a mapped train location. The final stop shown by a trip is used for “Toward” labels. <a href="https://api.mta.info/" target="_blank" rel="noreferrer">MTA realtime source</a></p>
  </section>
}
