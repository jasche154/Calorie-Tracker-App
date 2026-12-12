import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import Account from './Account'

const ME = { id: 1, email: 'user@example.com', age: 30, is_minor: false }

it('deletes the account only after a second, explicit confirmation', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'deleteAccount').mockResolvedValue(null)
  const onSignedOut = vi.fn()
  render(<Account me={ME} onSignedOut={onSignedOut} />)

  await user.click(screen.getByRole('button', { name: 'Delete my account…' }))
  expect(api.deleteAccount).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Keep my account' }))
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Delete my account…' }))
  await user.click(screen.getByRole('button', { name: 'Yes, delete everything' }))
  expect(api.deleteAccount).toHaveBeenCalledOnce()
  expect(onSignedOut).toHaveBeenCalledOnce()
})

it('downloads the export as a file', async () => {
  vi.spyOn(api, 'exportAccount').mockResolvedValue({ account: { email: ME.email } })
  URL.createObjectURL = vi.fn(() => 'blob:export')
  URL.revokeObjectURL = vi.fn()
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  render(<Account me={ME} onSignedOut={() => {}} />)

  await userEvent.click(screen.getByRole('button', { name: 'Download my data' }))

  expect(click).toHaveBeenCalledOnce()
  expect(click.mock.contexts[0].download).toBe('my-data.json')
  // The URL is released later, not straight away: some browsers cancel the download otherwise.
  expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  expect(document.querySelector('a[download]')).toBeNull()
})

it('says so when signing out fails and stays signed in', async () => {
  vi.spyOn(api, 'signOut').mockRejectedValue(new Error('Failed to fetch'))
  const onSignedOut = vi.fn()
  render(<Account me={ME} onSignedOut={onSignedOut} />)
  await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch')
  expect(onSignedOut).not.toHaveBeenCalled()
})

it('sends one delete however many times the button is pressed', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'deleteAccount').mockReturnValue(new Promise(() => {}))
  render(<Account me={ME} onSignedOut={() => {}} />)
  await user.click(screen.getByRole('button', { name: 'Delete my account…' }))
  const confirm = screen.getByRole('button', { name: 'Yes, delete everything' })
  await user.click(confirm)
  await user.click(confirm)
  expect(api.deleteAccount).toHaveBeenCalledOnce()
  expect(screen.getByRole('button', { name: 'Download my data' })).toBeDisabled()
})
