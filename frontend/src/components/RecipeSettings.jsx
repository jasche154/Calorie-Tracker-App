import { useState } from 'react'
import { labelOf } from '../api'

const MAX_LEFT_OUT = 50 // same limit as backend/routers/recipes.py

/** Diet choices and ingredients to leave out: set once, applied to every idea and search. */
export default function RecipeSettings({ options, settings, onChange }) {
  const [picked, setPicked] = useState('')
  const nameOf = (id) => options.ingredients.find((item) => item.id === id)?.name ?? labelOf(id)
  const chosen = [...settings.diet.map(labelOf), ...settings.exclude_ingredients.map((id) => `no ${nameOf(id)}`)]
  const isFull = settings.exclude_ingredients.length >= MAX_LEFT_OUT

  const toggleDiet = (flag) => onChange({
    ...settings,
    diet: settings.diet.includes(flag) ? settings.diet.filter((f) => f !== flag) : [...settings.diet, flag],
  })

  function handleLeaveOut(e) {
    e.preventDefault()
    if (!picked || isFull) return
    onChange({ ...settings, exclude_ingredients: [...settings.exclude_ingredients, picked] })
    setPicked('')
  }

  return (
    <details className="recipe-settings">
      <summary>Your diet settings: {chosen.length ? chosen.join(', ') : 'none set'}</summary>
      <fieldset className="recipe-settings__diet">
        <legend>Only show recipes that are</legend>
        {options.diet_flags.map((flag) => (
          <label key={flag} className="check">
            <input type="checkbox" checked={settings.diet.includes(flag)} onChange={() => toggleDiet(flag)} />
            {labelOf(flag)}
          </label>
        ))}
      </fieldset>
      <form className="search" onSubmit={handleLeaveOut}>
        <select aria-label="Ingredient to leave out" value={picked} onChange={(e) => setPicked(e.target.value)}>
          <option value="">Choose an ingredient…</option>
          {options.ingredients
            .filter((item) => !settings.exclude_ingredients.includes(item.id))
            .map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <button type="submit" aria-disabled={!picked || isFull}>Leave out</button>
      </form>
      {settings.exclude_ingredients.length > 0 && (
        <ul className="recipe-settings__left-out" aria-label="Ingredients left out">
          {settings.exclude_ingredients.map((id) => (
            <li key={id}>
              {nameOf(id)}
              <button
                type="button" className="ghost" aria-label={`Allow ${nameOf(id)} again`}
                onClick={() => onChange({ ...settings, exclude_ingredients: settings.exclude_ingredients.filter((x) => x !== id) })}
              >✕</button>
            </li>
          ))}
        </ul>
      )}
      <p className="muted small">
        Saved for next time. These are a guide for filtering, not an allergen guarantee: packaged products vary, so check labels.
      </p>
    </details>
  )
}
