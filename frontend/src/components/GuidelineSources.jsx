import { useEffect, useId, useRef, useState } from 'react'
import { api } from '../api'
import PaperList from './PaperList'

const WHO = {
  adults: 'Based on research in adults.',
  minors: 'A rule for people under 18.',
  all: 'Applies to everyone.',
}

// The API gives shares as fractions ("0.005 fraction_of_bodyweight/week"); people read "0.5% of bodyweight per week".
const FRACTION = 'fraction_of_'
const amount = (value, unit) => (unit.startsWith(FRACTION) ? `${Number((value * 100).toFixed(2))}%` : value.toLocaleString())
const unitWords = (unit) =>
  (unit.startsWith(FRACTION) ? `of ${unit.slice(FRACTION.length)}` : unit).replaceAll('_', ' ').replaceAll('/', ' per ')

function Guideline({ guideline }) {
  const { value, unit, safe_min: min, safe_max: max, sources } = guideline
  const isStudied = guideline.evidence === 'cited'
  return (
    <article className="guideline">
      <h4>{amount(value, unit)} {unitWords(unit)}</h4>
      <p>{guideline.summary}</p>
      <p className="small">
        <span className="pill">{isStudied ? 'Based on published research' : 'Rule of thumb'}</span>{' '}
        {isStudied ? WHO[guideline.applies_to] : 'A common convention. No single study sets this number.'}
      </p>
      <p className="muted small">
        {min === max
          ? 'This number is fixed. The app never changes it.'
          : `Allowed range: ${amount(min, unit)} to ${amount(max, unit)} ${unitWords(unit)}. The app never goes outside it, whatever new papers say.`}
      </p>
      {sources.length > 0 && <PaperList papers={sources} />}
    </article>
  )
}

/** Where a target's numbers come from: each guideline behind it, with its summary, range and sources. */
export default function GuidelineSources({ label, guidelineKeys, onClose }) {
  const headingId = useId()
  const headingRef = useRef(null)
  const [answer, setAnswer] = useState(null) // { wanted, guidelines: the ones that loaded, failures }
  const wanted = guidelineKeys.join(',')
  // An answer belongs to the keys it was asked for. When the keys change (new targets, same number)
  // the old guidelines and any alert go at once, not when the new answer arrives.
  const { guidelines, failures } = answer?.wanted === wanted ? answer : { guidelines: null, failures: [] }

  // Opened by a button further up the page: move there, so keyboard and screen reader users land on it.
  useEffect(() => { headingRef.current?.focus() }, [])

  useEffect(() => {
    let isCurrent = true
    // allSettled: one guideline that fails to load must not hide the others behind the same number.
    Promise.allSettled(wanted.split(',').map((key) => api.getGuideline(key))).then((results) => {
      if (!isCurrent) return
      setAnswer({
        wanted,
        guidelines: results.filter((r) => r.status === 'fulfilled').map((r) => r.value),
        failures: results.filter((r) => r.status === 'rejected').map((r) => r.reason.message),
      })
    })
    return () => { isCurrent = false }
  }, [wanted])

  return (
    <section className="card sources" aria-labelledby={headingId}>
      <div className="card__head">
        <h3 id={headingId} ref={headingRef} tabIndex={-1}>Sources for {label}</h3>
        <button type="button" className="ghost" onClick={onClose}>Close</button>
      </div>
      {!guidelines && <p className="muted" role="status">Loading sources…</p>}
      {failures.length > 0 && (
        <p className="error" role="alert">
          {guidelines.length === 0
            ? `The sources could not be loaded: ${failures[0]}`
            : `${failures.length === 1 ? 'One source' : `${failures.length} sources`} behind this number could not be loaded. The rest are shown below.`}
        </p>
      )}
      {guidelines?.map((guideline) => <Guideline key={guideline.key} guideline={guideline} />)}
      <p className="muted small">
        These are the papers the number was taken from, so you can read them yourself. The app checks what kind of
        paper each one is. It does not judge whether a paper is right, and none of this is medical advice.
      </p>
      <p className="muted small">Citations from PubMed, U.S. National Library of Medicine, which does not endorse this app.</p>
    </section>
  )
}
