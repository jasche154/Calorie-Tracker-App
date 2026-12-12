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

it('goes to sign-up without a leftover error when the server comes back with no profile', async () => {
  vi.spyOn(api, 'getProfile').mockRejectedValueOnce(offline()).mockRejectedValue(Object.assign(new Error('No profile yet'), { status: 404 }))
  render(<App />)
  await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))

  expect(await screen.findByRole('heading', { name: "Let's estimate your targets" })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('says the weigh-in was saved when only the targets refresh fails', async () => {
  vi.spyOn(api, 'getProfile').mockResolvedValueOnce(READY).mockRejectedValue(offline())
  vi.spyOn(api, 'addWeight').mockResolvedValue({ id: 1 })
  render(<App />)
  await userEvent.type(await screen.findByLabelText('Weight in lb'), '176')
  await userEvent.click(screen.getByRole('button', { name: 'Log weight' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Weigh-in saved, but your targets could not be refreshed')
  expect(screen.getByRole('heading', { name: "Today's log" })).toBeInTheDocument()
})
