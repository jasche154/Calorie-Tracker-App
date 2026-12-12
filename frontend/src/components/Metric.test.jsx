import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import Metric from './Metric'

it('opens and closes its explanation by click, Enter and Space', async () => {
  const user = userEvent.setup()
  render(<Metric name="tdee" metric={{ value: 2759, unit: 'kcal', why: 'BMR plus activity.' }} />)
  const card = screen.getByRole('button', { name: /Maintenance \(TDEE\)/ })
  expect(card).toHaveAttribute('aria-expanded', 'false')
  expect(card).toHaveAccessibleDescription('BMR plus activity.')

  await user.click(card)
  expect(card).toHaveAttribute('aria-expanded', 'true')
  expect(card).toHaveClass('is-open')

  await user.keyboard('{Enter}')
  expect(card).toHaveAttribute('aria-expanded', 'false')
  await user.keyboard(' ')
  expect(card).toHaveAttribute('aria-expanded', 'true')
})
