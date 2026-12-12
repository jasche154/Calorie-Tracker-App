import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import DailyLog from './DailyLog'

const metric = (value) => ({ value, unit: '', why: '' })
const TARGETS = { calories: metric(2000), protein: metric(150), carbs: metric(200), fat: metric(60) }
const LOG = {
  totals: { calories: 330, protein: 62, carbs: 0, fat: 7.2 },
  entries: [{ id: 3, grams: 200, calories: 330, protein: 62, food: { id: 1, name: 'Chicken breast' } }],
}

it('keeps the entry and says why when a delete fails', async () => {
  vi.spyOn(api, 'deleteLog').mockRejectedValue(new Error('Failed to fetch'))
  const onChanged = vi.fn()
  render(<DailyLog log={LOG} targets={TARGETS} onChanged={onChanged} />)

  await userEvent.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Could not remove that entry: Failed to fetch')
  expect(onChanged).not.toHaveBeenCalled()
  expect(screen.getByText('Chicken breast')).toBeInTheDocument()
})

it('drops the delete error once the log has been reloaded', async () => {
  vi.spyOn(api, 'deleteLog').mockRejectedValue(new Error('Failed to fetch'))
  const { rerender } = render(<DailyLog log={LOG} targets={TARGETS} onChanged={() => {}} />)
  await userEvent.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))
  expect(await screen.findByRole('alert')).toBeInTheDocument()

  rerender(<DailyLog log={{ ...LOG }} targets={TARGETS} onChanged={() => {}} />)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('refreshes the log after a successful delete', async () => {
  vi.spyOn(api, 'deleteLog').mockResolvedValue(null)
  const onChanged = vi.fn()
  render(<DailyLog log={LOG} targets={TARGETS} onChanged={onChanged} />)
  await userEvent.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))
  expect(onChanged).toHaveBeenCalledOnce()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})
