import { useState } from 'react'
import { MAX_LOG_GRAMS } from '../api'

const DEFAULT_GRAMS = 100
const SERVING_STEP = 0.5
const roundGrams = (grams) => Math.round(grams * 10) / 10

/** One food with an amount field and an add button. The amount is always sent on as grams. */
export default function FoodRow({ food, dayName, onAdd, initialGrams = DEFAULT_GRAMS, addLabel = 'Add' }) {
  const [amount, setAmount] = useState(initialGrams)
  const [unit, setUnit] = useState('g') // g | serving
  const [status, setStatus] = useState({ state: 'idle' }) // idle | adding | added | error

  const isAdding = status.state === 'adding'
  const hasServing = food.serving_g > 0
  const inServings = unit === 'serving'
  const grams = inServings ? roundGrams(Number(amount) * food.serving_g) : Number(amount)
  const amountLimits = inServings
    ? { min: SERVING_STEP, step: SERVING_STEP, max: Math.floor(MAX_LOG_GRAMS / food.serving_g / SERVING_STEP) * SERVING_STEP }
    : { min: 1, step: 'any', max: MAX_LOG_GRAMS }

  // Clear an old note, but never an in-flight add: that would re-open the double-add path.
  const clearNote = () => setStatus((current) => (current.state === 'adding' ? current : { state: 'idle' }))

  function handleUnit(next) {
    // One serving is the natural start; going back to grams keeps the amount that was chosen.
    // An empty or half-typed amount has no gram value to carry over.
    setAmount(next === 'serving' ? 1 : Number.isFinite(grams) && grams > 0 ? grams : DEFAULT_GRAMS)
    setUnit(next)
    clearNote()
  }

  async function handleSubmit(e) {
    e.preventDefault()
    if (isAdding) return
    setStatus({ state: 'adding' })
    try {
      await onAdd(food, grams)
      setStatus({ state: 'added', text: `✓ Added ${grams} g to ${dayName}` })
    } catch (err) {
      setStatus({ state: 'error', text: err.message })
    }
  }

  return (
    <li className="food-row">
      <div className="food-row__info">
        <strong>{food.name}</strong>
        {food.brand && <span className="muted"> · {food.brand}</span>}
        <div className="macros">
          {Math.round(food.calories)} kcal · Protein {+food.protein.toFixed(1)} g · Carbs {+food.carbs.toFixed(1)} g · Fat {+food.fat.toFixed(1)} g
          <span className="muted"> per 100 g</span>
        </div>
        {hasServing && (
          <div className="macros muted">
            Serving: {food.serving_label || `${food.serving_g} g`}{inServings && ` · adding ${grams} g`}
          </div>
        )}
        {/* Feedback sits in the row: on a phone the log it changes is off-screen. */}
        {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
        <div className="food-row__status" role="status">{status.state === 'added' ? status.text : ''}</div>
        {status.state === 'error' && <div className="food-row__status error" role="alert">{status.text}</div>}
      </div>
      <form className="food-row__add" onSubmit={handleSubmit}>
        <input
          type="number" {...amountLimits} required value={amount}
          aria-label={`${inServings ? 'Servings' : 'Grams'} of ${food.name}`}
          onChange={(e) => { setAmount(e.target.value); clearNote() }}
        />
        {hasServing ? (
          <select aria-label={`Unit for ${food.name}`} value={unit} onChange={(e) => handleUnit(e.target.value)}>
            <option value="g">g</option>
            <option value="serving">servings</option>
          </select>
        ) : <span>g</span>}
        {/* aria-disabled, not disabled: a disabled button drops keyboard focus mid-request. */}
        <button type="submit" aria-disabled={isAdding}>{isAdding ? 'Adding…' : addLabel}</button>
      </form>
    </li>
  )
}
