import { useState } from 'react'
import { api, CM_PER_IN, HEIGHT_LIMITS_CM, toDisplayWeight, toStoredKg, weightLimits } from '../api'
import Targets from './Targets'

const ACTIVITY = [
  ['sedentary', 'Sedentary (desk job, little exercise)'],
  ['light', 'Light (1-3 workouts/week)'],
  ['moderate', 'Moderate (3-5 workouts/week)'],
  ['active', 'Active (6-7 workouts/week)'],
  ['very_active', 'Very active (physical job + training)'],
]

const PACES = [['slow', 'Slow'], ['moderate', 'Moderate'], ['aggressive', 'Aggressive']]
// Percent of body weight per week. Mirrors GOAL_PACE_PCT_PER_WEEK in backend/calculator.py;
// used only to say what each pace means, the API still computes the targets.
const PACE_PCT_PER_WEEK = {
  cut: { slow: 0.25, moderate: 0.5, aggressive: 1 },
  bulk: { slow: 0.1, moderate: 0.25, aggressive: 0.5 },
}

function paceLabel(name, pct, weight, units) {
  const perWeek = Number(weight) * pct / 100
  // Under 0.05 the one-decimal figure would read "0.0", so say the percentage instead.
  if (weight === '' || perWeek < 0.05) return `${name} (${pct}% of body weight a week)`
  return `${name} (about ${perWeek.toFixed(1)} ${units === 'imperial' ? 'lb' : 'kg'} a week)`
}

const EMPTY_PROFILE = { sex: 'male', height_cm: '', weight_kg: '', activity: 'moderate', goal: 'cut', pace: 'moderate' }
const GOALS = [['cut', 'Lose fat'], ['maintain', 'Maintain'], ['bulk', 'Build muscle']]
const round = (n, digits) => Math.round(n * 10 ** digits) / 10 ** digits

/** Form fields shown for a metric height/weight. An empty value stays empty. */
function displayFields(height_cm, weight_kg, units) {
  // Round to whole inches first: rounding the remainder alone turned 182 cm into "5 ft 12 in".
  const totalIn = height_cm === '' ? '' : Math.round(height_cm / CM_PER_IN)
  return {
    feet: totalIn === '' ? '' : Math.floor(totalIn / 12),
    inches: totalIn === '' ? '' : totalIn % 12,
    height: height_cm === '' ? '' : round(height_cm, 1),
    weight: weight_kg === '' ? '' : toDisplayWeight(weight_kg, units),
  }
}

// The form keeps the exact metric height_cm / weight_kg next to the displayed fields.
// Only a field the user edits is converted back, so switching units or saving an
// untouched profile can never drift (180 cm -> 5 ft 11 in -> 180.3 cm).
function toForm(profile, units, isMinor) {
  const base = profile ?? EMPTY_PROFILE
  // Under 18 the app sets no weight-loss targets, so that goal is not offered.
  const goal = isMinor && base.goal === 'cut' ? 'maintain' : base.goal
  return { ...base, goal, ...displayFields(base.height_cm, base.weight_kg, units) }
}

function withMetric(form, editedKey, units) {
  if (editedKey === 'weight') {
    return { ...form, weight_kg: form.weight === '' ? '' : toStoredKg(Number(form.weight), units) }
  }
  if (editedKey === 'height') {
    return { ...form, height_cm: form.height === '' ? '' : round(Number(form.height), 1) }
  }
  if (editedKey === 'feet' || editedKey === 'inches') {
    // No feet means no height yet: inches alone (or a leftover 0) is not a height.
    const totalIn = Number(form.feet) * 12 + Number(form.inches || 0)
    return { ...form, height_cm: form.feet === '' ? '' : round(totalIn * CM_PER_IN, 1) }
  }
  return form
}

function toProfile(form, age) {
  return {
    sex: form.sex,
    // From the account's date of birth; the server uses its own copy regardless.
    age,
    height_cm: Number(form.height_cm),
    weight_kg: Number(form.weight_kg),
    activity: form.activity,
    goal: form.goal,
    pace: form.pace,
  }
}

export default function ProfileForm({ profile, me, units, setUnits, onSaved }) {
  const [form, setForm] = useState(() => toForm(profile, units, me.is_minor))
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const set = (key) => (e) => {
    setForm(withMetric({ ...form, [key]: e.target.value }, key, units))
    setPreview(null)
  }

  const switchUnits = (next) => {
    if (next === units) return
    setUnits(next)
    setForm({ ...form, ...displayFields(form.height_cm, form.weight_kg, next) })
  }

  async function run(action) {
    setError('')
    const body = toProfile(form, me.age)
    // Feet and inches cannot carry a min/max of their own, so the combined height is checked here.
    if (body.height_cm < HEIGHT_LIMITS_CM.min || body.height_cm > HEIGHT_LIMITS_CM.max) {
      setError(units === 'imperial'
        ? 'Height must be between 3 ft 4 in and 8 ft 2 in.'
        : `Height must be between ${HEIGHT_LIMITS_CM.min} and ${HEIGHT_LIMITS_CM.max} cm.`)
      return
    }
    setBusy(true)
    try {
      if (action === 'preview') setPreview(await api.calculate(body))
      else onSaved(await api.saveProfile(body))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card">
      <h2>{profile ? 'Edit profile' : "Let's estimate your targets"}</h2>
      <form className="profile-form" onSubmit={(e) => { e.preventDefault(); run('preview') }}>
        <fieldset className="toggle">
          <legend>Units</legend>
          {['imperial', 'metric'].map((u) => (
            <button type="button" key={u} aria-pressed={units === u} onClick={() => switchUnits(u)}>
              {u === 'imperial' ? 'lb / ft' : 'kg / cm'}
            </button>
          ))}
        </fieldset>

        <label>Sex (used to estimate calories)
          <select value={form.sex} onChange={set('sex')}>
            <option value="male">Male</option>
            <option value="female">Female</option>
          </select>
        </label>

        {units === 'imperial' ? (
          <div className="row">
            <label>Height (ft)
              <input type="number" min="3" max="8" required value={form.feet} onChange={set('feet')} />
            </label>
            <label>(in)
              <input type="number" min="0" max="11" value={form.inches} onChange={set('inches')} />
            </label>
          </div>
        ) : (
          <label>Height (cm)
            <input type="number" step="0.1" min="100" max="250" required value={form.height} onChange={set('height')} />
          </label>
        )}
        <label>Weight ({units === 'imperial' ? 'lb' : 'kg'})
          <input type="number" step="0.1" {...weightLimits(units)} required value={form.weight} onChange={set('weight')} />
        </label>

        <label>Activity
          <select value={form.activity} onChange={set('activity')}>
            {ACTIVITY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>

        <fieldset className="toggle">
          <legend>Goal</legend>
          {GOALS.filter(([v]) => !(me.is_minor && v === 'cut')).map(([v, l]) => (
            <button type="button" key={v} aria-pressed={form.goal === v} onClick={() => set('goal')({ target: { value: v } })}>
              {l}
            </button>
          ))}
        </fieldset>
        {form.goal !== 'maintain' && !me.is_minor && (
          <label>Pace
            <select value={form.pace} onChange={set('pace')}>
              {PACES.map(([value, name]) => (
                <option key={value} value={value}>{paceLabel(name, PACE_PCT_PER_WEEK[form.goal][value], form.weight, units)}</option>
              ))}
            </select>
          </label>
        )}

        {me.is_minor && (
          <p className="muted small minor-note">
            Because you are under 18, the app does not set weight-loss targets and keeps any gain gentle: you are
            still growing. If you are worried about your weight, talk to a parent or a doctor.
          </p>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions">
          <button type="submit" disabled={busy}>Calculate</button>
          {preview && (
            <button type="button" className="primary" disabled={busy} onClick={() => run('save')}>
              Save &amp; start tracking
            </button>
          )}
        </div>
      </form>
      {preview && <Targets targets={preview} units={units} />}
    </div>
  )
}
