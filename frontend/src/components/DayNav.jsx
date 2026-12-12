import { useState } from 'react'
import { EARLIEST_DATE, shiftDate } from '../api'

/** Previous / next / Today and a date field, limited to the days the API accepts. */
const ISO_DATE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/

export default function DayNav({ date, today, onChange }) {
  // Raw field value while it is not a usable date (a segment being retyped), else null.
  const [draft, setDraft] = useState(null)
  const isEarliest = date <= EARLIEST_DATE
  const isToday = date >= today

  function handlePicked(value) {
    // The shape is checked too: as text, a five-digit year like "20000-01-01" sorts inside the range.
    const isUsable = ISO_DATE.test(value) && value >= EARLIEST_DATE && value <= today
    setDraft(isUsable ? null : value)
    if (isUsable) onChange(value)
  }

  // aria-disabled, not disabled: reaching either end must not drop keyboard focus from the button.
  return (
    <div className="day-nav" role="group" aria-label="Day shown">
      <button
        type="button" className="ghost" aria-label="Previous day" aria-disabled={isEarliest}
        onClick={() => { if (!isEarliest) onChange(shiftDate(date, -1)) }}
      >‹</button>
      <input
        type="date" aria-label="Day to show" value={draft ?? date} min={EARLIEST_DATE} max={today}
        onChange={(e) => handlePicked(e.target.value)} onBlur={() => setDraft(null)}
      />
      <button
        type="button" className="ghost" aria-label="Next day" aria-disabled={isToday}
        onClick={() => { if (!isToday) onChange(shiftDate(date, 1)) }}
      >›</button>
      <button type="button" className="day-nav__today" aria-disabled={isToday} onClick={() => { if (!isToday) onChange(today) }}>
        Today
      </button>
    </div>
  )
}
