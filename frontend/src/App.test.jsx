import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from './api'
import App from './App'

const metric = (value) => ({ value, unit: '', why: '' })
const TARGETS = Object.fromEntries(
  ['calories', 'protein', 'fat', 'carbs', 'fiber', 'water', 'bmr', 'tdee', 'bmi', 'weekly_change_kg'].map((k) => [k, metric(1)]),
)
const READY = {
  profile: { id: 1, sex: 'male', age: 30, height_cm: 180, weight_kg: 80, activity: 'moderate', goal: 'cut', pace: 'moderate' },
  targets: TARGETS,
}
const EMPTY_LOG = { entries: [], totals: { calories: 0, protein: 0, carbs: 0, fat: 0 } }
const ME = { id: 1, email: 'user@example.com', age: 30, is_minor: false }
const TRAINING = { focus: 'everything', experience: 'beginner', days_per_week: 3, equipment: ['bodyweight'], is_set: true }
const AI_OFF = { available: false, opted_in: false, disclosure: null }
const AI_OFFERED = { available: true, opted_in: false, disclosure: 'Some of what you enter will be sent to Anthropic\'s Claude.' }
const WEEK = {
  start: '2026-12-05', end: '2026-12-11',
  summary: {
    days: 7, days_logged: 0, calories: { average: null, target: 2000 }, protein: { average: null, target: 150 },
    weight_change_kg: null, workouts: null,
  },
  suggestion: { kind: 'log_more', text: 'Log your food on a few more days.', reason: 'Nothing is logged so far.', guidelines: [] },
  estimate: null,
}
/** What the Progress tab loads. */
function serveProgress() {
  vi.spyOn(api, 'getCheckin').mockResolvedValue(WEEK)
  vi.spyOn(api, 'getProgress').mockResolvedValue({ start: WEEK.start, end: WEEK.end, days: [], targets: null })
}
const NO_PROFILE = () => Object.assign(new Error('No profile yet'), { status: 404 })
const offline = () => new Error('Failed to fetch')
const signedOut = () => Object.assign(new Error('Sign in to continue'), { status: 401 })

beforeEach(() => {
  vi.spyOn(api, 'me').mockResolvedValue(ME)
  // Like the API, the log says which day it is for.
  vi.spyOn(api, 'getLog').mockImplementation(async (date) => ({ ...EMPTY_LOG, date }))
  vi.spyOn(api, 'getWeights').mockResolvedValue([])
  vi.spyOn(api, 'recentFoods').mockResolvedValue([])
  vi.spyOn(api, 'getTrainingPrefs').mockResolvedValue(TRAINING)
  vi.spyOn(api, 'getRatings').mockResolvedValue([])
  // As shipped: the server has no AI section.
  vi.spyOn(api, 'getAiStatus').mockResolvedValue(AI_OFF)
})
afterEach(() => vi.useRealTimers())

it('shows the sign-in screen when there is no session, then the app once signed in', async () => {
  const user = userEvent.setup()
  api.me.mockRejectedValue(signedOut())
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  vi.spyOn(api, 'requestCode').mockResolvedValue({})
  vi.spyOn(api, 'verifyCode').mockResolvedValue(ME)
  render(<App />)

  await user.click(await screen.findByRole('button', { name: 'Sign in' }))
  await user.type(screen.getByLabelText('Email'), 'user@example.com')
  await user.click(screen.getByRole('button', { name: 'Email me a code' }))
  await user.type(await screen.findByLabelText('6-digit code'), '123456')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))

  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
})

it('shows nothing of the previous person after someone else signs in', async () => {
  const user = userEvent.setup()
  const entry = { id: 3, grams: 200, calories: 330, protein: 62, food: { id: 1, name: 'Chicken breast' } }
  api.getLog
    .mockImplementationOnce(async (date) => ({ ...EMPTY_LOG, date, entries: [entry] }))
    .mockReturnValue(new Promise(() => {}))
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  vi.spyOn(api, 'signOut').mockResolvedValue(null)
  vi.spyOn(api, 'requestCode').mockResolvedValue({})
  vi.spyOn(api, 'verifyCode').mockResolvedValue({ ...ME, id: 2, email: 'other@example.com' })
  render(<App />)
  expect(await screen.findByText('Chicken breast')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Account' }))
  await user.click(screen.getByRole('button', { name: 'Sign out' }))
  await user.click(await screen.findByRole('button', { name: 'Sign in' }))
  await user.type(screen.getByLabelText('Email'), 'other@example.com')
  await user.click(screen.getByRole('button', { name: 'Email me a code' }))
  await user.type(await screen.findByLabelText('6-digit code'), '123456')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))

  // The second person's log has not arrived yet; the first person's must not fill the gap.
  expect(await screen.findByRole('heading', { name: 'Weigh-in' })).toBeInTheDocument()
  expect(screen.queryByText('Chicken breast')).not.toBeInTheDocument()
})

it('shows sign-in, not the outage screen, when the session has already ended', async () => {
  // The account check passed a moment ago, but the profile call (the real one) gets a 401.
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    new Response(JSON.stringify({ detail: 'Sign in to continue' }), { status: 401 }),
  )
  render(<App />)
  expect(await screen.findByRole('heading', { name: 'Welcome' })).toBeInTheDocument()
  expect(screen.queryByText(/Can't reach the app's server/)).not.toBeInTheDocument()
})

it('does not greet the next person with the last session\'s 401', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  // A log request still in flight when the session ends; its 401 arrives after sign-out.
  let failLateRequest
  api.getLog
    .mockReturnValueOnce(new Promise((_, reject) => { failLateRequest = reject }))
    .mockImplementation(async (date) => ({ ...EMPTY_LOG, date }))
  vi.spyOn(api, 'signOut').mockResolvedValue(null)
  vi.spyOn(api, 'requestCode').mockResolvedValue({})
  vi.spyOn(api, 'verifyCode').mockResolvedValue(ME)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Account' }))
  await user.click(screen.getByRole('button', { name: 'Sign out' }))
  const signInButton = await screen.findByRole('button', { name: 'Sign in' })
  failLateRequest(signedOut())
  await user.click(signInButton)
  await user.type(screen.getByLabelText('Email'), 'user@example.com')
  await user.click(screen.getByRole('button', { name: 'Email me a code' }))
  await user.type(await screen.findByLabelText('6-digit code'), '123456')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))

  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
  expect(screen.queryByText('Sign in to continue')).not.toBeInTheDocument()
})

it('signs out from the account page', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  vi.spyOn(api, 'signOut').mockResolvedValue(null)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Account' }))
  expect(screen.getByText('user@example.com')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Sign out' }))
  expect(await screen.findByRole('heading', { name: 'Welcome' })).toBeInTheDocument()
})

it('recovers with Try again once the server is back', async () => {
  api.me.mockRejectedValueOnce(offline())
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  render(<App />)
  expect(await screen.findByRole('alert')).toHaveTextContent("Can't reach the app's server right now.")

  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))

  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('does not bring the old outage message back after signing up', async () => {
  const user = userEvent.setup()
  api.me.mockRejectedValueOnce(offline())
  vi.spyOn(api, 'getProfile').mockRejectedValue(Object.assign(new Error('No profile yet'), { status: 404 }))
  vi.spyOn(api, 'calculate').mockResolvedValue(TARGETS)
  vi.spyOn(api, 'saveProfile').mockResolvedValue(READY)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Try again' }))

  // Sign-up never shows the banner, so finish it: the stale error would reappear on the ready screen.
  expect(await screen.findByRole('heading', { name: "Let's estimate your targets" })).toBeInTheDocument()
  await user.type(screen.getByLabelText('Height (ft)'), '5')
  await user.type(screen.getByLabelText('(in)'), '10')
  await user.type(screen.getByLabelText('Weight (lb)'), '176')
  await user.click(screen.getByRole('button', { name: 'Calculate' }))
  await user.click(await screen.findByRole('button', { name: 'Save & start tracking' }))

  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('keeps the stale-targets warning through a later successful log refresh', async () => {
  const user = userEvent.setup()
  const entry = { id: 3, grams: 200, calories: 330, protein: 62, food: { id: 1, name: 'Chicken breast' } }
  api.getLog.mockImplementation(async (date) => ({ ...EMPTY_LOG, date, entries: [entry] }))
  vi.spyOn(api, 'getProfile').mockResolvedValueOnce(READY).mockRejectedValue(offline())
  vi.spyOn(api, 'addWeight').mockResolvedValue({ id: 1 })
  vi.spyOn(api, 'deleteLog').mockResolvedValue(null)
  render(<App />)
  await user.type(await screen.findByLabelText('Weight in lb'), '176')
  await user.click(screen.getByRole('button', { name: 'Log weight' }))
  const warning = 'Weigh-in saved, but your targets could not be refreshed'
  expect(await screen.findByRole('alert')).toHaveTextContent(warning)

  // Removing an entry reloads the log, which clears ordinary errors. The targets are still
  // stale, so this warning has to survive it.
  const logLoads = api.getLog.mock.calls.length
  await user.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))
  await vi.waitFor(() => expect(api.getLog.mock.calls.length).toBeGreaterThan(logLoads))
  expect(screen.getByRole('alert')).toHaveTextContent(warning)
})

const YOGURT = { id: 7, name: 'Greek Yogurt', brand: 'Fage', calories: 97, protein: 9, carbs: 3.9, fat: 5, last_grams: 150 }
// Only the clock is faked, so timers and user events keep working.
const setClock = (...localTime) => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(...localTime))
}
// The section tabs have a "Today" button as well.
const backToToday = () => within(screen.getByRole('group', { name: 'Day shown' })).getByRole('button', { name: 'Today' })
const comeBackToTheTab = () => act(() => { document.dispatchEvent(new Event('visibilitychange')) })

it('shows another day and logs food to it', async () => {
  const user = userEvent.setup()
  setClock(2026, 11, 11, 12)
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  api.recentFoods.mockResolvedValue([YOGURT])
  vi.spyOn(api, 'addLog').mockResolvedValue({})
  render(<App />)
  await screen.findByRole('heading', { name: "Today's log" })

  await user.click(screen.getByRole('button', { name: 'Previous day' }))
  await user.click(screen.getByRole('button', { name: 'Previous day' }))
  expect(await screen.findByRole('heading', { name: 'Wed 9 Dec' })).toBeInTheDocument()
  expect(screen.getByLabelText('Day to show')).toHaveValue('2026-12-09')

  const logLoads = api.getLog.mock.calls.length
  await user.click(screen.getByRole('button', { name: 'Add again' }))
  expect(api.addLog).toHaveBeenCalledWith({ date: '2026-12-09', food_id: 7, grams: 150 })
  expect(await screen.findByText('✓ Added 150 g to Wed 9 Dec')).toBeInTheDocument()
  await vi.waitFor(() => expect(api.getLog.mock.calls.length).toBeGreaterThan(logLoads))
  expect(api.getLog).toHaveBeenLastCalledWith('2026-12-09')

  await user.click(backToToday())
  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
  expect(api.getLog).toHaveBeenLastCalledWith('2026-12-11')
})

it('removes an entry from the day that is shown', async () => {
  const user = userEvent.setup()
  setClock(2026, 11, 11, 12)
  const entry = { id: 3, grams: 200, calories: 330, protein: 62, food: { id: 1, name: 'Chicken breast' } }
  api.getLog.mockImplementation(async (date) => ({ ...EMPTY_LOG, date, entries: [entry] }))
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  vi.spyOn(api, 'deleteLog').mockResolvedValue(null)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Previous day' }))
  await screen.findByRole('heading', { name: 'Thu 10 Dec' })

  const logLoads = api.getLog.mock.calls.length
  await user.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))
  expect(api.deleteLog).toHaveBeenCalledWith(3)
  await vi.waitFor(() => expect(api.getLog.mock.calls.length).toBeGreaterThan(logLoads))
  expect(api.getLog).toHaveBeenLastCalledWith('2026-12-10')
})

it('rolls over to the new day overnight, but never away from a past day the user chose', async () => {
  const user = userEvent.setup()
  setClock(2026, 11, 11, 23, 50)
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  render(<App />)
  await screen.findByRole('heading', { name: "Today's log" })
  expect(api.getLog).toHaveBeenLastCalledWith('2026-12-11')

  vi.setSystemTime(new Date(2026, 11, 12, 0, 5))
  comeBackToTheTab()
  await vi.waitFor(() => expect(api.getLog).toHaveBeenLastCalledWith('2026-12-12'))
  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Previous day' }))
  expect(await screen.findByRole('heading', { name: 'Fri 11 Dec' })).toBeInTheDocument()
  const logLoads = api.getLog.mock.calls.length
  vi.setSystemTime(new Date(2026, 11, 13, 0, 5))
  comeBackToTheTab()
  expect(screen.getByLabelText('Day to show')).toHaveValue('2026-12-11')
  expect(screen.getByRole('heading', { name: 'Fri 11 Dec' })).toBeInTheDocument()
  expect(api.getLog.mock.calls.length).toBe(logLoads)

  // "Today" now means the day it has become.
  await user.click(backToToday())
  await vi.waitFor(() => expect(api.getLog).toHaveBeenLastCalledWith('2026-12-13'))
})

it('does not show a slow answer for a day the user has already left', async () => {
  const user = userEvent.setup()
  setClock(2026, 11, 11, 12)
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  render(<App />)
  await screen.findByRole('heading', { name: "Today's log" })

  let answerYesterday
  api.getLog.mockImplementationOnce(() => new Promise((resolve) => { answerYesterday = resolve }))
  await user.click(screen.getByRole('button', { name: 'Previous day' }))
  await user.click(screen.getByRole('button', { name: 'Previous day' }))
  expect(await screen.findByRole('heading', { name: 'Wed 9 Dec' })).toBeInTheDocument()

  await act(async () => answerYesterday({ ...EMPTY_LOG, date: '2026-12-10' }))
  expect(screen.getByRole('heading', { name: 'Wed 9 Dec' })).toBeInTheDocument()
})

it('refreshes the targets after a weigh-in is removed', async () => {
  const user = userEvent.setup()
  api.getWeights.mockResolvedValue([{ id: 2, date: '2026-12-09', weight_kg: 80 }])
  vi.spyOn(api, 'getProfile').mockResolvedValueOnce(READY).mockRejectedValue(offline())
  vi.spyOn(api, 'deleteWeight').mockResolvedValue(null)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: /^Remove weigh-in from/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Weigh-in removed, but your targets could not be refreshed')
  expect(api.getProfile).toHaveBeenCalledTimes(2)
})

it("does not leave one day's log on screen when another day fails to load", async () => {
  const user = userEvent.setup()
  const entry = { id: 3, grams: 200, calories: 330, protein: 62, food: { id: 1, name: 'Chicken breast' } }
  api.getLog
    .mockImplementationOnce(async (date) => ({ ...EMPTY_LOG, date, entries: [entry] }))
    .mockRejectedValue(offline())
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  render(<App />)
  expect(await screen.findByText('Chicken breast')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Previous day' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  // Today's entries must not pass for yesterday's.
  expect(screen.queryByText('Chicken breast')).not.toBeInTheDocument()
})

it('reaches the evidence library from the footer, not from a main tab', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue({
    last_refreshed_at: null, last_attempt_at: null, last_attempt_status: null, failing_topics: [], capped_topics: [],
    papers: 0, topics: [], turned_away: { total: 0, reasons: [] },
    screening: 'Screened means checked by rule.', credit: 'Citations from PubMed, U.S. National Library of Medicine',
  })
  vi.spyOn(api, 'getPapers').mockResolvedValue({ total: 0, limit: 20, offset: 0, papers: [] })
  render(<App />)
  await screen.findByRole('heading', { name: "Today's log" })
  const tabs = screen.getByRole('navigation', { name: 'Sections' })
  expect(within(tabs).queryByRole('button', { name: /numbers come from|evidence|research/i })).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: /Where the numbers come from/ }))

  expect(await screen.findByRole('heading', { name: 'Where the numbers come from' })).toHaveFocus()
  expect(await screen.findByText('Screened means checked by rule.')).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: "Today's log" })).not.toBeInTheDocument()
  // Back to the app through any main tab.
  await user.click(within(tabs).getByRole('button', { name: 'Today' }))
  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
})

it('does not offer the evidence library to someone who is not signed in', async () => {
  api.me.mockRejectedValue(signedOut())
  render(<App />)
  await screen.findByRole('heading', { name: 'Welcome' })
  expect(screen.queryByRole('button', { name: /Where the numbers come from/ })).not.toBeInTheDocument()
})

it('asks a new person what they want the app for, and lets them skip it', async () => {
  const user = userEvent.setup()
  api.getTrainingPrefs.mockResolvedValue({ ...TRAINING, is_set: false })
  vi.spyOn(api, 'getProfile').mockRejectedValue(NO_PROFILE())
  vi.spyOn(api, 'saveTrainingPrefs')
  render(<App />)
  expect(await screen.findByRole('group', { name: 'What do you want to use this for?' })).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Skip for now' }))

  expect(await screen.findByRole('heading', { name: "Let's estimate your targets" })).toBeInTheDocument()
  expect(api.saveTrainingPrefs).not.toHaveBeenCalled()
})

it('takes someone who is here for nutrition straight on, and never shows them the Train tab', async () => {
  const user = userEvent.setup()
  api.getTrainingPrefs.mockResolvedValue({ ...TRAINING, is_set: false })
  vi.spyOn(api, 'getProfile').mockRejectedValue(NO_PROFILE())
  vi.spyOn(api, 'saveTrainingPrefs').mockImplementation(async (prefs) => ({ ...prefs, is_set: true }))
  vi.spyOn(api, 'calculate').mockResolvedValue(TARGETS)
  vi.spyOn(api, 'saveProfile').mockResolvedValue(READY)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Nutrition' }))
  await user.click(screen.getByRole('button', { name: 'Continue' }))

  await user.type(await screen.findByLabelText('Height (ft)'), '5')
  await user.type(screen.getByLabelText('Weight (lb)'), '176')
  await user.click(screen.getByRole('button', { name: 'Calculate' }))
  await user.click(await screen.findByRole('button', { name: 'Save & start tracking' }))

  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Train' })).not.toBeInTheDocument()
})

it('opens the Train tab, and hides it once the app is set to nutrition only', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  vi.spyOn(api, 'getPlan').mockReturnValue(new Promise(() => {}))
  vi.spyOn(api, 'getConsistency').mockReturnValue(new Promise(() => {}))
  vi.spyOn(api, 'getWorkouts').mockReturnValue(new Promise(() => {}))
  vi.spyOn(api, 'saveTrainingPrefs').mockImplementation(async (prefs) => ({ ...prefs, is_set: true }))
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Train' }))
  expect(screen.getByText('Loading your plan…')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Account' }))
  await user.click(screen.getByRole('button', { name: 'Nutrition' }))
  await user.click(screen.getByRole('button', { name: 'Save' }))

  await vi.waitFor(() => expect(screen.queryByRole('button', { name: 'Train' })).not.toBeInTheDocument())
  expect(api.saveTrainingPrefs).toHaveBeenCalledWith(expect.objectContaining({ focus: 'nutrition' }))
})

it('opens as usual, asking nothing, when the training choices cannot be loaded', async () => {
  api.getTrainingPrefs.mockRejectedValue(offline())
  vi.spyOn(api, 'getProfile').mockRejectedValue(NO_PROFILE())
  render(<App />)
  expect(await screen.findByRole('heading', { name: "Let's estimate your targets" })).toBeInTheDocument()
})

it('does not offer a training form filled with defaults when the saved choices could not be loaded', async () => {
  const user = userEvent.setup()
  api.getTrainingPrefs.mockRejectedValue(offline())
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Account' }))
  // Saving such a form would overwrite what the person really chose.
  expect(screen.getByText(/training settings could not be loaded/)).toBeInTheDocument()
  expect(screen.queryByRole('group', { name: 'What do you want to use this for?' })).not.toBeInTheDocument()
})

it('opens recipe ideas from their own tab, and logging one there reloads the day', async () => {
  const user = userEvent.setup()
  const tacos = {
    id: 'tacos', name: 'Chicken Tacos', minutes: 20, rating: null, reason: 'Fits',
    per_serving: { calories: 450, protein: 35, carbs: 40, fat: 12 },
  }
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  vi.spyOn(api, 'recipeOptions').mockResolvedValue({ meal_types: [], styles: [], diet_flags: [], ingredients: [] })
  vi.spyOn(api, 'recipePreferences').mockResolvedValue({ settings: { diet: [], exclude_ingredients: [], styles: [] } })
  vi.spyOn(api, 'recipeSuggestions').mockResolvedValue({
    remaining: { calories: 640, protein: 52, carbs: 80, fat: 20 }, suggestions: [tacos], message: null,
  })
  vi.spyOn(api, 'logRecipe').mockResolvedValue({ calories: 450, protein: 35, carbs: 40, fat: 12 })
  render(<App />)
  await screen.findByRole('heading', { name: "Today's log" })

  await user.click(screen.getByRole('button', { name: 'Recipes' }))
  await user.click(await screen.findByRole('button', { name: 'I ate this' }))

  expect(await screen.findByText("✓ Added 1 serving to today's log")).toBeInTheDocument()
  expect(api.logRecipe).toHaveBeenCalledWith('tacos', { date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), servings: 1 })
  expect(api.getLog).toHaveBeenCalledTimes(2)
})

it('shows this week at the top of the Progress tab, above the charts', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  serveProgress()
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Progress' }))

  const card = await screen.findByRole('region', { name: 'This week' })
  const charts = await screen.findByRole('region', { name: 'Progress charts' })
  expect(card.compareDocumentPosition(charts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(within(card).getByText('Log your food on a few more days.')).toBeInTheDocument()
  // Not a tab of its own.
  expect(within(screen.getByRole('navigation', { name: 'Sections' })).queryByRole('button', { name: /week|check/i })).not.toBeInTheDocument()
})

it('keeps the charts when the weekly summary cannot be loaded', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  serveProgress()
  api.getCheckin.mockRejectedValue(offline())
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Progress' }))
  expect(await screen.findByText(/This week's summary could not be loaded/)).toBeInTheDocument()
  expect(await screen.findByRole('region', { name: 'Progress charts' })).toBeInTheDocument()
})

it.each([
  ['the server has no AI section', () => api.getAiStatus.mockResolvedValue(AI_OFF)],
  ['the AI status cannot be loaded', () => api.getAiStatus.mockRejectedValue(offline())],
])('shows nothing about AI anywhere when %s', async (_, arrange) => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  serveProgress()
  arrange()
  render(<App />)

  await user.click(await screen.findByRole('button', { name: 'Account' }))
  expect(await screen.findByRole('heading', { name: 'Account' })).toBeInTheDocument()
  expect(screen.queryByText(/\bAI\b|Anthropic|Claude|coach/i)).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Progress' }))
  await screen.findByRole('region', { name: 'This week' })
  expect(screen.queryByText(/\bAI\b|Anthropic|Claude|coach/i)).not.toBeInTheDocument()
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Today' }))
  await screen.findByRole('heading', { name: "Today's log" })
  expect(screen.queryByText(/\bAI\b|Anthropic|Claude|coach/i)).not.toBeInTheDocument()
})

it('offers the AI coach on the Account tab, and the question box only after opting in', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  serveProgress()
  api.getAiStatus.mockResolvedValue(AI_OFFERED)
  vi.spyOn(api, 'aiOptIn').mockResolvedValue({ ...AI_OFFERED, opted_in: true })
  vi.spyOn(api, 'aiOptOut').mockResolvedValue(AI_OFFERED)
  vi.spyOn(api, 'askCoach').mockResolvedValue({ answer: 'Add a pot of yogurt to breakfast.', notice: '' })
  render(<App />)

  // Offered, but off: no question box yet.
  await user.click(await screen.findByRole('button', { name: 'Progress' }))
  await screen.findByRole('region', { name: 'This week' })
  expect(screen.queryByRole('region', { name: 'Ask the coach' })).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Account' }))
  await user.click(await screen.findByRole('checkbox', { name: AI_OFFERED.disclosure }))
  await user.click(screen.getByRole('button', { name: 'Turn the AI coach on' }))
  expect(await screen.findByRole('button', { name: 'Turn the AI coach off' })).toBeInTheDocument()

  // The box sits under the week card and above the charts.
  await user.click(screen.getByRole('button', { name: 'Progress' }))
  const week = await screen.findByRole('region', { name: 'This week' })
  const box = screen.getByRole('region', { name: 'Ask the coach' })
  const charts = await screen.findByRole('region', { name: 'Progress charts' })
  expect(week.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(box.compareDocumentPosition(charts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(within(box).getByText('AI-generated, general information, not medical advice.')).toBeInTheDocument()

  await user.type(within(box).getByLabelText('Your question'), 'More protein at breakfast?')
  await user.click(within(box).getByRole('button', { name: 'Ask' }))
  expect(await screen.findByText('Add a pot of yogurt to breakfast.')).toBeInTheDocument()

  // Nothing is kept once the tab is left: neither the answer nor the question.
  await user.click(screen.getByRole('button', { name: 'Today' }))
  await user.click(screen.getByRole('button', { name: 'Progress' }))
  await screen.findByRole('region', { name: 'Ask the coach' })
  expect(screen.queryByText('Add a pot of yogurt to breakfast.')).not.toBeInTheDocument()
  expect(screen.getByLabelText('Your question')).toHaveValue('')

  // Opting out takes the box away again.
  await user.click(screen.getByRole('button', { name: 'Account' }))
  await user.click(await screen.findByRole('button', { name: 'Turn the AI coach off' }))
  await user.click(screen.getByRole('button', { name: 'Progress' }))
  await screen.findByRole('region', { name: 'This week' })
  expect(screen.queryByRole('region', { name: 'Ask the coach' })).not.toBeInTheDocument()
})

it('offers photo reading on the Today tab only to someone who opted in, and hides it once that ends', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  api.getAiStatus.mockResolvedValueOnce(AI_OFFERED)
  vi.spyOn(api, 'aiOptIn').mockResolvedValue({ ...AI_OFFERED, opted_in: true })
  vi.spyOn(api, 'readPhoto').mockRejectedValue(Object.assign(new Error('Not available'), { status: 404 }))
  render(<App />)

  await screen.findByRole('heading', { name: 'Add food' })
  expect(screen.queryByRole('button', { name: 'Read a nutrition label' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Photo of a meal' })).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Account' }))
  await user.click(await screen.findByRole('checkbox', { name: AI_OFFERED.disclosure }))
  await user.click(screen.getByRole('button', { name: 'Turn the AI coach on' }))
  await user.click(screen.getByRole('button', { name: 'Today' }))
  expect(await screen.findByRole('button', { name: 'Read a nutrition label' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Photo of a meal' })).toBeInTheDocument()
  expect(screen.getByText('AI-generated, check before you log.')).toBeInTheDocument()

  // The operator switches AI off: the next photo is refused, and the app stops offering it.
  api.getAiStatus.mockResolvedValue(AI_OFF)
  await user.upload(screen.getByLabelText('Photo of a meal: choose a photo'), new File(['pixels'], 'lunch.jpg', { type: 'image/jpeg' }))
  await vi.waitFor(() => expect(screen.queryByRole('button', { name: 'Photo of a meal' })).not.toBeInTheDocument())
  expect(screen.queryByText(/\bAI\b/)).not.toBeInTheDocument()
})

it('does not show one person\'s AI choice to the next person who signs in', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockResolvedValue(READY)
  serveProgress()
  api.getAiStatus.mockResolvedValueOnce({ ...AI_OFFERED, opted_in: true }).mockResolvedValue(AI_OFF)
  vi.spyOn(api, 'signOut').mockResolvedValue(null)
  vi.spyOn(api, 'requestCode').mockResolvedValue({})
  vi.spyOn(api, 'verifyCode').mockResolvedValue({ ...ME, id: 2, email: 'other@example.com' })
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Progress' }))
  expect(await screen.findByRole('region', { name: 'Ask the coach' })).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Account' }))
  await user.click(screen.getByRole('button', { name: 'Sign out' }))
  await user.click(await screen.findByRole('button', { name: 'Sign in' }))
  await user.type(screen.getByLabelText('Email'), 'other@example.com')
  await user.click(screen.getByRole('button', { name: 'Email me a code' }))
  await user.type(await screen.findByLabelText('6-digit code'), '123456')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))

  await user.click(await screen.findByRole('button', { name: 'Progress' }))
  await screen.findByRole('region', { name: 'This week' })
  expect(screen.queryByRole('region', { name: 'Ask the coach' })).not.toBeInTheDocument()
})
