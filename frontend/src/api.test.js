import { describe, expect, it, vi } from 'vitest'
import { api, toDisplayWeight, toStoredKg, weightLimits } from './api'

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

  it('survives a validation item without a message or field', async () => {
    respond(422, { detail: [{}] })
    await expect(api.addWeight({})).rejects.toThrow('Request: ')
  })

  it('carries the status so the app can tell "no profile yet" from a failure', async () => {
    respond(404, { detail: 'No profile yet' })
    await expect(api.getProfile()).rejects.toMatchObject({ status: 404, message: 'No profile yet' })
  })
})
