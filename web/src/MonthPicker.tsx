import { useEffect, useId, useRef, useState } from 'react'
import { CalendarDays, Check, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react'

const monthLabels = Array.from({ length: 12 }, (_, index) =>
  new Intl.DateTimeFormat('en-US', { month: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2020, index, 1))),
)

function formatMonth(value: string) {
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(value)) return 'Choose month'
  return `${monthLabels[Number(value.slice(5)) - 1]} ${value.slice(0, 4)}`
}

type MonthPickerProps = {
  label: string
  value: string
  months: string[]
  onChange: (month: string) => void
}

export default function MonthPicker({ label, value, months, onChange }: MonthPickerProps) {
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuId = useId()
  const available = [...new Set(months)].filter(month => /^\d{4}-(0[1-9]|1[0-2])$/.test(month)).sort()
  const years = [...new Set(available.map(month => Number(month.slice(0, 4))))]
  const [open, setOpen] = useState(false)
  const [showYears, setShowYears] = useState(false)
  const [viewYear, setViewYear] = useState(Number(value.slice(0, 4)) || years.at(-1) || 0)
  const yearIndex = years.indexOf(viewYear)

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    const closeOnFocusOutside = (event: FocusEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('focusin', closeOnFocusOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('focusin', closeOnFocusOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [open])

  function toggle() {
    if (!open) {
      setViewYear(Number(value.slice(0, 4)) || years.at(-1) || 0)
      setShowYears(false)
      requestAnimationFrame(() => rootRef.current?.querySelector<HTMLButtonElement>('.ride-month-grid .is-selected, .ride-month-grid button:not(:disabled)')?.focus())
    }
    setOpen(!open)
  }

  function choose(month: string) {
    onChange(month)
    setOpen(false)
    triggerRef.current?.focus()
  }

  return <div className="ride-month-select" ref={rootRef}>
    <span className="ride-month-label">{label}</span>
    <button ref={triggerRef} type="button" className={`ride-month-trigger ${open ? 'is-open' : ''}`} disabled={!available.length} aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? menuId : undefined} onClick={toggle}>
      <CalendarDays size={16} aria-hidden="true" /><span>{formatMonth(value)}</span><ChevronDown size={16} aria-hidden="true" />
    </button>
    {open && <div id={menuId} className="ride-month-menu" role="dialog" aria-label={`${label}: choose a month`}>
      <div className="ride-month-menu-head">
        <button type="button" className="ride-month-nav" aria-label="Previous year" disabled={yearIndex <= 0} onClick={() => { setViewYear(years[yearIndex - 1]); setShowYears(false) }}><ChevronLeft size={18} /></button>
        <button type="button" className={`ride-month-year-toggle ${showYears ? 'is-active' : ''}`} aria-expanded={showYears} onClick={() => setShowYears(!showYears)}>{viewYear}<ChevronDown size={15} /></button>
        <button type="button" className="ride-month-nav" aria-label="Next year" disabled={yearIndex < 0 || yearIndex >= years.length - 1} onClick={() => { setViewYear(years[yearIndex + 1]); setShowYears(false) }}><ChevronRight size={18} /></button>
      </div>
      {showYears ? <div className="ride-month-year-grid" aria-label="Available years">{years.map(year => <button key={year} type="button" className={year === viewYear ? 'is-selected' : ''} onClick={() => { setViewYear(year); setShowYears(false); requestAnimationFrame(() => rootRef.current?.querySelector<HTMLButtonElement>('.ride-month-grid .is-selected, .ride-month-grid button:not(:disabled)')?.focus()) }}>{year}</button>)}</div> : <div className="ride-month-grid" aria-label={`Available months in ${viewYear}`}>{monthLabels.map((name, index) => {
        const month = `${viewYear}-${String(index + 1).padStart(2, '0')}`
        return <button key={month} type="button" disabled={!available.includes(month)} className={month === value ? 'is-selected' : ''} aria-current={month === value ? 'date' : undefined} onClick={() => choose(month)}>{name}{month === value && <Check size={13} aria-hidden="true" />}</button>
      })}</div>}
    </div>}
  </div>
}
