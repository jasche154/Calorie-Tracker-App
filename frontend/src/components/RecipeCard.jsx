import { useId, useState } from 'react'
import { api } from '../api'

// Same limits as backend/routers/recipes.py; a heavy recipe carries its own lower max_servings.
const SERVING_LIMITS = { min: 0.25, max: 10, step: 0.25 }
const THUMBS = [['up', '👍', 'Thumbs up'], ['down', '👎', 'Thumbs down']]
const servingsText = (count) => `${count} ${count === 1 ? 'serving' : 'servings'}`

function RecipeDetail({ recipe }) {
  return (
    <>
      <p className="muted small">
        Makes {servingsText(recipe.servings)} of about {recipe.serving_g} g. Amounts are for the whole recipe.
      </p>
      <h4>Ingredients</h4>
      <ul>
        {recipe.ingredients.map((line, i) => (
          // A recipe can list the same ingredient twice (some in the pan, some to finish).
          <li key={`${line.ingredient_id}:${i}`}>
            {line.grams} g {line.name}{line.note && <span className="muted"> ({line.note})</span>}
          </li>
        ))}
      </ul>
      <h4>Steps</h4>
      <ol>{recipe.steps.map((step) => <li key={step}>{step}</li>)}</ol>
      {recipe.tips && <p><strong>Tip:</strong> {recipe.tips}</p>}
    </>
  )
}

/** One recipe: what a serving holds, thumbs up / down, "I ate this", and the full recipe on request. */
export default function RecipeCard({ recipe, date, onRated, onAte }) {
  const [servings, setServings] = useState(1)
  const [status, setStatus] = useState({ state: 'idle' }) // idle | adding | added | error
  const [detail, setDetail] = useState({ isOpen: false, recipe: null, error: '' })
  const detailId = useId()
  const { name, per_serving: macros } = recipe
  const isAdding = status.state === 'adding'

  async function handleRate(rating) {
    // Pressing the thumb that is already down (or up) takes it back.
    const next = recipe.rating === rating ? null : rating
    try {
      await api.rateRecipe(recipe.id, next)
      onRated(recipe, next)
    } catch (err) {
      setStatus({ state: 'error', text: `Could not save that: ${err.message}` })
    }
  }

  async function handleAte(e) {
    e.preventDefault()
    if (isAdding) return
    setStatus({ state: 'adding' })
    try {
      const entry = await api.logRecipe(recipe.id, { date, servings: Number(servings) })
      setStatus({ state: 'added', text: `✓ Added ${servingsText(Number(servings))} to today's log` })
      onAte(entry)
    } catch (err) {
      setStatus({ state: 'error', text: err.message })
    }
  }

  async function handleToggle() {
    const isOpen = !detail.isOpen
    setDetail((current) => ({ ...current, isOpen, error: '' }))
    if (!isOpen || detail.recipe) return
    try {
      const full = await api.getRecipe(recipe.id)
      setDetail((current) => ({ ...current, recipe: full }))
    } catch (err) {
      setDetail((current) => ({ ...current, error: `The recipe could not be loaded: ${err.message}` }))
    }
  }

  return (
    <li className="recipe">
      <div className="recipe__head">
        <h3>{name}</h3>
        <div className="recipe__thumbs">
          {THUMBS.map(([rating, icon, label]) => (
            <button
              key={rating} type="button" className="ghost" aria-pressed={recipe.rating === rating}
              aria-label={`${label}: ${name}`} onClick={() => handleRate(rating)}
            ><span aria-hidden="true">{icon}</span></button>
          ))}
        </div>
      </div>
      <p className="macros">
        {recipe.minutes} min · {Math.round(macros.calories)} kcal · Protein {Math.round(macros.protein)} g
        · Carbs {Math.round(macros.carbs)} g · Fat {Math.round(macros.fat)} g
        <span className="muted"> per serving</span>
      </p>
      {recipe.reason && <p className="muted small recipe__reason">{recipe.reason}.</p>}
      <div className="recipe__actions">
        <form className="food-row__add" onSubmit={handleAte}>
          <input
            type="number" {...SERVING_LIMITS} max={recipe.max_servings ?? SERVING_LIMITS.max} required value={servings} aria-label={`Servings of ${name}`}
            onChange={(e) => { setServings(e.target.value); if (!isAdding) setStatus({ state: 'idle' }) }}
          />
          <span>servings</span>
          {/* aria-disabled, not disabled: a disabled button drops keyboard focus mid-request. */}
          <button type="submit" aria-disabled={isAdding}>{isAdding ? 'Adding…' : 'I ate this'}</button>
        </form>
        <button type="button" className="ghost" aria-expanded={detail.isOpen} aria-controls={detailId} onClick={handleToggle}>
          {detail.isOpen ? 'Hide recipe' : 'Show recipe'}
        </button>
      </div>
      {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
      <div className="food-row__status" role="status">{status.state === 'added' ? status.text : ''}</div>
      {status.state === 'error' && <div className="food-row__status error" role="alert">{status.text}</div>}
      <div id={detailId} className="recipe__detail" hidden={!detail.isOpen}>
        {detail.recipe && <RecipeDetail recipe={detail.recipe} />}
        {!detail.recipe && !detail.error && detail.isOpen && <p className="muted">Loading the recipe…</p>}
        {detail.error && <p className="error" role="alert">{detail.error}</p>}
      </div>
    </li>
  )
}
