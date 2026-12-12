import { useState } from 'react'
import { liftWeightLimits, targetInUnits, today, toStoredLiftKg } from '../api'

const MAX_REPS = 100 // same limit as backend/routers/workout_log.py

// What was typed is kept per slot and exercise, so swapping an exercise starts it from its own suggestion.
const entryKey = (slot) => `${slot.slot_id}:${slot.exercise.id}`

/**
 * The form before anything is typed: the suggested weight, and no reps. Reps are never filled
 * in for the person, because the next targets are worked out from what the log says was done.
 */
function emptyEntry(slot, units) {
  const { weight } = targetInUnits(slot, units)
  return { weight: weight == null ? '' : String(weight), reps: slot.targets.target_reps.map(() => '') }
}

const hasReps = (entry) => entry.reps.some((reps) => reps !== '')

/** The sets to save for one exercise. A set with no reps was not done and is left out. */
function toLoggedExercise(slot, entry, units) {
  const weight_kg = entry.weight === '' ? null : toStoredLiftKg(Number(entry.weight), units)
  const sets = entry.reps.filter((reps) => reps !== '').map((reps) => ({ weight_kg, reps: Number(reps) }))
  return { exercise_id: slot.exercise.id, sets }
}

function Exercise({ slot, entry, units, busy, onEntry, onSwap, onRate }) {
  const { exercise, targets } = slot
  const unit = units === 'imperial' ? 'lb' : 'kg'
  const target = targetInUnits(slot, units)
  const targetWeight = target.weight == null ? '' : `${target.weight} ${unit} × `
  const setReps = (index, value) => onEntry({ ...entry, reps: entry.reps.map((reps, i) => (i === index ? value : reps)) })

  return (
    <li className="exercise">
      <div className="exercise__head">
        <h3>{exercise.name}</h3>
        <span className="pill">{slot.sets} sets × {slot.rep_min}–{slot.rep_max} reps</span>
      </div>
      <p className="exercise__target">
        <strong>Next: {targetWeight}{targets.target_reps.join(', ')} reps.</strong>{' '}
        <span className="muted">{target.message}</span>
      </p>
      <ul className="cues" aria-label={`What to focus on in ${exercise.name}`}>
        {exercise.cues.map((cue) => <li key={cue}>{cue}</li>)}
      </ul>
      <div className="exercise__log">
        <label>Weight ({unit})
          <input
            type="number" step="0.1" {...liftWeightLimits(units)} placeholder="none" value={entry.weight}
            aria-label={`${exercise.name}: weight (${unit})`} onChange={(e) => onEntry({ ...entry, weight: e.target.value })}
          />
        </label>
        {entry.reps.map((reps, index) => (
          // Sets have no identity beyond their position.
          <label key={index}>Set {index + 1}
            <input
              type="number" step="1" min="1" max={MAX_REPS} value={reps} placeholder={targets.target_reps[index]}
              aria-label={`${exercise.name}: set ${index + 1} reps`} onChange={(e) => setReps(index, e.target.value)}
            />
          </label>
        ))}
        <button
          type="button" className="exercise__planned" aria-label={`Did it as planned: ${exercise.name}`}
          onClick={() => onEntry({ ...entry, reps: targets.target_reps.map(String) })}
        >Did it as planned</button>
      </div>
      <div className="exercise__actions">
        <a href={exercise.demo_url} target="_blank" rel="noreferrer">Watch a demo</a>
        <span className="toggle">
          <button
            type="button" aria-pressed={slot.rating === 'up'} aria-label={`I like ${exercise.name}`} disabled={busy}
            onClick={() => onRate(slot, 'up')}
          >👍</button>
          <button
            type="button" aria-pressed={slot.rating === 'down'} aria-label={`I don't like ${exercise.name}`} disabled={busy}
            onClick={() => onRate(slot, 'down')}
          >👎</button>
        </span>
        <button type="button" className="ghost" disabled={busy} aria-label={`Swap ${exercise.name} for another exercise`} onClick={() => onSwap(slot)}>
          Swap
        </button>
      </div>
    </li>
  )
}

/** One day of the plan: each exercise with its next targets, and a form to log the workout as done. */
export default function WorkoutDay({ day, units, busy, onSwap, onRate, onSave }) {
  const [entries, setEntries] = useState({})
  // null = untouched: the field follows today, like the weigh-in form.
  const [pickedDate, setPickedDate] = useState(null)
  const entryOf = (slot) => entries[entryKey(slot)] ?? emptyEntry(slot, units)
  const done = day.slots.filter((slot) => hasReps(entryOf(slot)))

  async function handleSubmit(e) {
    e.preventDefault()
    // Enter in a field submits the form even while there is no Save button.
    if (done.length === 0) return
    const exercises = done.map((slot) => toLoggedExercise(slot, entryOf(slot), units))
    const isSaved = await onSave({ date: pickedDate || today(), day_name: day.name, exercises })
    if (isSaved) {
      setEntries({})
      setPickedDate(null)
    }
  }

  return (
    <form className="workout" onSubmit={handleSubmit} aria-label={`Log ${day.name}`}>
      <ul className="exercises">
        {day.slots.map((slot) => (
          <Exercise
            key={entryKey(slot)} slot={slot} entry={entryOf(slot)} units={units} busy={busy}
            onEntry={(entry) => setEntries({ ...entries, [entryKey(slot)]: entry })} onSwap={onSwap} onRate={onRate}
          />
        ))}
      </ul>
      <p className="muted small">
        Enter the reps you did for each set, or tap “Did it as planned”. Only exercises with reps are saved,
        so leave anything you skipped empty.
      </p>
      {done.length > 0 && (
        <div className="workout__save">
          <input
            type="date" value={pickedDate ?? today()} max={today()} aria-label={`Date of ${day.name}`}
            onChange={(e) => setPickedDate(e.target.value)}
          />
          <button type="submit" className="primary" disabled={busy}>
            Save workout ({done.length} of {day.slots.length} exercises)
          </button>
        </div>
      )}
    </form>
  )
}
