import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { Bell, CalendarClock, Info, Search, TrainFront } from 'lucide-react'
import type { Agency, AlertSnapshot, Notice } from './liveAlerts'
import { isTrainServiceNotice } from './liveAlerts'
import './incidents.css'

const SubwayArrivals = lazy(() => import('./SubwayArrivals'))

type Station = { id: number; name: string; borough: string; routes: string }
type Hourly = { status: 'approved'; coverage: { endMonth: string }; stations: { id: string; latest: { weekdayProfile: { hour: number; entries: number; observedHours: number }[]; weekendProfile: { hour: number; entries: number; observedHours: number }[] } }[] }

const agencies: { id: Agency; name: string }[] = [
  { id: 'subway', name: 'Subway' }, { id: 'sir', name: 'Staten Island Railway' },
  { id: 'lirr', name: 'LIRR' }, { id: 'mnr', name: 'Metro-North' },
]
const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })

function newYorkLocal(iso: string) {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(new Date(iso))
  const get = (type: string) => parts.find(part => part.type === type)?.value ?? ''
  return `${get('year')}-${get('month')}-${get('day')}T${get('hour')}:${get('minute')}`
}

function periodIncludes(notice: Notice, localTime: string) {
  return notice.activePeriods.some(period => (!period.start || newYorkLocal(period.start) <= localTime) && (!period.end || localTime < newYorkLocal(period.end)))
}
function periodIncludesNow(notice: Notice, now: number) {
  return notice.activePeriods.some(period => (!period.start || Date.parse(period.start) <= now) && (!period.end || now < Date.parse(period.end)))
}

function noticePeriod(notice: Notice, atMs?: number) {
  const period = notice.activePeriods.find(item => atMs !== undefined && (!item.start || Date.parse(item.start) <= atMs) && (!item.end || atMs < Date.parse(item.end))) ?? notice.activePeriods[0]
  if (!period) return 'MTA active period unavailable'
  const format = (value: string) => new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(new Date(value))
  return `MTA active period: ${period.start ? format(period.start) : 'start not listed'} – ${period.end ? format(period.end) : 'end not listed'} ET${notice.activePeriods.length > 1 ? ` · ${notice.activePeriods.length} periods` : ''}`
}
function trainOnlyDescription(value: string | null) {
  return value?.split(/\n\s*\n/).filter(paragraph => !/\bbus(?:es)?\b/i.test(paragraph)).join('\n\n').trim() || null
}

export default function ServiceAlertsPage({ liveSnapshot, now }: { liveSnapshot: AlertSnapshot | null; now: number }) {
  const [historical, setHistorical] = useState<AlertSnapshot | null>(null)
  const [mode, setMode] = useState<'live' | 'replay'>('live')
  const [scope, setScope] = useState<'all' | 'station'>('all')
  const [stations, setStations] = useState<Station[]>([])
  const [hourly, setHourly] = useState<Hourly | null>(null)
  const [agency, setAgency] = useState<Agency>('subway')
  const [stationId, setStationId] = useState('611')
  const [search, setSearch] = useState('')
  const [atLocal, setAtLocal] = useState('')

  useEffect(() => {
    fetch('/data/service-incidents.json', { cache: 'no-store' }).then(response => { if (!response.ok) throw new Error('No checked alert snapshot'); return response.json() }).then((value: AlertSnapshot) => { if (value.status === 'checked_historical_snapshot') { setHistorical(value); setAtLocal(newYorkLocal(value.capturedAtUtc)) } }).catch(() => setHistorical(null))
    fetch('/data/stations.json').then(response => response.json()).then(value => setStations(value.stations)).catch(() => setStations([]))
    fetch('/data/ridership-hourly.json').then(response => response.json()).then((value: Hourly) => { if (value.status === 'approved') setHourly(value) }).catch(() => setHourly(null))
  }, [])

  const snapshot = mode === 'live' ? liveSnapshot : historical
  const selectedLocal = mode === 'live' ? newYorkLocal(new Date(now).toISOString()) : atLocal
  const stationChoices = useMemo(() => stations.filter(row => agency === 'sir' ? row.borough === 'SI' : row.borough !== 'SI'), [stations, agency])
  const station = stationChoices.find(row => String(row.id) === stationId) ?? stationChoices[0]
  const matches = search.trim() ? stationChoices.filter(row => `${row.name} ${row.id} ${row.routes}`.toLowerCase().includes(search.trim().toLowerCase())).slice(0, 8) : []
  const atHour = Number(selectedLocal.slice(11, 13))
  const selectedDate = selectedLocal.slice(0, 10)
  const dayOfWeek = selectedDate ? new Date(`${selectedDate}T12:00:00Z`).getUTCDay() : -1
  const dayType = dayOfWeek === 0 || dayOfWeek === 6 ? 'weekend' : 'weekday'
  const profile = hourly?.stations.find(row => row.id === String(station?.id))?.latest[dayType === 'weekday' ? 'weekdayProfile' : 'weekendProfile']
  const observed = profile?.find(row => row.hour === atHour)
  const historicalHourlyAverage = observed?.observedHours ? observed.entries / observed.observedHours : null

  const listed = snapshot?.notices.filter(notice => isTrainServiceNotice(notice) && notice.serviceIds.includes(agency) && (mode === 'live' ? periodIncludesNow(notice, now) : selectedLocal && periodIncludes(notice, selectedLocal))) ?? []
  const stationScope = scope === 'station' && (agency === 'subway' || agency === 'sir')
  const exact = agency === 'subway' || agency === 'sir' ? listed.filter(notice => station && notice.complexIds.includes(String(station.id))) : []
  const routes = new Set(station?.routes.split(/\s+/).filter(Boolean) ?? [])
  const broad = agency === 'subway' || agency === 'sir'
    ? listed.filter(notice => notice.complexIds.length === 0 && (notice.routeIds.length === 0 || notice.routeIds.some(route => routes.has(route))))
    : listed

  const noticeCard = (notice: Notice, exactStation: boolean) => <article className="incident-notice" key={notice.id}>
    <div className="incident-notice-top"><span>{scope === 'all' ? 'MTA service notice' : exactStation ? 'Station explicitly listed' : agency === 'subway' || agency === 'sir' ? `${notice.routeIds.length ? 'Route' : 'Agency'} notice · station impact unconfirmed` : 'Agency notice · station impact not checked'}</span><small>{notice.routeIds.length ? notice.routeIds.join(' · ') : agencies.find(item => item.id === agency)?.name}</small></div>
    <h3>{notice.headline}</h3>{trainOnlyDescription(notice.description) && <p>{trainOnlyDescription(notice.description)}</p>}
    <div className="incident-notice-period"><CalendarClock size={15} /><span>{noticePeriod(notice, mode === 'live' ? now : undefined)}{notice.sourceUpdatedAtUtc && <small>MTA notice last updated {new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric', month: 'short', day: 'numeric' }).format(new Date(notice.sourceUpdatedAtUtc))}</small>}</span></div>
  </article>

  return <div className={stationScope ? 'incidents-page incidents-station-view' : agency === 'subway' || agency === 'sir' ? 'incidents-page incidents-rail-all-view' : 'incidents-page'}><section className="incidents-hero"><span className="section-kicker">MTA SERVICE ALERTS</span><h1>Current train service alerts</h1><p>See train delays, suspensions, skipped stops, and boarding changes by service. Bus replacement and station facility notices are excluded. Train notices may be shortened; the MTA feed has the full text.</p></section><div className="incidents-content">
    <div className="incident-mode" role="group" aria-label="Alert view"><button type="button" aria-pressed={mode === 'live'} onClick={() => setMode('live')}>Current alerts</button><button type="button" aria-pressed={mode === 'replay'} onClick={() => setMode('replay')}>Saved snapshot demo</button></div>
    {mode === 'live' && <Suspense fallback={<div className="incident-empty">Loading Subway arrivals…</div>}><SubwayArrivals stations={stations} stationId={Number(stationId)} onStationChange={id => setStationId(String(id))} /></Suspense>}
    {snapshot ? <><div className={mode === 'live' ? 'incident-snapshot incident-snapshot-live' : 'incident-snapshot'}><Bell size={22} /><div><strong>{mode === 'live' ? 'Live MTA feed' : 'Historical snapshot'} checked {new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(snapshot.capturedAtUtc))} ET</strong><p>{mode === 'live' ? 'Refreshed about every minute. The full feed timestamp is checked before notices appear; if the feed is unavailable or old, current results are hidden.' : 'This snapshot expired 90 minutes after capture. Selected dates replay what was listed then, including planned notices; they do not verify later service.'}</p></div></div>
      <div className="incident-controls"><div><span className="section-kicker">01 / SERVICE</span><div className="incident-agencies" role="group" aria-label="Choose service">{agencies.map(item => <button key={item.id} type="button" aria-pressed={agency === item.id} onClick={() => { setAgency(item.id); setSearch(''); setStationId(item.id === 'sir' ? '501' : '306') }}>{item.name}</button>)}</div></div>{mode === 'live' ? <div className="incident-time"><span className="section-kicker">02 / TIME · ET</span><strong>Now · {new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit' }).format(new Date(now))}</strong></div> : <label className="incident-time"><span className="section-kicker">02 / DATE & TIME · ET</span><input type="datetime-local" value={atLocal} onChange={event => setAtLocal(event.target.value)} /></label>}</div>
      {(agency === 'subway' || agency === 'sir') && <div className="incident-mode incident-scope" role="group" aria-label="Alert scope"><button type="button" aria-pressed={scope === 'all'} onClick={() => setScope('all')}>All {agency === 'subway' ? 'Subway' : 'SIR'} notices ({listed.length})</button><button type="button" aria-pressed={scope === 'station'} onClick={() => setScope('station')}>At a station</button></div>}
      {(agency === 'subway' || agency === 'sir') && scope === 'all' && <section className="incident-overview" aria-live="polite"><div className="incident-results-title"><span className="section-kicker">{mode === 'live' ? 'ACTIVE MTA NOTICES' : 'SAVED FEED RESULTS'}</span><h2>{agency === 'subway' ? 'Subway' : 'Staten Island Railway'} notices · {listed.length}</h2><p>{mode === 'live' ? 'Active now according to the checked MTA feed.' : 'Listed at the chosen time in the saved snapshot.'} Choose “At a station” to see exact station matches.</p></div><div className="incident-list">{listed.length ? listed.map(notice => noticeCard(notice, false)) : <div className="incident-empty">No active notice for this service at the selected time.</div>}</div></section>}
      {(agency === 'subway' || agency === 'sir') && <div className="incident-station"><span className="section-kicker">03 / STATION</span><label><Search size={18} /><input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search station, complex ID, or route" /></label>{search.trim() && <div className="incident-matches">{matches.length ? matches.map(row => <button type="button" key={row.id} onClick={() => { setStationId(String(row.id)); setSearch('') }}>{row.name}<small>#{row.id} · {row.routes}</small></button>) : <p>No station matches that search.</p>}</div>}<div className="incident-selected"><TrainFront size={20} /><div><strong>{station?.name ?? 'Choose a station'}</strong><span>{station ? `Complex ${station.id} · listed routes ${station.routes}` : ''}</span></div></div></div>}
      {(agency === 'subway' || agency === 'sir') && <div className="incident-hour-context"><Info size={18} /><span>{historicalHourlyAverage === null ? 'Historical station-hour comparison unavailable for this selection.' : `In ${hourly?.coverage.endMonth}, this complex averaged ${whole.format(historicalHourlyAverage)} estimated entries during ${atHour}:00–${atHour + 1}:00 on observed ${dayType}s.`} Historical entries describe the whole complex, not people affected by an alert.</span></div>}
      <section className="incident-results" aria-live="polite"><div className="incident-results-title"><span className="section-kicker">{mode === 'live' ? 'ACTIVE MTA NOTICES' : 'SAVED FEED RESULTS'}</span><h2>{agency === 'subway' || agency === 'sir' ? `Notices naming ${station?.name ?? 'this station'}` : `${agencies.find(item => item.id === agency)?.name} notices`}</h2><p>{mode === 'live' ? 'Active at the current time according to the checked MTA feed.' : `At the chosen time according to the ${new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', month: 'short', day: 'numeric' }).format(new Date(snapshot.capturedAtUtc))} snapshot.`} A missing match does not prove normal service.</p></div><div className="incident-list">{exact.length ? exact.map(notice => noticeCard(notice, true)) : agency === 'subway' || agency === 'sir' ? <div className="incident-empty">No active notice explicitly names the selected station in this {mode === 'live' ? 'feed' : 'snapshot'} at the chosen time.</div> : null}{(agency === 'lirr' || agency === 'mnr') && (broad.length ? broad.map(notice => noticeCard(notice, false)) : <div className="incident-empty">No matching agency notice was listed for this time in the {mode === 'live' ? 'feed' : 'saved snapshot'}.</div>)}</div></section>
      {(agency === 'subway' || agency === 'sir') && <section className="incident-results incident-broad"><div className="incident-results-title"><span className="section-kicker">WIDER SERVICE CONTEXT</span><h2>Route and agency notices</h2><p>These notices do not name this station. We cannot confirm station impact from their selectors.</p></div><div className="incident-list">{broad.length ? broad.map(notice => noticeCard(notice, false)) : <div className="incident-empty">No additional route or agency notice in this snapshot for the selected time.</div>}</div></section>}
      <p className="incident-method">Source: <a href={snapshot.sourceUrl} target="_blank" rel="noreferrer">MTA all-alerts feed</a>. {mode === 'live' ? 'Current notices come directly from the MTA feed and pass timestamp and structure checks in the browser.' : 'Alert text and planned periods came from a hash-verified saved snapshot.'} Exact station matches use checked GTFS stop-to-complex references. Historical entry context is from the last approved hourly month; it is not an estimate of riders affected or a safety score.</p>
    </> : <div className="incident-empty">{mode === 'live' ? <>Current MTA alerts are unavailable or have not passed the freshness check. <button type="button" className="incident-replay-link" onClick={() => setMode('replay')}>View the dated snapshot demo</button></> : 'A checked alert snapshot is not connected to this website build.'}</div>}
  </div></div>
}
