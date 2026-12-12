import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import ThisWeek from './ThisWeek'

const KEEP_GOING = {
  kind: 'keep_going', text: 'Keep going.',
  reason: 'What you are doing is working as planned. There is nothing to change this week.', guidelines: [],
}
const PROTEIN = {
  kind: 'protein', text: 'Add one protein-rich food to a meal you already eat.',
  reason: 'On the days you logged, protein averaged 110 g against a target of 163 g.',
  guidelines: ['protein_g_per_kg_cut'],
}
const WEEK = {
  start: '2026-12-05', end: '2026-12-11',
  summary: {
    days: 7, days_logged: 5,
    calories: { average: 2100, target: 2289 }, protein: { average: 110, target: 163 },
    weight_change_kg: -0.4, workouts: { done: 2, planned: 3 },
  },
  suggestion: PROTEIN,
  estimate: {
    low_kcal: 2300, high_kcal: 2800, guidelines: ['kcal_per_kg_fat'],
    note: 'A rough estimate of your maintenance calories. It does not change your targets.',
  },
}
const NEW_ACCOUNT = {
  start: '2026-12-05', end: '2026-12-11',
  summary: {
    days: 7, days_logged: 0, calories: { average: null, target: 2289 }, protein: { average: null, target: 163 },
    weight_change_kg: null, workouts: null,
  },
  suggestion: {
    kind: 'log_more', text: 'Log your food on a few more days.',
    reason: 'Nothing is logged so far. From 3 days there is enough to say something useful about your week.',
    guidelines: [],
  },
  estimate: null,
}
const GUIDELINE = {
  key: 'protein_g_per_kg_cut', topic: 'protein_intake', value: 2.2, unit: 'g/kg/day', safe_min: 1.6, safe_max: 3.1,
  summary: 'A higher protein intake helps keep muscle while dieting.', applies_to: 'adults', evidence: 'cited',
  sources: [],
}
const serve = (week) => vi.spyOn(api, 'getCheckin').mockResolvedValue(week)

it('puts the week in a few plain numbers, with one suggestion and the estimate', async () => {
  serve(WEEK)
  render(<ThisWeek units="metric" refreshKey={0} />)

  const card = await screen.findByRole('region', { name: 'This week' })
  expect(within(card).getByText(/The last 7 days, Sat 5 Dec to Fri 11 Dec/)).toBeInTheDocument()
  const facts = within(card).getAllByRole('listitem').map((item) => item.textContent)
  expect(facts).toEqual([
    'Food logged on 5 of 7 days.',
    'Calories averaged 2,100 on those days (target 2,289).',
    'Protein averaged 110 g (target 163 g).',
    'Weight trend down 0.4 kg from the week before.',
    '2 of 3 planned workouts done.',
  ])
  expect(within(card).getByText('One thing to try')).toBeInTheDocument()
  expect(within(card).getByText(PROTEIN.text)).toBeInTheDocument()
  expect(within(card).getByText(PROTEIN.reason)).toBeInTheDocument()
  expect(within(card).getByRole('heading', { name: 'What your own data suggests' })).toBeInTheDocument()
  expect(within(card).getByText(/Maintenance of roughly/).textContent).toBe('Maintenance of roughly 2,300 to 2,800 kcal a day.')
  expect(within(card).getByText(WEEK.estimate.note)).toBeInTheDocument()
  // A card on the page, not a pop-up: nothing modal, nothing to dismiss.
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
})

it.each([
  [-0.4, 'imperial', 'Weight trend down 0.9 lb from the week before.'],
  [0.5, 'metric', 'Weight trend up 0.5 kg from the week before.'],
  [0.02, 'metric', 'Weight trend steady against the week before.'],
])('shows a weight change of %s kg in %s units', async (change, units, text) => {
  serve({ ...WEEK, summary: { ...WEEK.summary, weight_change_kg: change } })
  render(<ThisWeek units={units} refreshKey={0} />)
  expect(await screen.findByText((_, element) => element.tagName === 'LI' && element.textContent === text)).toBeInTheDocument()
})

it('has a sensible empty state for a new account', async () => {
  serve(NEW_ACCOUNT)
  render(<ThisWeek units="metric" refreshKey={0} />)

  const card = await screen.findByRole('region', { name: 'This week' })
  expect(within(card).getByText(/Nothing to sum up yet/)).toBeInTheDocument()
  expect(within(card).queryByRole('list')).not.toBeInTheDocument()
  expect(within(card).getByText('Log your food on a few more days.')).toBeInTheDocument()
  expect(within(card).queryByRole('button', { name: /Sources/ })).not.toBeInTheDocument()
  expect(within(card).queryByText(/What your own data suggests/)).not.toBeInTheDocument()
})

it('leaves out what the server left out: no weight line, workouts or estimate', async () => {
  serve({ ...WEEK, summary: { ...WEEK.summary, weight_change_kg: null, workouts: null }, suggestion: KEEP_GOING, estimate: null })
  render(<ThisWeek units="metric" refreshKey={0} />)

  const card = await screen.findByRole('region', { name: 'This week' })
  expect(within(card).getAllByRole('listitem')).toHaveLength(3)
  expect(within(card).queryByText(/Weight trend/)).not.toBeInTheDocument()
  expect(within(card).queryByText(/workouts/)).not.toBeInTheDocument()
  expect(within(card).getByText('Nothing to change')).toBeInTheDocument()
  expect(within(card).getByText('Keep going.')).toBeInTheDocument()
})

it('opens the sources behind a suggestion that rests on a guideline, and returns focus on close', async () => {
  const user = userEvent.setup()
  serve(WEEK)
  vi.spyOn(api, 'getGuideline').mockResolvedValue(GUIDELINE)
  render(<ThisWeek units="metric" refreshKey={0} />)

  const link = await screen.findByRole('button', { name: 'Sources for this suggestion' })
  expect(link).toHaveTextContent('Sources')
  await user.click(link)

  const panel = await screen.findByRole('region', { name: 'Sources for this suggestion' })
  expect(api.getGuideline).toHaveBeenCalledWith('protein_g_per_kg_cut')
  expect(await within(panel).findByText(GUIDELINE.summary)).toBeInTheDocument()
  await user.click(within(panel).getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('region', { name: 'Sources for this suggestion' })).not.toBeInTheDocument()
  expect(link).toHaveFocus()
})

it('says so quietly when the summary cannot be loaded, without an alert', async () => {
  vi.spyOn(api, 'getCheckin').mockRejectedValue(new Error('Failed to fetch'))
  render(<ThisWeek units="metric" refreshKey={0} />)
  expect(await screen.findByText("This week's summary could not be loaded: Failed to fetch")).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('reloads when something was logged', async () => {
  serve(NEW_ACCOUNT)
  const { rerender } = render(<ThisWeek units="metric" refreshKey={0} />)
  await screen.findByText(/Nothing to sum up yet/)
  api.getCheckin.mockResolvedValue(WEEK)
  rerender(<ThisWeek units="metric" refreshKey={1} />)
  expect(await screen.findByText(PROTEIN.text)).toBeInTheDocument()
  expect(api.getCheckin).toHaveBeenCalledTimes(2)
})

it('keeps what it already showed when a refresh fails', async () => {
  serve(WEEK)
  const { rerender } = render(<ThisWeek units="metric" refreshKey={0} />)
  await screen.findByText(PROTEIN.text)
  api.getCheckin.mockRejectedValue(new Error('Failed to fetch'))
  rerender(<ThisWeek units="metric" refreshKey={1} />)
  expect(await screen.findByText('This could not be refreshed: Failed to fetch')).toBeInTheDocument()
  expect(screen.getByText(PROTEIN.text)).toBeInTheDocument()
})

it('shows no suggestion when the server has nothing to suggest yet', async () => {
  serve({ ...NEW_ACCOUNT, suggestion: { kind: 'nothing_yet', text: 'Nothing to suggest yet.', reason: 'Later.', guidelines: [] } })
  render(<ThisWeek units="metric" refreshKey={0} />)
  await screen.findByText(/Nothing to sum up yet/)
  expect(screen.queryByText('Nothing to suggest yet.')).not.toBeInTheDocument()
  expect(screen.queryByText('Nothing to change')).not.toBeInTheDocument()
})
