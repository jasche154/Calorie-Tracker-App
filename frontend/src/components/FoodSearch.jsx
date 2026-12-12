import { useState } from 'react'
import { api } from '../api'

const SOURCE_LABEL = {
  cache: 'Saved results from an earlier search',
  api: 'Fresh results, saved for next time',
  local: "Can't reach the food database right now. Showing foods already saved on this device",
}

function ResultRow({ food, onAdd }) {
  const [grams, setGrams] = useState(100)
  const [status, setStatus] = useState({ state: 'idle' }) // idle | adding | added | error

  const isAdding = status.state === 'adding'

  async function handleSubmit(e) {
    e.preventDefault()
    if (isAdding) return
    setStatus({ state: 'adding' })
    try {
      await onAdd(food, Number(grams))
      setStatus({ state: 'added', text: `✓ Added ${Number(grams)} g to today's log` })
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
        {/* Feedback sits in the row: on a phone the log it changes is off-screen. */}
        {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
        <div className="food-row__status" role="status">{status.state === 'added' ? status.text : ''}</div>
        {status.state === 'error' && <div className="food-row__status error" role="alert">{status.text}</div>}
      </div>
      <form className="food-row__add" onSubmit={handleSubmit}>
        <input
          type="number" min="1" max="5000" step="any" required value={grams} aria-label={`Grams of ${food.name}`}
          onChange={(e) => {
            setGrams(e.target.value)
            // Clear an old note, but never an in-flight add: that would re-open the double-add path.
            setStatus((current) => (current.state === 'adding' ? current : { state: 'idle' }))
          }}
        />
        <span>g</span>
        {/* aria-disabled, not disabled: a disabled button drops keyboard focus mid-request. */}
        <button type="submit" aria-disabled={isAdding}>{isAdding ? 'Adding…' : 'Add'}</button>
      </form>
    </li>
  )
}

const EMPTY_CUSTOM = { name: '', calories: '', protein: '', carbs: '', fat: '' }
// [field, label, highest value the API accepts per 100 g]
const CUSTOM_FIELDS = [
  ['calories', 'Calories (kcal)', 900],
  ['protein', 'Protein (g)', 100],
  ['carbs', 'Carbs (g)', 100],
  ['fat', 'Fat (g)', 100],
]

export default function FoodSearch({ date, onLogged }) {
  const [query, setQuery] = useState('')
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [custom, setCustom] = useState(null)

  async function handleSearch(e) {
    e.preventDefault()
    if (query.trim().length < 2) return
    setError('')
    setIsLoading(true)
    try {
      setResult(await api.searchFoods(query))
    } catch (err) {
      setError(err.message)
      setResult(null)
    } finally {
      setIsLoading(false)
    }
  }

  async function handleAdd(food, grams) {
    await api.addLog({ date, food_id: food.id, grams })
    onLogged()
  }

  async function handleCustom(e) {
    e.preventDefault()
    try {
      const food = await api.createFood({
        name: custom.name,
        calories: Number(custom.calories),
        protein: Number(custom.protein || 0),
        carbs: Number(custom.carbs || 0),
        fat: Number(custom.fat || 0),
      })
      setResult({ query: food.name, source: 'cache', results: [food], isCustom: true })
      setCustom(null)
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <section className="card" aria-labelledby="search-heading">
      <h2 id="search-heading">Add food</h2>
      <form className="search" onSubmit={handleSearch}>
        <input
          type="search" placeholder="Search foods, e.g. greek yogurt" value={query} required minLength={2}
          onChange={(e) => setQuery(e.target.value)} aria-label="Search foods"
        />
        <button type="submit" disabled={isLoading}>{isLoading ? 'Searching…' : 'Search'}</button>
      </form>

      {error && <p className="error" role="alert">{error}</p>}
      {result && !result.isCustom && (
        <p className={`source source--${result.source}`} data-testid="search-source">
          {SOURCE_LABEL[result.source]}
        </p>
      )}
      {result && result.results.length === 0 && <p className="muted">No foods found. Try a simpler term or add it yourself.</p>}
      {result && (
        <ul className="food-list">
          {/* Keyed by query too, so an "Added" note does not carry over to the next search. */}
          {result.results.map((f) => <ResultRow key={`${result.query}:${f.id}`} food={f} onAdd={handleAdd} />)}
        </ul>
      )}

      {custom ? (
        <form className="custom-food" onSubmit={handleCustom}>
          <label>Food name
            <input required maxLength={200} value={custom.name} onChange={(e) => setCustom({ ...custom, name: e.target.value })} />
          </label>
          {CUSTOM_FIELDS.map(([k, label, max]) => (
            <label key={k}>{label}
              <input
                type="number" min="0" max={max} step="0.1" required={k === 'calories'} value={custom[k]}
                onChange={(e) => setCustom({ ...custom, [k]: e.target.value })}
              />
            </label>
          ))}
          <p className="muted small custom-food__note">Enter the values for 100 g of the food (see the nutrition label).</p>
          <button type="submit">Save food</button>
          <button type="button" className="ghost" onClick={() => setCustom(null)}>Cancel</button>
        </form>
      ) : (
        <button type="button" className="ghost" onClick={() => setCustom(EMPTY_CUSTOM)}>+ Create custom food</button>
      )}
      <p className="muted small">📷 Photo logging (computer vision) is planned as an experimental feature.</p>
    </section>
  )
}
