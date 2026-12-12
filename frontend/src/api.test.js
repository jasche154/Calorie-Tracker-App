import { describe, expect, it, vi } from 'vitest'
import {
  api, formatDay, inUserUnits, labelOf, liftWeightLimits, setSignedOutHandler, shiftDate, toDisplayWeight,
  toStoredKg, toStoredLiftKg, weightLimits,
} from './api'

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

describe('lifting weights', () => {
  it.each(['imperial', 'metric'])('every value the %s form accepts is stored inside the API range', (units) => {
    const { min, max } = liftWeightLimits(units)
    expect(toStoredLiftKg(min, units)).toBe(0)
    expect(toStoredLiftKg(max, units)).toBeLessThanOrEqual(500)
    expect(toStoredLiftKg(max * 2, units)).toBe(500)
  })

  it('allows light weights that would be out of range for a body weight', () => {
    expect(toStoredLiftKg(5, 'metric')).toBe(5)
    expect(toDisplayWeight(toStoredLiftKg(25, 'imperial'), 'imperial')).toBe(25)
  })

  it("rewrites the planner's kg advice in the user's units", () => {
    const advice = 'Drop to about 54 kg and build back up, or hold at 60 kg. Add 2.5 kg next time.'
    expect(inUserUnits(advice, 'metric')).toBe(advice)
    expect(inUserUnits(advice, 'imperial')).toBe('Drop to about 119 lb and build back up, or hold at 132.3 lb. Add 5.5 lb next time.')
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

describe('days', () => {
  it('steps across month, year and leap-day boundaries', () => {
    expect(shiftDate('2026-12-01', -1)).toBe('2026-11-30')
    expect(shiftDate('2026-12-31', 1)).toBe('2027-01-01')
    expect(shiftDate('2024-03-01', -1)).toBe('2024-02-29')
  })

  it('names a day briefly, adding the year only when it is not this year', () => {
    expect(formatDay('2026-12-09', '2026-12-11')).toBe('Wed 9 Dec')
    expect(formatDay('2025-12-31', '2026-01-01')).toBe('Wed 31 Dec 2025')
  })
})

describe('new calls', () => {
  const answer = (body) => vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(body)))

  it('edits a log entry with PATCH', async () => {
    answer({})
    await api.editLog(3, { grams: 250 })
    expect(fetch).toHaveBeenCalledWith('/api/log/3', expect.objectContaining({ method: 'PATCH', body: '{"grams":250}' }))
  })

  it('only limits the weigh-in list when asked to', async () => {
    answer([])
    await api.getWeights(7)
    await api.getWeights()
    expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/weights?limit=7', '/api/weights'])
  })

  it('sends only the recipe filters that are set, and thumbs and servings in the body', async () => {
    answer({})
    await api.recipeSuggestions('2026-12-11', '')
    await api.recipeSuggestions('2026-12-11', 'dinner')
    await api.searchRecipes('black bean')
    await api.searchRecipes('')
    await api.rateRecipe('chicken-tacos', null)
    await api.logRecipe('chicken-tacos', { date: '2026-12-11', servings: 1.5 })
    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      '/api/recipes/suggestions?date=2026-12-11',
      '/api/recipes/suggestions?date=2026-12-11&meal_type=dinner',
      '/api/recipes?limit=100&q=black+bean',
      '/api/recipes?limit=100',
      '/api/recipes/chicken-tacos/rating',
      '/api/recipes/chicken-tacos/log',
    ])
    expect(fetch.mock.calls[4][1]).toMatchObject({ method: 'PUT', body: '{"rating":null}' })
    expect(fetch.mock.calls[5][1]).toMatchObject({ method: 'POST', body: '{"date":"2026-12-11","servings":1.5}' })
  })

  it('writes recipe data ids as words', () => {
    expect(labelOf('east_asian')).toBe('East Asian')
    expect(labelOf('vegan')).toBe('Vegan')
  })

  it('asks for recent foods and for a barcode', async () => {
    answer([])
    await api.recentFoods()
    await api.findBarcode('5449000000996')
    expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/foods/recent?limit=10', '/api/foods/barcode/5449000000996'])
  })
})
