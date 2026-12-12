import { downscalePhoto } from './photo'

// What the user calls each API field. The limits in the messages are metric, so say so.
const FIELD_LABELS = {
  email: 'Email', code: 'Code', birth_date: 'Date of birth',
  weight_kg: 'Weight (kg)', height_cm: 'Height (cm)', age: 'Age', grams: 'Amount (g)', date: 'Date',
  name: 'Name', calories: 'Calories', protein: 'Protein', carbs: 'Carbs', fat: 'Fat', q: 'Search',
  serving_g: 'Serving size (g)', serving_label: 'Serving name', servings: 'Servings',
  reps: 'Reps', days_per_week: 'Days per week', equipment: 'Equipment', experience: 'Experience',
  diet: 'Diet', styles: 'Styles', exclude_ingredients: 'Ingredients to leave out', meal_type: 'Meal',
  question: 'Question',
}

function describeValidationError({ loc, msg }) {
  const field = loc?.at(-1)
  const text = String(msg ?? '')
    .replace(/^Value error, /, '')
    .replace(/^Input should be/, 'should be')
    // Pydantic quotes the whole regular expression; nobody needs to read that.
    .replace(/^String should match pattern.*$/, field === 'email' ? 'enter a full address, like name@example.com' : 'is not in the expected format')
  return `${FIELD_LABELS[field] ?? field ?? 'Request'}: ${text}`
}

// Called when the server says the session is gone, so the app can show the sign-in screen.
let handleSignedOut = () => {}
export const setSignedOutHandler = (handler) => { handleSignedOut = handler }

async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
    // A photo goes as it is; everything else is JSON.
    body: options.body instanceof Blob ? options.body : options.body && JSON.stringify(options.body),
  })
  if (res.status === 204) return null
  const data = await res.json().catch(() => ({}))
  if (res.status === 401 && !path.startsWith('/auth/')) handleSignedOut()
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map(describeValidationError).join(', ')
      : data.detail
    const error = new Error(detail || `Request failed (${res.status})`)
    error.status = res.status
    throw error
  }
  return data
}

// Leaves out what is empty, so an unset filter is not sent at all.
const queryString = (params) => new URLSearchParams(Object.entries(params).filter(([, value]) => value)).toString()

export const api = {
  me: () => request('/auth/me'),
  requestCode: (email) => request('/auth/request-code', { method: 'POST', body: { email } }),
  verifyCode: (details) => request('/auth/verify', { method: 'POST', body: details }),
  signOut: () => request('/auth/logout', { method: 'POST' }),
  exportAccount: () => request('/account/export'),
  deleteAccount: () => request('/account', { method: 'DELETE' }),
  calculate: (profile) => request('/targets/calculate', { method: 'POST', body: profile }),
  getProfile: () => request('/profile'),
  saveProfile: (profile) => request('/profile', { method: 'PUT', body: profile }),
  searchFoods: (q) => request(`/foods/search?q=${encodeURIComponent(q)}`),
  createFood: (food) => request('/foods', { method: 'POST', body: food }),
  recentFoods: (limit = 10) => request(`/foods/recent?limit=${limit}`),
  findBarcode: (code) => request(`/foods/barcode/${encodeURIComponent(code)}`),
  getLog: (date) => request(`/log?date=${date}`),
  addLog: (entry) => request('/log', { method: 'POST', body: entry }),
  editLog: (id, changes) => request(`/log/${id}`, { method: 'PATCH', body: changes }),
  deleteLog: (id) => request(`/log/${id}`, { method: 'DELETE' }),
  getWeights: (limit) => request(limit ? `/weights?limit=${limit}` : '/weights'),
  addWeight: (entry) => request('/weights', { method: 'POST', body: entry }),
  deleteWeight: (id) => request(`/weights/${id}`, { method: 'DELETE' }),
  getProgress: (days) => request(`/progress?days=${days}&end=${today()}`),
  getTrainingPrefs: () => request('/training/preferences'),
  saveTrainingPrefs: (prefs) => request('/training/preferences', { method: 'PUT', body: prefs }),
  getPlan: () => request('/training/plan'),
  rebuildPlan: () => request('/training/plan/rebuild', { method: 'POST' }),
  // The exercise being replaced goes along, so a page that is out of date cannot swap the wrong one.
  swapExercise: (slotId, exerciseId) =>
    request(`/training/plan/slots/${encodeURIComponent(slotId)}/swap`, { method: 'POST', body: { exercise_id: exerciseId } }),
  getRatings: () => request('/training/ratings'),
  // rating: 'up', 'down', or null to clear it.
  rateExercise: (exerciseId, rating) =>
    request(`/training/exercises/${encodeURIComponent(exerciseId)}/rating`, { method: 'PUT', body: { rating } }),
  logWorkout: (session) => request('/training/sessions', { method: 'POST', body: session }),
  getWorkouts: (limit) => request(`/training/sessions?limit=${limit}`),
  deleteWorkout: (id) => request(`/training/sessions/${id}`, { method: 'DELETE' }),
  getConsistency: () => request(`/training/consistency?today=${today()}`),
  recipeOptions: () => request('/recipes/options'),
  recipePreferences: () => request('/recipes/preferences'),
  saveRecipeSettings: (settings) => request('/recipes/preferences', { method: 'PUT', body: settings }),
  recipeSuggestions: (date, mealType) => request(`/recipes/suggestions?${queryString({ date, meal_type: mealType })}`),
  searchRecipes: (q) => request(`/recipes?${queryString({ limit: RECIPE_SEARCH_LIMIT, q })}`),
  getRecipe: (id) => request(`/recipes/${encodeURIComponent(id)}`),
  rateRecipe: (id, rating) => request(`/recipes/${encodeURIComponent(id)}/rating`, { method: 'PUT', body: { rating } }),
  logRecipe: (id, entry) => request(`/recipes/${encodeURIComponent(id)}/log`, { method: 'POST', body: entry }),
  getGuideline: (key) => request(`/evidence/guidelines/${encodeURIComponent(key)}`),
  getEvidenceStatus: () => request('/evidence/status'),
  getPapers: ({ topic = '', limit = 20, offset = 0 } = {}) =>
    request(`/evidence/papers?topic=${encodeURIComponent(topic)}&limit=${limit}&offset=${offset}`),
  getCheckin: () => request(`/checkin?today=${today()}`),
  // The AI section. Where the server has it switched off, the status says so and nothing is shown.
  getAiStatus: () => request('/ai/status'),
  // The text that was shown goes back with the yes; the server refuses one it no longer uses.
  aiOptIn: (disclosure) => request('/ai/consent', { method: 'PUT', body: { accept: true, disclosure } }),
  aiOptOut: () => request('/ai/consent', { method: 'DELETE' }),
  askCoach: (question) => request('/ai/coach', { method: 'POST', body: { question, today: today() } }),
  // kind: 'label' (a nutrition label, answered with a draft food) or 'food' (a meal, answered with items).
  // The photo is scaled down first, which also leaves its location and other details behind.
  readPhoto: async (kind, file) => request(`/foods/recognize?kind=${kind}`, {
    method: 'POST', headers: { 'Content-Type': 'image/jpeg' }, body: await downscalePhoto(file),
  }),
}

// Same limits as backend/routers/ai.py.
export const MIN_QUESTION_CHARS = 3
export const MAX_QUESTION_CHARS = 500

// The most the recipe search returns: enough to browse the whole library.
const RECIPE_SEARCH_LIMIT = 100

/** An id from the recipe data as words: "east_asian" is "East Asian". */
export const labelOf = (id) => id.split('_').map((word) => word.charAt(0).toUpperCase() + word.slice(1)).join(' ')

export const LB_PER_KG = 2.20462
export const CM_PER_IN = 2.54

export function today() {
  const d = new Date()
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
}

// Same limits as backend/schemas.py.
export const EARLIEST_DATE = '2000-01-01'
export const MAX_LOG_GRAMS = 5000

/** The ISO date `days` after (or, when negative, before) another. */
export function shiftDate(iso, days) {
  const [year, month, day] = iso.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10)
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** "Mon 9 Dec", with the year added once it is not this year. */
export function formatDay(iso, thisDay = today()) {
  const date = new Date(`${iso}T00:00:00Z`)
  const text = `${WEEKDAYS[date.getUTCDay()]} ${date.getUTCDate()} ${MONTHS[date.getUTCMonth()]}`
  return iso.slice(0, 4) === thisDay.slice(0, 4) ? text : `${text} ${iso.slice(0, 4)}`
}

export const toDisplayWeight = (kg, units) =>
  kg == null ? null : Math.round((units === 'imperial' ? kg * LB_PER_KG : kg) * 10) / 10

export const toKg = (value, units) => (units === 'imperial' ? value / LB_PER_KG : value)

// Same limits as backend/schemas.py. The forms apply them in the user's own units,
// so the browser explains a mistake before the API answers in kg and cm.
export const HEIGHT_LIMITS_CM = { min: 100, max: 250 }
const WEIGHT_LIMITS_KG = { min: 30, max: 350 }

/** Weight limits as the forms display them, so a stored weight at either limit is never "out of range". */
export const weightLimits = (units) => ({
  min: toDisplayWeight(WEIGHT_LIMITS_KG.min, units),
  max: toDisplayWeight(WEIGHT_LIMITS_KG.max, units),
})

/**
 * A typed weight as the kg value to store (0.01 kg). The displayed limits are rounded to 0.1,
 * so the lowest allowed entry (66.1 lb) is 29.98 kg: values are held inside the API's range.
 * The inputs' min/max reject anything further out before this runs.
 */
export function toStoredKg(value, units) {
  const kg = Math.round(toKg(value, units) * 100) / 100
  return Math.min(Math.max(kg, WEIGHT_LIMITS_KG.min), WEIGHT_LIMITS_KG.max)
}

// Weights lifted: same limit as backend/routers/workout_log.py. The body-weight limits above do not apply.
const MAX_LIFT_KG = 500

export const liftWeightLimits = (units) => ({ min: 0, max: toDisplayWeight(MAX_LIFT_KG, units) })

/** A typed lifting weight as the kg value to store (0.01 kg), held inside the API's range. */
export function toStoredLiftKg(value, units) {
  return Math.min(Math.max(Math.round(toKg(value, units) * 100) / 100, 0), MAX_LIFT_KG)
}

// The smallest change most gyms can load in pounds.
const LB_PLATE_STEP = 2.5

/**
 * What to lift next and why, in the user's units: { weight, message }. In kg that is the planner's
 * own answer. In lb a change of weight is one a gym can load (2.5 kg becomes 5 lb, not 5.5), counted
 * from exactly what was lifted last time, and the advice is worded to match.
 */
export function targetInUnits(slot, units) {
  const { weight_kg, step_kg, reason, message } = slot.targets
  if (units !== 'imperial' || !step_kg) return { weight: toDisplayWeight(weight_kg, units), message }
  const last = toDisplayWeight(weight_kg - step_kg, units)
  // A step too small for a plate (a light dumbbell coming down) is shown as it is.
  const step = Math.round(step_kg * LB_PER_KG / LB_PLATE_STEP) * LB_PLATE_STEP || toDisplayWeight(step_kg, units)
  const weight = Math.round((last + step) * 10) / 10
  // Same advice as backend/workout_progress.py, with the weights in pounds.
  const advice = reason === 'add_weight'
    ? `Every set reached ${slot.rep_max} reps, so add ${step} lb and aim for ${slot.rep_min}. Small jumps you can repeat beat big ones.`
    : `Reps have dipped lately, which usually means fatigue, not failure. Drop to about ${weight} lb and build back up, or hold at ${last} lb. Showing up matters most.`
  return { weight, message: advice }
}
