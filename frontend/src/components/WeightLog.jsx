import { useEffect, useState } from 'react'
import { api, formatDay, today, toDisplayWeight, toStoredKg, weightLimits } from '../api'

const RECENT_WEIGH_INS = 7

const dayName = (date) => (date === today() ? 'today' : formatDay(date))

export default function WeightLog({ units, onChanged }) {
  // null = untouched: the field follows today, so a tab left open rolls over to the new day.
  // Once touched it holds the raw input value ('' while a segment is being retyped).
  const [pickedDate, setPickedDate] = useState(null)
  const [weight, setWeight] = useState('')
  const [error, setError] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [recent, setRecent] = useState([])
  const [recentVersion, setRecentVersion] = useState(0) // bump to reload the list
  const unit = units === 'imperial' ? 'lb' : 'kg'

  useEffect(() => {
    let isCurrent = true
    api.getWeights(RECENT_WEIGH_INS)
      .then((weights) => { if (isCurrent) setRecent(weights) })
      .catch((err) => { if (isCurrent) setError(`Could not load your recent weigh-ins: ${err.message}`) })
    return () => { isCurrent = false }
  }, [recentVersion])
  const reloadRecent = () => setRecentVersion((v) => v + 1)

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    setConfirmation('')
    const date = pickedDate || today()
    try {
      await api.addWeight({ date, weight_kg: toStoredKg(Number(weight), units) })
      setConfirmation(`✓ Saved ${Number(weight)} ${unit} for ${dayName(date)}`)
      setWeight('')
      setPickedDate(null)
      onChanged('saved')
      reloadRecent()
    } catch (err) {
      setError(err.message)
    }
  }

  async function handleRemove(entry) {
    setError('')
    setConfirmation('')
    try {
      await api.deleteWeight(entry.id)
      setConfirmation(`✓ Removed the weigh-in from ${dayName(entry.date)}`)
      onChanged('removed')
      reloadRecent()
    } catch (err) {
      setError(`Could not remove that weigh-in: ${err.message}`)
    }
  }

  return (
    <section className="card" aria-labelledby="weight-heading">
      <h2 id="weight-heading">Weigh-in</h2>
      <form className="weight-form" onSubmit={handleSubmit}>
        <input type="date" value={pickedDate ?? today()} max={today()} onChange={(e) => setPickedDate(e.target.value)} aria-label="Weigh-in date" />
        <input
          type="number" step="0.1" {...weightLimits(units)} required placeholder={`Weight (${unit})`} value={weight}
          onChange={(e) => setWeight(e.target.value)} aria-label={`Weight in ${unit}`}
        />
        <button type="submit">Log weight</button>
      </form>
      {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
      <p className="confirmation" role="status">{confirmation}</p>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="muted small">Your latest weigh-in updates your targets automatically. Logging the same date again overwrites it.</p>
      {recent.length > 0 && (
        <>
          <h3 id="recent-weights-heading">Recent weigh-ins</h3>
          <ul className="weights" aria-labelledby="recent-weights-heading">
            {recent.map((entry) => (
              <li key={entry.id}>
                <span>{formatDay(entry.date)}</span>
                <strong>{toDisplayWeight(entry.weight_kg, units)} {unit}</strong>
                <button
                  type="button" className="ghost" aria-label={`Remove weigh-in from ${formatDay(entry.date)}`}
                  onClick={() => handleRemove(entry)}
                >✕</button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
