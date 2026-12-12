import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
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
const offline = () => new Error('Failed to fetch')
const signedOut = () => Object.assign(new Error('Sign in to continue'), { status: 401 })

beforeEach(() => {
  vi.spyOn(api, 'me').mockResolvedValue(ME)
  vi.spyOn(api, 'getLog').mockResolvedValue(EMPTY_LOG)
})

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
  api.getLog.mockResolvedValueOnce({ ...EMPTY_LOG, entries: [entry] }).mockReturnValue(new Promise(() => {}))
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
  api.getLog.mockReturnValueOnce(new Promise((_, reject) => { failLateRequest = reject })).mockResolvedValue(EMPTY_LOG)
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
  api.getLog.mockResolvedValue({ ...EMPTY_LOG, entries: [entry] })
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
