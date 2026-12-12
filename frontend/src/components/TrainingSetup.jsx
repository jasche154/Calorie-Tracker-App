import { useState } from 'react'
import { api } from '../api'

// Mirrors DEFAULT_PREFS in backend/training_plans.py: what someone who skips this gets.
const DEFAULT_PREFS = { focus: 'everything', experience: 'beginner', days_per_week: 3, equipment: [] }
const FOCUS = [['nutrition', 'Nutrition'], ['workouts', 'Workouts'], ['everything', 'Everything']]
const EXPERIENCE = [
  ['none', 'New to lifting'],
  ['beginner', 'Beginner (under a year)'],
  ['intermediate', 'Intermediate (1 to 3 years)'],
  ['advanced', 'Advanced (3 years or more)'],
]
const DAYS = [2, 3, 4, 5, 6]
// Bodyweight is not listed: it needs nothing, so the server always includes it.
const EQUIPMENT = [
  ['dumbbell', 'Dumbbells'], ['barbell', 'Barbell'], ['pullup_bar', 'Pull-up bar'], ['band', 'Resistance bands'],
  ['kettlebell', 'Kettlebell'], ['machine', 'Gym machines'], ['cable', 'Cable machine'],
  ['other', 'Other gym kit (trap bar, exercise ball, suspension straps)'],
]

/** What the app is for and, for training, the few things a plan needs. Every answer has a default. */
export default function TrainingSetup({ prefs, isOnboarding = false, onSaved, onSkip }) {
  const [form, setForm] = useState(() => {
    const { focus, experience, days_per_week, equipment } = prefs ?? DEFAULT_PREFS
    return { focus, experience, days_per_week, equipment }
  })
  const [error, setError] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [busy, setBusy] = useState(false)

  const set = (key, value) => {
    setForm({ ...form, [key]: value })
    setConfirmation('')
  }
  const toggleEquipment = (name) => set(
    'equipment',
    form.equipment.includes(name) ? form.equipment.filter((e) => e !== name) : [...form.equipment, name],
  )

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const saved = await api.saveTrainingPrefs(form)
      setConfirmation('✓ Saved')
      onSaved(saved)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="training-setup-heading">
      <h2 id="training-setup-heading">{isOnboarding ? 'Welcome' : 'What you use the app for'}</h2>
      <form className="training-form" onSubmit={handleSubmit}>
        <fieldset className="toggle">
          <legend>What do you want to use this for?</legend>
          {FOCUS.map(([value, label]) => (
            <button type="button" key={value} aria-pressed={form.focus === value} onClick={() => set('focus', value)}>
              {label}
            </button>
          ))}
        </fieldset>

        {form.focus !== 'nutrition' && (
          <>
            <div className="training-form__row">
              <label>Lifting experience
                <select value={form.experience} onChange={(e) => set('experience', e.target.value)}>
                  {EXPERIENCE.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <label>Training days a week
                <select value={form.days_per_week} onChange={(e) => set('days_per_week', Number(e.target.value))}>
                  {DAYS.map((days) => <option key={days} value={days}>{days}</option>)}
                </select>
              </label>
            </div>
            <fieldset className="equipment">
              <legend>Equipment you have</legend>
              <p className="muted small">None is fine: bodyweight exercises are always included.</p>
              {EQUIPMENT.map(([value, label]) => (
                <label className="check" key={value}>
                  <input type="checkbox" checked={form.equipment.includes(value)} onChange={() => toggleEquipment(value)} />
                  {label}
                </label>
              ))}
            </fieldset>
          </>
        )}

        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions">
          <button type="submit" className="primary" disabled={busy}>{isOnboarding ? 'Continue' : 'Save'}</button>
          {isOnboarding && <button type="button" className="ghost" onClick={onSkip}>Skip for now</button>}
        </div>
        {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
        <p className="confirmation" role="status">{confirmation}</p>
        {isOnboarding && <p className="muted small">Nothing here is final. You can change it any time under Account.</p>}
      </form>
    </section>
  )
}
