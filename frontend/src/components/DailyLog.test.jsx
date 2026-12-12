import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import DailyLog from './DailyLog'

const metric = (value) => ({ value, unit: '', why: '' })
const TARGETS = { calories: metric(2000), protein: metric(150), carbs: metric(200), fat: metric(60) }
const TODAY = '2026-12-11'
const LOG = {
  date: TODAY,
  totals: { calories: 330, protein: 62, carbs: 0, fat: 7.2 },
  entries: [{ id: 3, grams: 200, calories: 330, protein: 62, food: { id: 1, name: 'Chicken breast' } }],
}

it('keeps the entry and says why when a delete fails', async () => {
  vi.spyOn(api, 'deleteLog').mockRejectedValue(new Error('Failed to fetch'))
  const onChanged = vi.fn()
  render(<DailyLog log={LOG} today={TODAY} targets={TARGETS} onChanged={onChanged} />)

  await userEvent.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Could not remove that entry: Failed to fetch')
  expect(onChanged).not.toHaveBeenCalled()
  expect(screen.getByText('Chicken breast')).toBeInTheDocument()
})

it('drops the delete error once the log has been reloaded', async () => {
  vi.spyOn(api, 'deleteLog').mockRejectedValue(new Error('Failed to fetch'))
  const { rerender } = render(<DailyLog log={LOG} today={TODAY} targets={TARGETS} onChanged={() => {}} />)
  await userEvent.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))
  expect(await screen.findByRole('alert')).toBeInTheDocument()

  rerender(<DailyLog log={{ ...LOG }} today={TODAY} targets={TARGETS} onChanged={() => {}} />)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('refreshes the log after a successful delete', async () => {
  vi.spyOn(api, 'deleteLog').mockResolvedValue(null)
  const onChanged = vi.fn()
  render(<DailyLog log={LOG} today={TODAY} targets={TARGETS} onChanged={onChanged} />)
  await userEvent.click(screen.getByRole('button', { name: 'Remove Chicken breast' }))
  expect(onChanged).toHaveBeenCalledOnce()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('names the day in the heading once it is not today', () => {
  const { rerender } = render(<DailyLog log={LOG} today={TODAY} targets={TARGETS} onChanged={() => {}} />)
  expect(screen.getByRole('heading', { name: "Today's log" })).toBeInTheDocument()
  expect(screen.getByText('1670 kcal left')).toBeInTheDocument()

  rerender(<DailyLog log={{ ...LOG, date: '2026-12-07' }} today={TODAY} targets={TARGETS} onChanged={() => {}} />)
  expect(screen.getByRole('heading', { name: 'Mon 7 Dec' })).toBeInTheDocument()
})

describe('editing an amount in place', () => {
  const amountField = () => screen.getByLabelText('Amount of Chicken breast in grams')
  let user
  let onChanged
  beforeEach(() => {
    user = userEvent.setup()
    onChanged = vi.fn()
    render(<DailyLog log={LOG} today={TODAY} targets={TARGETS} onChanged={onChanged} />)
  })

  it('saves on Enter, shows that it is saving, and does not save again on blur', async () => {
    let finish
    vi.spyOn(api, 'editLog').mockReturnValue(new Promise((resolve) => { finish = resolve }))
    expect(amountField()).toHaveValue(200)

    await user.clear(amountField())
    await user.type(amountField(), '250{Enter}')
    expect(screen.getByRole('status')).toHaveTextContent('Saving…')
    expect(api.editLog).toHaveBeenCalledWith(3, { grams: 250 })

    finish({})
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalledOnce())
    await user.tab()
    expect(api.editLog).toHaveBeenCalledOnce()
    expect(screen.getByRole('status')).toBeEmptyDOMElement()
  })

  it('saves when the field is left', async () => {
    vi.spyOn(api, 'editLog').mockResolvedValue({})
    await user.clear(amountField())
    await user.type(amountField(), '120')
    await user.tab()
    expect(api.editLog).toHaveBeenCalledWith(3, { grams: 120 })
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalledOnce())
  })

  it('does nothing when the amount was not changed', async () => {
    vi.spyOn(api, 'editLog')
    await user.click(amountField())
    await user.tab()
    expect(api.editLog).not.toHaveBeenCalled()
  })

  it('puts the old amount back and says why next to the row when saving fails', async () => {
    vi.spyOn(api, 'editLog').mockRejectedValue(new Error('Failed to fetch'))
    await user.clear(amountField())
    await user.type(amountField(), '250{Enter}')

    const row = screen.getByRole('listitem')
    expect(await within(row).findByRole('alert')).toHaveTextContent('Could not change the amount: Failed to fetch')
    expect(amountField()).toHaveValue(200)
    expect(onChanged).not.toHaveBeenCalled()
  })

  it.each(['0', '5001', ''])('refuses the amount "%s" without calling the server', async (typed) => {
    vi.spyOn(api, 'editLog')
    await user.clear(amountField())
    if (typed) await user.type(amountField(), typed)
    await user.keyboard('{Enter}')
    expect(screen.getByRole('alert')).toHaveTextContent('Enter an amount above 0 and up to 5000 g.')
    expect(amountField()).toHaveValue(200)
    expect(api.editLog).not.toHaveBeenCalled()
  })
})
