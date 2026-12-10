import { useEffect, useState } from 'react'

export type Agency = 'subway' | 'sir' | 'lirr' | 'mnr'
export type Notice = {
  id: string
  headline: string
  description: string | null
  serviceIds: Agency[]
  routeIds: string[]
  complexIds: string[]
  activePeriods: { start?: string; end?: string }[]
  timingAtCapture: 'active' | 'upcoming'
  alertType: string | null
  sourceUpdatedAtUtc?: string | null
}
export type AlertSnapshot = {
  status: 'checked_historical_snapshot' | 'checked_live_feed'
  sourceUrl: string
  capturedAtUtc: string
  staleAfterUtc: string
  notices: Notice[]
}

// Keep the rider view focused on train operations. Station facilities and
// replacement-bus notices remain in the source snapshot for provenance.
const TRAIN_ALERT_TYPES = new Set([
  'Boarding Change', 'Delays', 'Expect Delays', 'Extra Service', 'Part Suspended',
  'Planned - Express to Local', 'Planned - Part Suspended', 'Planned - Reroute',
  'Planned - Stops Skipped', 'Planned - Suspended', 'Reduced Service',
  'Special Schedule', 'Weekend Schedule',
])

export function isTrainServiceNotice(notice: Notice) {
  return TRAIN_ALERT_TYPES.has(notice.alertType ?? '') && !/\bbus(?:es)?\b/i.test(notice.headline)
}

const FEED_URL = 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/camsys%2Fall-alerts.json'
type Selector = { agency_id?: string; route_id?: string; stop_id?: string }
type Period = { start?: number | string; end?: number | string }
type TextField = { translation?: { language?: string; text?: string }[] }
type Feed = { header?: { incrementality?: string; gtfs_realtime_version?: string; timestamp?: number | string }; entity?: { id?: string; alert?: { informed_entity?: Selector[]; header_text?: TextField; description_text?: TextField; active_period?: Period[]; 'transit_realtime.mercury_alert'?: { alert_type?: string; updated_at?: number | string } } }[] }
type StopMap = { status: string; version: string; stops: Record<string, string> }

function serviceFor(selector: Selector): Agency | null {
  if (selector.agency_id === 'MTASBWY' && selector.route_id === 'SI') return 'sir'
  if (selector.agency_id === 'MTASBWY' && selector.route_id) return 'subway'
  if (selector.agency_id === 'LI') return 'lirr'
  if (selector.agency_id === 'MNR') return 'mnr'
  return null
}
function english(field?: TextField) {
  return field?.translation?.find(part => part.language === 'en' && part.text)?.text ?? null
}
function isoTime(seconds: number | string) {
  const time = Number(seconds)
  if (!Number.isFinite(time) || time < 0) throw new Error('Invalid alert period')
  return new Date(time * 1000).toISOString()
}
function optionalIsoTime(seconds?: number | string) {
  const value = Number(seconds)
  return Number.isFinite(value) && value > 0 ? new Date(value * 1000).toISOString() : null
}

export function normalizeLiveAlerts(feed: Feed, stopMap: StopMap, capturedAt: Date): AlertSnapshot {
  if (stopMap.status !== 'checked_reference' || !stopMap.version || !stopMap.stops
      || feed.header?.incrementality !== 'FULL_DATASET'
      || feed.header.gtfs_realtime_version !== '2.0'
      || !Array.isArray(feed.entity) || !feed.entity.length) throw new Error('Incomplete alert feed or stop map')
  const feedTime = Number(feed.header.timestamp) * 1000
  const age = capturedAt.getTime() - feedTime
  if (!Number.isFinite(age) || age < -5 * 60_000 || age > 30 * 60_000) throw new Error('MTA alert feed is stale')
  const seen = new Set<string>()
  const notices: Notice[] = []
  for (const item of feed.entity) {
    if (!item.id || seen.has(item.id) || !item.alert) throw new Error('Invalid or repeated MTA alert')
    seen.add(item.id)
    const title = english(item.alert.header_text)
    const selectors = item.alert.informed_entity
    if (!title || !Array.isArray(selectors) || !selectors.length) throw new Error('Incomplete MTA alert')
    const supported = selectors.filter(selector => serviceFor(selector))
    const serviceIds = [...new Set(supported.map(selector => serviceFor(selector)!))].sort()
    if (!serviceIds.length) continue
    const periods = (item.alert.active_period ?? []).map(period => ({
      ...(period.start !== undefined ? { start: isoTime(period.start) } : {}),
      ...(period.end !== undefined ? { end: isoTime(period.end) } : {}),
    }))
    const active = periods.some(period => (!period.start || Date.parse(period.start) <= capturedAt.getTime()) && (!period.end || capturedAt.getTime() < Date.parse(period.end)))
    const upcoming = periods.some(period => period.start && Date.parse(period.start) > capturedAt.getTime())
    if (!active && !upcoming) continue
    const stopIds = supported.filter(selector => selector.agency_id === 'MTASBWY' && selector.stop_id).map(selector => selector.stop_id!)
    const complexIds = [...new Set(stopIds.map(stopId => stopMap.stops[stopId]).filter((id): id is string => !!id))].sort((a, b) => Number(a) - Number(b))
    notices.push({
      id: item.id, headline: title, description: english(item.alert.description_text),
      serviceIds, routeIds: [...new Set(supported.map(selector => selector.route_id).filter((route): route is string => !!route))].sort(),
      complexIds, activePeriods: periods, timingAtCapture: active ? 'active' : 'upcoming',
      alertType: item.alert['transit_realtime.mercury_alert']?.alert_type ?? null,
      sourceUpdatedAtUtc: optionalIsoTime(item.alert['transit_realtime.mercury_alert']?.updated_at),
    })
  }
  if (!notices.length) throw new Error('No supported rail alerts in MTA feed')
  return { status: 'checked_live_feed', sourceUrl: FEED_URL, capturedAtUtc: capturedAt.toISOString(), staleAfterUtc: new Date(capturedAt.getTime() + 90 * 60_000).toISOString(), notices }
}

export function useLiveAlerts() {
  const [snapshot, setSnapshot] = useState<AlertSnapshot | null>(null)
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    let stopped = false
    let controller: AbortController | null = null
    async function refresh() {
      controller?.abort()
      controller = new AbortController()
      const timeout = window.setTimeout(() => controller?.abort(), 20_000)
      try {
        const [mapResponse, feedResponse] = await Promise.all([
          fetch('/data/alert-stop-map.json', { cache: 'no-store', signal: controller.signal }),
          fetch(FEED_URL, { cache: 'no-store', signal: controller.signal, headers: { Accept: 'application/json' } }),
        ])
        if (!mapResponse.ok || !feedResponse.ok || !feedResponse.headers.get('Content-Type')?.includes('json')) throw new Error('Live alert feed unavailable')
        const [map, feed] = await Promise.all([mapResponse.json(), feedResponse.json()])
        const checked = normalizeLiveAlerts(feed, map, new Date())
        if (!stopped) setSnapshot(checked)
      } catch {
        if (!stopped) setSnapshot(null)
      } finally {
        window.clearTimeout(timeout)
        if (!stopped) setNow(Date.now())
      }
    }
    void refresh()
    const timer = window.setInterval(() => { setNow(Date.now()); void refresh() }, 60_000)
    return () => { stopped = true; controller?.abort(); window.clearInterval(timer) }
  }, [])
  const current = snapshot && now < Date.parse(snapshot.staleAfterUtc) ? snapshot : null
  return { snapshot: current, now }
}
