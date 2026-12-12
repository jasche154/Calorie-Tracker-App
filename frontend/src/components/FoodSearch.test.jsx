import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import FoodSearch from './FoodSearch'

const YOGURT = { id: 7, name: 'Greek Yogurt', brand: 'Fage', calories: 97, protein: 9, carbs: 3.9, fat: 5 }

async function searchFor(user) {
  vi.spyOn(api, 'searchFoods').mockResolvedValue({ query: 'yogurt', source: 'api', results: [YOGURT] })
  await user.type(screen.getByLabelText('Search foods'), 'yogurt')
  await user.click(screen.getByRole('button', { name: 'Search' }))
  return screen.findByRole('button', { name: 'Add' })
}

describe('adding a food from search', () => {
  let user
  let onLogged
  beforeEach(() => {
    user = userEvent.setup()
    onLogged = vi.fn()
    render(<FoodSearch date="2026-12-11" onLogged={onLogged} />)
  })

  it('blocks a second add while the first is in flight, then confirms in the row', async () => {
    let finish
    vi.spyOn(api, 'addLog').mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const add = await searchFor(user)

    await user.click(add)
    const pending = screen.getByRole('button', { name: 'Adding…' })
    expect(pending).toHaveAttribute('aria-disabled', 'true')
    await user.click(pending)
    // Editing the amount mid-request must not re-open the double add.
    await user.type(screen.getByLabelText('Grams of Greek Yogurt'), '5')
    await user.click(screen.getByRole('button', { name: 'Adding…' }))
    expect(api.addLog).toHaveBeenCalledOnce()
    expect(api.addLog).toHaveBeenCalledWith({ date: '2026-12-11', food_id: 7, grams: 100 })

    finish({})
    expect(await screen.findByText("✓ Added 100 g to today's log")).toHaveAttribute('role', 'status')
    expect(onLogged).toHaveBeenCalledOnce()
  })

  it('shows a failed add next to the row and does not report success', async () => {
    vi.spyOn(api, 'addLog').mockRejectedValue(new Error('Food not found'))
    await user.click(await searchFor(user))
    expect(await screen.findByRole('alert')).toHaveTextContent('Food not found')
    expect(onLogged).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Add' })).toHaveAttribute('aria-disabled', 'false')
  })

  it('labels every custom-food field', async () => {
    await user.click(screen.getByRole('button', { name: '+ Create custom food' }))
    for (const label of ['Food name', 'Calories (kcal)', 'Protein (g)', 'Carbs (g)', 'Fat (g)']) {
      expect(screen.getByLabelText(label)).toBeInTheDocument()
    }
  })
})
