import { useEffect, useRef, useState } from 'react'
import { api, formatDay, toDisplayWeight } from '../api'
import GuidelineSources from './GuidelineSources'

function WeightLine({ changeKg, units }) {
  const amount = toDisplayWeight(Math.abs(changeKg), units)
  if (amount === 0) return <li>Weight trend <strong>steady</strong> against the week before.</li>
  const direction = changeKg < 0 ? 'down' : 'up'
  return <li>Weight trend <strong>{direction} {amount} {units === 'imperial' ? 'lb' : 'kg'}</strong> from the week before.</li>
}

function Facts({ summary, units }) {
  const { calories, protein, workouts } = summary
  return (
    <ul className="week__facts">
      <li>Food logged on <strong>{summary.days_logged} of {summary.days}</strong> days.</li>
      {summary.days_logged > 0 && (
        <>
          <li>Calories averaged <strong>{calories.average.toLocaleString()}</strong> on those days (target {calories.target.toLocaleString()}).</li>
          <li>Protein averaged <strong>{protein.average} g</strong> (target {protein.target} g).</li>
        </>
      )}
      {summary.weight_change_kg != null && <WeightLine changeKg={summary.weight_change_kg} units={units} />}
      {workouts && <li><strong>{workouts.done} of {workouts.planned}</strong> planned workouts done.</li>}
    </ul>
  )
}

/**
 * The weekly check-in: the last 7 days in a few plain numbers and at most one thing to try.
 * Worked out by the server from the person's own logs, with no AI. It only ever informs:
 * if it cannot be loaded, the rest of the page is unaffected.
 */
export default function ThisWeek({ units, refreshKey }) {
  const [week, setWeek] = useState(null)
  const [error, setError] = useState('')
  const [isShowingSources, setIsShowingSources] = useState(false)
  const sourcesButton = useRef(null)

  useEffect(() => {
    let isCurrent = true
    api.getCheckin()
      .then((loaded) => { if (isCurrent) { setWeek(loaded); setError('') } })
      .catch((err) => { if (isCurrent && err.status !== 401) setError(err.message) })
    return () => { isCurrent = false }
  }, [refreshKey])

  const closeSources = () => {
    setIsShowingSources(false)
    sourcesButton.current?.focus() // back to the link that opened them, not the top of the page
  }

  if (!week) {
    return error
      ? <p className="muted small" role="status">This week's summary could not be loaded: {error}</p>
      : <p className="muted">Loading this week…</p>
  }

  const { summary, suggestion, estimate } = week
  const hasNothingYet = summary.days_logged === 0 && summary.weight_change_kg == null && !summary.workouts?.done
  const hasSources = suggestion.guidelines.length > 0

  return (
    <>
      <section className="card week" aria-labelledby="week-heading">
        <h2 id="week-heading">This week</h2>
        <p className="muted small">The last 7 days, {formatDay(week.start)} to {formatDay(week.end)}.</p>
        {/* A failed refresh keeps what was already shown. */}
        {error && <p className="muted small" role="status">This could not be refreshed: {error}</p>}
        {hasNothingYet
          ? <p className="muted">Nothing to sum up yet. Once a few days are logged, your week shows here in a few numbers.</p>
          : <Facts summary={summary} units={units} />}
        {suggestion.kind !== 'nothing_yet' && (
          <div className="week__suggestion">
            <p className="week__label">{suggestion.kind === 'keep_going' ? 'Nothing to change' : 'One thing to try'}</p>
            <p className="week__text">{suggestion.text}</p>
            <p>{suggestion.reason}</p>
            {hasSources && (
              <button
                type="button" className="link small" ref={sourcesButton} aria-label="Sources for this suggestion"
                aria-expanded={isShowingSources} onClick={() => setIsShowingSources(true)}
              >Sources</button>
            )}
          </div>
        )}
        {estimate && (
          <div className="week__estimate">
            <h3>What your own data suggests</h3>
            <p>
              Maintenance of roughly <strong>{estimate.low_kcal.toLocaleString()} to {estimate.high_kcal.toLocaleString()} kcal</strong> a day.
            </p>
            <p className="muted small">{estimate.note}</p>
          </div>
        )}
      </section>
      {isShowingSources && hasSources && (
        <GuidelineSources label="this suggestion" guidelineKeys={suggestion.guidelines} onClose={closeSources} />
      )}
    </>
  )
}
