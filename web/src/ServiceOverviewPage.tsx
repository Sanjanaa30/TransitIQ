import { useEffect, useMemo, useState, type CSSProperties } from 'react'
import { ArrowRight, ArrowUpRight, CalendarDays, Info, TrainFront } from 'lucide-react'
import type { AlertSnapshot } from './liveAlerts'
import { isTrainServiceNotice } from './liveAlerts'
import ServiceIntelligence from './ServiceIntelligence'
import './serviceOverview.css'

type Service = 'Subway' | 'SIR' | 'LIRR' | 'MNR'
type Row = {
  month: string
  line?: string
  day_type?: string
  time_group?: string
  branch_line?: string
  published_on_time_pct?: string
  published_otp_pct?: string
  scheduled_trips?: number
  on_time_trips?: number
}
type Family = {
  sourceUrl: string
  coverage: { first_month: string; last_month: string; observed_months: number }
  revisionUtc: string
  version: string
  measure?: string
  note: string
  rows: Row[]
}
type Export = { status: 'approved'; families: Record<Service, Family> }
type ExtendedExport = Export & { extras?: { subwayJourney?: Family; metroNorthService?: Family } }
type HomeExport = { status: string; monthly: { services: Record<Service, { month: string; estimate: number } | null> } }

const SERVICES: { id: Service; name: string; subtitle: string; color: string; logo: string; agency: string }[] = [
  { id: 'Subway', name: 'Subway', subtitle: 'Terminal on time performance', color: '#1766bb', logo: '/service-logos/subway.svg', agency: 'subway' },
  { id: 'SIR', name: 'Staten Island Railway', subtitle: '7-Day on time performance', color: '#237c62', logo: '/service-logos/staten-island-railway.svg', agency: 'sir' },
  { id: 'LIRR', name: 'Long Island Rail Road', subtitle: 'Published system and branch performance', color: '#a76816', logo: '/service-logos/lirr.svg', agency: 'lirr' },
  { id: 'MNR', name: 'Metro-North Railroad', subtitle: 'East and West of Hudson performance', color: '#754aa0', logo: '/service-logos/metro-north.svg', agency: 'mnr' },
]
const percent = (row: Row) => {
  const value = Number(row.published_on_time_pct ?? row.published_otp_pct)
  return Number.isFinite(value) ? value : null
}
const monthName = (value: string) => /^\d{4}-\d{2}$/.test(value)
  ? new Intl.DateTimeFormat('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}-01T00:00:00Z`)) : value
const sourceDate = (value: string) => value ? new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'America/New_York' }).format(new Date(value)) : 'Unknown'
const rowLabel = (row: Row, service: Service) => service === 'Subway'
  ? `${row.line ?? 'Unknown'} · ${row.day_type ?? 'all days'}`
  : service === 'SIR' ? row.time_group ?? 'Unknown' : row.branch_line ?? 'Unknown'

function featuredRows(rows: Row[], service: Service) {
  if (service === 'SIR') return rows.filter(row => row.time_group === '7-Day')
  if (service === 'LIRR') return rows.filter(row => row.branch_line === 'System Total')
  if (service === 'MNR') return rows.filter(row => row.branch_line === 'East of Hudson' || row.branch_line === 'West of Hudson')
  return rows.filter(row => row.day_type === 'Weekday' || row.day_type === 'weekday')
}

export default function ServiceOverviewPage({ liveSnapshot, now }: { liveSnapshot: AlertSnapshot | null; now: number }) {
  const [data, setData] = useState<ExtendedExport | null>(null)
  const [home, setHome] = useState<HomeExport | null>(null)
  const [service, setService] = useState<Service>(() => {
    const requested = new URLSearchParams(window.location.search).get('service')
    return SERVICES.find(item => item.id === requested)?.id ?? 'Subway'
  })
  const [month, setMonth] = useState('')
  useEffect(() => {
    fetch('/data/service-overview.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('No checked export'); return response.json() })
      .then((value: ExtendedExport) => { if (value.status === 'approved' && value.families) setData(value) })
      .catch(() => setData(null))
    fetch('/data/home.json').then(response => response.json()).then((value: HomeExport) => { if (value.status === 'approved') setHome(value) }).catch(() => setHome(null))
  }, [])
  const family = data?.families[service]
  const config = SERVICES.find(item => item.id === service)!
  const months = useMemo(() => [...new Set(family?.rows.map(row => row.month) ?? [])].sort(), [family])
  const currentMonth = months.includes(month) ? month : months.at(-1) ?? ''
  const latestRows = useMemo(() => family?.rows.filter(row => row.month === currentMonth) ?? [], [family, currentMonth])
  const displayedRows = latestRows.filter(row => percent(row) !== null).sort((a, b) => (percent(b) ?? 0) - (percent(a) ?? 0))
  const headlineRows = featuredRows(latestRows, service)
  const headline = service === 'SIR' || service === 'LIRR' ? headlineRows[0] : null
  const ridership = home?.monthly.services[service]
  const alerts = liveSnapshot && Date.parse(liveSnapshot.staleAfterUtc) > now
    ? liveSnapshot.notices.filter(notice => notice.serviceIds.includes(config.agency as 'subway' | 'sir' | 'lirr' | 'mnr') && isTrainServiceNotice(notice) && notice.activePeriods.some(period => (!period.start || Date.parse(period.start) <= now) && (!period.end || now < Date.parse(period.end)))).length : null

  return <div className="so-page" style={{ '--so-color': config.color } as CSSProperties}>
    <section className="so-hero"><div><span className="so-eyebrow">TRANSITIQ / SERVICE OVERVIEW</span><h1>See how your service is performing.</h1><p>Explore published on time results for New York's train services. Each result is labeled with its measure and reporting month.</p></div><div className="so-hero-icon"><TrainFront size={58} strokeWidth={1.3}/><span>PUBLIC SERVICE DATA</span></div></section>
      <div className="so-inner"><div className="so-service-tabs" role="group" aria-label="Choose service">{SERVICES.map(item => <button key={item.id} className={service === item.id ? 'so-tab so-tab-active' : 'so-tab'} onClick={() => { const url = new URL(window.location.href); url.searchParams.set('service', item.id); window.history.replaceState(null, '', url); setService(item.id); setMonth('') }} style={{ '--so-tab-color': item.color } as CSSProperties} aria-pressed={service === item.id}><img src={item.logo} alt=""/><span>{item.name}</span></button>)}</div>
      <section className="so-service-head"><div><span className="so-eyebrow">{config.subtitle}</span><h2>{config.name}</h2><p>{family ? family.note : 'The checked service data export has not been connected to this build yet.'}</p></div><a href="/service-alerts" className="so-alert-link"><span>{alerts === null ? 'Current train alerts unavailable' : `${alerts} active train ${alerts === 1 ? 'notice' : 'notices'}`}</span><ArrowRight size={18}/></a></section>
      {family ? <>
        <div className="so-kpis"><div className="so-kpi"><span>HISTORICAL CHARTS THROUGH</span><strong>{monthName(family.coverage.last_month)}</strong><small>Historical performance</small></div><div className="so-kpi"><span>{service === 'LIRR' ? 'SYSTEM ON TIME' : service === 'SIR' ? '7-DAY ON TIME' : service === 'Subway' ? 'LINE MEASURES' : 'TERRITORIES'}</span><strong>{headline ? `${percent(headline)?.toFixed(1)}%` : service === 'MNR' ? 'East + West' : `${latestRows.length} results`}</strong><small>{service === 'Subway' ? 'Separate lines and day types' : service === 'MNR' ? 'Reported separately' : monthName(currentMonth)}</small></div><div className="so-kpi"><span>LATEST MONTHLY RIDERSHIP</span><strong>{ridership ? new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(ridership.estimate) : 'Unavailable'}</strong><small>{ridership ? `${monthName(ridership.month)} · estimated rides` : 'No connected estimate'}</small></div></div>
        <ServiceIntelligence service={service} family={family} extras={data?.extras} />
        <div className="so-content-grid so-content-grid-single"><section className="so-panel"><div className="so-panel-head"><div><span className="so-eyebrow">MONTHLY SNAPSHOT</span><h3>Which measures were reported?</h3></div><label className="so-picker">Month<select value={currentMonth} onChange={event => setMonth(event.target.value)}>{months.map(value => <option key={value} value={value}>{monthName(value)}</option>)}</select></label></div><p className="so-caption">{monthName(currentMonth)} · {service === 'LIRR' ? 'System Total is the publisher’s network measure; branches are shown separately.' : service === 'MNR' ? 'East and West of Hudson are separate territories, with no networkwide total.' : service === 'SIR' ? 'Time groups overlap; they are not added together.' : 'Lines and day types are separate measures.'}</p><div className="so-bars">{displayedRows.map(row => <div className="so-bar-row" key={`${row.month}-${rowLabel(row, service)}`}><div><span>{rowLabel(row, service)}</span><strong>{percent(row)?.toFixed(1)}%</strong></div><div className="so-track"><span style={{ width: `${percent(row)}%` }}/></div></div>)}</div></section></div>
        <div className="so-source"><Info size={18}/><div><strong>About this result</strong><p>{service === 'Subway' ? 'On time means a train reached its destination terminal on time. This is different from a rider’s full journey.' : service === 'SIR' ? 'The 7-Day rate is the published SIR service measure. Boat-related percentages are separate.' : service === 'LIRR' ? 'The published System Total is used for the network result. Branch percentages have no published train-count weights here.' : 'Published East and West of Hudson percentages are separate. They cannot be combined into a single network rate.'} Source last revised {sourceDate(family.revisionUtc)}. Reliability covers {family.coverage.observed_months} reported months, {monthName(family.coverage.first_month)}–{monthName(family.coverage.last_month)}. <a href={family.sourceUrl} target="_blank" rel="noreferrer">Open source <ArrowUpRight size={14}/></a></p></div></div>
        <div className="so-next-links"><a href="/ridership">Explore ridership <ArrowUpRight size={16}/></a><a href="/#nearby">Find Subway & SIR stations <ArrowUpRight size={16}/></a><a href="/service-alerts">See current train alerts <ArrowUpRight size={16}/></a></div>
      </> : <div className="so-unavailable"><CalendarDays size={28}/><h3>Checked reliability export needed</h3><p>This page is ready for the approved Gold data. Run the read only service overview export to connect the published values.</p></div>}
    </div>
  </div>
}
