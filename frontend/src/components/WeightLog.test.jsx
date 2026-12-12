import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { api, formatDay, today } from '../api'
import WeightLog from './WeightLog'

const WEIGHTS = [
  { id: 2, date: '2026-12-09', weight_kg: 80 },
  { id: 1, date: '2026-12-02', weight_kg: 81.5 },
]
const dec9 = formatDay('2026-12-09')

let user
let onChanged
beforeEach(() => {
  user = userEvent.setup()
  onChanged = vi.fn()
  vi.spyOn(api, 'getWeights').mockResolvedValue(WEIGHTS)
})

it("lists the most recent weigh-ins in the user's units", async () => {
  render(<WeightLog units="imperial" onChanged={onChanged} />)
  const rows = within(await screen.findByRole('list', { name: 'Recent weigh-ins' })).getAllByRole('listitem')
  expect(rows.map((row) => row.textContent)).toEqual([`${dec9}176.4 lb✕`, `${formatDay('2026-12-02')}179.7 lb✕`])
  expect(api.getWeights).toHaveBeenCalledWith(7)
})

it('shows no list before the first weigh-in', async () => {
  api.getWeights.mockResolvedValue([])
  render(<WeightLog units="metric" onChanged={onChanged} />)
  await vi.waitFor(() => expect(api.getWeights).toHaveBeenCalled())
  expect(screen.queryByRole('list')).not.toBeInTheDocument()
})

it('removes a weigh-in, then refreshes the list and the targets', async () => {
  vi.spyOn(api, 'deleteWeight').mockResolvedValue(null)
  render(<WeightLog units="metric" onChanged={onChanged} />)
  await user.click(await screen.findByRole('button', { name: `Remove weigh-in from ${dec9}` }))

  expect(api.deleteWeight).toHaveBeenCalledWith(2)
  expect(await screen.findByText(`✓ Removed the weigh-in from ${dec9}`)).toHaveAttribute('role', 'status')
  expect(onChanged).toHaveBeenCalledWith('removed')
  expect(api.getWeights).toHaveBeenCalledTimes(2)
})

it('keeps the weigh-in and says why when removing fails', async () => {
  vi.spyOn(api, 'deleteWeight').mockRejectedValue(new Error('Failed to fetch'))
  render(<WeightLog units="metric" onChanged={onChanged} />)
  await user.click(await screen.findByRole('button', { name: `Remove weigh-in from ${dec9}` }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Could not remove that weigh-in: Failed to fetch')
  expect(onChanged).not.toHaveBeenCalled()
  expect(screen.getAllByRole('listitem')).toHaveLength(2)
})

it('confirms a saved weigh-in by weight and day, and reloads the list', async () => {
  vi.spyOn(api, 'addWeight').mockResolvedValue({ id: 3 })
  render(<WeightLog units="imperial" onChanged={onChanged} />)
  await user.type(screen.getByLabelText('Weight in lb'), '176')
  await user.click(screen.getByRole('button', { name: 'Log weight' }))

  expect(await screen.findByText('✓ Saved 176 lb for today')).toHaveAttribute('role', 'status')
  expect(api.addWeight).toHaveBeenCalledWith({ date: today(), weight_kg: 79.83 })
  expect(onChanged).toHaveBeenCalledWith('saved')
  expect(api.getWeights).toHaveBeenCalledTimes(2)
})

it('says so when the list cannot be loaded, and the form still works', async () => {
  api.getWeights.mockRejectedValue(new Error('Failed to fetch'))
  render(<WeightLog units="metric" onChanged={onChanged} />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load your recent weigh-ins: Failed to fetch')
  expect(screen.getByRole('button', { name: 'Log weight' })).toBeEnabled()
})
