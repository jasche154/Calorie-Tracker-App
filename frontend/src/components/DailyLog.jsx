import { useState } from 'react'
import { api, formatDay, MAX_LOG_GRAMS } from '../api'

const BARS = [
  ['calories', 'Calories', 'kcal'],
  ['protein', 'Protein', 'g'],
  ['carbs', 'Carbs', 'g'],
  ['fat', 'Fat', 'g'],
]

function ProgressBar({ label, value, target, unit }) {
  const pct = target ? Math.min((value / target) * 100, 100) : 0
  const isOver = target && value > target * 1.05
  return (
    <div className="bar">
      <div className="bar__label">
        <span>{label}</span>
        <span><strong>{Math.round(value)}</strong> / {Math.round(target)} {unit}</span>
      </div>
      <div className="bar__track" role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemax={Math.round(target)}>
        <div className={`bar__fill bar__fill--${isOver ? 'over' : label.toLowerCase()}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

function EntryRow({ entry, onChanged, onDelete }) {
  // What the server holds; the field goes back to it when a save fails.
  const [savedGrams, setSavedGrams] = useState(entry.grams)
  const [draft, setDraft] = useState(String(entry.grams))
  const [status, setStatus] = useState({ state: 'idle' }) // idle | saving | error
  const name = entry.food.name

  // Runs on Enter and again on blur, so it must do nothing when there is nothing new to save.
  async function save() {
    const grams = Number(draft)
    if (status.state === 'saving' || grams === savedGrams) return
    if (!(grams > 0 && grams <= MAX_LOG_GRAMS)) {
      setDraft(String(savedGrams))
      setStatus({ state: 'error', text: `Enter an amount above 0 and up to ${MAX_LOG_GRAMS} g.` })
      return
    }
    setStatus({ state: 'saving' })
    try {
      await api.editLog(entry.id, { grams })
      setSavedGrams(grams)
      setStatus({ state: 'idle' })
      onChanged()
    } catch (err) {
      setDraft(String(savedGrams))
      setStatus({ state: 'error', text: `Could not change the amount: ${err.message}` })
    }
  }

  return (
    <li>
      <span className="entry__name">{name}</span>
      <form className="entry__amount" noValidate onSubmit={(e) => { e.preventDefault(); save() }}>
        <input
          type="number" min="1" max={MAX_LOG_GRAMS} step="any" inputMode="decimal" value={draft}
          aria-label={`Amount of ${name} in grams`} readOnly={status.state === 'saving'}
          onChange={(e) => { setDraft(e.target.value); setStatus({ state: 'idle' }) }} onBlur={save}
        />
        <span>g</span>
      </form>
      <button type="button" className="ghost" aria-label={`Remove ${name}`} onClick={() => onDelete(entry.id)}>✕</button>
      <span className="entry__macros muted">{Math.round(entry.calories)} kcal · {entry.protein} g protein</span>
      {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
      <span className="entry__status" role="status">{status.state === 'saving' ? 'Saving…' : ''}</span>
      {status.state === 'error' && <span className="entry__status error" role="alert">{status.text}</span>}
    </li>
  )
}

export default function DailyLog({ log, today, targets, onChanged }) {
  // Remembered with the log it happened on, so the message goes away once the log refreshes.
  const [failure, setFailure] = useState(null)

  async function handleDelete(id) {
    setFailure(null)
    try {
      await api.deleteLog(id)
      onChanged()
    } catch (err) {
      setFailure({ log, message: `Could not remove that entry: ${err.message}` })
    }
  }
  const remaining = Math.round(targets.calories.value - log.totals.calories)

  return (
    <section className="card" aria-labelledby="log-heading">
      <div className="card__head">
        <h2 id="log-heading">{log.date === today ? "Today's log" : formatDay(log.date, today)}</h2>
        <span className={`pill ${remaining < 0 ? 'pill--over' : ''}`}>
          {remaining >= 0 ? `${remaining} kcal left` : `${-remaining} kcal over`}
        </span>
      </div>
      {BARS.map(([key, label, unit]) => (
        <ProgressBar key={key} label={label} unit={unit} value={log.totals[key]} target={targets[key].value} />
      ))}
      {log.entries.length === 0 ? (
        <p className="muted">Nothing logged yet. Search for a food to get started.</p>
      ) : (
        <ul className="entries">
          {log.entries.map((e) => <EntryRow key={e.id} entry={e} onChanged={onChanged} onDelete={handleDelete} />)}
        </ul>
      )}
      {failure?.log === log && <p className="error" role="alert">{failure.message}</p>}
    </section>
  )
}
