import { describe, expect, it, vi } from 'vitest'
import { api, setSignedOutHandler, toDisplayWeight, toStoredKg, weightLimits } from './api'

describe('weight limits', () => {
  it.each(['imperial', 'metric'])('every value the %s form accepts is stored inside the API range', (units) => {
    const { min, max } = weightLimits(units)
    expect(toStoredKg(min, units)).toBe(30)
    expect(toStoredKg(max, units)).toBeLessThanOrEqual(350)
  })

  it('a stored weight at the limit is displayed inside the form limits', () => {
    expect(toDisplayWeight(30, 'imperial')).toBeGreaterThanOrEqual(weightLimits('imperial').min)
    expect(toDisplayWeight(350, 'imperial')).toBeLessThanOrEqual(weightLimits('imperial').max)
  })

  it('keeps a typed weight at 0.01 kg so it reads back unchanged', () => {
    expect(toDisplayWeight(toStoredKg(180, 'imperial'), 'imperial')).toBe(180)
  })
})

describe('request errors', () => {
  const respond = (status, body) =>
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(body), { status }))

  it('names the field the way the user knows it and drops the Pydantic prefixes', async () => {
    respond(422, { detail: [
      { loc: ['body', 'weight_kg'], msg: 'Input should be greater than or equal to 30' },
      { loc: ['body', 'date'], msg: 'Value error, Date must be from 2000-01-01 to tomorrow' },
    ] })
    await expect(api.addWeight({})).rejects.toThrow(
      'Weight (kg): should be greater than or equal to 30, Date: Date must be from 2000-01-01 to tomorrow',
    )
  })

  it('does not show a regular expression to someone who mistyped their email', async () => {
    respond(422, { detail: [{ loc: ['body', 'email'], msg: "String should match pattern '^[A-Za-z0-9._+-]+@'" }] })
    await expect(api.requestCode('me@localhost')).rejects.toThrow('Email: enter a full address, like name@example.com')
  })

  it('survives a validation item without a message or field', async () => {
    respond(422, { detail: [{}] })
    await expect(api.addWeight({})).rejects.toThrow('Request: ')
  })

  it('carries the status so the app can tell "no profile yet" from a failure', async () => {
    respond(404, { detail: 'No profile yet' })
    await expect(api.getProfile()).rejects.toMatchObject({ status: 404, message: 'No profile yet' })
  })
})

describe('a session that has ended', () => {
  const respond401 = () =>
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ detail: 'Sign in to continue' }), { status: 401 }))

  it('tells the app, so it can show the sign-in screen', async () => {
    const onSignedOut = vi.fn()
    setSignedOutHandler(onSignedOut)
    respond401()
    await expect(api.getLog('2026-12-11')).rejects.toMatchObject({ status: 401 })
    expect(onSignedOut).toHaveBeenCalledOnce()
  })

  it('does not fire for the sign-in calls themselves', async () => {
    const onSignedOut = vi.fn()
    setSignedOutHandler(onSignedOut)
    respond401()
    await expect(api.me()).rejects.toMatchObject({ status: 401 })
    expect(onSignedOut).not.toHaveBeenCalled()
  })
})
