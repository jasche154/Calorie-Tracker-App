import { Fragment, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import FoodRow from './FoodRow'

const KINDS = [['label', 'Read a nutrition label'], ['food', 'Photo of a meal']]

const statusText = ({ state, items }, isBusy) => {
  if (state === 'reading') return 'Reading the photo…'
  // Closed while the server was still reading: it takes one photo at a time, so the next one has to wait.
  if (state === 'idle' && isBusy) return 'Finishing the last photo…'
  if (state === 'foods') return `Found ${items.length} ${items.length === 1 ? 'food' : 'foods'}. Check each one, then add it.`
  return ''
}

/** One food the AI named: the person picks the match from the food database and sets the amount. */
function SeenFood({ item, dayName, onAdd }) {
  const [chosenId, setChosenId] = useState(item.candidates[0]?.id)
  const chosen = item.candidates.find((food) => food.id === chosenId)
  return (
    <li className="photo__item">
      <div><strong>{item.name}</strong> <span className="muted">about {item.grams} g</span></div>
      {chosen ? (
        <>
          <label>Closest match for {item.name}
            <select value={chosenId} onChange={(e) => setChosenId(Number(e.target.value))}>
              {item.candidates.map((food) => (
                <option key={food.id} value={food.id}>{food.name}{food.brand ? ` · ${food.brand}` : ''}</option>
              ))}
            </select>
          </label>
          <ul className="food-list">
            {/* Keyed by food: another match starts again from the estimate, in grams. */}
            <FoodRow key={chosen.id} food={chosen} dayName={dayName} onAdd={onAdd} initialGrams={item.grams} />
          </ul>
        </>
      ) : (
        <p className="muted small">
          {item.lookup_failed
            ? 'The food database could not be reached just now. Search for it by name in a moment.'
            : 'No match in the food database. Search for it by name instead.'}
        </p>
      )}
    </li>
  )
}

/**
 * Have the AI read a photo of a nutrition label or of a meal. Only rendered for someone who opted in.
 * Nothing is saved or logged from here by itself: a label becomes a draft to check (onDraft), a meal
 * a list of rows the person adds one by one (onAdd).
 */
export default function PhotoReader({ dayName, onAdd, onDraft, onUnavailable }) {
  const [status, setStatus] = useState({ state: 'idle' }) // idle | reading | foods | error
  const pickers = useRef({})
  // Counts the photos sent, so an answer that arrives after Close is dropped.
  const latest = useRef(0)
  // True from sending a photo until the server has answered, also when the person closed it meanwhile.
  const [isBusy, setIsBusy] = useState(false)

  // Leaving the page counts as closing: an answer that arrives later has no form left to go to.
  useEffect(() => () => { latest.current += 1 }, [])

  function close() {
    latest.current += 1
    setStatus({ state: 'idle' })
  }

  async function read(kind, file) {
    if (!file || isBusy) return
    latest.current += 1
    const mine = latest.current
    setIsBusy(true)
    setStatus({ state: 'reading' })
    try {
      const result = await api.readPhoto(kind, file)
      if (mine !== latest.current) return
      // A label's draft opens in the custom-food form, which takes the focus: nothing is left to show here.
      if (kind === 'label') onDraft(result.draft)
      setStatus(kind === 'label' ? { state: 'idle' } : { state: 'foods', items: result.items })
    } catch (err) {
      // Opted out in another tab, or switched off by the operator: let the app find out and hide this.
      if (err.status === 403 || err.status === 404) onUnavailable?.()
      if (mine !== latest.current) return
      setStatus(err.status === 401 ? { state: 'idle' } : { state: 'error', text: err.message })
    } finally {
      setIsBusy(false)
    }
  }

  function handleChosen(kind, input) {
    const [file] = input.files
    input.value = '' // so choosing the same photo again is still a change
    read(kind, file)
  }

  return (
    <div className="photo" role="group" aria-label="Read a photo">
      <div className="actions">
        {KINDS.map(([kind, label]) => (
          <Fragment key={kind}>
            {/* aria-disabled, not disabled: a disabled button drops keyboard focus mid-request. */}
            <button type="button" aria-disabled={isBusy} onClick={() => { if (!isBusy) pickers.current[kind].click() }}>
              {label}
            </button>
            <input
              hidden type="file" accept="image/*" aria-label={`${label}: choose a photo`}
              ref={(input) => { pickers.current[kind] = input }} onChange={(e) => handleChosen(kind, e.target)}
            />
          </Fragment>
        ))}
      </div>
      {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
      <div role="status">{statusText(status, isBusy)}</div>
      {status.state === 'error' && <p className="error" role="alert">{status.text}</p>}
      {status.state === 'foods' && (
        <ul className="photo__items">
          {status.items.map((item, index) => (
            // The list never changes once shown, and the same food can be named twice.
            <SeenFood key={index} item={item} dayName={dayName} onAdd={onAdd} />
          ))}
        </ul>
      )}
      {status.state !== 'idle' && (
        <div className="actions"><button type="button" className="ghost" onClick={close}>Close photo</button></div>
      )}
      <p className="muted small">AI-generated, check before you log.</p>
    </div>
  )
}
