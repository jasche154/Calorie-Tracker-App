import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import DayNav from './DayNav'

const TODAY = '2026-12-11'

function setup(date) {
  const onChange = vi.fn()
  render(<DayNav date={date} today={TODAY} onChange={onChange} />)
  return onChange
}

it('steps to the previous and next day and jumps back to today', async () => {
  const onChange = setup('2026-12-01')
  await userEvent.click(screen.getByRole('button', { name: 'Previous day' }))
  await userEvent.click(screen.getByRole('button', { name: 'Next day' }))
  await userEvent.click(screen.getByRole('button', { name: 'Today' }))
  expect(onChange.mock.calls).toEqual([['2026-11-30'], ['2026-12-02'], [TODAY]])
})

it('cannot go past today, and says so without dropping focus', async () => {
  const onChange = setup(TODAY)
  for (const name of ['Next day', 'Today']) {
    const button = screen.getByRole('button', { name })
    expect(button).toHaveAttribute('aria-disabled', 'true')
    expect(button).toBeEnabled() // still focusable
    await userEvent.click(button)
  }
  expect(onChange).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Previous day' })).toHaveAttribute('aria-disabled', 'false')
})

it('cannot go before the first day the app accepts', async () => {
  const onChange = setup('2000-01-01')
  await userEvent.click(screen.getByRole('button', { name: 'Previous day' }))
  expect(onChange).not.toHaveBeenCalled()
})

it('takes a typed date inside the range and ignores one outside it', () => {
  const onChange = setup(TODAY)
  const field = screen.getByLabelText('Day to show')
  expect(field).toHaveAttribute('min', '2000-01-01')
  expect(field).toHaveAttribute('max', TODAY)

  fireEvent.change(field, { target: { value: '2026-11-02' } })
  fireEvent.change(field, { target: { value: '2026-12-25' } })
  fireEvent.change(field, { target: { value: '20000-01-01' } }) // as text this sorts inside the range
  fireEvent.change(field, { target: { value: '' } })
  expect(onChange.mock.calls).toEqual([['2026-11-02']])

  // Leaving the field puts the day that is actually shown back.
  fireEvent.blur(field)
  expect(field).toHaveValue(TODAY)
})
