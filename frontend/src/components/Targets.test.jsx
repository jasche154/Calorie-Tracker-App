import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import Targets from './Targets'

const metric = (value, guidelines = []) => ({ value, unit: 'g', why: 'Why it matters.', guidelines })
const TARGETS = {
  calories: metric(2100, ['cut_pace_moderate']),
  protein: metric(150, ['protein_g_per_kg_cut', 'water_ml_per_kg']),
  fat: metric(63), carbs: metric(230), fiber: metric(29), water: metric(2.7),
  tdee: metric(2600), bmr: metric(1700), bmi: metric(24.7), weekly_change_kg: metric(-0.4),
}
const GUIDELINES = {
  protein_g_per_kg_cut: {
    key: 'protein_g_per_kg_cut', topic: 'protein_intake', value: 2.2, unit: 'g/kg/day', safe_min: 1.6, safe_max: 3.1,
    summary: 'A higher protein intake helps keep muscle while dieting.', applies_to: 'adults', evidence: 'cited',
    sources: [{
      pmid: '24092765', title: 'A systematic review of dietary protein during caloric restriction.',
      journal: 'International journal of sport nutrition', year: 2014, tier: 'systematic_review',
      url: 'https://pubmed.ncbi.nlm.nih.gov/24092765/',
    }],
  },
  water_ml_per_kg: {
    key: 'water_ml_per_kg', topic: 'hydration', value: 35, unit: 'ml/kg/day', safe_min: 25, safe_max: 45,
    summary: 'A common rule of thumb for adults.', applies_to: 'adults', evidence: 'convention', sources: [],
  },
  cut_pace_moderate: {
    key: 'cut_pace_moderate', topic: 'energy_deficit', value: 0.005, unit: 'fraction_of_bodyweight/week',
    safe_min: 0.0025, safe_max: 0.0075, summary: 'About half a percent a week.', applies_to: 'adults',
    evidence: 'cited', sources: [],
  },
  min_age: {
    key: 'min_age', topic: 'youth_dieting', value: 18, unit: 'years', safe_min: 18, safe_max: 18,
    summary: 'No deficit under 18.', applies_to: 'minors', evidence: 'cited', sources: [],
  },
}
const serveGuidelines = () => vi.spyOn(api, 'getGuideline').mockImplementation(async (key) => GUIDELINES[key])

it('offers Sources only on numbers that rest on a guideline', () => {
  render(<Targets targets={TARGETS} units="metric" />)
  expect(screen.getByRole('button', { name: 'Sources for Protein' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Sources for Calories' })).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^Sources for/ })).toHaveLength(2)
  // Targets from before the API named guidelines still render.
  const { guidelines: _unused, ...oldProtein } = TARGETS.protein
  render(<Targets targets={{ ...TARGETS, protein: oldProtein, calories: oldProtein }} units="metric" />)
  expect(screen.getAllByRole('button', { name: /^Sources for/ })).toHaveLength(2)
})

it('opens the guidelines behind a number with summary, range, kind of evidence and linked sources', async () => {
  const user = userEvent.setup()
  serveGuidelines()
  render(<Targets targets={TARGETS} units="metric" />)
  const card = screen.getByRole('button', { name: /^Protein/ })

  await user.click(screen.getByRole('button', { name: 'Sources for Protein' }))

  const panel = await screen.findByRole('region', { name: 'Sources for Protein' })
  expect(card).toHaveAttribute('aria-expanded', 'false') // the Sources button is not part of the card
  expect(within(panel).getByRole('heading', { name: 'Sources for Protein' })).toHaveFocus()
  expect(await within(panel).findByRole('heading', { name: '2.2 g per kg per day' })).toBeInTheDocument()
  expect(within(panel).getByText('A higher protein intake helps keep muscle while dieting.')).toBeInTheDocument()
  expect(within(panel).getByText(/Allowed range: 1.6 to 3.1 g per kg per day/)).toBeInTheDocument()
  expect(within(panel).getByText('Based on published research')).toBeInTheDocument()
  expect(within(panel).getByText('Based on research in adults.')).toBeInTheDocument()

  const link = within(panel).getByRole('link', { name: /A systematic review of dietary protein/ })
  expect(link).toHaveAttribute('href', 'https://pubmed.ncbi.nlm.nih.gov/24092765/')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noreferrer')
  expect(link).toHaveAccessibleName(/opens PubMed in a new tab/)
  expect(within(panel).getByText(/International journal of sport nutrition · 2014 · Systematic review/)).toBeInTheDocument()

  // The second guideline behind the same number is a convention, and says so.
  expect(within(panel).getByRole('heading', { name: '35 ml per kg per day' })).toBeInTheDocument()
  expect(within(panel).getByText('Rule of thumb')).toBeInTheDocument()
  expect(within(panel).getByText(/No single study sets this number/)).toBeInTheDocument()
  expect(within(panel).getByText(/does not judge whether a paper is right/)).toBeInTheDocument()
  expect(within(panel).getByText(/Citations from PubMed, U.S. National Library of Medicine/)).toBeInTheDocument()
  expect(api.getGuideline.mock.calls.map(([key]) => key)).toEqual(['protein_g_per_kg_cut', 'water_ml_per_kg'])
})

it('shows shares as percentages and fixed numbers as fixed', async () => {
  const user = userEvent.setup()
  serveGuidelines()
  render(<Targets targets={{ ...TARGETS, calories: metric(2100, ['cut_pace_moderate', 'min_age']) }} units="metric" />)
  await user.click(screen.getByRole('button', { name: 'Sources for Calories' }))
  expect(await screen.findByRole('heading', { name: '0.5% of bodyweight per week' })).toBeInTheDocument()
  expect(screen.getByText(/Allowed range: 0.25% to 0.75% of bodyweight per week/)).toBeInTheDocument()
  expect(screen.getByText('This number is fixed. The app never changes it.')).toBeInTheDocument()
  expect(screen.getByText('A rule for people under 18.')).toBeInTheDocument()
})

it('closes by keyboard and returns focus to the button that opened it', async () => {
  const user = userEvent.setup()
  serveGuidelines()
  render(<Targets targets={TARGETS} units="metric" />)
  const opener = screen.getByRole('button', { name: 'Sources for Protein' })
  opener.focus()
  await user.keyboard('{Enter}')
  await screen.findByRole('heading', { name: '2.2 g per kg per day' })

  await user.tab()
  expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
  await user.keyboard('{Enter}')

  expect(screen.queryByRole('region', { name: 'Sources for Protein' })).not.toBeInTheDocument()
  expect(opener).toHaveFocus()
})

it('switches to another number and says so when the sources cannot be loaded', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getGuideline').mockRejectedValue(new Error('Failed to fetch'))
  render(<Targets targets={TARGETS} units="metric" />)
  await user.click(screen.getByRole('button', { name: 'Sources for Protein' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The sources could not be loaded: Failed to fetch')

  serveGuidelines()
  await user.click(screen.getByRole('button', { name: 'Sources for Calories' }))
  expect(await screen.findByRole('heading', { name: '0.5% of bodyweight per week' })).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Sources for Protein' })).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('shows the sources that loaded when one behind the same number could not be', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getGuideline').mockImplementation(async (key) => {
    if (key === 'water_ml_per_kg') throw new Error('Failed to fetch')
    return GUIDELINES[key]
  })
  render(<Targets targets={TARGETS} units="metric" />)
  await user.click(screen.getByRole('button', { name: 'Sources for Protein' }))

  const panel = await screen.findByRole('region', { name: 'Sources for Protein' })
  expect(await within(panel).findByRole('heading', { name: '2.2 g per kg per day' })).toBeInTheDocument()
  expect(within(panel).getByRole('link', { name: /A systematic review of dietary protein/ })).toBeInTheDocument()
  expect(within(panel).getByRole('alert')).toHaveTextContent('One source behind this number could not be loaded. The rest are shown below.')
  expect(within(panel).queryByRole('heading', { name: '35 ml per kg per day' })).not.toBeInTheDocument()
})

it('closes for good and keeps the focus nearby when new targets leave the open number without sources', async () => {
  const user = userEvent.setup()
  serveGuidelines()
  const { rerender } = render(<Targets targets={TARGETS} units="metric" />)
  await user.click(screen.getByRole('button', { name: 'Sources for Protein' }))
  await screen.findByRole('heading', { name: '2.2 g per kg per day' })
  expect(screen.getByRole('heading', { name: 'Sources for Protein' })).toHaveFocus()

  // A new goal: protein no longer rests on a guideline, so its Sources button goes too.
  rerender(<Targets targets={{ ...TARGETS, protein: metric(120) }} units="metric" />)

  expect(screen.queryByRole('region', { name: 'Sources for Protein' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Sources for Protein' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^Protein/ })).toHaveFocus() // not dropped to the top of the page

  // The guidelines come back with a later change: the panel stays closed until asked for.
  rerender(<Targets targets={TARGETS} units="metric" />)
  expect(screen.queryByRole('region', { name: 'Sources for Protein' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Sources for Protein' })).toBeInTheDocument()
})

it('leaves the focus alone when the panel closes while the person is typing somewhere else', async () => {
  const user = userEvent.setup()
  serveGuidelines()
  const view = (targets) => (
    <>
      <label>Weight <input /></label>
      <Targets targets={targets} units="metric" />
    </>
  )
  const { rerender } = render(view(TARGETS))
  await user.click(screen.getByRole('button', { name: 'Sources for Protein' }))
  await screen.findByRole('heading', { name: '2.2 g per kg per day' })
  await user.click(screen.getByLabelText('Weight'))

  rerender(view({ ...TARGETS, protein: metric(120) }))

  expect(screen.queryByRole('region', { name: 'Sources for Protein' })).not.toBeInTheDocument()
  expect(screen.getByLabelText('Weight')).toHaveFocus()
})

it('clears the old sources and alert at once when the same number comes to rest on other guidelines', async () => {
  const user = userEvent.setup()
  let answerNewGuideline
  vi.spyOn(api, 'getGuideline').mockImplementation((key) => {
    if (key === 'water_ml_per_kg') return Promise.reject(new Error('Failed to fetch'))
    if (key === 'cut_pace_moderate') return new Promise((resolve) => { answerNewGuideline = () => resolve(GUIDELINES[key]) })
    return Promise.resolve(GUIDELINES[key])
  })
  const { rerender } = render(<Targets targets={TARGETS} units="metric" />)
  await user.click(screen.getByRole('button', { name: 'Sources for Protein' }))
  await screen.findByRole('heading', { name: '2.2 g per kg per day' })
  expect(screen.getByRole('alert')).toHaveTextContent('One source behind this number could not be loaded')

  // New targets: protein now rests on a different guideline, which is slow to load.
  rerender(<Targets targets={{ ...TARGETS, protein: metric(140, ['cut_pace_moderate']) }} units="metric" />)

  const panel = screen.getByRole('region', { name: 'Sources for Protein' })
  expect(within(panel).queryByRole('heading', { name: '2.2 g per kg per day' })).not.toBeInTheDocument()
  expect(within(panel).queryByRole('alert')).not.toBeInTheDocument()
  expect(within(panel).getByRole('status')).toHaveTextContent('Loading sources…')

  await act(async () => answerNewGuideline())
  expect(within(panel).getByRole('heading', { name: '0.5% of bodyweight per week' })).toBeInTheDocument()
})
