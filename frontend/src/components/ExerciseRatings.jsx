import { useEffect, useState } from 'react'
import { api } from '../api'

const RATING_LABELS = { up: '👍 More of this', down: '👎 Not for me' }

/** Every exercise the person gave a thumb, with a way to take it back that does not need the plan. */
export default function ExerciseRatings() {
  const [ratings, setRatings] = useState([])
  const [error, setError] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [version, setVersion] = useState(0) // bump to reload the list

  useEffect(() => {
    let isCurrent = true
    api.getRatings()
      .then((loaded) => { if (isCurrent) setRatings(loaded) })
      // A 401 is not an error to show: the sign-in screen is already up.
      .catch((err) => { if (isCurrent && err.status !== 401) setError(`Could not load your rated exercises: ${err.message}`) })
    return () => { isCurrent = false }
  }, [version])

  async function handleClear(rating) {
    setError('')
    setConfirmation('')
    try {
      await api.rateExercise(rating.exercise_id, null)
      setConfirmation(`✓ Cleared your rating of ${rating.name}`)
      setVersion((v) => v + 1)
    } catch (err) {
      if (err.status !== 401) setError(`Could not clear that rating: ${err.message}`)
    }
  }

  // Nothing rated and nothing to say: someone who never used thumbs sees no empty card.
  if (ratings.length === 0 && !error && !confirmation) return null

  return (
    <section className="card" aria-labelledby="ratings-heading">
      <h2 id="ratings-heading">Exercises you rated</h2>
      <p className="muted small">
        A thumbs-up is suggested more often and a thumbs-down is kept out of your plan. Clear one to undo it.
      </p>
      <ul className="weights" aria-labelledby="ratings-heading">
        {ratings.map((rating) => (
          <li key={rating.exercise_id}>
            <span>{rating.name}</span>
            <strong>{RATING_LABELS[rating.rating]}</strong>
            <button type="button" className="ghost" aria-label={`Clear your rating of ${rating.name}`} onClick={() => handleClear(rating)}>
              Clear
            </button>
          </li>
        ))}
      </ul>
      {/* Always mounted while the card is: screen readers skip a live region that appears with its text in it. */}
      <p className="confirmation" role="status">{confirmation}</p>
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  )
}
