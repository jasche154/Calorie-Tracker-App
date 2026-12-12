import { useEffect, useRef, useState } from 'react'
import { api, formatDay } from '../api'
import WorkoutDay from './WorkoutDay'

const RECENT_WORKOUTS = 5
// The server answers 409 when there is nothing to do (no other exercise, a plan that has moved
// on, a full day): that is information, not a failure, and what is on screen may be out of date.
const NOTHING_DONE = 409
const SEEN_BUILD_KEY = 'calorie-tracker-plan-build-seen'

/** True the first time this build of the plan is seen in this browser, so its reason is said once. */
function isNewBuild(plan) {
  try {
    if (localStorage.getItem(SEEN_BUILD_KEY) === plan.built_at) return false
    localStorage.setItem(SEEN_BUILD_KEY, plan.built_at)
    return true
  } catch {
    return true // storage unavailable: saying it again beats never saying it
  }
}

function ratingNotice(name, rating) {
  if (rating === 'up') return `Noted: more of ${name}.`
  if (rating === 'down') return `Noted: ${name} is out of your plan and will not be suggested again.`
  return `Cleared your rating of ${name}.`
}

const NOT_LOADED = Symbol('not loaded')

/** The Train tab: the next workout first, the rest of the week below, and the recent log. */
export default function Train({ units }) {
  const [plan, setPlan] = useState(null)
  const [consistency, setConsistency] = useState(null)
  const [workouts, setWorkouts] = useState([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [version, setVersion] = useState(0) // bump to reload everything
  const [extrasFailed, setExtrasFailed] = useState(false)
  const hasPlan = useRef(false)

  useEffect(() => {
    let isCurrent = true
    // The plan is the page; the streak line and the recent log are extras that may be missing.
    Promise.all([
      api.getPlan(),
      api.getConsistency().catch(() => NOT_LOADED),
      api.getWorkouts(RECENT_WORKOUTS).catch(() => NOT_LOADED),
    ])
      .then(([loadedPlan, loadedConsistency, loadedWorkouts]) => {
        if (!isCurrent) return
        setPlan(loadedPlan)
        hasPlan.current = true
        // An extra that failed keeps what was shown before and says so. Emptying it would make
        // a workout that was just saved look lost.
        if (loadedConsistency !== NOT_LOADED) setConsistency(loadedConsistency)
        if (loadedWorkouts !== NOT_LOADED) setWorkouts(loadedWorkouts)
        setExtrasFailed(loadedConsistency === NOT_LOADED || loadedWorkouts === NOT_LOADED)
        setError('')
        if (loadedPlan.rebuilt_because && isNewBuild(loadedPlan)) setNotice(loadedPlan.rebuilt_because)
      })
      // A 401 is not an error to show: the sign-in screen is already up.
      .catch((err) => {
        if (!isCurrent || err.status === 401) return
        // "Out of date" only makes sense when there is something on the page already.
        setError(hasPlan.current ? `This page could not be refreshed, so it may be out of date: ${err.message}` : err.message)
      })
      // Buttons stay off until the screen shows the result of the last change: a second tap on
      // a card that is about to be replaced would act on what is no longer there.
      .finally(() => { if (isCurrent) setBusy(false) })
    return () => { isCurrent = false }
  }, [version])

  /** Runs one change, then says what happened. Returns whether it worked. */
  async function run(action) {
    setError('')
    setNotice('')
    setBusy(true)
    try {
      setNotice(await action())
      return true
    } catch (err) {
      if (err.status === NOTHING_DONE) {
        setNotice(err.message)
        reload()
      } else {
        if (err.status !== 401) setError(err.message)
        setBusy(false) // nothing changed, so there is no reload to wait for
      }
      return false
    }
  }
  // Only a load writes what is on screen, and only the newest load counts (the effect above), so a
  // slow answer to an earlier request can never cover a newer change.
  const reload = () => setVersion((v) => v + 1)

  const handleSwap = (slot) => run(async () => {
    const swapped = await api.swapExercise(slot.slot_id, slot.exercise.id)
    const now = swapped.days?.flatMap((day) => day.slots).find((s) => s.slot_id === slot.slot_id)
    reload()
    return now ? `Swapped ${slot.exercise.name} for ${now.exercise.name}.` : `Swapped ${slot.exercise.name}.`
  })

  const handleRate = (slot, thumb) => run(async () => {
    const rating = slot.rating === thumb ? null : thumb // pressing the same thumb again clears it
    const { message } = await api.rateExercise(slot.exercise.id, rating)
    reload()
    return message ?? ratingNotice(slot.exercise.name, rating)
  })

  const handleSave = (session) => run(async () => {
    await api.logWorkout(session)
    reload()
    return `✓ Saved ${session.day_name}. Nice work.`
  })

  const handleRemove = (workout) => run(async () => {
    await api.deleteWorkout(workout.id)
    reload()
    return `✓ Removed the workout from ${formatDay(workout.date)}.`
  })

  const handleRebuild = () => run(async () => {
    await api.rebuildPlan()
    reload()
    return 'Plan rebuilt from your preferences and ratings.'
  })

  // Always mounted: screen readers skip a live region that appears with its text already in it.
  const messages = (
    <>
      <p className="confirmation" role="status">{notice}</p>
      {error && <p className="error" role="alert">{error}</p>}
    </>
  )
  if (!plan) return <div className="train">{error ? messages : <p className="muted">Loading your plan…</p>}</div>

  const nextDay = plan.days.find((day) => day.name === plan.next_day) ?? plan.days[0]
  const dayProps = { units, busy, onSwap: handleSwap, onRate: handleRate, onSave: handleSave }

  return (
    <div className="train">
      <section className="card" aria-labelledby="train-heading">
        <h2 id="train-heading">Your training</h2>
        {plan.notes.length > 0 && (
          <ul className={plan.settings.is_minor ? 'plan-notes plan-notes--first' : 'plan-notes'} aria-label="About your plan">
            {plan.notes.map((note) => <li key={note}>{note}</li>)}
          </ul>
        )}
        {consistency && <p className="consistency">{consistency.message}</p>}
        <p className="muted small">
          Progress comes from adding a little at a time, and being consistent matters more than any single session.
          Start lighter than you think, and stop if something hurts.
        </p>
      </section>
      {messages}

      <section className="card" aria-labelledby="next-workout-heading">
        <h2 id="next-workout-heading">Next workout: {nextDay.name}</h2>
        <WorkoutDay key={nextDay.name} day={nextDay} {...dayProps} />
      </section>

      <section aria-labelledby="week-heading">
        <h2 id="week-heading" className="train__subhead">The rest of your week</h2>
        {plan.days.filter((day) => day !== nextDay).map((day) => (
          <details className="card" key={day.name}>
            <summary>{day.name} <span className="muted">· {day.slots.map((slot) => slot.exercise.name).join(', ')}</span></summary>
            <WorkoutDay day={day} {...dayProps} />
          </details>
        ))}
        <button type="button" className="ghost" disabled={busy} onClick={handleRebuild}>Rebuild my plan</button>
        <p className="muted small">Rebuilding starts over from your preferences and ratings, and undoes your swaps.</p>
      </section>

      {extrasFailed && (
        <p className="muted small" role="status">
          Your weekly count and recent workouts could not be refreshed just now. Anything you saved is safe.
        </p>
      )}
      {workouts.length > 0 && (
        <section className="card" aria-labelledby="recent-workouts-heading">
          <h2 id="recent-workouts-heading">Recent workouts</h2>
          <ul className="weights" aria-labelledby="recent-workouts-heading">
            {workouts.map((workout) => (
              <li key={workout.id}>
                <span>{formatDay(workout.date)}</span>
                <strong>{workout.day_name ?? 'Workout'}</strong>
                <button
                  type="button" className="ghost" disabled={busy}
                  aria-label={`Remove ${workout.day_name ?? 'workout'} from ${formatDay(workout.date)}`}
                  onClick={() => handleRemove(workout)}
                >✕</button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
