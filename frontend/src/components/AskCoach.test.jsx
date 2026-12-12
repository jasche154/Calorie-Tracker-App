import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import AskCoach from './AskCoach'

const NOTICE = 'AI-generated, general information, not medical advice.'
const answerWith = (answer) => ({ answer, notice: 'AI-generated, general information, not medical advice' })

it('asks one question and shows the one answer, with the AI notice always visible', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'askCoach').mockResolvedValue(answerWith('Add a pot of yogurt to breakfast.'))
  render(<AskCoach />)
  expect(screen.getByText(NOTICE)).toBeInTheDocument()

  await user.type(screen.getByLabelText('Your question'), '  More protein at breakfast?  ')
  await user.click(screen.getByRole('button', { name: 'Ask' }))

  expect(await screen.findByText('Add a pot of yogurt to breakfast.')).toBeInTheDocument()
  expect(api.askCoach).toHaveBeenCalledExactlyOnceWith('More protein at breakfast?')
  expect(screen.getByRole('status')).toHaveTextContent('Add a pot of yogurt to breakfast.')
  expect(screen.getByText(NOTICE)).toBeInTheDocument()
})

it('replaces the old answer with the new one: nothing piles up', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'askCoach')
    .mockResolvedValueOnce(answerWith('First answer.'))
    .mockResolvedValueOnce(answerWith('Second answer.'))
  render(<AskCoach />)
  await user.type(screen.getByLabelText('Your question'), 'First question')
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  await screen.findByText('First answer.')

  await user.clear(screen.getByLabelText('Your question'))
  await user.type(screen.getByLabelText('Your question'), 'Second question{Enter}')

  expect(await screen.findByText('Second answer.')).toBeInTheDocument()
  expect(screen.queryByText('First answer.')).not.toBeInTheDocument()
})

it('shows the server\'s plain message when the coach cannot answer, and lets the person try again', async () => {
  const user = userEvent.setup()
  const down = Object.assign(new Error('The coach could not answer just now. Nothing was lost; try again in a little while.'), { status: 502 })
  vi.spyOn(api, 'askCoach').mockRejectedValueOnce(down).mockResolvedValueOnce(answerWith('Here now.'))
  render(<AskCoach />)
  await user.type(screen.getByLabelText('Your question'), 'More protein?')
  await user.click(screen.getByRole('button', { name: 'Ask' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('The coach could not answer just now.')
  expect(screen.getByLabelText('Your question')).toHaveValue('More protein?') // the question is still there
  expect(screen.getByRole('button', { name: 'Ask' })).toBeEnabled()

  await user.click(screen.getByRole('button', { name: 'Ask' }))
  expect(await screen.findByText('Here now.')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('sends one request however many times Ask is pressed, and bounds the question', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'askCoach').mockReturnValue(new Promise(() => {}))
  render(<AskCoach />)
  const input = screen.getByLabelText('Your question')
  expect(input).toBeRequired()
  expect(input).toHaveAttribute('maxlength', '500')
  expect(input).toHaveAttribute('minlength', '3')

  await user.type(input, 'More protein?{Enter}{Enter}')
  expect(screen.getByRole('button', { name: 'Asking…' })).toBeDisabled()
  expect(api.askCoach).toHaveBeenCalledOnce()
})

it('does not send a question that is too short once its spaces are trimmed', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'askCoach')
  render(<AskCoach />)
  await user.type(screen.getByLabelText('Your question'), '   a{Enter}')
  expect(await screen.findByRole('alert')).toHaveTextContent('at least 3 characters')
  expect(api.askCoach).not.toHaveBeenCalled()
})

it.each([403, 404])('tells the app when the coach is no longer available to this person (%i)', async (status) => {
  const user = userEvent.setup()
  vi.spyOn(api, 'askCoach').mockRejectedValue(Object.assign(new Error('Not available'), { status }))
  const onUnavailable = vi.fn()
  render(<AskCoach onUnavailable={onUnavailable} />)
  await user.type(screen.getByLabelText('Your question'), 'More protein?{Enter}')
  expect(await screen.findByRole('alert')).toHaveTextContent('Not available')
  expect(onUnavailable).toHaveBeenCalledOnce()
})
