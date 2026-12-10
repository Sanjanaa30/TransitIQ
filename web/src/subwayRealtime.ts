import GtfsRealtimeBindings from 'gtfs-realtime-bindings'

export type SubwayStation = { id: number; name: string; borough: string; routes: string }
export type Arrival = {
  key: string
  route: string
  direction: 'Northbound' | 'Southbound'
  arrivalMs: number
  destination: string | null
  movement: 'recent' | 'check_train' | 'unknown'
}
export type ArrivalBoard = { capturedMs: number; feedTimeMs: number; arrivals: Arrival[]; missingFeeds: string[] }
type StopMap = { status: string; stops: Record<string, string> }

const ROOT = 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2F'
const GROUPS: { name: string; routes: string[] }[] = [
  { name: 'gtfs', routes: ['1', '2', '3', '4', '5', '6', '7', 'S'] },
  { name: 'gtfs-ace', routes: ['A', 'C', 'E', 'S'] },
  { name: 'gtfs-bdfm', routes: ['B', 'D', 'F', 'M'] },
  { name: 'gtfs-g', routes: ['G'] },
  { name: 'gtfs-jz', routes: ['J', 'Z'] },
  { name: 'gtfs-l', routes: ['L'] },
  { name: 'gtfs-nqrw', routes: ['N', 'Q', 'R', 'W'] },
]

export function feedGroups(routes: string) {
  const served = new Set(routes.split(/\s+/).filter(Boolean))
  return GROUPS.filter(group => group.routes.some(route => served.has(route)))
}

function eventSeconds(value: number | { toString(): string } | null | undefined) {
  const seconds = Number(value)
  return Number.isFinite(seconds) && seconds > 0 ? seconds : null
}

export async function loadArrivalBoard(station: SubwayStation, stations: SubwayStation[], signal: AbortSignal): Promise<ArrivalBoard> {
  const groups = feedGroups(station.routes)
  if (!groups.length) throw new Error('No Subway feed is mapped to this station')
  const mapResponse = await fetch('/data/alert-stop-map.json', { signal })
  if (!mapResponse.ok) throw new Error('Checked stop reference unavailable')
  const stopMap = await mapResponse.json() as StopMap
  if (stopMap.status !== 'checked_reference' || !stopMap.stops) throw new Error('Unchecked stop reference')
  const stationStops = new Set(Object.entries(stopMap.stops).filter(([, complex]) => complex === String(station.id)).map(([stop]) => stop))
  if (!stationStops.size) throw new Error('Station has no checked GTFS stop ID')
  const names = new Map(stations.map(row => [String(row.id), row.name]))
  const captures = await Promise.allSettled(groups.map(async group => {
    const response = await fetch(`${ROOT}${group.name}`, { signal, cache: 'no-store' })
    if (!response.ok) throw new Error(`MTA ${group.name}: ${response.status}`)
    const bytes = new Uint8Array(await response.arrayBuffer())
    if (!bytes.length || bytes.length > 5_000_000) throw new Error(`Invalid MTA ${group.name} feed size`)
    const feed = GtfsRealtimeBindings.transit_realtime.FeedMessage.decode(bytes)
    const capturedMs = Date.now()
    const feedTimeMs = Number(feed.header?.timestamp) * 1000
    if (feed.header?.gtfsRealtimeVersion !== '1.0' || feed.header.incrementality !== 0 || !feed.entity.length ||
        !Number.isFinite(feedTimeMs) || capturedMs - feedTimeMs > 5 * 60_000 || feedTimeMs - capturedMs > 2 * 60_000) {
      throw new Error(`MTA ${group.name} feed failed freshness or structure checks`)
    }
    return { feed, capturedMs, feedTimeMs }
  }))
  const valid = captures.flatMap(result => result.status === 'fulfilled' ? [result.value] : [])
  if (!valid.length) throw new Error('No current Subway train feed available')
  const missingFeeds = groups.filter((_, index) => captures[index].status === 'rejected').map(group => group.name)
  const capturedMs = Math.max(...valid.map(result => result.capturedMs))
  const feedTimeMs = Math.min(...valid.map(result => result.feedTimeMs))
  const arrivals: Arrival[] = []
  const seen = new Set<string>()
  for (const { feed } of valid) {
    const movement = new Map<string, number>()
    for (const entity of feed.entity) {
      const vehicle = entity.vehicle
      const trip = vehicle?.trip
      const time = eventSeconds(vehicle?.timestamp)
      if (trip?.tripId && time) {
        const key = `${trip.startDate}/${trip.tripId}/${trip.routeId}`
        movement.set(key, Math.max(time, movement.get(key) ?? 0))
      }
    }
    for (const entity of feed.entity) {
      if (entity.isDeleted || !entity.tripUpdate) continue
      const update = entity.tripUpdate
      const trip = update.trip
      if (!trip?.tripId || !trip.routeId || !trip.startDate) continue
      const stops = update.stopTimeUpdate ?? []
      const finalStop = stops.at(-1)?.stopId?.replace(/[NS]$/, '')
      const destination = finalStop ? names.get(stopMap.stops[finalStop]) ?? null : null
      for (const stop of stops) {
        const stopId = stop.stopId
        if (!stopId || !stationStops.has(stopId.replace(/[NS]$/, '')) || !/[NS]$/.test(stopId)) continue
        const arrivalSeconds = eventSeconds(stop.arrival?.time ?? stop.departure?.time)
        if (arrivalSeconds === null) continue
        const arrivalMs = arrivalSeconds * 1000
        if (arrivalMs < capturedMs - 15_000 || arrivalMs > capturedMs + 60 * 60_000) continue
        const key = `${trip.startDate}/${trip.tripId}/${stopId}`
        if (seen.has(key)) continue
        seen.add(key)
        const movedAt = movement.get(`${trip.startDate}/${trip.tripId}/${trip.routeId}`)
        const movementAge = movedAt === undefined ? null : capturedMs / 1000 - movedAt
        arrivals.push({
          key, route: trip.routeId, direction: stopId.endsWith('N') ? 'Northbound' : 'Southbound',
          arrivalMs, destination, movement: movementAge === null ? 'unknown' : movementAge >= -30 && movementAge <= 90 ? 'recent' : 'check_train',
        })
      }
    }
  }
  arrivals.sort((a, b) => a.arrivalMs - b.arrivalMs || a.route.localeCompare(b.route))
  return { capturedMs, feedTimeMs, arrivals, missingFeeds }
}
