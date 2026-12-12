import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import AiConsent from './AiConsent'

const DISCLOSURE = "Some of what you enter will be sent to Anthropic's Claude to answer your question: your question; "
  + "your goal and pace; your daily targets and calorie minimum; this week's summary (days you logged, "
  + "average calories and protein, weight trend, workouts done, the app's suggestion and its rough "
  + 'maintenance estimate); and your training choices. Your targets are worked out from your height, '
  + 'weight, age, sex and activity level, so they could be used to estimate those. '
  + 'A photo of a meal or a nutrition label is sent too, when you choose to have one read. '
  + 'Not your email or date of birth.'
const OFFERED = { available: true, opted_in: false, disclosure: DISCLOSURE }
const ON = { ...OFFERED, opted_in: true }

it('shows the exact disclosure and turns on only after it is ticked', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'aiOptIn').mockResolvedValue(ON)
  const onChanged = vi.fn()
  render(<AiConsent status={OFFERED} onChanged={onChanged} />)

  expect(screen.getByRole('heading', { name: 'AI coach' })).toBeInTheDocument()
  expect(screen.getByText(/The app works fully without it/)).toBeInTheDocument()
  const box = screen.getByRole('checkbox', { name: DISCLOSURE })
  expect(box).not.toBeChecked()
  const turnOn = screen.getByRole('button', { name: 'Turn the AI coach on' })
  expect(turnOn).toBeDisabled()
  expect(api.aiOptIn).not.toHaveBeenCalled()

  await user.click(box)
  await user.click(turnOn)

  expect(api.aiOptIn).toHaveBeenCalledExactlyOnceWith(DISCLOSURE)
  expect(onChanged).toHaveBeenCalledExactlyOnceWith(ON)
})

it('shows the new wording, unticked, when the text changed since the page was loaded', async () => {
  const user = userEvent.setup()
  const changed = Object.assign(new Error('This text has changed since the page was loaded.'), { status: 409 })
  vi.spyOn(api, 'aiOptIn').mockRejectedValue(changed)
  const NEWER = { ...OFFERED, disclosure: 'The newer text.' }
  vi.spyOn(api, 'getAiStatus').mockResolvedValue(NEWER)
  const onChanged = vi.fn()
  render(<AiConsent status={OFFERED} onChanged={onChanged} />)
  await user.click(screen.getByRole('checkbox'))
  await user.click(screen.getByRole('button', { name: 'Turn the AI coach on' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('This text has changed')
  expect(onChanged).toHaveBeenCalledExactlyOnceWith(NEWER)
  expect(screen.getByRole('checkbox')).not.toBeChecked()
})

it('can be turned off again at any time, and still shows what is sent', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'aiOptOut').mockResolvedValue(OFFERED)
  const onChanged = vi.fn()
  render(<AiConsent status={ON} onChanged={onChanged} />)

  expect(screen.getByText(DISCLOSURE)).toBeInTheDocument()
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Turn the AI coach off' }))

  expect(api.aiOptOut).toHaveBeenCalledOnce()
  expect(onChanged).toHaveBeenCalledExactlyOnceWith(OFFERED)
})

it('says to reload when the text changed and the new one cannot be loaded', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'aiOptIn').mockRejectedValue(Object.assign(new Error('This text has changed.'), { status: 409 }))
  vi.spyOn(api, 'getAiStatus').mockRejectedValue(new Error('Failed to fetch'))
  const onChanged = vi.fn()
  render(<AiConsent status={OFFERED} onChanged={onChanged} />)
  await user.click(screen.getByRole('checkbox'))
  await user.click(screen.getByRole('button', { name: 'Turn the AI coach on' }))

  expect(await screen.findByText('The new text could not be loaded. Reload the page, then try again.')).toBeInTheDocument()
  expect(onChanged).not.toHaveBeenCalled()
  expect(screen.getByRole('checkbox')).not.toBeChecked()
})

it('says so when the choice could not be saved and changes nothing', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'aiOptIn').mockRejectedValue(new Error('Failed to fetch'))
  const onChanged = vi.fn()
  render(<AiConsent status={OFFERED} onChanged={onChanged} />)
  await user.click(screen.getByRole('checkbox'))
  await user.click(screen.getByRole('button', { name: 'Turn the AI coach on' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  expect(onChanged).not.toHaveBeenCalled()
  expect(screen.getByRole('checkbox')).toBeChecked()
})
