import { useEffect, useState, type CSSProperties } from 'react'
import {
  ArrowUpRight, Bell, CalendarDays, Check,
  Clock3, Database, ExternalLink, Info, Menu, X,
} from 'lucide-react'
import NearbyStations from './NearbyStations'
import HomeAlertBoard from './HomeAlertBoard'
import RidershipPage from './RidershipPage'
import ServiceAlertsPage from './ServiceAlertsPage'
import ServiceOverviewPage from './ServiceOverviewPage'
import FaresPage from './FaresPage'
import { useLiveAlerts } from './liveAlerts'

type ServiceId = 'Subway' | 'SIR' | 'LIRR' | 'MNR'
type MonthlyValue = { month: string; estimate: number } | null
type HomeData = {
  status: 'approved' | 'awaiting_export'
  monthly: {
    coverageStart: string
    coverageEnd: string
    sourceRevisionUtc: string
    sourceUrl: string
    services: Record<ServiceId, MonthlyValue>
  }
  alerts: { state: 'current' | 'stale' | 'unavailable'; capturedAtUtc: string | null }
}

const serviceInfo: { id: ServiceId; name: string; type: string; color: string; logo: string; detail: string }[] = [
  { id: 'Subway', name: 'Subway', type: 'NEW YORK CITY', color: '#1766bb', logo: '/service-logos/subway.svg', detail: 'Published Subway ridership and measured station entries.' },
  { id: 'SIR', name: 'Staten Island Railway', type: 'STATEN ISLAND', color: '#237c62', logo: '/service-logos/staten-island-railway.svg', detail: 'Staten Island Railway ridership shown separately.' },
  { id: 'LIRR', name: 'Long Island Rail Road', type: 'LONG ISLAND', color: '#a76816', logo: '/service-logos/lirr.svg', detail: 'LIRR ridership, reliability, and supported occupancy results.' },
  { id: 'MNR', name: 'Metro-North Railroad', type: 'HUDSON VALLEY & CONNECTICUT', color: '#754aa0', logo: '/service-logos/metro-north.svg', detail: 'Metro-North ridership and published territory measures.' },
]

const fallback: HomeData = {
  status: 'awaiting_export',
  monthly: {
    coverageStart: '2019-01', coverageEnd: '2026-09',
    sourceRevisionUtc: '2026-11-16T22:12:48+00:00',
    sourceUrl: 'https://data.ny.gov/resource/xfre-bxip.json',
    services: { Subway: null, SIR: null, LIRR: null, MNR: null },
  },
  alerts: { state: 'unavailable', capturedAtUtc: null },
}

function readableMonth(value: string) {
  const [year, month] = value.split('-').map(Number)
  if (!year || !month) return value
  return new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' })
    .format(new Date(Date.UTC(year, month - 1, 1)))
}

function readableTime(value: string | null) {
  if (!value) return 'No current snapshot'
  return new Intl.DateTimeFormat('en-US', {
    dateStyle: 'medium', timeStyle: 'short', timeZone: 'America/New_York',
  }).format(new Date(value)) + ' ET'
}

function App() {
  const isRidership = window.location.pathname.replace(/\/$/, '') === '/ridership'
  const isAlerts = window.location.pathname.replace(/\/$/, '') === '/service-alerts'
  const isOverview = window.location.pathname.replace(/\/$/, '') === '/service-overview'
  const isFares = window.location.pathname.replace(/\/$/, '') === '/fares'
  const [data, setData] = useState<HomeData>(fallback)
  const [selected, setSelected] = useState<ServiceId | null>(null)
  const [sourceOpen, setSourceOpen] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const { snapshot: liveAlerts, now } = useLiveAlerts()

  useEffect(() => {
    fetch('/data/home.json', { cache: 'no-store' })
      .then(response => { if (!response.ok) throw new Error('Home data unavailable'); return response.json() })
      .then((value: HomeData) => setData(value))
      .catch(() => setData(fallback))
  }, [])

  const selectedInfo = serviceInfo.find(service => service.id === selected)
  const hasApprovedValues = data.status === 'approved'
  const alertsCurrent = !!liveAlerts
  const alertLabel = alertsCurrent ? 'Current train alerts available' : 'Current train alerts unavailable'

  return (
    <>
      <a className="skip-link" href="#main">Skip to main content</a>
      <div className="site-shell">
        <div className="utility-bar"><span>New York transit data explorer</span><span>Independent project · Not an official MTA service</span></div>
        <header className="site-header">
          <a className="brand" href="/" aria-label="TransitIQ home">
            <img className="brand-mark" src="/mta-logo.svg" alt="MTA logo" />
            <span>Transit<span className="brand-iq">IQ</span></span>
          </a>
          <nav className={mobileOpen ? 'nav-links nav-open' : 'nav-links'} aria-label="Main navigation">
            <a className={!isRidership && !isAlerts && !isOverview && !isFares ? 'nav-active' : ''} href="/" aria-current={!isRidership && !isAlerts && !isOverview && !isFares ? 'page' : undefined}>Home</a>
            <a className={isRidership ? 'nav-active' : ''} href="/ridership" aria-current={isRidership ? 'page' : undefined}>Ridership</a>
            <a className={isAlerts ? 'nav-active' : ''} href="/service-alerts" aria-current={isAlerts ? 'page' : undefined}>Service alerts</a>
            <a className={isOverview ? 'nav-active' : ''} href="/service-overview" aria-current={isOverview ? 'page' : undefined}>Service overview</a>
            <a className={isFares ? 'nav-active' : ''} href="/fares" aria-current={isFares ? 'page' : undefined}>Fares</a>
          </nav>
          <div className="header-actions">
            <a className="mta-source" href="https://www.mta.info/" target="_blank" rel="noreferrer" aria-label="MTA public data source, opens MTA website"><span>MTA public data <ExternalLink size={13} /></span></a>
            <button className="source-button" onClick={() => setSourceOpen(true)}><Database size={16} /> About the data</button>
            <button className="mobile-button" onClick={() => setMobileOpen(!mobileOpen)} aria-label={mobileOpen ? 'Close menu' : 'Open menu'} aria-expanded={mobileOpen}>{mobileOpen ? <X size={22} /> : <Menu size={22} />}</button>
          </div>
        </header>

        <main id="main">
          {!isAlerts && <div className={alertsCurrent ? 'alert-banner alert-current' : 'alert-banner'}><span className="alert-banner-icon"><Bell size={18} /></span><span><strong>{alertLabel}.</strong> {alertsCurrent ? `Checked ${readableTime(liveAlerts?.capturedAtUtc ?? null)}.` : 'The current feed could not be checked.'}</span><a href="/service-alerts">View alerts <ArrowUpRight size={16} /></a></div>}
          {!isRidership && !isAlerts && !isOverview && !isFares && <HomeAlertBoard snapshot={liveAlerts} now={now} />}
          {isRidership ? <RidershipPage /> : isAlerts ? <ServiceAlertsPage liveSnapshot={liveAlerts} now={now} /> : isOverview ? <ServiceOverviewPage liveSnapshot={liveAlerts} now={now} /> : isFares ? <FaresPage /> : <>
          <div className="home-intro"><div className="home-intro-inner">
          <section className="hero" aria-labelledby="hero-title">
            <div className="hero-copy">
              <div className="eyebrow"><span className="route-markers" aria-hidden="true"><b className="route-one">1</b><b className="route-a">A</b><b className="route-four">4</b><b className="route-b">B</b><b className="route-g">G</b><b className="route-n">N</b><b className="route-seven">7</b><b className="route-j">J</b><b className="route-l">L</b><b className="route-s">S</b></span><span>NEW YORK CITY + REGIONAL RAIL</span></div>
              <h1 id="hero-title">Understand your transit service at a glance.</h1>
              <p>Find published ridership, compare services, and see when each result was last updated. Choose a service to get started.</p>
              <div className="hero-actions">
                <a className="primary-button" href="#services">Choose a service <ArrowUpRight size={18} /></a>
              </div>
              <div className="hero-footnote"><Check size={15} /><span>Published figures will include their source and reporting period.</span></div>
            </div>
          </section>

          <section className="section services-section" id="services" aria-labelledby="services-title">
            <div className="section-header"><div><div className="section-kicker">EXPLORE BY SERVICE</div><h2 id="services-title">Select a service</h2><p>Monthly ridership estimates are shown separately for each service.</p></div><span className="section-count">4 services</span></div>
            <div className="service-grid">
              {serviceInfo.map(service => {
                const value = hasApprovedValues ? data.monthly.services[service.id] : null
                return <button key={service.id} className={`service-card ${selected === service.id ? 'service-selected' : ''}`} style={{ '--service-color': service.color } as CSSProperties} onClick={() => setSelected(selected === service.id ? null : service.id)} aria-pressed={selected === service.id}>
                  <div className="service-top"><img className="service-logo" src={service.logo} alt="" /><ArrowUpRight size={18} /></div>
                  <div className="service-type">{service.type}</div>
                  <h3>{service.name}</h3>
                  <div className="service-rule" />
                  <div className="service-metric"><small>LATEST MONTHLY RIDERSHIP ESTIMATE</small><strong>{value ? Math.round(value.estimate).toLocaleString('en-US') : 'Awaiting data'}</strong><span>{value ? readableMonth(value.month) : 'Approved result not connected yet'}</span></div>
                </button>
              })}
            </div>
            {selectedInfo && <div className="selected-panel"><span className="panel-accent" style={{ background: selectedInfo.color }} /><div><strong>{selectedInfo.name}</strong><p>{selectedInfo.detail}</p></div><button onClick={() => setSelected(null)} aria-label="Close service detail"><X size={18} /></button></div>}
            <p className="section-note"><Info size={16} /> SIR is part of the published Subway total. Its card shows that portion, so do not add the two figures.</p>
          </section>
          </div></div>

          <NearbyStations />

          <section className="section insight-section" aria-labelledby="insight-title">
            <div className="section-header"><div><div className="section-kicker">READ THE DATA CORRECTLY</div><h2 id="insight-title">What these numbers mean</h2><p>A useful transit number always comes with its period and source.</p></div></div>
            <div className="insight-grid">
              <div className="insight-feature"><div className="insight-icon"><CalendarDays size={22} /></div><div className="insight-line" /><div className="insight-feature-bottom"><span>REPORTING PERIOD</span><h3>{readableMonth(data.monthly.coverageStart)} to {readableMonth(data.monthly.coverageEnd)}</h3><p>The most recent year is partial. Its charts will say so.</p></div></div>
              <div className="insight-side">
                <div className="insight-tile"><div className="tile-icon"><Clock3 size={19} /></div><div><span>SOURCE UPDATE</span><h3>When the source changed</h3><p>{readableTime(data.monthly.sourceRevisionUtc)}. This is different from the reporting month.</p></div></div>
                <div className="insight-tile"><div className="tile-icon"><Info size={19} /></div><div><span>MEASURE</span><h3>Estimate, not a headcount</h3><p>Ridership estimates are not counts of records or unique people.</p></div></div>
              </div>
            </div>
          </section>
          </>}
        </main>

        <footer className="site-footer"><div className="footer-top"><span className="footer-brand">Transit<span>IQ</span></span><span>Clear context for public New York transit data.</span></div><div className="footer-bottom"><span>TransitIQ · Independent data project</span><button onClick={() => setSourceOpen(true)}>Sources & methodology <ExternalLink size={14} /></button><span>Not an official MTA service</span></div></footer>
      </div>

      {sourceOpen && <div className="dialog-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) setSourceOpen(false) }}><section className="source-dialog" role="dialog" aria-modal="true" aria-labelledby="source-title"><button className="dialog-close" onClick={() => setSourceOpen(false)} aria-label="Close"><X size={20} /></button><div className="section-kicker">ABOUT THE DATA</div><h2 id="source-title">Know what you’re seeing.</h2><p>TransitIQ prepares public MTA data through source checks, cleaning, and quality reports before showing it on the dashboard.</p><div className="dialog-fact"><Database size={18} /><span><strong>Monthly ridership</strong><br />{readableMonth(data.monthly.coverageStart)} – {readableMonth(data.monthly.coverageEnd)} · published estimates</span></div><div className="dialog-fact"><Clock3 size={18} /><span><strong>Source last revised</strong><br />{readableTime(data.monthly.sourceRevisionUtc)}</span></div><div className="dialog-fact"><Bell size={18} /><span><strong>Current alerts</strong><br />{alertsCurrent ? `${alertLabel}; checked ${readableTime(liveAlerts?.capturedAtUtc ?? null)}` : 'Unavailable until the MTA feed passes the freshness check'}</span></div><a className="dialog-link" href={data.monthly.sourceUrl} target="_blank" rel="noreferrer">Open MTA monthly source <ArrowUpRight size={16} /></a><div className="dialog-note"><Info size={17} /> Ridership estimates are not counts of data records or unique people.</div></section></div>}
    </>
  )
}

export default App
