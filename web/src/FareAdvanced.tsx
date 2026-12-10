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
    <div className="fa-heading"><div><span className="fare-eyebrow">01 / PAYMENT TRANSITION</span><h3>How did OMNY use change each month?</h3><p>Each tile is a reporting month. Darker blue means a higher OMNY share. Select a month to inspect its actual entry estimates.</p></div><div className="fa-highlight"><span>SELECTED MONTH</span><strong>{currentShare.toFixed(1)}%</strong><small>OMNY · {monthLabel(current.month)}</small></div></div>
    <div className="fa-atlas-body"><div className="fa-grid" role="group" aria-label="Monthly OMNY adoption grid"><div className="fa-grid-months"><span/>{Array.from({ length: 12 }, (_, index) => <span key={index}>{new Intl.DateTimeFormat('en-US', { month: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2025, index, 1)))}</span>)}</div>{years.map(year => <div className="fa-grid-year" key={year}><strong>{year}</strong>{Array.from({ length: 12 }, (_, index) => { const month = `${year}-${String(index + 1).padStart(2, '0')}`; const row = history.find(item => item.month === month); if (!row) return <span className="fa-empty" key={month}/>; const value = omny(row); return <button type="button" key={month} className={month === current.month ? 'fa-tile selected' : 'fa-tile'} style={{ background: color(value), color: value > 58 ? '#fff' : '#103f60' }} onClick={() => choose(month)} aria-pressed={month === current.month} aria-label={`${monthLabel(month)}: ${value.toFixed(1)}% OMNY`} title={`${monthLabel(month)} · ${value.toFixed(1)}% OMNY`}>{tileLabel(value)}<span>%</span></button> })}</div>)}</div>
      <aside className="fa-month-detail"><span className="fa-detail-eyebrow">{monthLabel(current.month)} · ESTIMATED FARE ENTRIES</span><strong className="fa-total">{count(current.entryEstimate)}</strong><div className="fa-meter" aria-label={`OMNY ${currentShare.toFixed(1)} percent, MetroCard ${(100 - currentShare).toFixed(1)} percent`}><i style={{ width: `${currentShare}%` }}/></div><div className="fa-payment-row"><span><i className="fa-swatch omny"/>OMNY</span><strong>{count(payment(current, 'omny'))}</strong><em>{currentShare.toFixed(1)}%</em></div><div className="fa-payment-row"><span><i className="fa-swatch metro"/>MetroCard</span><strong>{count(payment(current, 'metrocard'))}</strong><em>{(100 - currentShare).toFixed(1)}%</em></div><p>{formatPoints(currentShare - omny(first))} in OMNY share since {monthLabel(first.month)}. These are entries, not individual riders.</p></aside>
    </div><div className="fa-scale"><span>Lower OMNY share</span><i/><span>Higher OMNY share</span></div>
  </section>
}

export function ServiceGapAtlas({ rows, selectedMonth }: { rows: Monthly[]; selectedMonth: string }) {
  const months = [...new Set(rows.map(row => row.month))].sort()
  const pairs = months.map(month => ({
    month,
    subway: rows.find(row => row.month === month && row.service === 'subway'),
    sir: rows.find(row => row.month === month && row.service === 'sir'),
  })).filter((pair): pair is { month: string; subway: Monthly; sir: Monthly } => !!pair.subway && !!pair.sir)
  const first = pairs[0]
  const current = pairs.find(pair => pair.month === selectedMonth) ?? pairs.at(-1)
  if (!first || !current) return null

  const firstGap = omny(first.subway) - omny(first.sir)
  const selectedGap = omny(current.subway) - omny(current.sir)
  const gapSize = Math.abs(selectedGap)
  const gapText = gapSize < 1 ? gapSize.toFixed(2) : gapSize.toFixed(1)
  const changeInGap = Math.abs(firstGap) - gapSize
  const explanation = current.month === first.month
    ? 'This is the first month in the saved fare history.'
    : changeInGap > 0.05
      ? 'Their OMNY shares are ' + changeInGap.toFixed(1) + ' percentage points closer than in ' + monthLabel(first.month) + '.'
      : changeInGap < -0.05
        ? 'Their OMNY shares are ' + Math.abs(changeInGap).toFixed(1) + ' percentage points further apart than in ' + monthLabel(first.month) + '.'
        : 'The difference between their shares is about the same as in ' + monthLabel(first.month) + '.'

  return <section className="fare-card fa-gap">
    <div className="fa-heading">
      <div>
        <span className="fare-eyebrow">02 / SUBWAY AND SIR</span>
        <h3>How did OMNY use compare between Subway and SIR?</h3>
        <p>For each service, the bar shows the share of its fare entries made with OMNY. Compare the first saved month with your selected month.</p>
      </div>
      <div className="fa-highlight"><span>{monthLabel(current.month)} DIFFERENCE</span><strong>{gapText}<small> points</small></strong><small>{gapSize < 0.05 ? 'Almost equal' : selectedGap > 0 ? 'Subway higher' : 'SIR higher'}</small></div>
    </div>
    <div className="fa-compare-periods">
      {[
        { label: 'FIRST SAVED MONTH', pair: first },
        { label: 'SELECTED MONTH', pair: current },
      ].map(({ label, pair }) => <article className="fa-compare-card" key={label}>
        <span className="fa-detail-eyebrow">{label}</span>
        <h4>{monthLabel(pair.month)}</h4>
        {([
          ['Subway', pair.subway, 'subway'],
          ['Staten Island Railway', pair.sir, 'sir'],
        ] as const).map(([name, row, service]) => <div className="fa-compare-row" key={service}>
          <span>{name}</span>
          <div className="fa-compare-track" aria-hidden="true"><i className={service} style={{ width: omny(row).toFixed(2) + '%' }}/></div>
          <strong>{omny(row).toFixed(1)}%</strong>
        </div>)}
        <div className="fa-compare-axis"><span>0%</span><span>100% of this service's fare entries</span></div>
      </article>)}
    </div>
    <p className="fa-compare-interpretation">{explanation} These percentages compare payment methods, not the number of riders.</p>
  </section>
}

export function CategoryAtlas({ rows, service, month }: { rows: CategoryRow[]; service: Service; month: string }) {
  const [selectedCategory, setSelectedCategory] = useState('')
  const history = rows.filter(row => row.service === service).sort((a, b) => a.month.localeCompare(b.month))
  const selected = history.find(row => row.month === month) ?? history.at(-1)
  if (!selected) return null

  const priorMonth = String(Number(selected.month.slice(0, 4)) - 1) + selected.month.slice(4)
  const prior = history.find(row => row.month === priorMonth)
  const priorCategories = new Map(prior?.categories.map(item => [item.category, item]) ?? [])
  const changes = selected.categories.map(item => {
    const currentTotal = item.omnyEntries + item.metrocardEntries
    const earlier = priorCategories.get(item.category)
    const priorTotal = earlier ? earlier.omnyEntries + earlier.metrocardEntries : 0
    const changePct = priorTotal ? (currentTotal / priorTotal - 1) * 100 : null
    return { category: item.category, currentTotal, priorTotal, changePct }
  }).sort((a, b) => (b.changePct ?? -Infinity) - (a.changePct ?? -Infinity))
  const active = changes.find(item => item.category === selectedCategory) ?? changes[0]
  const maxChange = Math.max(1, ...changes.map(item => Math.abs(item.changePct ?? 0)))
  const signedPct = (value: number) => (value >= 0 ? '+' : '') + value.toFixed(1) + '%'
  const signedCount = (value: number) => (value >= 0 ? '+' : '−') + count(Math.abs(value))

  return <section className="fare-card fa-category">
    <div className="fa-heading">
      <div>
        <span className="fare-eyebrow">03 / FARE CATEGORY ACTIVITY</span>
        <h3>Which fare types gained or lost entries from last year?</h3>
        <p>Compare the same calendar month in two years. Each fare type combines its OMNY and MetroCard entry estimates.</p>
      </div>
    </div>
    {prior ? <>
      <p className="fa-growth-period">{monthLabel(prior.month)} compared with {monthLabel(selected.month)} · {service === 'subway' ? 'Subway' : 'Staten Island Railway'}</p>
      <div className="fa-growth-grid" role="group" aria-label="Fare categories by change from the same month last year">
        {changes.map(item => <button type="button" key={item.category} className={'fa-growth-card' + (active?.category === item.category ? ' selected' : '')} onClick={() => setSelectedCategory(item.category)} aria-pressed={active?.category === item.category}>
          <span>{item.category}</span>
          <strong className={(item.changePct ?? 0) < 0 ? 'negative' : 'positive'}>{item.changePct === null ? 'Unavailable' : signedPct(item.changePct)}</strong>
          <div className="fa-growth-meter" aria-hidden="true"><i className={(item.changePct ?? 0) < 0 ? 'negative' : 'positive'} style={{ width: Math.abs(item.changePct ?? 0) / maxChange * 100 + '%' }}/></div>
          <small>{count(item.priorTotal)} → {count(item.currentTotal)} entries</small>
        </button>)}
      </div>
      {active && active.changePct !== null && <div className="fa-growth-detail">
        <span className="fa-detail-eyebrow">{active.category.toUpperCase()} · SAME-MONTH COMPARISON</span>
        <p>{count(active.priorTotal)} entries in {monthLabel(prior.month)} → <strong>{count(active.currentTotal)}</strong> in {monthLabel(selected.month)}. That is <strong>{signedCount(active.currentTotal - active.priorTotal)} entries</strong> ({signedPct(active.changePct)}).</p>
      </div>}
      <p className="fare-caption">Bar length compares percentage changes among these four fare types. These are recorded fare categories, not unique riders or fare revenue. “Other” and MetroCard-only unlimited categories are excluded because their labels are not comparable here.</p>
    </> : <>
      <p className="fa-growth-period">A same-month comparison needs the previous year. Select a 2026 month above to compare it with 2025.</p>
      <div className="fa-growth-grid">{changes.map(item => <div className="fa-growth-card" key={item.category}><span>{item.category}</span><strong>{count(item.currentTotal)}</strong><small>estimated entries in {monthLabel(selected.month)}</small></div>)}</div>
    </>}
  </section>
}
