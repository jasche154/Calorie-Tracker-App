import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { api, formatDay, today } from '../api'
import Train from './Train'

const exercise = (id, name) => ({
  id, name, cues: [`${name} cue one`, `${name} cue two`], instructions: [], primary_muscles: [], equipment: 'barbell',
  images: [], demo_url: `https://www.youtube.com/results?search_query=${id}`,
})
const SQUAT = {
  slot_id: 'd1s1', pattern: 'squat', exercise_id: 'Barbell_Squat', sets: 3, rep_min: 8, rep_max: 12,
  exercise: exercise('Barbell_Squat', 'Barbell Squat'), rating: null,
  targets: { weight_kg: 60, target_reps: [8, 8, 8], message: 'Every set reached 12 reps, so add 5 kg and aim for 8.' },
}
const PUSHUPS = {
  slot_id: 'd1s2', pattern: 'push_horizontal', exercise_id: 'Pushups', sets: 2, rep_min: 8, rep_max: 12,
  exercise: exercise('Pushups', 'Pushups'), rating: 'up',
  targets: { weight_kg: null, target_reps: [10, 9], message: 'Stay at the same load and aim for one more rep.' },
}
const LUNGE = {
  slot_id: 'd2s1', pattern: 'lunge', exercise_id: 'Lunge', sets: 2, rep_min: 10, rep_max: 15,
  exercise: exercise('Lunge', 'Walking Lunge'), rating: null,
  targets: { weight_kg: null, target_reps: [11, 11], message: 'Starting light is fine.' },
}
const GOBLET = { ...SQUAT, exercise_id: 'Goblet_Squat', exercise: exercise('Goblet_Squat', 'Goblet Squat') }
const PLAN = {
  days: [{ name: 'Full Body A', slots: [SQUAT, PUSHUPS] }, { name: 'Full Body B', slots: [LUNGE] }],
  notes: [], settings: { is_minor: false }, next_day: 'Full Body A',
}
const CONSISTENCY = { sessions_this_week: 1, target_sessions: 2, streak_weeks: 0, message: '1 of 3 done this week. Every session counts.' }
const WORKOUT = { id: 4, date: '2026-12-09', day_name: 'Full Body B', exercises: [] }
const status = () => screen.getByRole('status')
// jsdom also renders the days that are closed, so name the form.
const saveNextWorkout = () => within(screen.getByRole('form', { name: 'Log Full Body A' })).getByRole('button', { name: 'Save workout' })
const refused = (code, message) => Object.assign(new Error(message), { status: code })

let user
beforeEach(() => {
  user = userEvent.setup()
  vi.spyOn(api, 'getPlan').mockResolvedValue(PLAN)
  vi.spyOn(api, 'getConsistency').mockResolvedValue(CONSISTENCY)
  vi.spyOn(api, 'getWorkouts').mockResolvedValue([WORKOUT])
})

it("puts the next workout first, with its targets in the user's units", async () => {
  render(<Train units="imperial" />)
  expect(await screen.findByRole('heading', { name: 'Next workout: Full Body A' })).toBeInTheDocument()

  expect(screen.getByText('3 sets × 8–12 reps')).toBeInTheDocument()
  expect(screen.getByText('Next: 132.3 lb × 8, 8, 8 reps.')).toBeInTheDocument()
  expect(screen.getByText('Every set reached 12 reps, so add 11 lb and aim for 8.')).toBeInTheDocument()
  expect(screen.getByText('Next: 10, 9 reps.')).toBeInTheDocument() // no added weight
  const cues = within(screen.getByRole('list', { name: 'What to focus on in Barbell Squat' })).getAllByRole('listitem')
  expect(cues.map((cue) => cue.textContent)).toEqual(['Barbell Squat cue one', 'Barbell Squat cue two'])
  // The log form starts at the targets.
  expect(screen.getByLabelText('Barbell Squat: weight (lb)')).toHaveValue(132.3)
  expect(screen.getByLabelText('Barbell Squat: set 3 reps')).toHaveValue(8)
  expect(screen.getByLabelText('Pushups: weight (lb)')).toHaveValue(null)
  // The other days wait below, closed.
  expect(screen.getByText('Full Body B', { selector: 'summary' }).closest('details')).not.toHaveAttribute('open')
})

it('opens the demo in a new tab without passing the app along', async () => {
  render(<Train units="metric" />)
  const [demo] = await screen.findAllByRole('link', { name: 'Watch a demo' })
  expect(demo).toHaveAttribute('href', 'https://www.youtube.com/results?search_query=Barbell_Squat')
  expect(demo).toHaveAttribute('target', '_blank')
  expect(demo).toHaveAttribute('rel', 'noreferrer')
})

it('encourages, with the safety line, and nothing that reads as an alarm', async () => {
  render(<Train units="metric" />)
  expect(await screen.findByText('1 of 3 done this week. Every session counts.')).toBeInTheDocument()
  expect(screen.getByText(/Start lighter than you think, and stop if something hurts\./)).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.queryByRole('list', { name: 'About your plan' })).not.toBeInTheDocument()
})

it("shows an under-18's plan notes before everything else", async () => {
  const notes = ['Technique comes first.', 'Train with a qualified adult supervising.']
  api.getPlan.mockResolvedValue({ ...PLAN, notes, settings: { is_minor: true } })
  render(<Train units="metric" />)
  const list = await screen.findByRole('list', { name: 'About your plan' })
  expect(within(list).getAllByRole('listitem').map((note) => note.textContent)).toEqual(notes)
  const workout = screen.getByRole('heading', { name: 'Next workout: Full Body A' })
  expect(list.compareDocumentPosition(workout) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
})

it('swaps an exercise and says what it became', async () => {
  vi.spyOn(api, 'swapExercise').mockResolvedValue({ ...PLAN, days: [{ name: 'Full Body A', slots: [GOBLET, PUSHUPS] }, PLAN.days[1]] })
  render(<Train units="metric" />)
  await user.click(await screen.findByRole('button', { name: 'Swap Barbell Squat for another exercise' }))

  expect(api.swapExercise).toHaveBeenCalledWith('d1s1')
  expect(await screen.findByRole('heading', { name: 'Goblet Squat' })).toBeInTheDocument()
  expect(status()).toHaveTextContent('Swapped Barbell Squat for Goblet Squat.')
})

it('says calmly when there is nothing else to swap to', async () => {
  vi.spyOn(api, 'swapExercise').mockRejectedValue(refused(409, 'You have seen every exercise that fits here.'))
  render(<Train units="metric" />)
  await user.click(await screen.findByRole('button', { name: 'Swap Barbell Squat for another exercise' }))

  await vi.waitFor(() => expect(status()).toHaveTextContent('You have seen every exercise that fits here.'))
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Barbell Squat' })).toBeInTheDocument()
})

it('sends a thumbs-down, reloads the plan it changed, and clears a thumb pressed twice', async () => {
  vi.spyOn(api, 'rateExercise').mockResolvedValue({ message: null })
  render(<Train units="metric" />)
  const like = await screen.findByRole('button', { name: 'I like Pushups' })
  expect(like).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: "I don't like Pushups" })).toHaveAttribute('aria-pressed', 'false')

  await user.click(screen.getByRole('button', { name: "I don't like Barbell Squat" }))
  expect(api.rateExercise).toHaveBeenLastCalledWith('Barbell_Squat', 'down')
  await vi.waitFor(() => expect(status()).toHaveTextContent('Barbell Squat is out of your plan and will not be suggested again.'))
  expect(api.getPlan).toHaveBeenCalledTimes(2)

  await user.click(screen.getByRole('button', { name: 'I like Pushups' }))
  expect(api.rateExercise).toHaveBeenLastCalledWith('Pushups', null)
  await vi.waitFor(() => expect(status()).toHaveTextContent('Cleared your rating of Pushups.'))
})

it("passes on the server's word when a disliked exercise had to stay", async () => {
  vi.spyOn(api, 'rateExercise').mockResolvedValue({ message: 'Noted. Nothing else fits that spot.' })
  render(<Train units="metric" />)
  await user.click(await screen.findByRole('button', { name: "I don't like Barbell Squat" }))
  await vi.waitFor(() => expect(status()).toHaveTextContent('Noted. Nothing else fits that spot.'))
})

it('logs the workout as done, in kg, leaving out skipped sets, then loads the new targets', async () => {
  vi.spyOn(api, 'logWorkout').mockResolvedValue({ id: 5 })
  render(<Train units="imperial" />)
  const weight = await screen.findByLabelText('Barbell Squat: weight (lb)')
  await user.clear(weight)
  await user.type(weight, '135')
  await user.clear(screen.getByLabelText('Barbell Squat: set 2 reps'))
  await user.type(screen.getByLabelText('Barbell Squat: set 2 reps'), '7')
  await user.clear(screen.getByLabelText('Barbell Squat: set 3 reps'))
  await user.click(saveNextWorkout())

  expect(api.logWorkout).toHaveBeenCalledWith({
    date: today(), day_name: 'Full Body A',
    exercises: [
      { exercise_id: 'Barbell_Squat', sets: [{ weight_kg: 61.24, reps: 8 }, { weight_kg: 61.24, reps: 7 }] },
      { exercise_id: 'Pushups', sets: [{ weight_kg: null, reps: 10 }, { weight_kg: null, reps: 9 }] },
    ],
  })
  await vi.waitFor(() => expect(status()).toHaveTextContent('✓ Saved Full Body A. Nice work.'))
  expect(api.getPlan).toHaveBeenCalledTimes(2)
  // What was typed is gone: the form is back at the (reloaded) targets.
  expect(screen.getByLabelText('Barbell Squat: weight (lb)')).toHaveValue(132.3)
})

it('does not save a workout with no sets, and keeps what was typed when saving fails', async () => {
  vi.spyOn(api, 'logWorkout').mockRejectedValue(new Error('Failed to fetch'))
  api.getPlan.mockResolvedValue({ ...PLAN, days: [{ name: 'Full Body A', slots: [PUSHUPS] }] })
  render(<Train units="metric" />)
  await user.clear(await screen.findByLabelText('Pushups: set 1 reps'))
  await user.clear(screen.getByLabelText('Pushups: set 2 reps'))
  await user.click(saveNextWorkout())
  expect(screen.getByRole('alert')).toHaveTextContent('Enter the reps for at least one set.')
  expect(api.logWorkout).not.toHaveBeenCalled()

  await user.type(screen.getByLabelText('Pushups: set 1 reps'), '12')
  await user.click(saveNextWorkout())
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  expect(screen.getByLabelText('Pushups: set 1 reps')).toHaveValue(12)
})

it('lists recent workouts and removes one', async () => {
  vi.spyOn(api, 'deleteWorkout').mockResolvedValue(null)
  render(<Train units="metric" />)
  const dec9 = formatDay('2026-12-09')
  const rows = within(await screen.findByRole('list', { name: 'Recent workouts' })).getAllByRole('listitem')
  expect(rows.map((row) => row.textContent)).toEqual([`${dec9}Full Body B✕`])
  expect(api.getWorkouts).toHaveBeenCalledWith(5)

  await user.click(screen.getByRole('button', { name: `Remove Full Body B from ${dec9}` }))
  expect(api.deleteWorkout).toHaveBeenCalledWith(4)
  await vi.waitFor(() => expect(status()).toHaveTextContent(`✓ Removed the workout from ${dec9}.`))
})

it('rebuilds the plan on request', async () => {
  vi.spyOn(api, 'rebuildPlan').mockResolvedValue({ ...PLAN, next_day: 'Full Body B' })
  render(<Train units="metric" />)
  await user.click(await screen.findByRole('button', { name: 'Rebuild my plan' }))
  expect(await screen.findByRole('heading', { name: 'Next workout: Full Body B' })).toBeInTheDocument()
  expect(status()).toHaveTextContent('Plan rebuilt from your preferences and ratings.')
})

it('says why when the plan cannot be loaded', async () => {
  api.getPlan.mockRejectedValue(refused(409, 'No plan fits your equipment and thumbs-downs yet.'))
  render(<Train units="metric" />)
  expect(await screen.findByRole('alert')).toHaveTextContent('No plan fits your equipment and thumbs-downs yet.')
  expect(screen.queryByText('Loading your plan…')).not.toBeInTheDocument()
})
