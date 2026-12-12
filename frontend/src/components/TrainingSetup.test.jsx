import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api'
import TrainingSetup from './TrainingSetup'

const UNSET = { focus: 'everything', experience: 'beginner', days_per_week: 3, equipment: ['bodyweight'], is_set: false }

let user
let onSaved
beforeEach(() => {
  user = userEvent.setup()
  onSaved = vi.fn()
  vi.spyOn(api, 'saveTrainingPrefs').mockImplementation(async (prefs) => ({ ...prefs, is_set: true }))
})

it('starts every question at its default, so Continue alone is enough', async () => {
  render(<TrainingSetup prefs={UNSET} isOnboarding onSaved={onSaved} onSkip={() => {}} />)
  expect(screen.getByRole('group', { name: 'What do you want to use this for?' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Everything' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByLabelText('Lifting experience')).toHaveValue('beginner')
  expect(screen.getByLabelText('Training days a week')).toHaveValue('3')

  await user.click(screen.getByRole('button', { name: 'Continue' }))
  const defaults = { focus: 'everything', experience: 'beginner', days_per_week: 3, equipment: ['bodyweight'] }
  expect(api.saveTrainingPrefs).toHaveBeenCalledWith(defaults)
  expect(onSaved).toHaveBeenCalledWith({ ...defaults, is_set: true })
})

it('asks nothing about training from someone who is here for nutrition', async () => {
  render(<TrainingSetup prefs={UNSET} isOnboarding onSaved={onSaved} onSkip={() => {}} />)
  await user.click(screen.getByRole('button', { name: 'Nutrition' }))
  expect(screen.queryByLabelText('Lifting experience')).not.toBeInTheDocument()
  expect(screen.queryByRole('group', { name: 'Equipment you have' })).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(api.saveTrainingPrefs).toHaveBeenCalledWith(expect.objectContaining({ focus: 'nutrition' }))
})

it('saves the experience, days and equipment that were chosen', async () => {
  render(<TrainingSetup prefs={UNSET} isOnboarding onSaved={onSaved} onSkip={() => {}} />)
  await user.click(screen.getByRole('button', { name: 'Workouts' }))
  await user.selectOptions(screen.getByLabelText('Lifting experience'), 'intermediate')
  await user.selectOptions(screen.getByLabelText('Training days a week'), '4')
  await user.click(screen.getByLabelText('Dumbbells'))
  await user.click(screen.getByLabelText('Barbell'))
  await user.click(screen.getByLabelText('Barbell')) // changed their mind
  await user.click(screen.getByRole('button', { name: 'Continue' }))

  expect(api.saveTrainingPrefs).toHaveBeenCalledWith({
    focus: 'workouts', experience: 'intermediate', days_per_week: 4, equipment: ['bodyweight', 'dumbbell'],
  })
})

it('can be skipped without saving anything', async () => {
  const onSkip = vi.fn()
  render(<TrainingSetup prefs={UNSET} isOnboarding onSaved={onSaved} onSkip={onSkip} />)
  await user.click(screen.getByRole('button', { name: 'Skip for now' }))
  expect(onSkip).toHaveBeenCalled()
  expect(api.saveTrainingPrefs).not.toHaveBeenCalled()
})

it('later, in settings, shows what was chosen and confirms a change', async () => {
  const chosen = { ...UNSET, focus: 'workouts', equipment: ['bodyweight', 'barbell'], is_set: true }
  render(<TrainingSetup prefs={chosen} onSaved={onSaved} />)
  expect(screen.getByRole('button', { name: 'Workouts' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByLabelText('Barbell')).toBeChecked()
  expect(screen.queryByRole('button', { name: 'Skip for now' })).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('✓ Saved')).toHaveAttribute('role', 'status')
})

it('says why when saving fails, and still works when the choices could not be loaded', async () => {
  api.saveTrainingPrefs.mockRejectedValue(new Error('Failed to fetch'))
  render(<TrainingSetup prefs={null} onSaved={onSaved} />)
  expect(screen.getByRole('button', { name: 'Everything' })).toHaveAttribute('aria-pressed', 'true')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  expect(onSaved).not.toHaveBeenCalled()
})
