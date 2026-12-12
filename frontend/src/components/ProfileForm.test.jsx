import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import ProfileForm from './ProfileForm'

const PROFILE = { id: 1, sex: 'male', age: 30, height_cm: 180, weight_kg: 81.7, activity: 'moderate', goal: 'cut', pace: 'moderate' }

const ADULT = { age: 30, is_minor: false }
const TEEN = { age: 16, is_minor: true }

function Harness({ profile = PROFILE, initialUnits = 'imperial', me = ADULT }) {
  const [units, setUnits] = useState(initialUnits)
  return <ProfileForm profile={profile} me={me} units={units} setUnits={setUnits} onSaved={() => {}} />
}

beforeEach(() => {
  vi.spyOn(api, 'calculate').mockRejectedValue(new Error('stop here'))
})

const sentProfile = () => api.calculate.mock.calls.at(-1)[0]

describe('ProfileForm units', () => {
  it('shows 182 cm as 6 ft 0 in, never 5 ft 12 in', () => {
    render(<Harness profile={{ ...PROFILE, height_cm: 182 }} />)
    expect(screen.getByLabelText('Height (ft)')).toHaveValue(6)
    expect(screen.getByLabelText('(in)')).toHaveValue(0)
  })

  it('sends the stored values unchanged when nothing was edited, even after switching units', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'kg / cm' }))
    expect(screen.getByLabelText('Height (cm)')).toHaveValue(180)
    await user.click(screen.getByRole('button', { name: 'lb / ft' }))
    await user.click(screen.getByRole('button', { name: 'Calculate' }))
    expect(sentProfile()).toMatchObject({ height_cm: 180, weight_kg: 81.7 })
  })

  it('converts only the field the user edits', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const weight = screen.getByLabelText('Weight (lb)')
    await user.clear(weight)
    await user.type(weight, '180')
    await user.click(screen.getByRole('button', { name: 'Calculate' }))
    expect(sentProfile()).toMatchObject({ height_cm: 180, weight_kg: 81.65 })
  })

  it('leaves the height empty after a unit switch when feet were cleared', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.clear(screen.getByLabelText('Height (ft)'))
    await user.click(screen.getByRole('button', { name: 'kg / cm' }))
    expect(screen.getByLabelText('Height (cm)')).toHaveValue(null)
  })
})

describe('ProfileForm height limits', () => {
  async function submitHeight(feet, inches) {
    const user = userEvent.setup()
    render(<Harness />)
    for (const [label, value] of [['Height (ft)', feet], ['(in)', inches]]) {
      await user.clear(screen.getByLabelText(label))
      await user.type(screen.getByLabelText(label), String(value))
    }
    await user.click(screen.getByRole('button', { name: 'Calculate' }))
  }

  it.each([[3, 3], [8, 3]])('blocks %i ft %i in before calling the API', async (feet, inches) => {
    await submitHeight(feet, inches)
    expect(screen.getByRole('alert')).toHaveTextContent('Height must be between 3 ft 4 in and 8 ft 2 in.')
    expect(api.calculate).not.toHaveBeenCalled()
  })

  it.each([[3, 4], [8, 2]])('lets %i ft %i in through', async (feet, inches) => {
    await submitHeight(feet, inches)
    expect(api.calculate).toHaveBeenCalledOnce()
  })
})

describe('ProfileForm pace labels', () => {
  it('says what a pace means in the chosen units', () => {
    render(<Harness profile={{ ...PROFILE, weight_kg: 80 }} initialUnits="metric" />)
    expect(screen.getByRole('option', { name: 'Moderate (about 0.4 kg a week)' })).toBeInTheDocument()
  })

  it('falls back to the percentage when there is no weight', () => {
    render(<Harness profile={null} />)
    expect(screen.getByRole('option', { name: 'Moderate (0.5% of body weight a week)' })).toBeInTheDocument()
  })

  it('falls back to the percentage when the amount would read 0.0', () => {
    // Slow bulk at 40 kg is 0.04 kg a week.
    render(<Harness profile={{ ...PROFILE, weight_kg: 40, goal: 'bulk' }} initialUnits="metric" />)
    expect(screen.getByRole('option', { name: 'Slow (0.1% of body weight a week)' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Moderate (about 0.1 kg a week)' })).toBeInTheDocument()
  })
})

describe('ProfileForm and age', () => {
  it('does not ask for an age and sends the one from the account', async () => {
    render(<Harness />)
    expect(screen.queryByLabelText('Age')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Calculate' }))
    expect(sentProfile().age).toBe(30)
  })

  it('offers no weight-loss goal or pace under 18 and says why', async () => {
    render(<Harness me={TEEN} />)
    expect(screen.queryByRole('button', { name: 'Lose fat' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Maintain' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText(/does not set weight-loss targets/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Build muscle' }))
    expect(screen.queryByLabelText('Pace')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Calculate' }))
    expect(sentProfile()).toMatchObject({ age: 16, goal: 'bulk' })
  })
})
