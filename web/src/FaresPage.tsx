import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, ArrowUpRight, CreditCard, Info, Ticket } from 'lucide-react'
import { CategoryAtlas, PaymentAtlas, ServiceGapAtlas, type CategoryRow, type Monthly, type Service } from './FareAdvanced'
import './fares.css'

type Example = { status: 'passed'; origin: { station_name: string; fare_zone: number }; destination: { station_name: string; fare_zone: number }; prices_usd: { peak: string; off_peak: string }; effective_date_printed_in_pdf: string; source_url: string; display_note: string }
type FareData = { status: 'approved'; startMonth: string; endMonth: string; monthly: Monthly[]; lirrExample: Example }
type Insights = { status: 'approved_derived'; sourceStartMonth: string; sourceEndMonth: string; rows: CategoryRow[] }

const monthName = (value: string) => new Intl.DateTimeFormat('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}-01T00:00:00Z`))
const sourceDate = (value: string) => new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'America/New_York' }).format(new Date(value))

export default function FaresPage() {
  const [data, setData] = useState<FareData | null>(null)
  const [insights, setInsights] = useState<Insights | null>(null)
  const [service, setService] = useState<Service>('subway')
  const [month, setMonth] = useState('')
  useEffect(() => {
    fetch('/data/fares.json', { cache: 'no-store' }).then(response => { if (!response.ok) throw new Error('Fare export unavailable'); return response.json() }).then((value: FareData) => { if (value.status === 'approved') setData(value) }).catch(() => setData(null))
    fetch('/data/fare-insights.json', { cache: 'no-store' }).then(response => { if (!response.ok) throw new Error('Category export unavailable'); return response.json() }).then((value: Insights) => { if (value.status === 'approved_derived') setInsights(value) }).catch(() => setInsights(null))
  }, [])
  const history = useMemo(() => data?.monthly.filter(row => row.service === service).sort((a, b) => a.month.localeCompare(b.month)) ?? [], [data, service])
  const current = history.find(row => row.month === month) ?? history.at(-1)
  const derived = insights?.sourceStartMonth === data?.startMonth && insights?.sourceEndMonth === data?.endMonth ? insights : null
  const example = data?.lirrExample
  return <div className="fare-page">
    <section className="fare-hero"><div><div className="fare-eyebrow">TRANSITIQ / FARE INTELLIGENCE</div><h1>Explore how fare use is changing.</h1><p>Compare OMNY adoption across services and fare categories, then view a published LIRR fare-table example.</p><div className="fare-hero-links"><a href="#fare-activity">Explore fare activity <ArrowRight size={17}/></a><a href="#rail-fares">See LIRR price example <ArrowUpRight size={17}/></a></div></div><div className="fare-hero-symbol" aria-hidden="true"><CreditCard size={65} strokeWidth={1.3}/><span>FARE ACTIVITY + TABLE PRICES</span></div></section>
    <div className="fare-inner"><section id="fare-activity"><div className="fare-section-heading"><div><span className="fare-eyebrow">SUBWAY + STATEN ISLAND RAILWAY</span><h2>How are fare entries recorded?</h2><p>These are estimated entries at measured fare-control locations, not unique riders or fare revenue.</p></div><div className="fare-section-icon"><CreditCard size={21}/></div></div>
      <div className="fare-toolbar"><div className="fare-service-tabs" role="group" aria-label="Choose service"><button type="button" className={service === 'subway' ? 'selected' : ''} onClick={() => { setService('subway'); setMonth('') }} aria-pressed={service === 'subway'}>Subway</button><button type="button" className={service === 'sir' ? 'selected' : ''} onClick={() => { setService('sir'); setMonth('') }} aria-pressed={service === 'sir'}>Staten Island Railway</button></div><label className="fare-month-picker">Reporting month<select value={current?.month ?? ''} onChange={event => setMonth(event.target.value)}>{history.map(row => <option key={row.month} value={row.month}>{monthName(row.month)}</option>)}</select></label></div>
      {current ? <><PaymentAtlas history={history} current={current} choose={setMonth}/><ServiceGapAtlas rows={data!.monthly} selectedMonth={current.month} choose={setMonth}/>{derived ? <CategoryAtlas rows={derived.rows} service={service} month={current.month} choose={setMonth}/> : <p className="fare-unavailable">Checked category comparison is unavailable.</p>}<p className="fare-data-note"><Info size={16}/> Checked fare summaries · {monthName(data!.startMonth)}–{monthName(data!.endMonth)} · selected-month source revised {sourceDate(current.sourceRevisionUtc)}; earlier months may use earlier revisions · <a href={`https://data.ny.gov/d/${current.sourceId}`} target="_blank" rel="noreferrer">MTA source <ArrowUpRight size={14}/></a></p></> : <div className="fare-unavailable">Checked fare activity export is unavailable.</div>}</section>
      <section className="fare-rail-section" id="rail-fares"><div className="fare-section-heading"><div><span className="fare-eyebrow">LIRR FARE TABLE</span><h2>What does the published Penn Station–Babylon table show?</h2><p>A fixed adult one-way example from the reviewed MTA fare table.</p></div><div className="fare-section-icon"><Ticket size={22}/></div></div>{example ? <div className="fare-rail-card"><div className="fare-route"><span>{example.origin.station_name}<small>Zone {example.origin.fare_zone}</small></span><span className="fare-route-line"><i/><i/></span><span>{example.destination.station_name}<small>Zone {example.destination.fare_zone}</small></span></div><div className="fare-price-grid"><div><span>ADULT ONE-WAY · PEAK</span><strong>${example.prices_usd.peak}</strong></div><div><span>ADULT ONE-WAY · OFF-PEAK</span><strong>${example.prices_usd.off_peak}</strong></div></div><div className="fare-rail-bottom"><p>Effective date printed in the fare table: <strong>{new Intl.DateTimeFormat('en-US', { dateStyle: 'long', timeZone: 'UTC' }).format(new Date(`${example.effective_date_printed_in_pdf}T00:00:00Z`))}</strong>. {example.display_note}</p><div><a href={example.source_url} target="_blank" rel="noreferrer">View MTA fare table <ArrowUpRight size={16}/></a><a href="https://www.mta.info/fares-tolls/lirr-metro-north" target="_blank" rel="noreferrer">Check ticket guidance <ArrowUpRight size={16}/></a></div></div></div> : <div className="fare-unavailable">The reviewed LIRR table example is unavailable.</div>}</section>
    </div>
  </div>
}
