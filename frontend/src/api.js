// What the user calls each API field. The limits in the messages are metric, so say so.
const FIELD_LABELS = {
  email: 'Email', code: 'Code', birth_date: 'Date of birth',
  weight_kg: 'Weight (kg)', height_cm: 'Height (cm)', age: 'Age', grams: 'Amount (g)', date: 'Date',
  name: 'Name', calories: 'Calories', protein: 'Protein', carbs: 'Carbs', fat: 'Fat', q: 'Search',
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
    body: options.body ? JSON.stringify(options.body) : undefined,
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
  getLog: (date) => request(`/log?date=${date}`),
  addLog: (entry) => request('/log', { method: 'POST', body: entry }),
  deleteLog: (id) => request(`/log/${id}`, { method: 'DELETE' }),
  getWeights: () => request('/weights'),
  addWeight: (entry) => request('/weights', { method: 'POST', body: entry }),
  deleteWeight: (id) => request(`/weights/${id}`, { method: 'DELETE' }),
  getProgress: (days) => request(`/progress?days=${days}&end=${today()}`),
}

export const LB_PER_KG = 2.20462
export const CM_PER_IN = 2.54

export function today() {
  const d = new Date()
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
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
