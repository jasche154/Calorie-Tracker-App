import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api'
import ExerciseRatings from './ExerciseRatings'

const RATINGS = [
  { exercise_id: 'Barbell_Squat', name: 'Barbell Squat', rating: 'up' },
  { exercise_id: 'Pushups', name: 'Push-Up', rating: 'down' },
]

let user
beforeEach(() => {
  user = userEvent.setup()
  vi.spyOn(api, 'getRatings').mockResolvedValue(RATINGS)
})

it('lists every rated exercise with its thumb, whether or not it is in the plan', async () => {
  render(<ExerciseRatings />)
  const rows = within(await screen.findByRole('list', { name: 'Exercises you rated' })).getAllByRole('listitem')
  expect(rows.map((row) => row.textContent)).toEqual(['Barbell Squat👍 More of thisClear', 'Push-Up👎 Not for meClear'])
})

it('clears a thumb and reloads the list', async () => {
  vi.spyOn(api, 'rateExercise').mockResolvedValue({ message: null })
  render(<ExerciseRatings />)
  const clear = await screen.findByRole('button', { name: 'Clear your rating of Push-Up' })
  api.getRatings.mockResolvedValue([RATINGS[0]])
  await user.click(clear)

  expect(api.rateExercise).toHaveBeenCalledWith('Pushups', null)
  expect(await screen.findByText('✓ Cleared your rating of Push-Up')).toHaveAttribute('role', 'status')
  await vi.waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(1))
})

it('keeps the thumb and says why when clearing fails', async () => {
  vi.spyOn(api, 'rateExercise').mockRejectedValue(new Error('Failed to fetch'))
  render(<ExerciseRatings />)
  await user.click(await screen.findByRole('button', { name: 'Clear your rating of Push-Up' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not clear that rating: Failed to fetch')
  expect(screen.getAllByRole('listitem')).toHaveLength(2)
})

it('shows nothing to someone who never rated an exercise', async () => {
  api.getRatings.mockResolvedValue([])
  const { container } = render(<ExerciseRatings />)
  await vi.waitFor(() => expect(api.getRatings).toHaveBeenCalled())
  expect(container).toBeEmptyDOMElement()
})

it('says so when the list cannot be loaded', async () => {
  api.getRatings.mockRejectedValue(new Error('Failed to fetch'))
  render(<ExerciseRatings />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load your rated exercises: Failed to fetch')
})
