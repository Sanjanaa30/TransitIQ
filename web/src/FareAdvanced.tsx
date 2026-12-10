import { useState } from 'react'
import './fareAdvanced.css'

export type Service = 'subway' | 'sir'
export type Group = { name: string; entries: number }
export type Monthly = { month: string; service: Service; entryEstimate: number; payment: Group[]; categories: Group[]; sourceId: string; sourceRevisionUtc: string; bronzeSetId: string }
export type Category = { category: string; omnyEntries: number; metrocardEntries: number; omnySharePct: number }
export type CategoryRow = { service: Service; month: string; categories: Category[] }

const monthLabel = (value: string) => new Intl.DateTimeFormat('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}-01T00:00:00Z`))
const count = (value: number) => Math.round(value).toLocaleString('en-US')
const payment = (row: Monthly, method: string) => row.payment.find(item => item.name.toLowerCase() === method)?.entries ?? 0
const percent = (part: number, total: number) => total ? part / total * 100 : 0
const omny = (row: Monthly) => percent(payment(row, 'omny'), row.entryEstimate)
const formatPoints = (value: number) => `${value > 0 ? '+' : ''}${value.toFixed(1)} points`
const color = (value: number) => `hsl(${194 + value * .11} 72% ${95 - value * .55}%)`
const tileLabel = (value: number) => value >= 99.5 && value < 100 ? '99+' : String(Math.round(value))

export function PaymentAtlas({ history, current, choose }: { history: Monthly[]; current: Monthly; choose: (month: string) => void }) {
  const years = [...new Set(history.map(row => row.month.slice(0, 4)))]
  const first = history[0]
  const currentShare = omny(current)
  return <section className="fare-card fa-atlas">
    <div className="fa-heading"><div><span className="fare-eyebrow">01 / PAYMENT TRANSITION</span><h3>When did OMNY become the main way entries were recorded?</h3><p>Each tile is a reporting month. Darker blue means a higher OMNY share. Select a month to inspect its actual entry estimates.</p></div><div className="fa-highlight"><span>SELECTED MONTH</span><strong>{currentShare.toFixed(1)}%</strong><small>OMNY · {monthLabel(current.month)}</small></div></div>
    <div className="fa-atlas-body"><div className="fa-grid" role="group" aria-label="Monthly OMNY adoption grid"><div className="fa-grid-months"><span/>{Array.from({ length: 12 }, (_, index) => <span key={index}>{new Intl.DateTimeFormat('en-US', { month: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2025, index, 1)))}</span>)}</div>{years.map(year => <div className="fa-grid-year" key={year}><strong>{year}</strong>{Array.from({ length: 12 }, (_, index) => { const month = `${year}-${String(index + 1).padStart(2, '0')}`; const row = history.find(item => item.month === month); if (!row) return <span className="fa-empty" key={month}/>; const value = omny(row); return <button type="button" key={month} className={month === current.month ? 'fa-tile selected' : 'fa-tile'} style={{ background: color(value), color: value > 58 ? '#fff' : '#103f60' }} onClick={() => choose(month)} aria-pressed={month === current.month} aria-label={`${monthLabel(month)}: ${value.toFixed(1)}% OMNY`} title={`${monthLabel(month)} · ${value.toFixed(1)}% OMNY`}>{tileLabel(value)}<span>%</span></button> })}</div>)}</div>
      <aside className="fa-month-detail"><span className="fa-detail-eyebrow">{monthLabel(current.month)} · ESTIMATED FARE ENTRIES</span><strong className="fa-total">{count(current.entryEstimate)}</strong><div className="fa-meter" aria-label={`OMNY ${currentShare.toFixed(1)} percent, MetroCard ${(100 - currentShare).toFixed(1)} percent`}><i style={{ width: `${currentShare}%` }}/></div><div className="fa-payment-row"><span><i className="fa-swatch omny"/>OMNY</span><strong>{count(payment(current, 'omny'))}</strong><em>{currentShare.toFixed(1)}%</em></div><div className="fa-payment-row"><span><i className="fa-swatch metro"/>MetroCard</span><strong>{count(payment(current, 'metrocard'))}</strong><em>{(100 - currentShare).toFixed(1)}%</em></div><p>{formatPoints(currentShare - omny(first))} in OMNY share since {monthLabel(first.month)}. These are entries, not individual riders.</p></aside>
    </div><div className="fa-scale"><span>Lower OMNY share</span><i/><span>Higher OMNY share</span></div>
  </section>
}

export function ServiceGapAtlas({ rows, selectedMonth, choose }: { rows: Monthly[]; selectedMonth: string; choose: (month: string) => void }) {
  const months = [...new Set(rows.map(row => row.month))].sort()
  const pairs = months.map(month => ({ month, subway: rows.find(row => row.month === month && row.service === 'subway'), sir: rows.find(row => row.month === month && row.service === 'sir') })).filter((pair): pair is { month: string; subway: Monthly; sir: Monthly } => !!pair.subway && !!pair.sir)
  const current = pairs.find(pair => pair.month === selectedMonth) ?? pairs.at(-1)
  if (!current) return null
  const selectedGap = omny(current.subway) - omny(current.sir)
  const maxGap = Math.max(5, Math.ceil(Math.max(...pairs.map(pair => Math.abs(omny(pair.subway) - omny(pair.sir)))) / 5) * 5)
  return <section className="fare-card fa-gap"><div className="fa-heading"><div><span className="fare-eyebrow">02 / SUBWAY AND SIR</span><h3>Which service adopted OMNY faster?</h3><p>Every mark shows the difference between the two services for one month. The center line means equal OMNY shares.</p></div><div className="fa-highlight"><span>{monthLabel(current.month)} GAP</span><strong>{Math.abs(selectedGap).toFixed(1)}<small> points</small></strong><small>{Math.abs(selectedGap) < .05 ? 'Nearly equal' : selectedGap > 0 ? 'Subway ahead' : 'SIR ahead'}</small></div></div>
    <div className="fa-diverge-key"><span>← SIR ahead</span><span>Equal share</span><span>Subway ahead →</span></div><div className="fa-diverge" role="group" aria-label="Monthly Subway versus SIR OMNY adoption gap">{pairs.map(pair => { const gap = omny(pair.subway) - omny(pair.sir); const width = Math.abs(gap) / maxGap * 48; return <button type="button" key={pair.month} className={pair.month === current.month ? 'fa-diverge-row selected' : 'fa-diverge-row'} onClick={() => choose(pair.month)} aria-label={`${monthLabel(pair.month)}: ${Math.abs(gap).toFixed(1)} percentage points, ${gap >= 0 ? 'Subway' : 'SIR'} ahead`} aria-pressed={pair.month === current.month}><span>{monthLabel(pair.month)}</span><div className="fa-diverge-track"><i className={gap < 0 ? 'sir' : 'subway'} style={{ width: `${width}%`, left: gap < 0 ? `${50 - width}%` : '50%' }}/><b/></div><strong>{gap > 0 ? '+' : ''}{gap.toFixed(1)}</strong></button> })}</div><div className="fa-gap-readout"><div><span>SUBWAY OMNY SHARE</span><strong>{omny(current.subway).toFixed(1)}%</strong></div><div><span>SIR OMNY SHARE</span><strong>{omny(current.sir).toFixed(1)}%</strong></div><p>Shares allow comparison even though the services have very different entry totals.</p></div>
  </section>
}

export function CategoryAtlas({ rows, service, month, choose }: { rows: CategoryRow[]; service: Service; month: string; choose: (month: string) => void }) {
  const [selectedCategory, setSelectedCategory] = useState('Fair Fare')
  const history = rows.filter(row => row.service === service).sort((a, b) => a.month.localeCompare(b.month))
  const selected = history.find(row => row.month === month) ?? history.at(-1)
  const first = history[0]
  if (!selected || !first) return null
  const categories = selected.categories.map(item => item.category)
  const active = categories.includes(selectedCategory) ? selectedCategory : categories[0]
  const currentValue = selected.categories.find(item => item.category === active)!
  const firstValue = first.categories.find(item => item.category === active)!
  const total = currentValue.omnyEntries + currentValue.metrocardEntries
  return <section className="fare-card fa-category"><div className="fa-heading"><div><span className="fare-eyebrow">03 / FARE CATEGORY ADOPTION</span><h3>Did every fare category change at the same time?</h3><p>Read across a row to follow one category from 2025 to 2026. Select any cell for its exact OMNY and MetroCard entry estimates.</p></div></div>
    <div className="fa-heat-scroll"><div className="fa-heat"><div className="fa-heat-labels"><span>FARE CATEGORY</span>{history.map(row => <span key={row.month}>{row.month.endsWith('-01') ? row.month.slice(0, 4) : row.month.slice(5)}</span>)}</div>{categories.map(category => <div className="fa-heat-row" key={category}><strong>{category}</strong>{history.map(row => { const item = row.categories.find(value => value.category === category)!; const activeCell = row.month === selected.month && category === active; return <button type="button" key={row.month} className={activeCell ? 'fa-heat-cell selected' : 'fa-heat-cell'} style={{ background: color(item.omnySharePct) }} onClick={() => { setSelectedCategory(category); choose(row.month) }} aria-label={`${category}, ${monthLabel(row.month)}: ${item.omnySharePct.toFixed(1)}% OMNY`} aria-pressed={activeCell} title={`${category} · ${monthLabel(row.month)} · ${item.omnySharePct.toFixed(1)}% OMNY`}/> })}</div>)}</div></div>
    <div className="fa-category-detail"><div><span className="fa-detail-eyebrow">{active.toUpperCase()} · {monthLabel(selected.month)}</span><strong>{currentValue.omnySharePct.toFixed(1)}% <small>OMNY share</small></strong><p>{formatPoints(currentValue.omnySharePct - firstValue.omnySharePct)} since {monthLabel(first.month)}.</p></div><div className="fa-category-counts"><span><i className="fa-swatch omny"/>OMNY <strong>{count(currentValue.omnyEntries)}</strong></span><span><i className="fa-swatch metro"/>MetroCard <strong>{count(currentValue.metrocardEntries)}</strong></span><small>{count(total)} entries in this category</small></div></div>
    <p className="fare-caption">Only categories with matching MTA labels are compared. “Other” and MetroCard-only unlimited categories are excluded. The colors show entry shares, not people switching payment methods.</p>
  </section>
}
