import { useMemo, useState } from 'react'
import { Search } from 'lucide-react'

export type ForecastData = {
  status: 'verified_experimental_forecast' | 'validated_local_catboost_preview'
  model: string
  forecastStartLocal: string
  forecastEndExclusiveLocal: string
  generatedAtUtc: string
  sourceThrough: string
  hoursLocal: string[]
  stations: { id: string; name: string; estimates: number[]; usualEstimates?: number[]; pastErrorPct: number | null }[]
  unavailableCount: number
  warning: string
}

const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const day = (value: string) => new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}T12:00:00Z`))
const hour = (value: string) => new Intl.DateTimeFormat('en-US', { hour: 'numeric', timeZone: 'America/New_York' }).format(new Date(value))

function todayInNewYork() {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date())
  const get = (type: string) => parts.find(part => part.type === type)?.value ?? ''
  return `${get('year')}-${get('month')}-${get('day')}`
}

export function ForecastExplorer({ data }: { data: ForecastData }) {
  const [query, setQuery] = useState('')
  const [stationId, setStationId] = useState('611')
  const [selectedDay, setSelectedDay] = useState(todayInNewYork())
  const [selectedHour, setSelectedHour] = useState<number | null>(null)
  const dates = [...new Set(data.hoursLocal.map(value => value.slice(0, 10)))]
  const activeDay = dates.includes(selectedDay) ? selectedDay : dates[0]
  const station = data.stations.find(item => item.id === stationId) ?? data.stations[0]
  const matches = useMemo(() => data.stations.filter(item => `${item.name} ${item.id}`.toLowerCase().includes(query.trim().toLowerCase())).slice(0, 8), [data.stations, query])
  const indices = data.hoursLocal.map((value, index) => value.startsWith(activeDay) ? index : -1).filter(index => index >= 0)
  const maximum = Math.max(...indices.map(index => station.estimates[index]), 1)
  const midday = indices.find(index => data.hoursLocal[index].slice(11, 13) === '12') ?? indices[0]
  const chosen = selectedHour !== null && indices.includes(selectedHour) ? selectedHour : midday
  const dayTotal = indices.reduce((total, index) => total + station.estimates[index], 0)
  const windowAverage = (start: number, end: number) => {
    const hours = indices.filter(index => { const clockHour = Number(data.hoursLocal[index].slice(11, 13)); return clockHour >= start && clockHour <= end })
    return hours.reduce((total, index) => total + station.estimates[index], 0) / hours.length
  }
  const morning = windowAverage(7, 9)
  const evening = windowAverage(16, 19)
  const eveningDifference = morning ? (evening / morning - 1) * 100 : null
  const average = dayTotal / indices.length
  const comparison = average ? (station.estimates[chosen] / average - 1) * 100 : 0
  const ranking = [...data.stations].sort((a, b) => b.estimates[chosen] - a.estimates[chosen])
  const rank = ranking.findIndex(item => item.id === station.id) + 1
  const modelName = data.model === 'eight_week_same_weekday_hour_median' ? 'Eight-week historical baseline' : 'CatBoost'
  const isLocalPreview = data.status === 'validated_local_catboost_preview'
  const isPast = todayInNewYork() >= data.forecastEndExclusiveLocal
  const usual = station.usualEstimates?.[chosen]
  const fromUsual = usual && usual > 0 ? (station.estimates[chosen] / usual - 1) * 100 : null

  return <div className="ride-forecast-explorer">
    <div className="ride-forecast-meta"><span className="ride-status-pill ride-status-approved">{isLocalPreview ? `${isPast ? 'Past ' : ''}experimental local preview` : 'Checked Gold forecast'}</span><strong>{data.stations.length} Subway complexes · {day(data.forecastStartLocal)}–{day(dates.at(-1)!)}</strong><p>{modelName}. Based on saved entries through {day(data.sourceThrough)}. {data.unavailableCount} complexes have no prediction. {isLocalPreview ? 'This preview was checked locally but was not published to Gold.' : 'This version was checked against its Gold manifest.'} Values are estimated entries, not unique riders or live counts.</p></div>
    <div className="ride-forecast-picker"><label htmlFor="ride-forecast-search"><Search size={17} /> Find a station complex</label><input id="ride-forecast-search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Search name or complex ID" /><div className="ride-forecast-matches">{matches.map(item => <button key={item.id} type="button" className={item.id === station.id ? 'is-selected' : ''} onClick={() => { setStationId(item.id); setQuery('') }}><strong>{item.name}</strong><small>#{item.id}</small></button>)}</div></div>
    <div className="ride-forecast-top"><div><small>SELECTED COMPLEX</small><h3>{station.name}</h3><span>#{station.id} · {station.pastErrorPct == null ? 'Station error unavailable' : `${station.pastErrorPct.toFixed(1)}% error in its historical check`}</span></div><div><small>ESTIMATED ENTRIES ON {day(activeDay).toUpperCase()}</small><strong>{whole.format(dayTotal)}</strong><span>Sum of 24 predicted hours</span></div><div><small>MORNING VS EVENING</small><div className="ride-forecast-window"><span>7–9 am <b>{whole.format(morning)}/h</b></span><span>4–7 pm <b>{whole.format(evening)}/h</b></span></div><span>{eveningDifference === null ? 'Window comparison unavailable' : `${Math.abs(eveningDifference).toFixed(0)}% ${eveningDifference >= 0 ? 'more' : 'fewer'} entries per hour in the evening`}</span></div></div>
    <div className="ride-forecast-days" role="group" aria-label="Forecast date">{dates.map(value => <button type="button" key={value} aria-pressed={value === activeDay} onClick={() => { setSelectedDay(value); setSelectedHour(null) }}>{day(value)}</button>)}</div>
    <div className="ride-forecast-bars" role="group" aria-label={`Hourly estimated entries for ${station.name} on ${day(activeDay)}`}>{indices.map(index => <button type="button" key={index} className={index === chosen ? 'is-selected' : ''} style={{ height: `${Math.max(9, 100 * station.estimates[index] / maximum)}%` }} title={`${hour(data.hoursLocal[index])}: ${whole.format(station.estimates[index])} estimated entries`} aria-label={`${hour(data.hoursLocal[index])}: ${whole.format(station.estimates[index])} estimated entries`} aria-pressed={index === chosen} onClick={() => setSelectedHour(index)}><span>{hour(data.hoursLocal[index])}</span></button>)}</div>
    <div className="ride-forecast-hour-detail"><div><small>{day(activeDay).toUpperCase()} AT {hour(data.hoursLocal[chosen]).toUpperCase()}</small><strong>{whole.format(station.estimates[chosen])} estimated entries</strong><span>{fromUsual === null ? `${Math.abs(comparison).toFixed(0)}% ${comparison >= 0 ? 'above' : 'below'} this station's predicted hourly average for the day` : `${Math.abs(fromUsual).toFixed(0)}% ${fromUsual >= 0 ? 'above' : 'below'} its usual ${hour(data.hoursLocal[chosen])} estimate of ${whole.format(usual!)}`}</span></div><div><small>COMPARE COMPLEXES AT THIS HOUR</small><strong>#{rank} of {data.stations.length}</strong><span>Ranked by estimated entries at the selected hour</span></div></div>
    <p className="ride-chart-note">Saved prediction made on {new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'America/New_York' }).format(new Date(data.generatedAtUtc))}. Morning and evening use averages per hour because the windows have different lengths. Actual entries can differ, especially on holidays or disrupted days; counts belong to the whole complex, not individual lines.</p>
  </div>
}

export function isCurrentForecast(data: ForecastData | null): data is ForecastData {
  return !!data && (data.status === 'verified_experimental_forecast' || data.status === 'validated_local_catboost_preview') && data.stations.length > 0 && data.hoursLocal.length > 0 && todayInNewYork() < data.forecastEndExclusiveLocal
}
