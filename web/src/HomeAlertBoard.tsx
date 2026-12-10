import { useEffect, useMemo, useState } from 'react'
import { ArrowLeft, ArrowRight, ArrowUpRight, Pause, Play } from 'lucide-react'
import type { Agency, AlertSnapshot, Notice } from './liveAlerts'
import { isTrainServiceNotice } from './liveAlerts'
import './homeAlertBoard.css'

const serviceNames: Record<Agency, string> = {
  subway: 'Subway', sir: 'Staten Island Railway', lirr: 'Long Island Rail Road', mnr: 'Metro-North Railroad',
}

function activeNow(notice: Notice, now: number) {
  return notice.activePeriods.some(period =>
    (!period.start || Date.parse(period.start) <= now) && (!period.end || now < Date.parse(period.end)))
}

export default function HomeAlertBoard({ snapshot, now }: { snapshot: AlertSnapshot | null; now: number }) {
  const [index, setIndex] = useState(0)
  const [paused, setPaused] = useState(false)
  const [visible, setVisible] = useState(!document.hidden)
  const notices = useMemo(() => snapshot?.notices.filter(notice => isTrainServiceNotice(notice) && activeNow(notice, now)).sort((a, b) => a.id.localeCompare(b.id)) ?? [], [snapshot, now])
  const selected = notices.length ? notices[index % notices.length] : null

  useEffect(() => {
    const checkVisibility = () => setVisible(!document.hidden)
    document.addEventListener('visibilitychange', checkVisibility)
    return () => document.removeEventListener('visibilitychange', checkVisibility)
  }, [])

  useEffect(() => {
    if (notices.length < 2 || paused || !visible || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const timer = window.setInterval(() => setIndex(current => (current + 1) % notices.length), 8_000)
    return () => window.clearInterval(timer)
  }, [notices.length, paused, visible])

  const move = (direction: number) => setIndex(current => (current + direction + notices.length) % notices.length)
  const serviceLabel = selected?.serviceIds.map(id => serviceNames[id]).join(' · ')
  const routeLabel = selected?.routeIds.length ? ` · ${selected.routeIds.slice(0, 3).join(', ')}${selected.routeIds.length > 3 ? ' +' : ''}` : ''

  return <section className="home-alert-board" aria-label="Current MTA service notices">
    <span className="home-board-label"><span className="home-board-pulse" /> Train updates</span>
    {selected ? <div className="home-board-message" key={selected.id}><span className="home-board-service">{serviceLabel}{routeLabel}</span><a href="/service-alerts" className="home-board-headline" title={selected.headline}>{selected.headline}</a></div>
      : <span className="home-board-empty">{snapshot ? 'No active train notices listed right now.' : 'Current notices are unavailable.'}</span>}
    <div className="home-board-controls">{notices.length > 1 && <><span className="home-board-count">{index % notices.length + 1} / {notices.length}</span><button type="button" onClick={() => move(-1)} aria-label="Previous alert"><ArrowLeft size={15} /></button><button type="button" onClick={() => move(1)} aria-label="Next alert"><ArrowRight size={15} /></button><button type="button" onClick={() => setPaused(value => !value)} aria-label={paused ? 'Resume alert rotation' : 'Pause alert rotation'}>{paused ? <Play size={15} /> : <Pause size={15} />}</button></>}</div>
    <a className="home-board-all" href="/service-alerts">All alerts <ArrowUpRight size={15} /></a>
  </section>
}
