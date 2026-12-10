import { useEffect, useMemo, useState, type CSSProperties } from 'react'
import { ArrowDownRight, ArrowRight, ArrowUpRight, CalendarDays, Info, TrendingUp } from 'lucide-react'
import './ridership.css'
import { MonthlyChart, MatchedComparison, DailyCalendar } from './RidershipVisuals'
import { ForecastReview, type RidershipMlData } from './RidershipMore'
import type { ForecastData } from './ForecastExplorer'
import { HourlySection, OccupancySection, type HourlyData, type OccupancyData } from './RidershipDetails'
import MonthPicker from './MonthPicker'

type Service = 'Subway' | 'SIR' | 'LIRR' | 'MNR'
type MonthlyRow = { month: string; service: Service; estimate: number }
type DailyRow = { date: string; service: Service; estimate: number | null }
type Source = { coverageStart: string; coverageEnd: string; revisionUtc: string; url: string; runId: string }
type RidershipData = {
  status: 'approved' | 'awaiting_export'
  monthlySource: Source
  dailySource: Source
  monthly: MonthlyRow[]
  daily: DailyRow[]
}

const SERVICES: { id: Service; label: string; color: string; badge: string }[] = [
  { id: 'Subway', label: 'Subway', color: '#0039a6', badge: 'S' },
  { id: 'SIR', label: 'Staten Island Railway', color: '#237c62', badge: 'SI' },
  { id: 'LIRR', label: 'Long Island Rail Road', color: '#a76816', badge: 'L' },
  { id: 'MNR', label: 'Metro-North Railroad', color: '#754aa0', badge: 'M' },
]

const EMPTY: RidershipData = {
  status: 'awaiting_export',
  monthlySource: { coverageStart: '2019-01', coverageEnd: '2026-09', revisionUtc: '', url: 'https://data.ny.gov/d/xfre-bxip', runId: '' },
  dailySource: { coverageStart: '2020-03-01', coverageEnd: '2026-12-01', revisionUtc: '', url: 'https://data.ny.gov/d/sayj-mze2', runId: '' },
  monthly: [], daily: [],
}

const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })

function monthName(value: string) {
  if (!/^\d{4}-\d{2}$/.test(value)) return value
  return new Intl.DateTimeFormat('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}-01T00:00:00Z`))
}

function dayName(value: string) {
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}T00:00:00Z`))
}

function sourceDate(value: string) {
  if (!value) return 'Website export pending'
  return new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'America/New_York' }).format(new Date(value))
}

export default function RidershipPage() {
  const [data, setData] = useState<RidershipData>(EMPTY)
  const [mlData, setMlData] = useState<RidershipMlData | null>(null)
  const [forecastData, setForecastData] = useState<ForecastData | null>(null)
  const [catboostPreview, setCatboostPreview] = useState<ForecastData | null>(null)
  const [hourlyData, setHourlyData] = useState<HourlyData | null>(null)
  const [occupancyData, setOccupancyData] = useState<OccupancyData | null>(null)
  const [service, setService] = useState<Service>('Subway')
  const [calendarMonth, setCalendarMonth] = useState('')

  useEffect(() => {
    fetch('/data/ridership.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('Ridership export unavailable'); return response.json() })
      .then((value: RidershipData) => setData(value))
      .catch(() => setData(EMPTY))
  }, [])

  useEffect(() => {
    fetch('/data/ridership-ml.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('Historical ML export unavailable'); return response.json() })
      .then((value: RidershipMlData) => { if (value.status === 'historical_results' && value.groups.status === 'approved_gold') setMlData(value) })
      .catch(() => setMlData(null))
  }, [])

  useEffect(() => {
    fetch('/data/ridership-forecast.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('Forecast export unavailable'); return response.json() })
      .then((value: ForecastData) => { if (value.status === 'verified_experimental_forecast') setForecastData(value) })
      .catch(() => setForecastData(null))
  }, [])

  useEffect(() => {
    fetch('/data/ridership-catboost-preview.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('CatBoost preview unavailable'); return response.json() })
      .then((value: ForecastData) => { if (value.status === 'validated_local_catboost_preview') setCatboostPreview(value) })
      .catch(() => setCatboostPreview(null))
  }, [])

  useEffect(() => {
    fetch('/data/ridership-hourly.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('Hourly export unavailable'); return response.json() })
      .then((value: HourlyData) => { if (value.status === 'approved') setHourlyData(value) })
      .catch(() => setHourlyData(null))
    fetch('/data/ridership-occupancy.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('Occupancy export unavailable'); return response.json() })
      .then((value: OccupancyData) => { if (value.status === 'approved') setOccupancyData(value) })
      .catch(() => setOccupancyData(null))
  }, [])

  const months = useMemo(() => [...new Set(data.daily.map(row => row.date.slice(0, 7)))].sort(), [data.daily])
  useEffect(() => {
    if (!months.length) return
    const [year, month] = data.dailySource.coverageEnd.slice(0, 7).split('-').map(Number)
    const finalDay = new Date(Date.UTC(year, month, 0)).getUTCDate()
    const isPartialMonth = Number(data.dailySource.coverageEnd.slice(8)) < finalDay
    const preferred = months.length > 1 && isPartialMonth ? months.at(-2)! : months.at(-1)!
    setCalendarMonth(preferred)
  }, [months, data.dailySource.coverageEnd])
  const selected = SERVICES.find(item => item.id === service)!
  const monthlySeries = data.monthly.filter(row => row.service === service)
  const latest = monthlySeries.at(-1)
  const prior = monthlySeries.length > 1 ? monthlySeries.at(-2) : null
  const change = latest && prior && prior.estimate > 0 ? (latest.estimate / prior.estimate - 1) * 100 : null
  const latestDaily = data.daily.reduce<DailyRow | null>((best, row) => row.service === service && row.estimate !== null && (!best || row.date > best.date) ? row : best, null)

  return <div className="ride-page">
    <div className="ride-hero"><div className="ride-hero-inner"><div><div className="section-kicker">RIDER & RIDERSHIP EXPLORER</div><h1>How New York moves, over time.</h1><p>Follow published ridership estimates from the monthly picture down to individual travel days. Choose a service and explore its history.</p><div className="ride-hero-tags"><span><CalendarDays size={16} /> Monthly history from {monthName(data.monthlySource.coverageStart)}</span><span><TrendingUp size={16} /> Daily history from March 2020</span></div></div></div></div>

    <div className="ride-content">
      <div className="ride-toolbar"><div><span className="section-kicker">CHOOSE A SERVICE</span><h2>Ridership by service</h2></div><div className="ride-service-tabs" role="group" aria-label="Choose a transit service">{SERVICES.map(item => <button key={item.id} type="button" className={service === item.id ? 'ride-service-active' : ''} style={{ '--ride-color': item.color } as CSSProperties} onClick={() => setService(item.id)} aria-pressed={service === item.id}><span className="ride-service-mark" aria-hidden="true">{item.badge}</span><span>{item.label}</span></button>)}</div></div>

      <div className="ride-stat-grid">
        <div className="ride-stat ride-stat-feature" style={{ '--ride-color': selected.color } as CSSProperties}><small>LATEST PUBLISHED MONTH</small><strong>{latest ? whole.format(Math.round(latest.estimate)) : 'Awaiting data'}</strong><span>{latest ? `${monthName(latest.month)} · estimated rides` : 'Checked result not connected yet'}</span></div>
        <a className="ride-stat ride-stat-action" href="#ride-trend-title" aria-label="View monthly ridership trend" title="View monthly ridership trend"><small>CHANGE FROM PREVIOUS MONTH</small><strong>{change === null ? '—' : `${change > 0 ? '+' : ''}${change.toFixed(1)}%`}</strong><span>{change === null ? 'Available with monthly Gold export' : `${monthName(prior!.month)} to ${monthName(latest!.month)}`}</span>{change !== null && (change >= 0 ? <ArrowUpRight size={20} /> : <ArrowDownRight size={20} />)}</a>
        <div className="ride-stat"><small>LATEST PUBLISHED DAY</small><strong>{latestDaily ? whole.format(Math.round(latestDaily.estimate!)) : 'Awaiting data'}</strong><span>{latestDaily ? `${dayName(latestDaily.date)} · estimated rides` : 'Checked result not connected yet'}</span></div>
      </div>

      <div className="ride-overview-grid">
      <section className="ride-section" aria-labelledby="ride-trend-title"><div className="ride-section-head"><div><span className="section-kicker">01 / LONG VIEW</span><h2 id="ride-trend-title">How has monthly ridership changed?</h2><p>Hover, tap, or use the slider to inspect a reporting month.</p></div><a href={data.monthlySource.url} target="_blank" rel="noreferrer">Monthly source <ArrowUpRight size={15} /></a></div><div className="ride-panel"><div className="ride-panel-title"><strong>{selected.label} monthly estimate</strong><span>{monthName(data.monthlySource.coverageStart)} – {monthName(data.monthlySource.coverageEnd)}</span></div><MonthlyChart rows={data.monthly} service={service} color={selected.color} /></div></section>

      <section className="ride-section" aria-labelledby="ride-compare-title"><div className="ride-section-head"><div><span className="section-kicker">02 / FAIR COMPARISON</span><h2 id="ride-compare-title">How does ridership compare with pre-COVID 2019?</h2><p>We compare the same months in 2019 and the latest published year.</p></div></div><div className="ride-panel"><div className="ride-panel-title"><strong>Matched-month change by service</strong><span>Published monthly estimates</span></div><MatchedComparison rows={data.monthly} /></div></section>

      </div>

      <section className="ride-section" aria-labelledby="ride-daily-title"><div className="ride-section-head"><div><span className="section-kicker">03 / DAY BY DAY</span><h2 id="ride-daily-title">Which days were busiest?</h2><p>The calendar shows daily estimates, missing values, and the busiest observed date.</p></div><MonthPicker label="View month" value={calendarMonth} months={months} onChange={setCalendarMonth} /></div><div className="ride-panel"><div className="ride-panel-title"><strong>{selected.label} · {calendarMonth ? monthName(calendarMonth) : 'daily history'}</strong><span>{data.dailySource.revisionUtc ? `Daily source revised ${sourceDate(data.dailySource.revisionUtc)}` : 'Source date available after export'}</span></div><DailyCalendar rows={data.daily} month={calendarMonth} service={service} /></div></section>

      <HourlySection service={service} data={hourlyData} />
      <OccupancySection service={service} data={occupancyData} />
      {service === 'Subway' && <ForecastReview data={mlData} forecast={catboostPreview ?? forecastData} />}

      <div className="ride-method"><Info size={19} /><div><strong>How to read these figures</strong><p>These are published ridership estimates, not unique people. Subway’s published grouping includes SIR, so the two series must not be added. Missing daily values stay blank. Historical periods are labeled by travel date, while source dates show when the publisher revised the data.</p><div><a href={data.monthlySource.url} target="_blank" rel="noreferrer">Monthly MTA data <ArrowRight size={14} /></a><a href={data.dailySource.url} target="_blank" rel="noreferrer">Daily MTA data <ArrowRight size={14} /></a></div></div></div>
    </div>
  </div>
}
