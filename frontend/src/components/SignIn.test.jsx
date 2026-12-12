import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, today } from '../api'
import SignIn from './SignIn'

const ME = { id: 1, email: 'user@example.com', age: 30, is_minor: false }
const yearsAgo = (years) => `${Number(today().slice(0, 4)) - years}${today().slice(4)}`
const failing = (status, message) => Object.assign(new Error(message), { status })

describe('SignIn', () => {
  let user
  let onSignedIn
  beforeEach(() => {
    user = userEvent.setup()
    onSignedIn = vi.fn()
    vi.spyOn(api, 'requestCode').mockResolvedValue({})
    vi.spyOn(api, 'verifyCode').mockResolvedValue(ME)
    render(<SignIn onSignedIn={onSignedIn} />)
  })

  const enterEmail = async (button) => {
    await user.type(screen.getByLabelText('Email'), 'user@example.com')
    await user.click(screen.getByRole('button', { name: button }))
  }
  const enterCode = async (button) => {
    await user.type(await screen.findByLabelText('6-digit code'), '123456')
    await user.click(screen.getByRole('button', { name: button }))
  }
  const enterBirthDate = async (years) => {
    await user.type(screen.getByLabelText('Date of birth'), yearsAgo(years))
    await user.click(screen.getByRole('button', { name: 'Continue' }))
  }

  it('signs a returning person in with email and code only', async () => {
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await enterEmail('Email me a code')
    expect(api.requestCode).toHaveBeenCalledWith('user@example.com')
    await enterCode('Sign in')
    expect(api.verifyCode).toHaveBeenCalledWith({ email: 'user@example.com', code: '123456' })
    expect(onSignedIn).toHaveBeenCalledWith(ME)
  })

  it('creates an account with date of birth and consent', async () => {
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    await enterBirthDate(30)
    await user.click(screen.getByRole('checkbox'))
    await enterEmail('Email me a code')
    await enterCode('Create account')
    expect(api.verifyCode).toHaveBeenCalledWith({
      email: 'user@example.com', code: '123456', birth_date: yearsAgo(30), consent: true,
    })
    expect(onSignedIn).toHaveBeenCalledWith(ME)
  })

  it('turns away someone under 13 before asking for anything else, and does not offer a retry', async () => {
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    await enterBirthDate(12)
    expect(screen.getByRole('heading', { name: "Sorry, you can't use this app." })).toBeInTheDocument()
    expect(screen.queryByLabelText('Email')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Back' }))
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(screen.queryByLabelText('Date of birth')).not.toBeInTheDocument()
    expect(api.requestCode).not.toHaveBeenCalled()
  })

  it('asks a thirteen-year-old for an email like anyone else', async () => {
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    await enterBirthDate(13)
    expect(screen.getByLabelText('Email')).toBeInTheDocument()
  })

  it('moves to sign-up with the same code when the email has no account yet', async () => {
    api.verifyCode.mockRejectedValueOnce(failing(409, 'There is no account for this email yet.'))
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await enterEmail('Email me a code')
    await enterCode('Sign in')

    expect(await screen.findByText(/no account for that email yet/)).toBeInTheDocument()
    await enterBirthDate(30)
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Create account' }))

    expect(api.requestCode).toHaveBeenCalledOnce()
    expect(api.verifyCode).toHaveBeenLastCalledWith({
      email: 'user@example.com', code: '123456', birth_date: yearsAgo(30), consent: true,
    })
    expect(onSignedIn).toHaveBeenCalledWith(ME)
  })

  it('recovers when the kept code no longer works while finishing sign-up', async () => {
    api.verifyCode
      .mockRejectedValueOnce(failing(409, 'There is no account for this email yet.'))
      .mockRejectedValueOnce(failing(400, 'That code has expired. Request a new one.'))
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await enterEmail('Email me a code')
    await enterCode('Sign in')
    await enterBirthDate(30)
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Create account' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('That code has expired')
    // Not a dead end: the same step now offers a fresh code.
    await user.click(screen.getByRole('button', { name: 'Email me a code' }))
    expect(api.requestCode).toHaveBeenCalledTimes(2)
    expect(await screen.findByLabelText('6-digit code')).toHaveValue('')
  })

  it('lets the person go back and correct a mistyped email', async () => {
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await enterEmail('Email me a code')
    await user.click(await screen.findByRole('button', { name: 'Use a different email' }))
    expect(screen.getByLabelText('Email')).toHaveValue('user@example.com')
    expect(screen.getByRole('button', { name: 'Email me a code' })).toBeInTheDocument()
  })

  it('shows what went wrong with a code and lets the person ask for a new one', async () => {
    api.verifyCode.mockRejectedValue(failing(400, 'That code is not right.'))
    await user.click(screen.getByRole('button', { name: 'Sign in' }))
    await enterEmail('Email me a code')
    await enterCode('Sign in')
    expect(await screen.findByRole('alert')).toHaveTextContent('That code is not right.')
    expect(onSignedIn).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Send a new code' }))
    expect(api.requestCode).toHaveBeenCalledTimes(2)
  })

  it('shows the closed screen when the server refuses the birth date', async () => {
    api.verifyCode.mockRejectedValue(failing(403, "Sorry, you can't use this app."))
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    await enterBirthDate(30)
    await user.click(screen.getByRole('checkbox'))
    await enterEmail('Email me a code')
    await enterCode('Create account')
    expect(await screen.findByRole('heading', { name: "Sorry, you can't use this app." })).toBeInTheDocument()

    // The server's answer is remembered like the local check's: no second try with another date.
    await user.click(screen.getByRole('button', { name: 'Back' }))
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(screen.queryByLabelText('Date of birth')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: "Sorry, you can't use this app." })).toBeInTheDocument()
  })
})
