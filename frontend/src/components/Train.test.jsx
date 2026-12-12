import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { api, formatDay, today } from '../api'
import Train from './Train'

const exercise = (id, name) => ({
  id, name, cues: [`${name} cue one`, `${name} cue two`], instructions: [], primary_muscles: [], equipment: 'barbell',
  images: [], demo_url: `https://www.youtube.com/results?search_query=${id}`,
})
const ADD_5_KG = 'Every set reached 12 reps, so add 5 kg and aim for 8. Small jumps you can repeat beat big ones.'
// Last time: 135 lb (61.24 kg) for 12, 12, 12, so the planner moves up one lower-body step.
const SQUAT = {
  slot_id: 'd1s1', pattern: 'squat', exercise_id: 'Barbell_Squat', sets: 3, rep_min: 8, rep_max: 12,
  exercise: exercise('Barbell_Squat', 'Barbell Squat'), rating: null,
  targets: { weight_kg: 66.24, target_reps: [8, 8, 8], message: ADD_5_KG, reason: 'add_weight', step_kg: 5 },
}
const PUSHUPS = {
  slot_id: 'd1s2', pattern: 'push_horizontal', exercise_id: 'Pushups', sets: 2, rep_min: 8, rep_max: 12,
  exercise: exercise('Pushups', 'Pushups'), rating: 'up',
  targets: { weight_kg: null, target_reps: [10, 9], message: 'Stay at the same load and aim for one more rep.', reason: 'add_rep', step_kg: 0 },
}
const LUNGE = {
  slot_id: 'd2s1', pattern: 'lunge', exercise_id: 'Lunge', sets: 2, rep_min: 10, rep_max: 15,
  exercise: exercise('Lunge', 'Walking Lunge'), rating: null,
  targets: { weight_kg: null, target_reps: [11, 11], message: 'Starting light is fine.', reason: 'start', step_kg: 0 },
}
const GOBLET = { ...SQUAT, exercise_id: 'Goblet_Squat', exercise: exercise('Goblet_Squat', 'Goblet Squat') }
const PLAN = {
  days: [{ name: 'Full Body A', slots: [SQUAT, PUSHUPS] }, { name: 'Full Body B', slots: [LUNGE] }],
  notes: [], settings: { is_minor: false }, next_day: 'Full Body A', rebuilt_because: null, built_at: '2026-12-01T10:00:00',
}
const WITH_GOBLET = { ...PLAN, days: [{ name: 'Full Body A', slots: [GOBLET, PUSHUPS] }, PLAN.days[1]] }
const CONSISTENCY = { sessions_this_week: 1, target_sessions: 2, streak_weeks: 0, message: '1 of 3 done this week. Every session counts.' }
const WORKOUT = { id: 4, date: '2026-12-09', day_name: 'Full Body B', exercises: [] }
const status = () => screen.getByRole('status')
// jsdom also renders the days that are closed, so name the form.
const nextWorkout = () => within(screen.getByRole('form', { name: 'Log Full Body A' }))
const saveButton = () => nextWorkout().queryByRole('button', { name: /^Save workout/ })
const refused = (code, message) => Object.assign(new Error(message), { status: code })

let user
beforeEach(() => {
  user = userEvent.setup()
  localStorage.clear()
  vi.spyOn(api, 'getPlan').mockResolvedValue(PLAN)
  vi.spyOn(api, 'getConsistency').mockResolvedValue(CONSISTENCY)
  vi.spyOn(api, 'getWorkouts').mockResolvedValue([WORKOUT])
})

it('puts the next workout first, with a step up a gym can load in pounds', async () => {
  render(<Train units="imperial" />)
  expect(await screen.findByRole('heading', { name: 'Next workout: Full Body A' })).toBeInTheDocument()

  expect(screen.getByText('3 sets × 8–12 reps')).toBeInTheDocument()
  // 135 lb last time and a 5 kg step: 145 lb, not the 146 lb a plain conversion gives.
  expect(screen.getByText('Next: 145 lb × 8, 8, 8 reps.')).toBeInTheDocument()
  expect(screen.getByText('Every set reached 12 reps, so add 10 lb and aim for 8. Small jumps you can repeat beat big ones.')).toBeInTheDocument()
  expect(screen.getByText('Next: 10, 9 reps.')).toBeInTheDocument() // no added weight
  const cues = within(screen.getByRole('list', { name: 'What to focus on in Barbell Squat' })).getAllByRole('listitem')
  expect(cues.map((cue) => cue.textContent)).toEqual(['Barbell Squat cue one', 'Barbell Squat cue two'])
  expect(screen.getByLabelText('Pushups: weight (lb)')).toHaveValue(null)
  // The other days wait below, closed.
  expect(screen.getByText('Full Body B', { selector: 'summary' }).closest('details')).not.toHaveAttribute('open')
})

it("shows the planner's own advice in kg", async () => {
  render(<Train units="metric" />)
  expect(await screen.findByText('Next: 66.2 kg × 8, 8, 8 reps.')).toBeInTheDocument()
  expect(screen.getByText(ADD_5_KG)).toBeInTheDocument()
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
  expect(status()).toBeEmptyDOMElement()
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

it('says once why the plan was rebuilt, and not again for the same build', async () => {
  const reason = 'Your plan was rebuilt because your equipment changed.'
  api.getPlan.mockResolvedValue({ ...PLAN, rebuilt_because: reason, built_at: '2026-12-10T09:00:00' })
  const first = render(<Train units="metric" />)
  await vi.waitFor(() => expect(status()).toHaveTextContent(reason))
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  first.unmount()

  render(<Train units="metric" />)
  await screen.findByRole('heading', { name: 'Next workout: Full Body A' })
  expect(status()).toBeEmptyDOMElement()
})

it('swaps the exercise on screen and says what it became', async () => {
  vi.spyOn(api, 'swapExercise').mockResolvedValue(WITH_GOBLET)
  render(<Train units="metric" />)
  const swap = await screen.findByRole('button', { name: 'Swap Barbell Squat for another exercise' })
  api.getPlan.mockResolvedValue(WITH_GOBLET)
  await user.click(swap)

  // The exercise goes along with the slot, so a page that is out of date cannot swap the wrong one.
  expect(api.swapExercise).toHaveBeenCalledWith('d1s1', 'Barbell_Squat')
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

it('loads the current plan and says so when a swap comes from a page that is out of date', async () => {
  vi.spyOn(api, 'swapExercise').mockRejectedValue(refused(409, 'Your plan has changed since this page loaded.'))
  render(<Train units="metric" />)
  const swap = await screen.findByRole('button', { name: 'Swap Barbell Squat for another exercise' })
  api.getPlan.mockResolvedValue(WITH_GOBLET)
  await user.click(swap)

  expect(await screen.findByRole('heading', { name: 'Goblet Squat' })).toBeInTheDocument()
  expect(status()).toHaveTextContent('Your plan has changed since this page loaded.')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('does not take another change while the reload after the last one is still loading', async () => {
  vi.spyOn(api, 'rateExercise').mockResolvedValue({ message: null })
  vi.spyOn(api, 'swapExercise').mockResolvedValue(WITH_GOBLET)
  let answerSlowReload
  render(<Train units="metric" />)
  const like = await screen.findByRole('button', { name: 'I like Pushups' })

  api.getPlan.mockReturnValueOnce(new Promise((resolve) => { answerSlowReload = resolve })).mockResolvedValue(WITH_GOBLET)
  await user.click(like) // its reload is the slow one
  await vi.waitFor(() => expect(status()).toHaveTextContent('Cleared your rating of Pushups.'))
  // What is on screen is about to be replaced, so nothing on it can be acted on yet.
  await user.click(screen.getByRole('button', { name: 'Swap Barbell Squat for another exercise' }))
  expect(api.swapExercise).not.toHaveBeenCalled()

  await act(async () => answerSlowReload(PLAN))
  await user.click(screen.getByRole('button', { name: 'Swap Barbell Squat for another exercise' }))
  expect(await screen.findByRole('heading', { name: 'Goblet Squat' })).toBeInTheDocument()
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

it('records nothing that was not entered: no reps are filled in, and there is nothing to save', async () => {
  vi.spyOn(api, 'logWorkout').mockResolvedValue({ id: 5 })
  render(<Train units="imperial" />)
  // The target is only a hint in each field; the weight to load is filled in.
  const firstSet = await screen.findByLabelText('Barbell Squat: set 1 reps')
  expect(firstSet).toHaveValue(null)
  expect(firstSet).toHaveAttribute('placeholder', '8')
  expect(screen.getByLabelText('Barbell Squat: weight (lb)')).toHaveValue(145)
  expect(saveButton()).not.toBeInTheDocument()

  // Enter in a field submits a form even without a button.
  await user.type(screen.getByLabelText('Barbell Squat: weight (lb)'), '{Enter}')
  expect(api.logWorkout).not.toHaveBeenCalled()
})

it('fills an exercise in as planned in one tap, and saves only the exercises that were done', async () => {
  vi.spyOn(api, 'logWorkout').mockResolvedValue({ id: 5 })
  render(<Train units="imperial" />)
  await user.click(await screen.findByRole('button', { name: 'Did it as planned: Barbell Squat' }))
  expect(screen.getByLabelText('Barbell Squat: set 1 reps')).toHaveValue(8)
  expect(screen.getByLabelText('Barbell Squat: set 3 reps')).toHaveValue(8)
  // What actually happened: one rep short on the second set, and no third set.
  await user.clear(screen.getByLabelText('Barbell Squat: set 2 reps'))
  await user.type(screen.getByLabelText('Barbell Squat: set 2 reps'), '7')
  await user.clear(screen.getByLabelText('Barbell Squat: set 3 reps'))
  expect(saveButton()).toHaveTextContent('Save workout (1 of 2 exercises)')
  await user.click(saveButton())

  // Pushups were never touched, so they are not in the log.
  expect(api.logWorkout).toHaveBeenCalledWith({
    date: today(), day_name: 'Full Body A',
    exercises: [{ exercise_id: 'Barbell_Squat', sets: [{ weight_kg: 65.77, reps: 8 }, { weight_kg: 65.77, reps: 7 }] }],
  })
  await vi.waitFor(() => expect(status()).toHaveTextContent('✓ Saved Full Body A. Nice work.'))
  expect(api.getPlan).toHaveBeenCalledTimes(2)
  // The form is empty again for next time.
  expect(screen.getByLabelText('Barbell Squat: set 1 reps')).toHaveValue(null)
  expect(saveButton()).not.toBeInTheDocument()
})

it('logs bodyweight work without a weight, and keeps what was typed when saving fails', async () => {
  vi.spyOn(api, 'logWorkout').mockRejectedValueOnce(new Error('Failed to fetch')).mockRejectedValueOnce(
    refused(409, 'That day already has 10 workouts. Remove one to log another.'),
  )
  render(<Train units="metric" />)
  await user.type(await screen.findByLabelText('Pushups: set 1 reps'), '12')
  await user.click(saveButton())
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  expect(api.logWorkout).toHaveBeenCalledWith({
    date: today(), day_name: 'Full Body A', exercises: [{ exercise_id: 'Pushups', sets: [{ weight_kg: null, reps: 12 }] }],
  })
  expect(screen.getByLabelText('Pushups: set 1 reps')).toHaveValue(12)

  // A full day is said calmly, and what was typed is still there.
  await user.click(saveButton())
  await vi.waitFor(() => expect(status()).toHaveTextContent('That day already has 10 workouts.'))
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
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
  const rebuild = await screen.findByRole('button', { name: 'Rebuild my plan' })
  api.getPlan.mockResolvedValue({ ...PLAN, next_day: 'Full Body B' })
  await user.click(rebuild)
  expect(await screen.findByRole('heading', { name: 'Next workout: Full Body B' })).toBeInTheDocument()
  expect(status()).toHaveTextContent('Plan rebuilt from your preferences and ratings.')
})

it('says why when the plan cannot be loaded', async () => {
  api.getPlan.mockRejectedValue(new Error('Failed to fetch'))
  render(<Train units="metric" />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  expect(screen.queryByText('Loading your plan…')).not.toBeInTheDocument()
})

it('keeps the buttons off until the screen shows the result of a swap', async () => {
  vi.spyOn(api, 'swapExercise').mockResolvedValue(WITH_GOBLET)
  render(<Train units="metric" />)
  const swap = await screen.findByRole('button', { name: 'Swap Barbell Squat for another exercise' })
  let finishReload
  api.getPlan.mockReturnValue(new Promise((resolve) => { finishReload = resolve }))

  await user.click(swap)
  await vi.waitFor(() => expect(api.swapExercise).toHaveBeenCalledOnce())
  // The old card is still on screen while the new plan loads: a second tap must not act on it.
  expect(swap).toBeDisabled()
  await user.click(swap)
  expect(api.swapExercise).toHaveBeenCalledOnce()

  await act(async () => finishReload(WITH_GOBLET))
  expect(await screen.findByRole('button', { name: 'Swap Goblet Squat for another exercise' })).toBeEnabled()
})

it('still shows the plan when the streak line and the recent log cannot be loaded', async () => {
  api.getConsistency.mockRejectedValue(new Error('Failed to fetch'))
  api.getWorkouts.mockRejectedValue(new Error('Failed to fetch'))
  render(<Train units="metric" />)
  expect(await screen.findByRole('heading', { name: 'Next workout: Full Body A' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.getByText(/could not be refreshed just now/)).toBeInTheDocument()
})

it('keeps the recent workouts on screen when their refresh fails after a save', async () => {
  vi.spyOn(api, 'rebuildPlan').mockResolvedValue(PLAN)
  render(<Train units="metric" />)
  expect(await screen.findByRole('heading', { name: 'Recent workouts' })).toBeInTheDocument()
  api.getWorkouts.mockRejectedValue(new Error('Failed to fetch'))

  await user.click(screen.getByRole('button', { name: 'Rebuild my plan' }))

  expect(await screen.findByText(/could not be refreshed just now/)).toBeInTheDocument()
  // Still listed: an empty list here would make the last workout look lost.
  expect(screen.getByRole('heading', { name: 'Recent workouts' })).toBeInTheDocument()
})

it('says the page may be out of date when a reload fails, and clears that once one works', async () => {
  vi.spyOn(api, 'rebuildPlan').mockResolvedValue(PLAN)
  render(<Train units="metric" />)
  const rebuild = await screen.findByRole('button', { name: 'Rebuild my plan' })
  api.getPlan.mockRejectedValueOnce(new Error('Failed to fetch'))
  await user.click(rebuild)
  expect(await screen.findByRole('alert')).toHaveTextContent('may be out of date: Failed to fetch')

  await user.click(screen.getByRole('button', { name: 'Rebuild my plan' }))
  await vi.waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
})
