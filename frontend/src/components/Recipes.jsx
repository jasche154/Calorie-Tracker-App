import { useEffect, useRef, useState } from 'react'
import { api, labelOf } from '../api'
import RecipeCard from './RecipeCard'
import RecipeSettings from './RecipeSettings'

const NO_SETTINGS = { diet: [], exclude_ingredients: [], styles: [] }
const MAX_QUERY_LENGTH = 100 // same limit as backend/routers/recipes.py
// Being over a target is shown as nothing left, never as a negative number.
const left = (value) => Math.max(0, Math.round(value))

function Filters({ options, settings, mealType, onMealType, onSettings }) {
  const toggleStyle = (style) => onSettings({
    ...settings,
    styles: settings.styles.includes(style) ? settings.styles.filter((s) => s !== style) : [...settings.styles, style],
  })
  return (
    <div className="recipe-filters">
      <fieldset className="toggle">
        <legend>Meal</legend>
        {['', ...options.meal_types].map((meal) => (
          <button key={meal} type="button" aria-pressed={mealType === meal} onClick={() => onMealType(meal)}>
            {meal ? labelOf(meal) : 'Any'}
          </button>
        ))}
      </fieldset>
      <fieldset className="toggle">
        <legend>Styles you like (remembered)</legend>
        {options.styles.map((style) => (
          <button key={style} type="button" aria-pressed={settings.styles.includes(style)} onClick={() => toggleStyle(style)}>
            {labelOf(style)}
          </button>
        ))}
      </fieldset>
      <RecipeSettings options={options} settings={settings} onChange={onSettings} />
    </div>
  )
}

function Browse({ search, onSearch, cardProps }) {
  const [query, setQuery] = useState('')
  return (
    <section className="card" aria-labelledby="browse-heading">
      <h2 id="browse-heading">Browse all recipes</h2>
      <form className="search" role="search" onSubmit={(e) => { e.preventDefault(); onSearch(query.trim()) }}>
        <input
          type="search" placeholder="Name, style or ingredient, e.g. chicken" value={query} maxLength={MAX_QUERY_LENGTH}
          onChange={(e) => setQuery(e.target.value)} aria-label="Search recipes"
        />
        <button type="submit" aria-disabled={search.isLoading}>{query.trim() ? 'Search' : 'Show all'}</button>
      </form>
      <p className="hint">Your diet settings apply here too.</p>
      {search.error && <p className="error" role="alert">Recipes could not be searched: {search.error}</p>}
      {search.results?.length === 0 && (
        <p className="muted">No recipes match that. Try one simple word, like “chicken” or “soup”.</p>
      )}
      {search.results?.length > 0 && (
        <ul className="recipe-list" aria-labelledby="browse-heading">
          {search.results.map((recipe) => <RecipeCard key={recipe.id} recipe={recipe} {...cardProps} />)}
        </ul>
      )}
    </section>
  )
}

/** Meal ideas that fit what is left of today's targets, and the whole recipe library to browse. */
export default function Recipes({ today, onLogged }) {
  const [options, setOptions] = useState(null)
  const [settings, setSettings] = useState(NO_SETTINGS)
  const [setupError, setSetupError] = useState('')
  const [mealType, setMealType] = useState('')
  const [ideas, setIdeas] = useState({ state: 'loading' }) // loading | ready | error
  const [reloadKey, setReloadKey] = useState(0) // bump to ask for ideas again
  const [notice, setNotice] = useState('')
  const [search, setSearch] = useState({}) // { query, results } once searched; isLoading; error
  const ideasHeading = useRef(null)
  const latestSearch = useRef(0)
  const latestSave = useRef(0)
  // What the server is known to hold: put back at once when a save fails.
  const confirmedSettings = useRef(null)

  useEffect(() => {
    let isCurrent = true
    Promise.all([api.recipeOptions(), api.recipePreferences()])
      .then(([loaded, preferences]) => {
        if (!isCurrent) return
        setOptions(loaded)
        setSettings(preferences.settings)
        confirmedSettings.current = preferences.settings
      })
      // Ideas still work without the filters.
      .catch((err) => { if (isCurrent) setSetupError(`The filters could not be loaded: ${err.message}`) })
    return () => { isCurrent = false }
  }, [])

  useEffect(() => {
    // Changing a filter twice quickly: only the answer to the latest choice is shown.
    let isCurrent = true
    api.recipeSuggestions(today, mealType)
      .then((data) => { if (isCurrent) setIdeas({ state: 'ready', ...data }) })
      .catch((err) => { if (isCurrent) setIdeas({ state: 'error', text: err.message }) })
    return () => { isCurrent = false }
  }, [today, mealType, reloadKey])

  const reloadIdeas = () => { setNotice(''); setReloadKey((key) => key + 1) }

  async function runSearch(query) {
    const request = ++latestSearch.current
    setSearch((current) => ({ ...current, isLoading: true, error: '' }))
    try {
      const { results } = await api.searchRecipes(query)
      // Only the newest search may answer: an older one arriving late must not replace it.
      if (request === latestSearch.current) setSearch({ query, results })
    } catch (err) {
      if (request === latestSearch.current) setSearch({ error: err.message })
    }
  }

  async function saveSettings(next) {
    const request = ++latestSave.current
    setSettings(next) // shown at once
    setSetupError('')
    try {
      const saved = (await api.saveRecipeSettings(next)).settings
      // Two quick changes: the answer to the first must not undo the second on screen.
      confirmedSettings.current = saved
      if (request !== latestSave.current) return
      setSettings(saved)
      reloadIdeas()
      if (search.results) runSearch(search.query)
    } catch (err) {
      if (request !== latestSave.current) return
      if (confirmedSettings.current) setSettings(confirmedSettings.current)
      // An earlier save may have gone through unseen: ask what the server holds, if it answers.
      api.recipePreferences()
        .then((current) => {
          confirmedSettings.current = current.settings
          if (request !== latestSave.current) return
          setSettings(current.settings)
          reloadIdeas()
          if (search.results) runSearch(search.query)
        })
        .catch(() => {})
      setSetupError(`Your choice could not be saved: ${err.message}`)
    }
  }

  function handleRated(recipe, rating, isIdea) {
    const withRating = (item) => (item.id === recipe.id ? { ...item, rating } : item)
    setIdeas((current) => (current.state !== 'ready' ? current : {
      ...current,
      suggestions: rating === 'down'
        ? current.suggestions.filter((item) => item.id !== recipe.id)
        : current.suggestions.map(withRating),
    }))
    setSearch((current) => (current.results ? { ...current, results: current.results.map(withRating) } : current))
    setNotice(rating === 'down' ? `${recipe.name} won't be suggested again. Search still finds it if you change your mind.` : '')
    // Its card, and the button that had focus, are gone: move focus to the list's heading, not nowhere.
    if (rating === 'down' && isIdea) ideasHeading.current?.focus()
  }

  function handleAte(entry) {
    // The cards stay where they are; only what is left changes.
    setIdeas((current) => (current.state !== 'ready' ? current : {
      ...current,
      remaining: Object.fromEntries(Object.entries(current.remaining).map(([macro, amount]) => [macro, amount - entry[macro]])),
    }))
    onLogged()
  }

  const cardProps = { date: today, onAte: handleAte }
  return (
    <div className="recipes">
      <section className="card" aria-labelledby="ideas-heading">
        <h2 id="ideas-heading" tabIndex={-1} ref={ideasHeading}>Ideas for what you have left today</h2>
        {ideas.remaining && (
          <p data-testid="remaining">
            <strong>{left(ideas.remaining.calories)} kcal</strong> and <strong>{left(ideas.remaining.protein)} g protein</strong> left today.
          </p>
        )}
        {options && (
          <Filters options={options} settings={settings} mealType={mealType} onMealType={setMealType} onSettings={saveSettings} />
        )}
        {setupError && <p className="error" role="alert">{setupError}</p>}
        {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
        <p className="confirmation" role="status">{notice}</p>
        {ideas.state === 'loading' && <p className="muted">Finding ideas…</p>}
        {ideas.state === 'error' && <p className="error" role="alert">Recipe ideas could not be loaded: {ideas.text}</p>}
        {ideas.state === 'ready' && ideas.message && <p className="empty">{ideas.message}</p>}
        {ideas.state === 'ready' && !ideas.message && ideas.suggestions.length === 0 && (
          <p className="muted">No more ideas on this list. Refresh for others.</p>
        )}
        {ideas.state === 'ready' && ideas.suggestions.length > 0 && (
          <ul className="recipe-list" aria-labelledby="ideas-heading">
            {ideas.suggestions.map((recipe) => (
              <RecipeCard key={recipe.id} recipe={recipe} {...cardProps} onRated={(r, rating) => handleRated(r, rating, true)} />
            ))}
          </ul>
        )}
        {ideas.state !== 'loading' && (
          <button type="button" className="ghost" onClick={reloadIdeas}>{ideas.state === 'error' ? 'Try again' : 'Refresh ideas'}</button>
        )}
      </section>
      <Browse search={search} onSearch={runSearch} cardProps={{ ...cardProps, onRated: handleRated }} />
      <p className="muted small">
        Recipe nutrition is worked out from ingredient weights with values from{' '}
        <a href="https://fdc.nal.usda.gov" target="_blank" rel="noopener noreferrer">USDA FoodData Central</a> (U.S. Department
        of Agriculture, Agricultural Research Service). Ideas are general guidance, not medical advice.
      </p>
    </div>
  )
}
