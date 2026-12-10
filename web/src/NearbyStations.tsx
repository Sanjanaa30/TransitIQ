import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import { ArrowRight, LocateFixed, MapPin, Search, X } from 'lucide-react'
import 'leaflet/dist/leaflet.css'

type Station = { id: number; name: string; borough: string; routes: string; lat: number; lon: number }
type StationCatalog = { sourceUrl: string; checkedAtUtc: string; stationCount: number; stations: Station[] }
type Point = { lat: number; lon: number }

const MIDTOWN = { lat: 40.755, lon: -73.987 }
const BOROUGH_NAMES: Record<string, string> = { M: 'Manhattan', Bk: 'Brooklyn', Bx: 'The Bronx', Q: 'Queens', SI: 'Staten Island' }
// MTA F/M weekday route change, effective December 8, 2025.
const F_M_SWAP_STATIONS = new Set([221, 222, 223, 224])
const F_M_SWAP_SOURCE = 'https://www.mta.info/map/40511'
const ROUTE_COLORS: Record<string, string> = {
  '1': '#ee352e', '2': '#ee352e', '3': '#ee352e',
  '4': '#00933c', '5': '#00933c', '6': '#00933c',
  '7': '#b933ad', A: '#0039a6', C: '#0039a6', E: '#0039a6',
  B: '#ff6319', D: '#ff6319', F: '#ff6319', M: '#ff6319',
  G: '#6cbe45', J: '#996633', Z: '#996633', L: '#a7a9ac',
  N: '#fccc0a', Q: '#fccc0a', R: '#fccc0a', W: '#fccc0a',
  S: '#808183', SIR: '#187b5c',
}

function routeStyle(route: string) {
  return { backgroundColor: ROUTE_COLORS[route] ?? '#496a7d', color: ['G', 'L', 'N', 'Q', 'R', 'W'].includes(route) ? '#173044' : '#fff' }
}

function distanceMiles(a: Point, b: Point) {
  const radians = Math.PI / 180
  const latDifference = (b.lat - a.lat) * radians
  const lonDifference = (b.lon - a.lon) * radians
  const arc = Math.sin(latDifference / 2) ** 2 +
    Math.cos(a.lat * radians) * Math.cos(b.lat * radians) * Math.sin(lonDifference / 2) ** 2
  return 3958.8 * 2 * Math.atan2(Math.sqrt(arc), Math.sqrt(1 - arc))
}

export default function NearbyStations() {
  const [catalog, setCatalog] = useState<StationCatalog | null>(null)
  const [center, setCenter] = useState<Point>(MIDTOWN)
  const [centerName, setCenterName] = useState('Midtown Manhattan')
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [message, setMessage] = useState('')
  const mapElement = useRef<HTMLDivElement>(null)
  const map = useRef<L.Map | null>(null)
  const markers = useRef<L.LayerGroup | null>(null)

  useEffect(() => {
    fetch('/data/stations.json')
      .then(response => { if (!response.ok) throw new Error('Station reference unavailable'); return response.json() })
      .then((value: StationCatalog) => {
        if (value.stations.length !== value.stationCount) throw new Error('Station count mismatch')
        setCatalog(value)
      })
      .catch(() => setMessage('Station map is unavailable right now.'))
  }, [])

  useEffect(() => {
    if (!catalog || !mapElement.current || map.current) return
    map.current = L.map(mapElement.current, { center: [center.lat, center.lon], zoom: 13, scrollWheelZoom: false, zoomControl: false })
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 18,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map.current)
    L.control.zoom({ position: 'topright' }).addTo(map.current)
    markers.current = L.layerGroup().addTo(map.current)
    return () => { map.current?.remove(); map.current = null; markers.current = null }
  }, [catalog])

  const stations = catalog?.stations ?? []
  const sameNameCounts = new Map<string, number>()
  const sameRouteCounts = new Map<string, number>()
  for (const station of stations) {
    const nameKey = `${station.borough}|${station.name}`
    const routeKey = `${nameKey}|${station.routes}`
    sameNameCounts.set(nameKey, (sameNameCounts.get(nameKey) ?? 0) + 1)
    sameRouteCounts.set(routeKey, (sameRouteCounts.get(routeKey) ?? 0) + 1)
  }
  function stationLabel(station: Station) {
    const nameKey = `${station.borough}|${station.name}`
    if ((sameNameCounts.get(nameKey) ?? 0) < 2) return station.name
    const routeKey = `${nameKey}|${station.routes}`
    const idSuffix = (sameRouteCounts.get(routeKey) ?? 0) > 1 ? ` · #${station.id}` : ''
    return `${station.name} · ${station.routes.replaceAll(' ', ', ')}${idSuffix}`
  }
  const search = query.trim().toLowerCase()
  const matchingStations = search
    ? stations.filter(station => `${station.name} ${station.routes} ${station.id} ${BOROUGH_NAMES[station.borough] ?? station.borough}`.toLowerCase().includes(search))
    : stations
  const visible = search
    ? matchingStations.slice(0, 8)
    : [...stations].sort((a, b) => distanceMiles(center, a) - distanceMiles(center, b)).slice(0, 8)

  useEffect(() => {
    if (!map.current) return
    map.current.setView([center.lat, center.lon], centerName === 'Midtown Manhattan' ? 13 : 14)
  }, [catalog, center, centerName])

  useEffect(() => {
    if (!map.current || !markers.current) return
    markers.current.clearLayers()
    for (const station of matchingStations) {
      const selected = station.id === selectedId
      const icon = L.divIcon({
        className: `nearby-pin ${station.borough === 'SI' ? 'nearby-pin-sir' : ''} ${selected ? 'nearby-pin-selected' : ''}`,
        html: '<span class="nearby-pin-core"></span>',
        iconSize: selected ? [28, 28] : [14, 14],
        iconAnchor: selected ? [14, 14] : [7, 7],
      })
      L.marker([station.lat, station.lon], { icon, title: stationLabel(station), zIndexOffset: selected ? 1000 : 0 })
        .on('click', () => chooseStation(station)).addTo(markers.current)
    }
    if (search && matchingStations.length) {
      map.current.fitBounds(L.latLngBounds(matchingStations.map(station => [station.lat, station.lon])), { padding: [30, 30], maxZoom: 14 })
    }
  }, [catalog, query, selectedId])

  function useMyLocation() {
    if (!navigator.geolocation) { setMessage('Your browser does not provide location.'); return }
    setMessage('Finding your location…')
    navigator.geolocation.getCurrentPosition(
      position => {
        const found = { lat: position.coords.latitude, lon: position.coords.longitude }
        const nearest = stations.length ? Math.min(...stations.map(station => distanceMiles(found, station))) : Infinity
        if (nearest > 25) {
          setMessage('No Subway or SIR station is near your location. Showing Midtown instead.')
          return
        }
        setCenter(found)
        setCenterName('Your location')
        setSelectedId(null)
        setQuery('')
        setMessage('')
      },
      () => setMessage('Location was not shared. The map is still centered on Midtown.'),
      { enableHighAccuracy: false, timeout: 10_000 },
    )
  }

  function chooseStation(station: Station) {
    setCenter({ lat: station.lat, lon: station.lon })
    setCenterName(stationLabel(station))
    setSelectedId(station.id)
    setQuery('')
  }

  const selectedStation = stations.find(station => station.id === selectedId)
  const sameNameStations = selectedStation
    ? stations.filter(station => station.id !== selectedStation.id && station.name === selectedStation.name && station.borough === selectedStation.borough)
    : []

  return <section className="section nearby-section" id="nearby" aria-labelledby="nearby-title">
    <div className="section-header"><div><div className="section-kicker">EXPLORE THE NETWORK</div><h2 id="nearby-title">Nearby stations & stops</h2><p>See all Subway and Staten Island Railway station complexes. Pan or zoom to explore the network.</p></div></div>
    <div className="nearby-card">
      <div className="nearby-map-shell">
      <div ref={mapElement} className="nearby-map" aria-label={`Station map centered on ${centerName}`} />
      {!catalog && <div className="nearby-map-message">{message || 'Loading station map…'}</div>}
      {catalog && <div className="nearby-map-search">
        <label className="nearby-search"><Search size={18} /><span className="sr-only">Search stations or routes</span><input type="search" placeholder="Find a station or route" value={query} onChange={event => setQuery(event.target.value)} /></label>
        <button type="button" className="nearby-map-location" onClick={useMyLocation} title="Use my location" aria-label="Use my location"><LocateFixed size={20} /></button>
        {search && <div className="nearby-map-suggestions" role="listbox" aria-label="Station search results">
          {visible.map(station => <button type="button" role="option" aria-selected={station.id === selectedId} key={station.id} onClick={() => chooseStation(station)}><MapPin size={16} /><span><strong>{stationLabel(station)}</strong><small>{BOROUGH_NAMES[station.borough] ?? station.borough} · {station.routes || 'Route not listed'}</small></span></button>)}
          {!visible.length && <p>No matching station</p>}
        </div>}
      </div>}
      {catalog && message && <p className="nearby-map-status" role="status">{message}</p>}
      {selectedStation && <div className="nearby-selected-card" role="region" aria-label={`${stationLabel(selectedStation)} station details`}>
        <button type="button" className="nearby-selected-close" aria-label="Close station details" onClick={() => setSelectedId(null)}><X size={17} /></button>
        <span className="nearby-selected-eyebrow">{selectedStation.borough === 'SI' ? 'STATEN ISLAND RAILWAY' : 'SUBWAY STATION COMPLEX'} · #{selectedStation.id}</span>
        <h3>{stationLabel(selectedStation)}</h3>
        <p><MapPin size={15} /> {BOROUGH_NAMES[selectedStation.borough] ?? selectedStation.borough}</p>
        <div className="nearby-selected-routes" aria-label="Listed routes">{selectedStation.routes.split(' ').filter(Boolean).map(route => <span key={route} style={routeStyle(route)}>{route}</span>)}</div>
        <small>MTA-listed weekday daytime routes for this complex · <a href={catalog?.sourceUrl} target="_blank" rel="noreferrer">Source</a></small>
        {F_M_SWAP_STATIONS.has(selectedStation.id) && <div className="nearby-service-note"><strong>F at other times</strong><span>F trains also serve this station in late evenings, at night, and on weekends. <a href={F_M_SWAP_SOURCE} target="_blank" rel="noreferrer">MTA route change</a></span></div>}
        {sameNameStations.length > 0 && <div className="nearby-same-name"><strong>Other {selectedStation.name} stations in {BOROUGH_NAMES[selectedStation.borough]}</strong>{sameNameStations.map(station => <button key={station.id} type="button" onClick={() => chooseStation(station)}>{stationLabel(station)} <ArrowRight size={14} /></button>)}<small>These are separate complexes; their routes are not combined.</small></div>}
      </div>}
      </div>
      <button type="button" className="nearby-card-action" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="nearby-details">
        <span className="nearby-action-icon"><MapPin size={23} /></span><span>Find Subway & SIR stations</span><ArrowRight size={20} />
      </button>
      {open && <div className="nearby-details" id="nearby-details">
        <div className="nearby-tools"><span>Choose a nearby station to place a pin and view its details.</span></div>
        <p className="nearby-context">{query ? `Matches for “${query}”` : `Closest to ${centerName}`} · {catalog?.stationCount ?? 0} complexes in the reference</p>
        {message && <p className="nearby-message" role="status">{message}</p>}
        <div className="nearby-list">
          {visible.map(station => <button type="button" key={station.id} className={selectedId === station.id ? 'nearby-station nearby-station-selected' : 'nearby-station'} onClick={() => chooseStation(station)}>
            <span className="nearby-station-dot" /><span><strong>{stationLabel(station)}</strong><small>{station.borough === 'SI' ? 'Staten Island Railway' : 'Subway'} · {station.routes || 'Route not listed'}</small></span><em>{distanceMiles(center, station).toFixed(1)} mi</em>
          </button>)}
          {!visible.length && <p className="nearby-empty">No matching station in this reference.</p>}
        </div>
        <p className="nearby-source">Stations: <a href={catalog?.sourceUrl || 'https://data.ny.gov/d/5f5g-n3cz'} target="_blank" rel="noreferrer">MTA Open Data</a>. Distances are straight-line estimates, not travel times. TransitIQ does not save your location; OpenStreetMap receives the map area viewed.</p>
      </div>}
    </div>
  </section>
}
