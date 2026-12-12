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
const offline = () => new Error('Failed to fetch')

beforeEach(() => {
  vi.spyOn(api, 'getLog').mockResolvedValue(EMPTY_LOG)
})

it('recovers with Try again once the server is back', async () => {
  vi.spyOn(api, 'getProfile').mockRejectedValueOnce(offline()).mockResolvedValue(READY)
  render(<App />)
  expect(await screen.findByRole('alert')).toHaveTextContent("Can't reach the app's server right now.")

  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))

  expect(await screen.findByRole('heading', { name: "Today's log" })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('does not bring the old outage message back after signing up', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getProfile').mockRejectedValueOnce(offline()).mockRejectedValue(Object.assign(new Error('No profile yet'), { status: 404 }))
  vi.spyOn(api, 'calculate').mockResolvedValue(TARGETS)
  vi.spyOn(api, 'saveProfile').mockResolvedValue(READY)
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Try again' }))

  // Sign-up never shows the banner, so finish it: the stale error would reappear on the ready screen.
  expect(await screen.findByRole('heading', { name: "Let's estimate your targets" })).toBeInTheDocument()
  await user.type(screen.getByLabelText('Age'), '30')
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
