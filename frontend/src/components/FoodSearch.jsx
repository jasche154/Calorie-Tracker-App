import { useEffect, useState } from 'react'
import { api, formatDay } from '../api'
import BarcodeLookup from './BarcodeLookup'
import FoodRow from './FoodRow'
import PhotoReader from './PhotoReader'

const SOURCE_LABEL = {
  cache: 'Saved results from an earlier search',
  api: 'Fresh results, saved for next time',
  local: "Can't reach the food database right now. Showing foods already saved on this device",
}

const EMPTY_CUSTOM = { name: '', brand: '', calories: '', protein: '', carbs: '', fat: '', fiber: '', serving_g: '', serving_label: '' }
const MAX_SERVING_G = 2000 // same limit as backend/schemas.py
const SERVING_LABEL_LENGTH = 100
// [field, label, highest value the API accepts per 100 g]
const CUSTOM_FIELDS = [
  ['calories', 'Calories (kcal)', 900],
  ['protein', 'Protein (g)', 100],
  ['carbs', 'Carbs (g)', 100],
  ['fat', 'Fat (g)', 100],
  ['fiber', 'Fiber (g)', 100],
]

export default function FoodSearch({ date, today, onLogged, canReadPhotos = false, onAiUnavailable }) {
  const [query, setQuery] = useState('')
  const [recent, setRecent] = useState({ foods: [], hasFailed: false })
  const [recentVersion, setRecentVersion] = useState(0) // bump to reload the list
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [custom, setCustom] = useState(null)
  const dayName = date === today ? "today's log" : formatDay(date, today)

  useEffect(() => {
    let isCurrent = true
    api.recentFoods()
      .then((foods) => { if (isCurrent) setRecent({ foods, hasFailed: false }) })
      // Recent foods are a shortcut: without them, search still does the whole job.
      .catch(() => { if (isCurrent) setRecent((current) => ({ ...current, hasFailed: true })) })
    return () => { isCurrent = false }
  }, [recentVersion])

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

  // The recent list is left as it is after "add again", so rows do not move under the finger.
  async function handleAddAgain(food, grams) {
    await api.addLog({ date, food_id: food.id, grams })
    onLogged()
  }

  async function handleAdd(food, grams) {
    await handleAddAgain(food, grams)
    setRecentVersion((v) => v + 1)
  }

  // One food found directly (barcode, custom): shown like a search result, without a source note.
  const showFood = (food) => {
    setError('')
    setResult({ query: `food ${food.id}`, source: 'cache', results: [food], hideSource: true })
  }

  // A label read from a photo opens the same form as a food typed in, filled in for the person to check.
  const showDraft = (draft) => {
    const filled = Object.fromEntries(Object.entries(draft).map(([field, value]) => [field, value ?? '']))
    setError('')
    // Numbered, so a second label read while the form is open is a new form (see its key).
    setCustom((open) => ({ ...EMPTY_CUSTOM, ...filled, isFromLabel: true, draftNumber: (open?.draftNumber ?? 0) + 1 }))
  }

  async function handleCustom(e) {
    e.preventDefault()
    try {
      const food = await api.createFood({
        name: custom.name,
        brand: custom.brand.trim() || null,
        calories: Number(custom.calories),
        protein: Number(custom.protein || 0),
        carbs: Number(custom.carbs || 0),
        fat: Number(custom.fat || 0),
        fiber: Number(custom.fiber || 0),
        serving_g: custom.serving_g ? Number(custom.serving_g) : null,
        serving_label: custom.serving_label.trim() || null,
      })
      showFood(food)
      setCustom(null)
    } catch (err) {
      setError(err.message)
    }
  }

  return (
    <section className="card" aria-labelledby="search-heading">
      <h2 id="search-heading">Add food</h2>
      {recent.foods.length > 0 && (
        <>
          <h3 id="recent-foods-heading">Recent</h3>
          <ul className="food-list food-list--recent" aria-labelledby="recent-foods-heading">
            {recent.foods.map((f) => (
              <FoodRow key={`${f.id}:${f.last_grams}`} food={f} dayName={dayName} onAdd={handleAddAgain} initialGrams={f.last_grams} addLabel="Add again" />
            ))}
          </ul>
        </>
      )}
      {recent.hasFailed && <p className="muted small">Your recent foods could not be loaded. Search still works.</p>}
      <form className="search" onSubmit={handleSearch}>
        <input
          type="search" placeholder="Search foods, e.g. greek yogurt" value={query} required minLength={2}
          onChange={(e) => setQuery(e.target.value)} aria-label="Search foods"
        />
        <button type="submit" disabled={isLoading}>{isLoading ? 'Searching…' : 'Search'}</button>
      </form>
      <BarcodeLookup onFound={showFood} />
      {canReadPhotos && <PhotoReader dayName={dayName} onAdd={handleAdd} onDraft={showDraft} onUnavailable={onAiUnavailable} />}

      {error && <p className="error" role="alert">{error}</p>}
      {result && !result.hideSource && (
        <p className={`source source--${result.source}`} data-testid="search-source">
          {SOURCE_LABEL[result.source]}
        </p>
      )}
      {result && result.results.length === 0 && <p className="muted">No foods found. Try a simpler term or add it yourself.</p>}
      {result && (
        <ul className="food-list">
          {/* Keyed by query too, so an "Added" note does not carry over to the next search. */}
          {result.results.map((f) => <FoodRow key={`${result.query}:${f.id}`} food={f} dayName={dayName} onAdd={handleAdd} />)}
        </ul>
      )}

      {custom ? (
        // Keyed, so a draft that arrives while the form is open starts a fresh form and takes the focus.
        <form className="custom-food" key={custom.isFromLabel ? `label-${custom.draftNumber}` : 'typed'} onSubmit={handleCustom}>
          {custom.isFromLabel && (
            <p className="custom-food__note" id="label-draft-note">
              <strong>Check these against the label.</strong> AI-generated, check before you log.
            </p>
          )}
          <label>Food name
            <input
              required maxLength={200} value={custom.name} autoFocus={custom.isFromLabel}
              // Read out with the field the focus lands on, so the reminder is heard as well as seen.
              aria-describedby={custom.isFromLabel ? 'label-draft-note' : undefined}
              onChange={(e) => setCustom({ ...custom, name: e.target.value })}
            />
          </label>
          <label>Brand, optional
            <input maxLength={200} value={custom.brand} onChange={(e) => setCustom({ ...custom, brand: e.target.value })} />
          </label>
          {CUSTOM_FIELDS.map(([k, label, max]) => (
            <label key={k}>{label}
              <input
                type="number" min="0" max={max} step="0.1" required={k === 'calories'} value={custom[k]}
                onChange={(e) => setCustom({ ...custom, [k]: e.target.value })}
              />
            </label>
          ))}
          <label>Serving size (g), optional
            <input
              type="number" min="0.1" max={MAX_SERVING_G} step="any" value={custom.serving_g}
              onChange={(e) => setCustom({ ...custom, serving_g: e.target.value })}
            />
          </label>
          <label>Serving name, optional
            <input
              maxLength={SERVING_LABEL_LENGTH} placeholder="1 slice" value={custom.serving_label}
              onChange={(e) => setCustom({ ...custom, serving_label: e.target.value })}
            />
          </label>
          <p className="muted small custom-food__note">
            {custom.isFromLabel
              ? 'These are the values for 100 g of the food, worked out from the label.'
              : 'Enter the values for 100 g of the food (see the nutrition label).'}
          </p>
          <button type="submit">Save food</button>
          <button type="button" className="ghost" onClick={() => setCustom(null)}>Cancel</button>
        </form>
      ) : (
        <button type="button" className="ghost" onClick={() => setCustom(EMPTY_CUSTOM)}>+ Create custom food</button>
      )}
    </section>
  )
}
